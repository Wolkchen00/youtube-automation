"""Buffer GraphQL API'si (https://api.buffer.com/): TikTok paylasimi ve ortak Buffer istemcisi.

Ileri saatli Instagram da Buffer'dan gider (buffer_instagram.py bu modulun `paylas`ini
kullanir). Yayin_Zamanlayici/buffer_zamanla.py ve Shorts_Fabrikasi/infrastructure/
buffer_publisher.py derslerinin tasindigi yer:
- createPost bir UNION dondurur. Hata da HTTP 200 ile ve `errors` alani BOS gelir:
  `__typename != PostActionSuccess` ise BASARISIZ.
- TikTok basligi `metadata.tiktok.title` ister.
- Ozel kapak GORSELI gitmez; kapak karesi `assets.video.metadata.thumbnailOffset` (ms).
- Ucretsiz plan: kanal basina 10 bekleyen gonderi (dolu ise istek atilmadan reddedilir).

25 Kas 2026 salt okuma semasi (bu hesapla olculdu):
- TikTokPostMetadataInput { title, isAiGenerated }: yapay zeka etiketi VAR, ilk yorum YOK.
- Post { status, externalLink, sentAt, error{message}, metrics[...] }: gonderildikten sonra
  externalLink TikTok video adresidir; metrics izlenme/begeni/yorum/paylasim verir.
- Istek tavani basligi `ratelimit: "15m"; r=146; ..., "24h"; r=596; ..., "30d"; r=2996`
  (pencere basina 150 / 600 / 3000). `x-ratelimit-remaining` 30 GUNLUK penceredir.
- dailyPostingLimits: kanal basina gunde 25.

27 Kas 2026 canli TASLAK denemeleri (saveToDraft, okundu, hemen deletePost; hicbir sey
yayinlanmadi), kanal aksam.dizisi TikTok:
- catbox adresi createPost'ta da editPost'ta da "Invalid post: Video could not be read from
  its URL" (InvalidInputError) ile reddedildi. Drive ve kie adresi kabul edildi. Barindirma
  sirasi buna gore (barindirma.BUFFER_SIRA); okunamayan adreste siradaki servis denenir.
- editPost { id, assets } YALNIZ videoyu degistirir: dueAt, metin, durum (draft) aynen kaldi,
  yeni kaynak + yeni thumbnailOffset okundu. Bekci olen adresi boyle yeniler.
- Son kare hilesi (kapak_karesi.py): 6.0 sn videoya 0.3 sn kirmizi kapak eklendi,
  thumbnailOffset 6150 verildi; Buffer'in urettigi kapak karesi (images.buffer.com) KIRMIZI,
  yani kapak gorseli. TikTok'a giden kare zamani bu deger (API: video_cover_timestamp_ms).
- Varlik `video { durationMs, thumbnailOffset }` geri okunuyor; Buffer videoyu kaydederken
  kaynak adresi degistirmiyor (source hala barindirma adresi): adres gonderi anina dek yasamali.
"""
from __future__ import annotations

import os
import re
import tempfile
from datetime import timedelta
from pathlib import Path

from ..env import logger
from . import barindirma, ortak

BUFFER_API = "https://api.buffer.com/"
SIRA_TAVANI = 10
SLOT_TUTAN = ["scheduled", "sending", "draft", "needs_approval", "error"]
YOKLAMA_ARALIKLARI = (10, 15, 20, 30, 45, 60)
AZAMI_BEKLEME_SN = 600
ZAMAN_PAYI = timedelta(minutes=2)
UYARI_ESIKLERI = {"15m": 15, "24h": 50, "30d": 200}
TIKTOK_METIN_TAVANI = 2200
AZAMI_BARINDIRMA = 2
OKUNAMADI = "could not be read"
SERVIS_ADI = {"tiktok": "TikTok", "instagram": "Instagram"}

_SONUC_PARCALARI = """
  ... on RestProxyError { message }
  ... on InvalidInputError { message }
  ... on LimitReachedError { message }
  ... on UnauthorizedError { message }
  ... on NotFoundError { message }
  ... on UnexpectedError { message }"""

OLUSTUR = """mutation($i:CreatePostInput!){ createPost(input:$i){
  __typename
  ... on PostActionSuccess { post { id status dueAt externalLink } }""" + _SONUC_PARCALARI + """
} }"""

DUZENLE = """mutation($i:EditPostInput!){ editPost(input:$i){
  __typename
  ... on PostActionSuccess { post { id status dueAt } }""" + _SONUC_PARCALARI + """
} }"""

SIL = """mutation($i:DeletePostInput!){ deletePost(input:$i){
  __typename ... on DeletePostSuccess { id } ... on VoidMutationError { message } } }"""

KANALLAR = """query($k:ChannelsInput!){ channels(input:$k){
  id name service isDisconnected isLocked } }"""

DOLULUK = """query($i:PostsInput!,$d:DailyPostingLimitsInput!){
  posts(first:50,input:$i){ edges{ node{ id status } } }
  dailyPostingLimits(input:$d){ channelId isAtLimit limit sent scheduled } }"""

GONDERI = """query($i:PostInput!){ post(input:$i){
  id status dueAt sentAt externalLink error{ message } } }"""

_ORAN = re.compile(r'"(\w+)"\s*;\s*r=(\d+)')


class KanalYok(ortak.KimlikHatasi):
    """Profilde tanimli Buffer kanali bu hesapta bagli degil (ya da kopuk/kilitli)."""


class Buffer:
    def __init__(self, anahtar: str):
        ortak.gizli_kaydet(anahtar)
        self._anahtar = anahtar
        self.kalan: dict[str, int] = {}
        self.istek_sayisi = 0

    def _oran_oku(self, basliklar) -> None:
        try:
            ham = basliklar.get("ratelimit") or basliklar.get("RateLimit") or ""
        except AttributeError:
            ham = ""
        for pencere, kalan in _ORAN.findall(str(ham)):
            self.kalan[pencere] = int(kalan)
            esik = UYARI_ESIKLERI.get(pencere)
            if esik is not None and int(kalan) <= esik:
                logger.warning(f"⚠️ Buffer istek hakki azaldi: {pencere} penceresinde {kalan} kaldi")

    def sor(self, sorgu: str, degiskenler: dict | None = None) -> dict:
        self.istek_sayisi += 1
        r = ortak.istek("POST", BUFFER_API, json={"query": sorgu, "variables": degiskenler or {}},
                        headers={"Authorization": f"Bearer {self._anahtar}"}, timeout=60)
        self._oran_oku(getattr(r, "headers", {}) or {})
        if r.status_code == 429:
            raise ortak.KotaHatasi("Buffer istek siniri doldu (HTTP 429); bu kosuda tekrar denenmez")
        govde = ortak.json_govde(r)
        if "ham" in govde and len(govde) == 1:
            raise ortak.YayinHatasi(f"Buffer JSON donmedi (HTTP {r.status_code})")
        hatalar = govde.get("errors") or []
        if hatalar:
            mesaj = ortak.maskele("; ".join(str((h or {}).get("message", h)) for h in hatalar)[:400])
            kodlar = {str(((h or {}).get("extensions") or {}).get("code") or "") for h in hatalar}
            if "rate" in mesaj.lower() and "limit" in mesaj.lower() or "RATE_LIMIT_EXCEEDED" in kodlar:
                raise ortak.KotaHatasi(f"Buffer istek siniri: {mesaj}")
            if "UNAUTHENTICATED" in kodlar or r.status_code == 401:
                raise ortak.KimlikHatasi(f"Buffer anahtari gecersiz: {mesaj}")
            raise ortak.YayinHatasi(f"Buffer hatasi (HTTP {r.status_code}): {mesaj}")
        if r.status_code >= 400:
            raise ortak.YayinHatasi(f"Buffer HTTP {r.status_code}")
        return govde.get("data") or {}


def organizasyon(b: Buffer) -> str:
    sabit = os.getenv("BUFFER_ORG_ID", "").strip()
    if sabit:
        return sabit
    orglar = ((b.sor("query{ account{ organizations{ id name } } }").get("account") or {})
              .get("organizations")) or []
    if len(orglar) != 1:
        raise ortak.YayinHatasi(f"{len(orglar)} Buffer organizasyonu var; BUFFER_ORG_ID ile birini sec")
    return str(orglar[0]["id"])


def kanallar(b: Buffer, org: str) -> list[dict]:
    return b.sor(KANALLAR, {"k": {"organizationId": org}}).get("channels") or []


def kanal_bul(b: Buffer, org: str, ad: str, servis: str = "tiktok") -> dict:
    """Bu hesaptaki `servis` (tiktok/instagram) kanali. Yoksa/kopuksa KanalYok."""
    servis_adi = SERVIS_ADI.get(servis, servis)
    hepsi = kanallar(b, org)
    adaylar = [k for k in hepsi if k.get("service") == servis
               and str(k.get("name") or "").casefold() == str(ad).casefold()]
    if not adaylar:
        bagli = sorted(str(k.get("name")) for k in hepsi if k.get("service") == servis)
        raise KanalYok(f"Buffer'da '{ad}' {servis_adi} kanali yok (bu hesapta bagli {servis_adi}: "
                       f"{bagli or 'yok'}); Buffer'da bagla")
    kanal = adaylar[0]
    if kanal.get("isDisconnected"):
        raise KanalYok(f"Buffer'daki '{ad}' {servis_adi} baglantisi kopuk; Buffer'da yeniden bagla")
    if kanal.get("isLocked"):
        raise KanalYok(f"Buffer'daki '{ad}' kanali kilitli (plan siniri)")
    return kanal


def yer_var_mi(b: Buffer, org: str, kanal_id: str) -> None:
    veri = b.sor(DOLULUK, {
        "i": {"organizationId": org, "filter": {"channelIds": [kanal_id], "status": SLOT_TUTAN}},
        "d": {"channelIds": [kanal_id]},
    })
    dolu = len(((veri.get("posts") or {}).get("edges")) or [])
    if dolu >= SIRA_TAVANI:
        raise ortak.KotaHatasi(
            f"Buffer kanalinda {dolu}/{SIRA_TAVANI} bekleyen gonderi var (ucretsiz plan tavani)"
        )
    for gun in veri.get("dailyPostingLimits") or []:
        if gun.get("channelId") == kanal_id and gun.get("isAtLimit"):
            raise ortak.KotaHatasi(f"Buffer gunluk paylasim siniri dolu ({gun.get('limit')})")


def tiktok_kimligi(link: str | None) -> str | None:
    eslesme = re.search(r"/video/(\d+)", str(link or ""))
    return eslesme.group(1) if eslesme else None


def _gonderildi_govdesi(post: dict, ek: dict | None = None, uyarilar=None, platform: str = "tiktok") -> dict:
    link = post.get("externalLink")
    bilgi = {"buffer_post_id": post.get("id"), "sent_at": post.get("sentAt")}
    if platform == "tiktok":
        tiktok_id = tiktok_kimligi(link)
        bilgi["tiktok_video_id"] = tiktok_id
        kimlik = tiktok_id or f"buffer:{post.get('id')}"
    else:
        kimlik = f"buffer:{post.get('id')}"
    bilgi.update(ek or {})
    return ortak.basari(platform, post_id=kimlik, url=link or None, ek=bilgi, uyarilar=uyarilar)


def gonderi(b: Buffer, post_id: str) -> dict:
    return b.sor(GONDERI, {"i": {"id": post_id}}).get("post") or {}


def adres_degistir(b: Buffer, post_id: str, adres: str, ofset: int | None = None) -> None:
    """Zamanli gonderinin videosunu yeni adresle degistir (editPost, yalniz assets). Olmazsa YayinHatasi."""
    video: dict = {"url": adres}
    if ofset is not None:
        video["metadata"] = {"thumbnailOffset": int(ofset)}
    sonuc = b.sor(DUZENLE, {"i": {"id": post_id, "assets": [{"video": video}]}}).get("editPost") or {}
    if sonuc.get("__typename") != "PostActionSuccess":
        mesaj = ortak.maskele(str(sonuc.get("message") or sonuc)[:300])
        raise ortak.YayinHatasi(f"Buffer editPost reddetti ({sonuc.get('__typename')}): {mesaj}")


def sil(b: Buffer, post_id: str) -> bool:
    sonuc = b.sor(SIL, {"i": {"id": post_id}}).get("deletePost") or {}
    return sonuc.get("__typename") == "DeletePostSuccess"


def bekle(b: Buffer, post_id: str) -> tuple[str, dict]:
    """('sent' | 'error' | 'pending', post). Zaman asiminda 'pending' (Buffer'da kuyrukta)."""
    bas = ortak._SAAT()
    sira = 0
    post: dict = {}
    while True:
        ortak._UYU(YOKLAMA_ARALIKLARI[min(sira, len(YOKLAMA_ARALIKLARI) - 1)])
        sira += 1
        try:
            post = gonderi(b, post_id) or post
        except ortak.KotaHatasi:
            return "pending", post
        except ortak.YayinHatasi as hata:
            logger.warning(f"Buffer gonderi durumu okunamadi ({hata}); tekrar denenecek")
        durum = str(post.get("status") or "")
        if durum == "sent":
            return "sent", post
        if durum == "error":
            return "error", post
        if ortak._SAAT() - bas >= AZAMI_BEKLEME_SN:
            return "pending", post


# --------------------------------------------------------------------------- girdi ve hazirlik

def girdi(kanal_id: str, metin: str, adres: str, metadata: dict, zaman, ofset: int | None = None) -> dict:
    video = {"url": adres}
    if ofset is not None:
        video["metadata"] = {"thumbnailOffset": int(ofset)}
    sonuc = {
        "channelId": kanal_id,
        "text": metin,
        "assets": [{"video": video}],
        "metadata": metadata,
        "schedulingType": "automatic",
        "needsApproval": False,
        "mode": "shareNow",
    }
    if zaman is not None:
        sonuc["mode"] = "customScheduled"
        sonuc["dueAt"] = ortak.iso_z(zaman)
    return sonuc


def girdi_kur(kanal_id: str, metin: str, baslik: str, adres: str, zaman, sec) -> dict:
    """TikTok girdisi (geriye uyum)."""
    return girdi(kanal_id, metin, adres, {"tiktok": tiktok_metadata(baslik, sec)}, zaman, sec.tiktok_kapak_ms)


def tiktok_metadata(baslik: str, sec) -> dict:
    tiktok = {"title": str(baslik or "")[:90]}
    if sec.yapay_zeka is not None:
        tiktok["isAiGenerated"] = bool(sec.yapay_zeka)
    return tiktok


def ilk_yorumu_metne_ekle(metin: str, ilk_yorum: str, acik: bool = True) -> tuple[str, str | None, str | None]:
    """(metin, sonuc notu, uyari). TikTok'ta yorum yazan API yok: ilk yorum aciklamanin sonuna."""
    yorum = str(ilk_yorum or "").strip()
    if not yorum:
        return metin, None, None
    if not acik:
        return metin, "yazilmadi (aciklamaya ekleme kapali)", \
            "TikTok ilk yorumu yazilmadi (API'de yorum yok, aciklamaya ekleme kapali)"
    if yorum in metin:
        return metin, "aciklamada zaten var", None
    yeni = f"{metin.rstrip()}\n\n{yorum}" if metin.strip() else yorum
    if len(yeni) > TIKTOK_METIN_TAVANI:
        return metin, "eklenmedi (aciklama 2.200 haneyi asardi)", \
            f"TikTok ilk yorumu aciklamaya sigmadi ({len(yeni)} > {TIKTOK_METIN_TAVANI} hane); eklenmedi"
    return yeni, "aciklamanin sonuna eklendi (TikTok API'sinde yorum yok)", None


def video_hazirla(dosya: Path, kapak_dosya, kare_kapak: bool, gecici: Path) -> tuple[Path, int | None, str | None, str | None]:
    """(gidecek dosya, kapak ofseti ms, kapak notu, uyari). Kapak hilesi olmazsa orijinal gider."""
    if not kapak_dosya:
        return dosya, None, None, None
    if not kare_kapak:
        return dosya, None, "kare kapak kapali (kapak gorseli kullanilmadi)", None
    from . import kapak_karesi
    try:
        yol, ofset = kapak_karesi.kapakli_kopya(dosya, kapak_dosya, gecici)
    except ortak.YayinHatasi as hata:
        return dosya, None, None, f"kapak karesi eklenemedi, varsayilan kare ile devam: {ortak.maskele(hata)}"
    return yol, ofset, f"kapak gorseli son {kapak_karesi.PARCA_SN} sn kare olarak eklendi ({ofset} ms)", None


def _olustur(b: Buffer, kanal_id: str, dosya: Path, metin: str, metadata: dict, zaman, ofset,
             gereken: timedelta, yenilenebilir: bool) -> tuple[dict, str, str]:
    """(createPost sonucu, adres, servis). Buffer adresi okuyamazsa siradaki barindirma denenir."""
    denenen = 0
    for adres, servis in barindirma.adresler(dosya, en_az_sure=gereken, sira_=barindirma.buffer_sira(),
                                             yenilenebilir=yenilenebilir):
        denenen += 1
        sonuc = b.sor(OLUSTUR, {"i": girdi(kanal_id, metin, adres, metadata, zaman, ofset)}).get("createPost") or {}
        if (sonuc.get("__typename") != "PostActionSuccess" and OKUNAMADI in str(sonuc.get("message") or "").lower()
                and denenen < AZAMI_BARINDIRMA):
            logger.warning(f"Buffer {servis} adresinden videoyu okuyamadi; siradaki barindirma deneniyor")
            barindirma.birak(adres, servis)
            continue
        return sonuc, adres, servis
    raise ortak.YayinHatasi("video icin Buffer'in okuyabildigi herkese acik adres alinamadi (barindirma)")


def _sil_sessiz(yol: Path | None) -> None:
    if yol is not None:
        try:
            yol.unlink()
        except OSError:
            pass


def paylas(platform: str, profil: dict, video_path, metin: str, metadata: dict, sec, *,
           kapak_dosya=None, sabit_ofset: int | None = None, uyarilar: list[str] | None = None,
           ek: dict | None = None, takip_ek: dict | None = None, on_hazirlik=None) -> dict | None:
    """Buffer'a tek gonderi (TikTok ya da Instagram). Ileri saatli ise customScheduled + takip.

    Ileri saatli gonderide gidecek dosyanin kopyasi `buffer_videolar/`'da gonderi gidene dek
    TUTULUR (bekci adres olurse oradan yeniden barindirir) ve buffer_takip'e yazilir."""
    from . import profiller

    etiket = platform.upper()
    anahtar_env = profiller.buffer_anahtar_env(profil, platform)
    anahtar, kaynak = profiller.env_anahtari(anahtar_env)
    if not anahtar:
        logger.error(f"❌ {etiket} Buffer anahtari yok: profil {profil['profil']}, anahtar {kaynak}")
        return None
    kanal_adi = profiller.buffer_kanal_adi(profil, platform)
    if not kanal_adi:
        alan = "buffer_instagram" if platform == "instagram" else "buffer_tiktok"
        logger.error(f"❌ {etiket} profil {profil['profil']} icin Buffer kanali tanimsiz ({alan})")
        return None

    uyarilar = list(uyarilar or [])
    ek = dict(ek or {})
    zaman = ortak.zaman_coz(sec.zaman)
    if zaman is not None and zaman <= ortak.simdi() + ZAMAN_PAYI:
        logger.warning(f"⚠️ {etiket} zaman {ortak.iso_z(zaman)} gecmis ya da cok yakin; hemen paylasiliyor")
        zaman = None

    b = Buffer(anahtar)
    org = organizasyon(b)
    kanal = kanal_bul(b, org, kanal_adi, platform)
    yer_var_mi(b, org, kanal["id"])

    saklanan: Path | None = None
    with tempfile.TemporaryDirectory(prefix=f"ucretsiz_{platform}_") as gecici:
        dosya = Path(video_path)
        if on_hazirlik is not None:
            dosya = on_hazirlik(dosya, Path(gecici))
        dosya, ofset, kapak_notu, kapak_uyarisi = video_hazirla(dosya, kapak_dosya, sec.kare_kapak, Path(gecici))
        if kapak_notu:
            ek["cover"] = kapak_notu
        if kapak_uyarisi:
            uyarilar.append(kapak_uyarisi)
        if ofset is None:
            ofset = sabit_ofset
        if zaman is not None:
            from . import buffer_takip
            saklanan = buffer_takip.video_sakla(dosya)
            dosya = saklanan
        gereken = (zaman - ortak.simdi()) if zaman is not None else timedelta(minutes=30)
        try:
            sonuc, adres, servis = _olustur(b, kanal["id"], dosya, metin, metadata, zaman, ofset, gereken,
                                            yenilenebilir=zaman is not None)
        except ortak.AgHatasi as hata:
            # Istek Buffer'a ulasip gonderi olusmus olabilir; kimlik yok. Yeniden gonderme YOK.
            ortak.bekleyen_kaydet(platform, f"createPost cevabi alinamadi, gonderi olusmus olabilir: {hata}", None)
            logger.error(f"❌ {etiket} Buffer cevabi alinamadi; mukerrer riskine karsi yeniden gonderilmeyecek")
            _sil_sessiz(saklanan)  # gonderi kimligi yok: takip edilemez, kopya ise yaramaz
            return None
        except ortak.YayinHatasi:
            _sil_sessiz(saklanan)
            raise
    tur = sonuc.get("__typename")
    post = sonuc.get("post") or {}
    post_id = str(post.get("id") or "")
    if tur != "PostActionSuccess" or not post_id:
        mesaj = ortak.maskele(str(sonuc.get("message") or sonuc)[:300])
        logger.error(f"❌ {etiket} Buffer reddetti (HTTP 200, {tur}): {mesaj}")
        barindirma.birak(adres, servis)
        _sil_sessiz(saklanan)
        return None
    ek.update({"buffer_post_id": post_id, "buffer_channel": kanal.get("name"), "hosting": servis,
               "ai_label": (metadata.get(platform) or {}).get("isAiGenerated")})
    if ofset is not None:
        ek["thumbnail_offset_ms"] = ofset

    if zaman is not None:
        ek["due_at"] = post.get("dueAt") or ortak.iso_z(zaman)
        try:
            from . import buffer_takip
            buffer_takip.kaydet(
                post_id=post_id, profil=profil["profil"], platform=platform, anahtar_env=anahtar_env,
                kanal=kanal.get("name"), due_at=ek["due_at"], video=saklanan, adres=adres, servis=servis,
                ofset=ofset, **(takip_ek or {}))
            ek["takip"] = "bekci (adres sagligi" + (", ilk yorum" if (takip_ek or {}).get("ilk_yorum") else "") + ")"
        except Exception as hata:  # noqa: BLE001 , gonderi Buffer'da kuruldu; takip yazilamadi uyarisi
            uyarilar.append(f"Buffer gonderisi kuruldu ama takip kaydi yazilamadi: {ortak.maskele(hata)}")
        return ortak.basari(platform, post_id=f"buffer:{post_id}", status="scheduled", ek=ek, uyarilar=uyarilar)

    durum, post = bekle(b, post_id)
    if durum == "sent":
        barindirma.birak(adres, servis)
        return _gonderildi_govdesi(post, ek, uyarilar, platform)
    if durum == "error":
        barindirma.birak(adres, servis)
        mesaj = ortak.maskele(str((post.get("error") or {}).get("message") or "bilinmeyen hata")[:300])
        logger.error(f"❌ {etiket} Buffer gonderisi hata verdi: {mesaj}")
        return None
    ortak.bekleyen_kaydet(
        platform, f"Buffer gonderisi {AZAMI_BEKLEME_SN} sn icinde gitmedi (durum {post.get('status')})",
        f"buffer:{profil['profil']}:{post_id}",
    )
    logger.error(f"❌ {etiket} gonderisi Buffer kuyrugunda; dogrulanamadi, yeniden gonderilmeyecek")
    return None


# --------------------------------------------------------------------------- TikTok

def yayinla(video_path, baslik: str, kullanici: str, social_caption: str, ilk_yorum: str,
            sec, profil: dict) -> dict | None:
    uyarilar: list[str] = []
    metin = str(social_caption or baslik or "")[:2100]
    metin, yorum_notu, yorum_uyarisi = ilk_yorumu_metne_ekle(metin, ilk_yorum, sec.tiktok_ilk_yorum_metne)
    if yorum_uyarisi:
        uyarilar.append(yorum_uyarisi)
    ek = {"first_comment": yorum_notu} if yorum_notu else {}
    return paylas("tiktok", profil, video_path, metin, {"tiktok": tiktok_metadata(baslik, sec)}, sec,
                  kapak_dosya=sec.tiktok_kapak_dosya, sabit_ofset=sec.tiktok_kapak_ms, uyarilar=uyarilar, ek=ek)


def mutabakat(profil: dict, post_id: str, platform: str = "tiktok") -> tuple[str, str, dict | None]:
    from . import profiller

    anahtar, _ = profiller.buffer_anahtar(profil, "instagram" if platform == "instagram" else "tiktok")
    if not anahtar:
        return "pending", "Buffer anahtari yok", None
    try:
        post = gonderi(Buffer(anahtar), post_id)
    except ortak.YayinHatasi as hata:
        return "pending", f"Buffer gonderisi okunamadi: {hata}", None
    durum = str(post.get("status") or "")
    if durum == "sent":
        return "success", "Buffer gonderisi sent", _gonderildi_govdesi(post, {"reconciled": True}, platform=platform)
    if durum == "error":
        return "failure", ortak.maskele(str((post.get("error") or {}).get("message") or "error")), post
    return "pending", f"Buffer gonderisi {durum or 'belirsiz'}", post

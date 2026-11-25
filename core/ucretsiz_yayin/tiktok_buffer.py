"""TikTok'a Buffer GraphQL API'si (https://api.buffer.com/) uzerinden paylasim.

Yayin_Zamanlayici/buffer_zamanla.py ve Shorts_Fabrikasi/infrastructure/buffer_publisher.py
derslerinin tasindigi yer:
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
"""
from __future__ import annotations

import os
import re
from datetime import timedelta

from ..env import logger
from . import barindirma, ortak

BUFFER_API = "https://api.buffer.com/"
SIRA_TAVANI = 10
SLOT_TUTAN = ["scheduled", "sending", "draft", "needs_approval", "error"]
YOKLAMA_ARALIKLARI = (10, 15, 20, 30, 45, 60)
AZAMI_BEKLEME_SN = 600
ZAMAN_PAYI = timedelta(minutes=2)
UYARI_ESIKLERI = {"15m": 15, "24h": 50, "30d": 200}

OLUSTUR = """mutation($i:CreatePostInput!){ createPost(input:$i){
  __typename
  ... on PostActionSuccess { post { id status dueAt externalLink } }
  ... on RestProxyError { message }
  ... on InvalidInputError { message }
  ... on LimitReachedError { message }
  ... on UnauthorizedError { message }
  ... on NotFoundError { message }
  ... on UnexpectedError { message }
} }"""

KANALLAR = """query($k:ChannelsInput!){ channels(input:$k){
  id name service isDisconnected isLocked } }"""

DOLULUK = """query($i:PostsInput!,$d:DailyPostingLimitsInput!){
  posts(first:50,input:$i){ edges{ node{ id status } } }
  dailyPostingLimits(input:$d){ channelId isAtLimit limit sent scheduled } }"""

GONDERI = """query($i:PostInput!){ post(input:$i){
  id status dueAt sentAt externalLink error{ message } } }"""

_ORAN = re.compile(r'"(\w+)"\s*;\s*r=(\d+)')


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


def kanal_bul(b: Buffer, org: str, ad: str) -> dict:
    kanallar = b.sor(KANALLAR, {"k": {"organizationId": org}}).get("channels") or []
    adaylar = [k for k in kanallar if k.get("service") == "tiktok"
               and str(k.get("name") or "").casefold() == str(ad).casefold()]
    if not adaylar:
        bagli = sorted(str(k.get("name")) for k in kanallar if k.get("service") == "tiktok")
        raise ortak.KimlikHatasi(f"Buffer'da '{ad}' TikTok kanali yok (bagli TikTok: {bagli or 'yok'})")
    kanal = adaylar[0]
    if kanal.get("isDisconnected"):
        raise ortak.KimlikHatasi(f"Buffer'daki '{ad}' TikTok baglantisi kopuk; Buffer'da yeniden bagla")
    if kanal.get("isLocked"):
        raise ortak.KimlikHatasi(f"Buffer'daki '{ad}' kanali kilitli (plan siniri)")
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


def _gonderildi_govdesi(post: dict, ek: dict | None = None, uyarilar=None) -> dict:
    link = post.get("externalLink")
    tiktok_id = tiktok_kimligi(link)
    bilgi = {"buffer_post_id": post.get("id"), "tiktok_video_id": tiktok_id,
             "sent_at": post.get("sentAt")}
    bilgi.update(ek or {})
    return ortak.basari("tiktok", post_id=tiktok_id or f"buffer:{post.get('id')}",
                        url=link or None, ek=bilgi, uyarilar=uyarilar)


def gonderi(b: Buffer, post_id: str) -> dict:
    return b.sor(GONDERI, {"i": {"id": post_id}}).get("post") or {}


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


def girdi_kur(kanal_id: str, metin: str, baslik: str, adres: str, zaman, sec) -> dict:
    video = {"url": adres}
    if sec.tiktok_kapak_ms is not None:
        video["metadata"] = {"thumbnailOffset": int(sec.tiktok_kapak_ms)}
    tiktok = {"title": str(baslik or "")[:90]}
    if sec.yapay_zeka is not None:
        tiktok["isAiGenerated"] = bool(sec.yapay_zeka)
    girdi = {
        "channelId": kanal_id,
        "text": metin,
        "assets": [{"video": video}],
        "metadata": {"tiktok": tiktok},
        "schedulingType": "automatic",
        "needsApproval": False,
        "mode": "shareNow",
    }
    if zaman is not None:
        girdi["mode"] = "customScheduled"
        girdi["dueAt"] = ortak.iso_z(zaman)
    return girdi


def yayinla(video_path, baslik: str, kullanici: str, social_caption: str, ilk_yorum: str,
            sec, profil: dict) -> dict | None:
    from . import profiller

    anahtar, kaynak = profiller.buffer_anahtar(profil)
    if not anahtar:
        logger.error(f"❌ TIKTOK Buffer anahtari yok: profil {profil['profil']}, anahtar {kaynak}")
        return None
    kanal_adi = profil.get("buffer_tiktok")
    if not kanal_adi:
        logger.error(f"❌ TIKTOK profil {profil['profil']} icin Buffer TikTok kanali tanimsiz (buffer_tiktok)")
        return None

    uyarilar: list[str] = []
    if ilk_yorum:
        uyarilar.append("Buffer TikTok ilk yorumu desteklemiyor; ilk yorum yazilmadi")
    zaman = ortak.zaman_coz(sec.zaman)
    if zaman is not None and zaman <= ortak.simdi() + ZAMAN_PAYI:
        logger.warning(f"⚠️ TIKTOK zaman {ortak.iso_z(zaman)} gecmis ya da cok yakin; hemen paylasiliyor")
        zaman = None

    b = Buffer(anahtar)
    org = organizasyon(b)
    kanal = kanal_bul(b, org, kanal_adi)
    yer_var_mi(b, org, kanal["id"])

    gereken = (zaman - ortak.simdi()) if zaman is not None else timedelta(minutes=30)
    adres, servis = next(barindirma.adresler(video_path, en_az_sure=gereken), (None, None))
    if not adres:
        raise ortak.YayinHatasi("video icin herkese acik adres alinamadi (barindirma)")

    metin = str(social_caption or baslik or "")[:2100]
    girdi = girdi_kur(kanal["id"], metin, baslik, adres, zaman, sec)
    try:
        sonuc = b.sor(OLUSTUR, {"i": girdi}).get("createPost") or {}
    except ortak.AgHatasi as hata:
        # Istek Buffer'a ulasip gonderi olusmus olabilir; kimlik yok. Yeniden gonderme YOK.
        ortak.bekleyen_kaydet("tiktok", f"createPost cevabi alinamadi, gonderi olusmus olabilir: {hata}", None)
        logger.error("❌ TIKTOK Buffer cevabi alinamadi; mukerrer riskine karsi yeniden gonderilmeyecek")
        return None
    tur = sonuc.get("__typename")
    if tur != "PostActionSuccess":
        mesaj = ortak.maskele(str(sonuc.get("message") or sonuc)[:300])
        logger.error(f"❌ TIKTOK Buffer reddetti (HTTP 200, {tur}): {mesaj}")
        return None
    post = sonuc.get("post") or {}
    post_id = str(post.get("id") or "")
    if not post_id:
        logger.error("❌ TIKTOK Buffer gonderi kimligi dondurmedi")
        return None
    ek = {"buffer_post_id": post_id, "buffer_channel": kanal.get("name"), "hosting": servis,
          "ai_label": girdi["metadata"]["tiktok"].get("isAiGenerated")}

    if zaman is not None:
        ek["due_at"] = post.get("dueAt") or ortak.iso_z(zaman)
        return ortak.basari("tiktok", post_id=f"buffer:{post_id}", status="scheduled",
                            ek=ek, uyarilar=uyarilar)

    durum, post = bekle(b, post_id)
    if durum == "sent":
        return _gonderildi_govdesi(post, ek, uyarilar)
    if durum == "error":
        mesaj = ortak.maskele(str((post.get("error") or {}).get("message") or "bilinmeyen hata")[:300])
        logger.error(f"❌ TIKTOK Buffer gonderisi hata verdi: {mesaj}")
        return None
    ortak.bekleyen_kaydet(
        "tiktok", f"Buffer gonderisi {AZAMI_BEKLEME_SN} sn icinde gitmedi (durum {post.get('status')})",
        f"buffer:{profil['profil']}:{post_id}",
    )
    logger.error("❌ TIKTOK gonderisi Buffer kuyrugunda; dogrulanamadi, yeniden gonderilmeyecek")
    return None


def mutabakat(profil: dict, post_id: str) -> tuple[str, str, dict | None]:
    from . import profiller

    anahtar, _ = profiller.buffer_anahtar(profil)
    if not anahtar:
        return "pending", "Buffer anahtari yok", None
    try:
        post = gonderi(Buffer(anahtar), post_id)
    except ortak.YayinHatasi as hata:
        return "pending", f"Buffer gonderisi okunamadi: {hata}", None
    durum = str(post.get("status") or "")
    if durum == "sent":
        return "success", "Buffer gonderisi sent", _gonderildi_govdesi(post, {"reconciled": True})
    if durum == "error":
        return "failure", ortak.maskele(str((post.get("error") or {}).get("message") or "error")), post
    return "pending", f"Buffer gonderisi {durum or 'belirsiz'}", post

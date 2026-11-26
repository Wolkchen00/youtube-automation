"""YouTube'a dogrudan yukleme (Data API v3, resumable `videos.insert`).

Ornek alinan canli kod: Kick_Kesit/araclar/yt_yukle.py (gizli + publishAt zamanlama,
kapak hatasi videoyu kaybettirmez, `embeddable` acik kalir) ve
Hold_Your_City/araclar/yayinla.py:99 (yanlis kanala yukleme olmasin diye once kanal kontrolu).

Google istemci kutuphanesi YERINE dogrudan HTTP: hem testte her istek sahte yanitla
sinanabiliyor, hem de diger iki platformla ayni tek gecitten (ortak.istek) geciyor.

Kota (proje basina gunde 10.000 birim): videos.insert 1.600, thumbnails.set 50,
playlistItems.insert 50, commentThreads.insert 50, channels.list 1. Yukleme basina ~1.750.
"""
from __future__ import annotations

import re
from datetime import timedelta
from pathlib import Path

from ..env import logger
from . import ortak

YT_API = "https://www.googleapis.com/youtube/v3"
YT_YUKLE = "https://www.googleapis.com/upload/youtube/v3/videos"
YT_KAPAK = "https://www.googleapis.com/upload/youtube/v3/thumbnails/set"
TOKEN_URI = "https://oauth2.googleapis.com/token"
KAPSAM = (
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
)
_YUKLEME_KAPSAMLARI = {
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
}
PARCA = 8 * 1024 * 1024          # 256 KiB'in kati olmali
GECICI_KODLAR = (500, 502, 503, 504)
BEKLEMELER = (2, 5, 15, 30, 60)
VARSAYILAN_KATEGORI = "22"
KAPAK_AZAMI = 2 * 1024 * 1024
ZAMAN_PAYI = timedelta(minutes=5)
KOTA_NEDENLERI = {"quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded", "rateLimitExceeded"}


def _sade(metin: str) -> str:
    return "".join(c for c in str(metin or "").casefold() if c.isalnum())


def _yt_metin(metin: str) -> str:
    # YouTube baslik ve aciklamada < ve > karakterini reddeder (invalidTitle/invalidDescription).
    return str(metin or "").replace("<", "").replace(">", "")


def etiketleri_ayir(ham) -> list[str]:
    """'#a #b', 'a, b c' ya da liste -> YouTube etiket listesi (# yok, tekrar yok, 500 hane)."""
    if isinstance(ham, (list, tuple)):
        parcalar = [str(p) for p in ham]
    else:
        metin = str(ham or "")
        if "," not in metin:
            parcalar = metin.split()
        else:
            # Virgul ayirir; icinde # olan parca ('#a #b') bosluktan da bolunur.
            parcalar = []
            for parca in metin.split(","):
                parcalar.extend(parca.split() if "#" in parca else [parca])
    sonuc: list[str] = []
    gorulen: set[str] = set()
    toplam = 0
    for parca in parcalar:
        etiket = _yt_metin(parca).strip().lstrip("#").strip()
        if not etiket or etiket.casefold() in gorulen:
            continue
        maliyet = len(etiket) + (2 if " " in etiket else 0) + (1 if sonuc else 0)
        if toplam + maliyet > 500:
            break
        sonuc.append(etiket)
        gorulen.add(etiket.casefold())
        toplam += maliyet
    return sonuc


def _hata_bilgisi(yanit) -> tuple[str, str]:
    govde = ortak.json_govde(yanit)
    hata = govde.get("error")
    if isinstance(hata, dict):
        nedenler = [e.get("reason") for e in (hata.get("errors") or []) if isinstance(e, dict)]
        return (next((n for n in nedenler if n), "") or str(hata.get("status") or ""),
                ortak.maskele(str(hata.get("message") or "")[:300]))
    if isinstance(hata, str):  # oauth uc noktasi: {"error": "invalid_grant", ...}
        return hata, ortak.maskele(str(govde.get("error_description") or "")[:300])
    return "", ortak.maskele(str(govde)[:300])


def _hata(yanit, ne: str) -> ortak.YayinHatasi:
    neden, mesaj = _hata_bilgisi(yanit)
    metin = f"YouTube {ne}: HTTP {yanit.status_code} {neden} {mesaj}".strip()
    if neden in KOTA_NEDENLERI or yanit.status_code == 429:
        return ortak.KotaHatasi(metin)
    if yanit.status_code in (401, 403) and neden in ("forbidden", "insufficientPermissions",
                                                     "authError", "unauthorized", ""):
        return ortak.KimlikHatasi(metin)
    return ortak.YayinHatasi(metin)


class Oturum:
    """Belirtec yenileme + 401'de bir kez yenileyip tekrar deneme."""

    def __init__(self, belirtec: dict):
        eksik = [a for a in ("refresh_token", "client_id", "client_secret") if not belirtec.get(a)]
        if eksik:
            raise ortak.KimlikHatasi(f"YouTube belirtecinde eksik alan: {', '.join(eksik)}")
        kapsamlar = belirtec.get("scopes") or belirtec.get("scope") or []
        if isinstance(kapsamlar, str):
            kapsamlar = kapsamlar.split()
        if kapsamlar and not (set(kapsamlar) & _YUKLEME_KAPSAMLARI):
            raise ortak.KimlikHatasi(
                "YouTube belirteci yalniz okuma izni tasiyor (yukleme izni yok); "
                "`python -m core.ucretsiz_yayin baglan-yt <profil>` ile yeni izin gerekir"
            )
        self.belirtec = belirtec
        self.erisim: str | None = None
        self.bitis = 0.0

    def yenile(self) -> None:
        r = ortak.istek("POST", self.belirtec.get("token_uri") or TOKEN_URI, data={
            "client_id": self.belirtec["client_id"],
            "client_secret": self.belirtec["client_secret"],
            "refresh_token": self.belirtec["refresh_token"],
            "grant_type": "refresh_token",
        }, timeout=60)
        if r.status_code != 200:
            neden, mesaj = _hata_bilgisi(r)
            if neden == "invalid_grant":
                raise ortak.KimlikHatasi(
                    "YouTube izni dusmus (invalid_grant). Izin ekrani 'Testing' modundaysa "
                    "belirtec 7 gunde olur; `baglan-yt` ile yeniden izin gerekir"
                )
            raise ortak.KimlikHatasi(f"YouTube belirteci yenilenemedi: HTTP {r.status_code} {neden} {mesaj}")
        govde = ortak.json_govde(r)
        erisim = govde.get("access_token")
        if not erisim:
            raise ortak.KimlikHatasi("YouTube belirteci yenilenemedi: access_token yok")
        ortak.gizli_kaydet(erisim)
        self.erisim = erisim
        self.bitis = ortak._SAAT() + max(60, int(govde.get("expires_in") or 3600) - 60)

    def cagri(self, yontem: str, url: str, **kw):
        if not self.erisim or ortak._SAAT() >= self.bitis:
            self.yenile()
        basliklar = dict(kw.pop("headers", None) or {})
        for deneme in range(2):
            basliklar["Authorization"] = f"Bearer {self.erisim}"
            yanit = ortak.istek(yontem, url, headers=dict(basliklar), **kw)
            if yanit.status_code != 401 or deneme:
                return yanit
            self.yenile()
        return yanit


def kanal_dogrula(oturum: Oturum, profil: dict) -> tuple[str, str]:
    """Belirtecin acik oldugu kanal profilin kanali mi? Degilse KimlikHatasi (yukleme YOK)."""
    r = oturum.cagri("GET", f"{YT_API}/channels", params={"part": "id,snippet", "mine": "true"}, timeout=60)
    if r.status_code != 200:
        raise _hata(r, "kanal sorgusu")
    ogeler = ortak.json_govde(r).get("items") or []
    if not ogeler:
        raise ortak.KimlikHatasi("YouTube belirteci hicbir kanala bagli degil")
    kanal_id = str(ogeler[0].get("id") or "")
    kanal_adi = str((ogeler[0].get("snippet") or {}).get("title") or "")
    beklenen_id = profil.get("youtube_kanal_id")
    beklenen_ad = profil.get("youtube_kanal_adi")
    if beklenen_id:
        if kanal_id != beklenen_id:
            raise ortak.KimlikHatasi(
                f"YANLIS KANAL: belirtec {kanal_id} ({kanal_adi}) kanalina ait, "
                f"profil {profil['profil']} {beklenen_id} bekliyor; yukleme yapilmadi"
            )
    elif beklenen_ad:
        if _sade(beklenen_ad) not in _sade(kanal_adi):
            raise ortak.KimlikHatasi(
                f"YANLIS KANAL: belirtec '{kanal_adi}' kanalina ait, '{beklenen_ad}' bekleniyor"
            )
    else:
        raise ortak.KimlikHatasi(
            f"profil {profil['profil']} icin youtube_kanal_id ya da youtube_kanal_adi tanimsiz; "
            "hangi kanala yuklenecegi dogrulanamaz"
        )
    return kanal_id, kanal_adi


def govde_kur(baslik: str, aciklama: str, etiketler, gizlilik: str, zaman, sec, profil: dict) -> dict:
    snippet = {
        "title": _yt_metin(baslik).strip()[:100] or "Untitled",
        "description": _yt_metin(aciklama)[:5000],
        "categoryId": str(sec.kategori or profil.get("youtube_kategori") or VARSAYILAN_KATEGORI),
    }
    liste = etiketleri_ayir(etiketler)
    if liste:
        snippet["tags"] = liste
    dil = sec.dil or profil.get("youtube_dil")
    if dil:
        snippet["defaultLanguage"] = dil
        snippet["defaultAudioLanguage"] = dil
    durum = {
        "privacyStatus": gizlilik if gizlilik in ("public", "private", "unlisted") else "public",
        "selfDeclaredMadeForKids": bool(sec.cocuklara_yonelik),
        # Kick 26 Eki dersi: status yazilirken verilmeyen alan sifirlaniyordu; acik tutulur.
        "embeddable": True,
        "publicStatsViewable": True,
        "license": "youtube",
    }
    if zaman is not None:
        # publishAt yalniz 'private' ile calisir; saati gelince YouTube herkese acar.
        durum["privacyStatus"] = "private"
        durum["publishAt"] = ortak.iso_z(zaman)
    if sec.yapay_zeka is not None:
        durum["containsSyntheticMedia"] = bool(sec.yapay_zeka)
    return {"snippet": snippet, "status": durum}


def _oturum_ac(oturum: Oturum, govde: dict, boyut: int, bildirim: bool) -> str:
    params = {"uploadType": "resumable", "part": "snippet,status",
              "notifySubscribers": "true" if bildirim else "false"}
    for deneme in range(3):
        try:
            r = oturum.cagri("POST", YT_YUKLE, params=params, json=govde, timeout=60, headers={
                "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(boyut)})
        except ortak.AgHatasi:
            if deneme == 2:
                raise
            ortak._UYU(BEKLEMELER[deneme])
            continue
        if r.status_code == 200:
            adres = (getattr(r, "headers", {}) or {}).get("Location") or \
                (getattr(r, "headers", {}) or {}).get("location")
            if not adres:
                raise ortak.YayinHatasi("YouTube yukleme oturumu adres dondurmedi")
            return adres
        if r.status_code in GECICI_KODLAR and deneme < 2:
            ortak._UYU(BEKLEMELER[deneme])
            continue
        raise _hata(r, "yukleme oturumu")
    raise ortak.YayinHatasi("YouTube yukleme oturumu acilamadi")


def _sonraki_bayt(yanit) -> int:
    aralik = str((getattr(yanit, "headers", {}) or {}).get("Range") or "")
    eslesme = re.search(r"bytes=\d+-(\d+)", aralik)
    return int(eslesme.group(1)) + 1 if eslesme else 0


def _durum_sor(oturum: Oturum, adres: str, boyut: int):
    """Sunucuda kac bayt var? dict = yukleme bitmis (video), int = devam baytı, None = bilinmiyor."""
    try:
        r = oturum.cagri("PUT", adres, data=b"", timeout=60,
                         headers={"Content-Range": f"bytes */{boyut}", "Content-Length": "0"})
    except ortak.AgHatasi:
        return None
    if r.status_code in (200, 201):
        return ortak.json_govde(r)
    if r.status_code == 308:
        return _sonraki_bayt(r)
    if r.status_code in (404, 410):
        raise ortak.YayinHatasi("YouTube yukleme oturumu dustu (404/410); video olusmadi")
    return None


def _yukle(oturum: Oturum, adres: str, dosya: Path, boyut: int) -> dict:
    bas = 0
    ardisik_hata = 0
    with open(dosya, "rb") as f:
        while True:
            f.seek(bas)
            parca = f.read(PARCA)
            son = bas + len(parca) - 1
            yanit = None
            try:
                yanit = oturum.cagri("PUT", adres, data=parca, timeout=300, headers={
                    "Content-Length": str(len(parca)),
                    "Content-Range": f"bytes {bas}-{son}/{boyut}",
                })
            except ortak.AgHatasi as hata:
                neden = str(hata)
            if yanit is not None:
                if yanit.status_code in (200, 201):
                    return ortak.json_govde(yanit)
                if yanit.status_code == 308:
                    bas = _sonraki_bayt(yanit)
                    ardisik_hata = 0
                    continue
                if yanit.status_code not in GECICI_KODLAR:
                    raise _hata(yanit, "yukleme")
                neden = f"HTTP {yanit.status_code}"
            ardisik_hata += 1
            if ardisik_hata > len(BEKLEMELER):
                raise ortak.YayinHatasi(f"YouTube yuklemesi {len(BEKLEMELER)} denemede tamamlanamadi ({neden})")
            logger.warning(f"YouTube yuklemesi kesildi ({neden}); kaldigi yerden devam ediliyor")
            ortak._UYU(BEKLEMELER[ardisik_hata - 1])
            durum = _durum_sor(oturum, adres, boyut)
            if isinstance(durum, dict):
                return durum
            if isinstance(durum, int):
                bas = durum


def _kapak(oturum: Oturum, video_id: str, yol) -> str:
    p = Path(yol)
    if not p.is_file():
        return f"kapak atlandi: dosya yok ({p.name})"
    if p.stat().st_size > KAPAK_AZAMI:
        return f"kapak atlandi: {p.stat().st_size // 1024} KB > 2 MB"
    tur = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    try:
        r = oturum.cagri("POST", YT_KAPAK, params={"videoId": video_id, "uploadType": "media"},
                         data=p.read_bytes(), headers={"Content-Type": tur}, timeout=120)
    except ortak.AgHatasi as hata:
        return f"kapak eklenemedi: {hata}"
    if r.status_code == 200:
        return "ok"
    neden, mesaj = _hata_bilgisi(r)
    return f"kapak eklenemedi: HTTP {r.status_code} {neden} {mesaj}".strip()


def _oynatma_listesi(oturum: Oturum, video_id: str, liste_id: str) -> str:
    try:
        r = oturum.cagri("POST", f"{YT_API}/playlistItems", params={"part": "snippet"}, timeout=60,
                         json={"snippet": {"playlistId": liste_id,
                                           "resourceId": {"kind": "youtube#video", "videoId": video_id}}})
    except ortak.AgHatasi as hata:
        return f"oynatma listesine eklenemedi: {hata}"
    if r.status_code == 200:
        return "ok"
    neden, mesaj = _hata_bilgisi(r)
    return f"oynatma listesine eklenemedi: HTTP {r.status_code} {neden} {mesaj}".strip()


def _ilk_yorum(oturum: Oturum, video_id: str, kanal_id: str, metin: str) -> tuple[str, str | None]:
    try:
        r = oturum.cagri("POST", f"{YT_API}/commentThreads", params={"part": "snippet"}, timeout=60,
                         json={"snippet": {"channelId": kanal_id, "videoId": video_id,
                                           "topLevelComment": {"snippet": {"textOriginal": metin}}}})
    except ortak.AgHatasi as hata:
        return f"ilk yorum yazilamadi: {hata}", None
    if r.status_code == 200:
        return "ok", str(ortak.json_govde(r).get("id") or "") or None
    neden, mesaj = _hata_bilgisi(r)
    return f"ilk yorum yazilamadi: HTTP {r.status_code} {neden} {mesaj}".strip(), None


def ilk_yorum_yaz(oturum: Oturum, video_id: str, kanal_id: str, metin: str) -> tuple[str, str | None]:
    """('ok' | hata metni, yorum kimligi). Bekci zamanli videonun ilk yorumunu buradan yazar."""
    return _ilk_yorum(oturum, video_id, kanal_id, metin)


def video_durumu(oturum: Oturum, video_id: str) -> dict | None:
    """videos.list(status): {'privacyStatus', 'uploadStatus', 'publishAt'} ya da video yoksa None."""
    r = oturum.cagri("GET", f"{YT_API}/videos", params={"part": "status", "id": video_id}, timeout=60)
    if r.status_code != 200:
        raise _hata(r, "video durumu")
    ogeler = ortak.json_govde(r).get("items") or []
    return dict(ogeler[0].get("status") or {}) if ogeler else None


def kendi_yorumu(oturum: Oturum, video_id: str, kanal_id: str, metin: str) -> str | None:
    """Kanalin bu videoya ayni metinli ust duzey yorumu var mi (mukerrer ilk yorum emniyeti)."""
    hedef = " ".join(str(metin or "").split())
    sayfa = None
    for _ in range(3):
        params = {"part": "snippet", "videoId": video_id, "maxResults": "100", "order": "time",
                  "textFormat": "plainText"}
        if sayfa:
            params["pageToken"] = sayfa
        r = oturum.cagri("GET", f"{YT_API}/commentThreads", params=params, timeout=60)
        if r.status_code != 200:
            raise _hata(r, "yorum listesi")
        govde = ortak.json_govde(r)
        for oge in govde.get("items") or []:
            yorum = ((oge.get("snippet") or {}).get("topLevelComment") or {})
            ozet = yorum.get("snippet") or {}
            yazar = ((ozet.get("authorChannelId") or {}).get("value")) or ""
            metin_ = ozet.get("textOriginal") or ozet.get("textDisplay") or ""
            if yazar == kanal_id and " ".join(str(metin_).split()) == hedef:
                return str(yorum.get("id") or oge.get("id") or "") or None
        sayfa = govde.get("nextPageToken")
        if not sayfa:
            return None
    return None


def yayinla(video_path: Path, baslik: str, aciklama: str, gizlilik: str, etiketler,
            ilk_yorum: str, sec, profil: dict) -> dict | None:
    zaman = ortak.zaman_coz(sec.zaman)
    belirtec, kaynak = _belirtec(profil)
    if belirtec is None:
        logger.error(f"❌ YOUTUBE yayin izni yok: profil {profil['profil']}, belirtec {kaynak}")
        return None
    oturum = Oturum(belirtec)
    kanal_id, kanal_adi = kanal_dogrula(oturum, profil)

    if zaman is not None and zaman <= ortak.simdi() + ZAMAN_PAYI:
        logger.warning(f"⚠️ YOUTUBE zaman {ortak.iso_z(zaman)} gecmis ya da cok yakin; hemen yayinlaniyor")
        zaman = None
    if gizlilik not in ("public", "private", "unlisted"):
        logger.warning(f"⚠️ YOUTUBE bilinmeyen gizlilik {gizlilik!r}; public kullaniliyor")
        gizlilik = "public"
    if zaman is not None and gizlilik != "public":
        logger.warning(f"⚠️ YOUTUBE zamanlama verildi; gizlilik {gizlilik!r} yerine private+publishAt")

    boyut = video_path.stat().st_size
    if boyut <= 0:
        raise ortak.YayinHatasi(f"video bos: {video_path.name}")
    govde = govde_kur(baslik, aciklama, etiketler, gizlilik, zaman, sec, profil)
    adres = _oturum_ac(oturum, govde, boyut, sec.bildirim)
    video = _yukle(oturum, adres, video_path, boyut)
    video_id = str(video.get("id") or "").strip()
    if not video_id:
        raise ortak.YayinHatasi(f"YouTube yanitinda video kimligi yok: {ortak.maskele(str(video)[:200])}")
    durum = video.get("status") or {}
    yukleme_durumu = str(durum.get("uploadStatus") or "")
    if yukleme_durumu in ("rejected", "failed", "deleted"):
        neden = durum.get("rejectionReason") or durum.get("failureReason") or yukleme_durumu
        raise ortak.YayinHatasi(f"YouTube videoyu kabul etmedi ({video_id}): {neden}")

    uyarilar: list[str] = []
    ek = {
        "video_id": video_id,
        "channel_id": kanal_id,
        "channel_title": kanal_adi,
        "privacy": govde["status"]["privacyStatus"],
        "upload_status": yukleme_durumu or None,
        "token_source": kaynak,
    }
    if zaman is not None:
        ek["publish_at"] = ortak.iso_z(zaman)
    if sec.kapak:
        ek["thumbnail"] = _kapak(oturum, video_id, sec.kapak)
        if ek["thumbnail"] != "ok":
            uyarilar.append(ek["thumbnail"])
    if sec.oynatma_listesi:
        ek["playlist"] = _oynatma_listesi(oturum, video_id, sec.oynatma_listesi)
        if ek["playlist"] != "ok":
            uyarilar.append(ek["playlist"])
    if ilk_yorum:
        if zaman is not None or govde["status"]["privacyStatus"] != "public":
            # Gizli ya da henuz yayinlanmamis videoya yorum yazilamaz.
            ek["first_comment"] = "ertelendi: video henuz herkese acik degil"
            uyarilar.append("ilk yorum yazilmadi: video zamanli/gizli (yayindan sonra ayrica yazilmali)")
        else:
            ek["first_comment"], yorum_id = _ilk_yorum(oturum, video_id, kanal_id, ilk_yorum)
            if yorum_id:
                ek["first_comment_id"] = yorum_id
            if ek["first_comment"] != "ok":
                uyarilar.append(ek["first_comment"])

    durum_adi = "scheduled" if zaman is not None else "completed"
    return ortak.basari(
        "youtube", post_id=video_id, url=f"https://www.youtube.com/watch?v={video_id}",
        status=durum_adi, ek=ek, uyarilar=uyarilar, ust={"video_id": video_id},
    )


def _belirtec(profil: dict):
    from . import profiller

    return profiller.yt_belirtec(profil)

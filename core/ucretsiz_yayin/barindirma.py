"""Instagram ve Buffer icin videoyu HERKESE ACIK bir adrese koyar.

Ikisi de dosya kabul etmez, videoyu verilen adresten kendisi ceker (Kick_Kesit 15 Eki:
Instagram girisli baglanti resumable yuklemeyi "video_url is required" ile reddetti).

Dogrudan Instagram (graph) sirasi (degistirmek icin `UCRETSIZ_YAYIN_BARINDIRMA=kie,uguu,...`):

1. kie: Kie'nin gecici dosya deposu (3 gun). Bu depoda zaten canlida kullaniliyor
   (core.kie_api.upload_file_to_kie, series/produce.py Topaz girdisi) ve Shorts_Fabrikasi
   Buffer'a ayni depodan adres veriyor. Kimlikli (KIE_AI_API_KEY her yayin workflow'unda
   zaten secret), anonim servislerin hiz siniri ve kesintisi yok.
2. uguu (3 saat), 3. litterbox (24 saat), 4. catbox (kalici): HYC ve Kick_Kesit'in her gun
   graph.instagram.com ile canli kullandigi zincir. 20-21 Eki'de litterbox 500 ve catbox
   zaman asimi verdi; bu yuzden ana yol degil, yedek.

Buffer sirasi (TikTok ve ileri saatli Instagram; `UCRETSIZ_YAYIN_BUFFER_BARINDIRMA`):
kie, drive, uguu. 27 Kas canli olcum (bos deneme videosu, Buffer TASLAK + silindi,
Instagram KABI acildi, YAYINLANMADI):

    servis      Buffer createPost/editPost        Instagram kabi (aksam.dizisi)
    catbox      RED "Video could not be read"     FINISHED (31 sn)
    drive       kabul (video okundu, 6000 ms)     FINISHED (31 sn)
    kie         kabul                             FINISHED (62 sn)
    uguu        kabul (26 Kas, ust ajan)          (HYC/Kick canli kullaniyor)
    litterbox   yuklenemedi (HTTP 500)            -

Bu yuzden catbox ve litterbox Buffer sirasinda YOK. Ufka gore:
- ~70 saate kadar (kie omru 3 gun eksi 2 saat pay): kie, olmazsa drive.
- daha ileri (Aksam Dizisi ~8 gun): drive (silinene dek kalici; Buffer gonderdikten sonra
  bekci siler). Drive izni yoksa ya da olmazsa `yenilenebilir`: kie'ye konur, bekci
  (buffer_takip.py) kie dolmadan bir gun once yerel kopyadan yeniden barindirip Buffer
  gonderisini `editPost` ile gunceller (PC'nin ~2,5 gunde bir acilmasi yeter).

Drive: "baglantiya sahip herkes okuyabilir" + drive.usercontent indirme adresi. Yeni izin
akisi YOK; var olan bir drive.file izni `secrets_local/drive_barindirma.json`'a konursa
devreye girer (profiller.drive_belirtec).

Her adres teslimden once bir kez okunur (ilk 1 KB). Okunamayan adres verilmez.
`en_az_sure`: ileri tarihli gonderide adresin o ana kadar yasamasi gerekir; omru
yetmeyen servis atlanir (yenilenebilir degilse).
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

from ..env import logger
from . import ortak

VARSAYILAN_SIRA = ("kie", "uguu", "litterbox", "catbox")
BUFFER_SIRA = ("kie", "drive", "uguu")
BUFFER_RED = ("catbox", "litterbox")  # 27 Kas: Buffer bu adreslerden video okuyamadi
OMUR = {
    "kie": timedelta(days=3),
    "uguu": timedelta(hours=3),
    "litterbox": timedelta(hours=24),
    "catbox": None,  # kalici
    "drive": None,   # silinene dek (bekci gonderiden sonra siler)
}
# Adresin yayin anindan sonra da bir sure yasamasi icin pay.
OMUR_PAYI = timedelta(hours=2)
TARAYICI = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36"}

DRIVE_TOKEN_URI = "https://oauth2.googleapis.com/token"
DRIVE_YUKLE = "https://www.googleapis.com/upload/drive/v3/files"
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
DRIVE_INDIR = "https://drive.usercontent.google.com/download?id={kimlik}&export=download&confirm=t"
DRIVE_KAPSAMLARI = {"https://www.googleapis.com/auth/drive.file", "https://www.googleapis.com/auth/drive"}
_DRIVE_ERISIM: dict = {"tok": None, "bitis": 0.0}


def _kie(dosya: Path) -> str | None:
    from .. import kie_api

    if not kie_api.KIE_AI_API_KEY:
        logger.info("barindirma: KIE_AI_API_KEY yok, kie atlandi")
        return None
    return kie_api.upload_file_to_kie(dosya, upload_path="ucretsiz-yayin")


def _form_yukle(url: str, veri: dict, alan: str, dosya: Path, oku, tur: str = "video/mp4") -> str | None:
    with open(dosya, "rb") as f:
        r = ortak.istek("POST", url, data=veri, files={alan: (dosya.name, f, tur)},
                        headers=TARAYICI, timeout=(20, 600))
    if r.status_code != 200:
        logger.warning(f"barindirma: {url.split('/')[2]} HTTP {r.status_code}")
        return None
    adres = oku(r)
    return adres if isinstance(adres, str) and adres.startswith("https://") else None


def _uguu(dosya: Path) -> str | None:
    return _form_yukle("https://uguu.se/upload", {}, "files[]", dosya,
                       lambda r: (ortak.json_govde(r).get("files") or [{}])[0].get("url"))


def _litterbox(dosya: Path) -> str | None:
    return _form_yukle("https://litterbox.catbox.moe/resources/internals/api.php",
                       {"reqtype": "fileupload", "time": "24h"}, "fileToUpload", dosya,
                       lambda r: r.text.strip())


def _catbox(dosya: Path, tur: str = "video/mp4") -> str | None:
    return _form_yukle("https://catbox.moe/user/api.php", {"reqtype": "fileupload"},
                       "fileToUpload", dosya, lambda r: r.text.strip(), tur)


# --------------------------------------------------------------------------- drive

def _drive_basligi() -> dict | None:
    """Drive erisim basligi; izin yoksa ya da yenilenemezse None (Drive atlanir)."""
    from . import profiller

    if _DRIVE_ERISIM["tok"] and ortak._SAAT() < _DRIVE_ERISIM["bitis"]:
        return {"Authorization": f"Bearer {_DRIVE_ERISIM['tok']}"}
    belirtec, kaynak = profiller.drive_belirtec()
    if belirtec is None:
        logger.info(f"barindirma: Drive izni {kaynak}, drive atlandi")
        return None
    kapsamlar = belirtec.get("scopes") or belirtec.get("scope") or []
    if isinstance(kapsamlar, str):
        kapsamlar = kapsamlar.split()
    if kapsamlar and not (set(kapsamlar) & DRIVE_KAPSAMLARI):
        logger.warning("barindirma: Drive izni yazma kapsami tasimiyor (drive.file gerekir), drive atlandi")
        return None
    r = ortak.istek("POST", belirtec.get("token_uri") or DRIVE_TOKEN_URI, data={
        "client_id": belirtec.get("client_id"), "client_secret": belirtec.get("client_secret"),
        "refresh_token": belirtec.get("refresh_token"), "grant_type": "refresh_token"}, timeout=60)
    govde = ortak.json_govde(r)
    tok = govde.get("access_token")
    if r.status_code != 200 or not tok:
        logger.warning(f"barindirma: Drive izni yenilenemedi (HTTP {r.status_code} {ortak.maskele(govde.get('error'))})")
        return None
    ortak.gizli_kaydet(tok)
    _DRIVE_ERISIM.update(tok=tok, bitis=ortak._SAAT() + max(60, int(govde.get("expires_in") or 3600) - 120))
    return {"Authorization": f"Bearer {tok}"}


def _drive(dosya: Path) -> str | None:
    baslik = _drive_basligi()
    if baslik is None:
        return None
    boyut = dosya.stat().st_size
    r = ortak.istek("POST", DRIVE_YUKLE, params={"uploadType": "resumable"}, timeout=60,
                    json={"name": f"ucretsiz_yayin_{dosya.name}", "mimeType": "video/mp4"},
                    headers={**baslik, "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(boyut)})
    oturum = (getattr(r, "headers", {}) or {}).get("Location") or (getattr(r, "headers", {}) or {}).get("location")
    if r.status_code != 200 or not oturum:
        logger.warning(f"barindirma: Drive yukleme oturumu acilamadi (HTTP {r.status_code})")
        return None
    with open(dosya, "rb") as f:
        r = ortak.istek("PUT", oturum, data=f, timeout=(20, 900),
                        headers={**baslik, "Content-Type": "video/mp4", "Content-Length": str(boyut)})
    kimlik = str(ortak.json_govde(r).get("id") or "")
    if r.status_code not in (200, 201) or not kimlik:
        logger.warning(f"barindirma: Drive yuklemesi bitmedi (HTTP {r.status_code})")
        return None
    r = ortak.istek("POST", f"{DRIVE_API}/{kimlik}/permissions", json={"role": "reader", "type": "anyone"},
                    headers=baslik, timeout=60)
    if r.status_code != 200:
        logger.warning(f"barindirma: Drive paylasimi acilamadi (HTTP {r.status_code}); dosya siliniyor")
        drive_sil(kimlik)
        return None
    return DRIVE_INDIR.format(kimlik=kimlik)


def drive_kimligi(adres: str | None) -> str | None:
    eslesme = re.search(r"drive\.usercontent\.google\.com/download\?(?:.*&)?id=([A-Za-z0-9_\-]+)", str(adres or ""))
    return eslesme.group(1) if eslesme else None


def drive_sil(kimlik: str) -> bool:
    baslik = _drive_basligi()
    if baslik is None or not kimlik:
        return False
    try:
        r = ortak.istek("DELETE", f"{DRIVE_API}/{kimlik}", headers=baslik, timeout=60)
    except ortak.AgHatasi as hata:
        logger.warning(f"barindirma: Drive dosyasi silinemedi ({hata})")
        return False
    return r.status_code in (200, 204, 404)


def birak(adres: str | None, servis: str | None) -> None:
    """Artik gerekmeyen adresi temizle. Yalniz Drive silinir (digerleri kendiliginden dolar)."""
    if servis == "drive":
        kimlik = drive_kimligi(adres)
        if kimlik and drive_sil(kimlik):
            logger.info("barindirma: Drive kopyasi silindi")


SAGLAYICILAR = {"kie": _kie, "uguu": _uguu, "litterbox": _litterbox, "catbox": _catbox, "drive": _drive}


def _sira_oku(env_adi: str, varsayilan: tuple[str, ...]) -> tuple[str, ...]:
    ham = os.getenv(env_adi, "").strip()
    if not ham:
        return varsayilan
    secim = tuple(p.strip().lower() for p in ham.split(",") if p.strip())
    bilinmeyen = [p for p in secim if p not in SAGLAYICILAR]
    if bilinmeyen:
        raise ortak.YayinHatasi(f"{env_adi} bilinmeyen servis: {', '.join(bilinmeyen)}")
    return secim


def sira() -> tuple[str, ...]:
    return _sira_oku("UCRETSIZ_YAYIN_BARINDIRMA", VARSAYILAN_SIRA)


def buffer_sira() -> tuple[str, ...]:
    return _sira_oku("UCRETSIZ_YAYIN_BUFFER_BARINDIRMA", BUFFER_SIRA)


def bitis(servis: str | None, an: datetime | None = None) -> datetime | None:
    """Adresin olecegi an (kalici servis icin None)."""
    omur = OMUR.get(str(servis or ""))
    return None if omur is None else (an or ortak.simdi()) + omur


def erisilebilir(url: str) -> bool:
    """Adres gercekten video veriyor mu? HTML hata sayfasi ya da 4xx/5xx kabul edilmez."""
    try:
        r = ortak.istek("GET", url, headers={**TARAYICI, "Range": "bytes=0-1023"}, stream=True, timeout=30)
    except ortak.AgHatasi as hata:
        logger.warning(f"barindirma: adres okunamadi ({hata})")
        return False
    try:
        tur = str((getattr(r, "headers", {}) or {}).get("Content-Type", "")).lower()
        return r.status_code in (200, 206) and not tur.startswith("text/")
    finally:
        kapat = getattr(r, "close", None)
        if callable(kapat):
            kapat()


def _dene(ad: str, dosya: Path) -> str | None:
    try:
        adres = SAGLAYICILAR[ad](dosya)
    except ortak.YayinHatasi as hata:
        logger.warning(f"barindirma: {ad} olmadi ({hata})")
        return None
    except (OSError, ValueError, KeyError, IndexError, TypeError) as hata:
        logger.warning(f"barindirma: {ad} olmadi ({ortak.maskele(type(hata).__name__)})")
        return None
    if not adres:
        return None
    if not erisilebilir(adres):
        logger.warning(f"barindirma: {ad} adresi okunamadi, siradaki deneniyor")
        birak(adres, ad)
        return None
    logger.info(f"barindirma: video {ad} uzerinde herkese acik")
    return adres


def adresler(dosya, en_az_sure: timedelta | None = None, sira_: tuple[str, ...] | None = None, *,
             yenilenebilir: bool = False) -> Iterator[tuple[str, str]]:
    """(adres, servis) uretir; her biri istenince yuklenir (tembel). Biri olmazsa siradaki.

    yenilenebilir: omru yeten servislerin hicbiri olmazsa omru KISA olanlar da denenir (en
    uzun omurlu once). Cagiran, adres olmeden yenileyecek biri (bekci) oldugunu bilmelidir."""
    dosya = Path(dosya)
    gereken = (en_az_sure or timedelta(0)) + OMUR_PAYI
    atlanan: list[str] = []
    for ad in (sira_ or sira()):
        omur = OMUR.get(ad)
        if omur is not None and omur < gereken:
            logger.info(f"barindirma: {ad} atlandi (omur {omur} < gereken {gereken})")
            atlanan.append(ad)
            continue
        adres = _dene(ad, dosya)
        if adres:
            yield adres, ad
    if yenilenebilir and atlanan:
        logger.warning("barindirma: omru yeten servis olmadi; kisa omurlu adres verilecek, "
                       "bekci dolmadan yeniden barindirir")
        for ad in sorted(atlanan, key=lambda a: OMUR[a], reverse=True):
            adres = _dene(ad, dosya)
            if adres:
                yield adres, ad


def gorsel_adresi(dosya) -> str | None:
    """Kapak gorseli (JPEG/PNG) icin herkese acik adres: kie, olmazsa catbox. Olmazsa None.

    Instagram Reels kapagi dosya kabul etmez, `cover_url` ister (Upload-Post `cover_image`
    dosyasini kendisi barindiriyordu)."""
    dosya = Path(dosya)
    if not dosya.is_file():
        return None
    tur = "image/png" if dosya.suffix.lower() == ".png" else "image/jpeg"
    for ad, yukle in (("kie", _kie), ("catbox", lambda d: _catbox(d, tur))):
        try:
            adres = yukle(dosya)
        except (ortak.YayinHatasi, OSError, ValueError, KeyError, IndexError, TypeError) as hata:
            logger.warning(f"barindirma (kapak): {ad} olmadi ({ortak.maskele(type(hata).__name__)})")
            continue
        if adres and erisilebilir(adres):
            return adres
    return None

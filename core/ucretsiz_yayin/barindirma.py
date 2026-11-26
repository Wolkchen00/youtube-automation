"""Instagram ve Buffer icin videoyu HERKESE ACIK bir adrese koyar.

Ikisi de dosya kabul etmez, videoyu verilen adresten kendisi ceker (Kick_Kesit 15 Eki:
Instagram girisli baglanti resumable yuklemeyi "video_url is required" ile reddetti).

Sira (degistirmek icin `UCRETSIZ_YAYIN_BARINDIRMA=kie,uguu,litterbox,catbox`):

1. kie: Kie'nin gecici dosya deposu (3 gun). Bu depoda zaten canlida kullaniliyor
   (core.kie_api.upload_file_to_kie, series/produce.py Topaz girdisi) ve Shorts_Fabrikasi
   Buffer'a ayni depodan adres veriyor. Kimlikli (KIE_AI_API_KEY her yayin workflow'unda
   zaten secret), anonim servislerin hiz siniri ve kesintisi yok; 3 gunluk omur Buffer'a
   2 gun ileri zamanlanan gonderiyi de tasir.
2. uguu (3 saat), 3. litterbox (24 saat), 4. catbox (kalici): HYC ve Kick_Kesit'in her gun
   graph.instagram.com ile canli kullandigi zincir. 20-21 Eki'de litterbox 500 ve catbox
   zaman asimi verdi; bu yuzden ana yol degil, yedek.

Her adres teslimden once bir kez okunur (ilk 1 KB). Okunamayan adres verilmez.
`en_az_sure`: Buffer'a ileri tarihli gonderide adresin o ana kadar yasamasi gerekir; omru
yetmeyen servis atlanir.
"""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path
from typing import Iterator

from ..env import logger
from . import ortak

VARSAYILAN_SIRA = ("kie", "uguu", "litterbox", "catbox")
OMUR = {
    "kie": timedelta(days=3),
    "uguu": timedelta(hours=3),
    "litterbox": timedelta(hours=24),
    "catbox": None,  # kalici
}
# Adresin yayin anindan sonra da bir sure yasamasi icin pay.
OMUR_PAYI = timedelta(hours=2)
TARAYICI = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140.0 Safari/537.36"}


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


SAGLAYICILAR = {"kie": _kie, "uguu": _uguu, "litterbox": _litterbox, "catbox": _catbox}


def sira() -> tuple[str, ...]:
    ham = os.getenv("UCRETSIZ_YAYIN_BARINDIRMA", "").strip()
    if not ham:
        return VARSAYILAN_SIRA
    secim = tuple(p.strip().lower() for p in ham.split(",") if p.strip())
    bilinmeyen = [p for p in secim if p not in SAGLAYICILAR]
    if bilinmeyen:
        raise ortak.YayinHatasi(f"UCRETSIZ_YAYIN_BARINDIRMA bilinmeyen servis: {', '.join(bilinmeyen)}")
    return secim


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


def adresler(dosya, en_az_sure: timedelta | None = None,
             sira_: tuple[str, ...] | None = None) -> Iterator[tuple[str, str]]:
    """(adres, servis) uretir; her biri istenince yuklenir (tembel). Biri olmazsa siradaki."""
    dosya = Path(dosya)
    gereken = (en_az_sure or timedelta(0)) + OMUR_PAYI
    for ad in (sira_ or sira()):
        omur = OMUR.get(ad)
        if omur is not None and omur < gereken:
            logger.info(f"barindirma: {ad} atlandi (omur {omur} < gereken {gereken})")
            continue
        try:
            adres = SAGLAYICILAR[ad](dosya)
        except ortak.YayinHatasi as hata:
            logger.warning(f"barindirma: {ad} olmadi ({hata})")
            continue
        except (OSError, ValueError, KeyError, IndexError, TypeError) as hata:
            logger.warning(f"barindirma: {ad} olmadi ({ortak.maskele(type(hata).__name__)})")
            continue
        if not adres:
            continue
        if not erisilebilir(adres):
            logger.warning(f"barindirma: {ad} adresi okunamadi, siradaki deneniyor")
            continue
        logger.info(f"barindirma: video {ad} uzerinde herkese acik")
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

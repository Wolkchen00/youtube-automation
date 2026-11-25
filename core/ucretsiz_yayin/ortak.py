"""Ucretsiz yayin yolunun ortak parcalari.

- TEK HTTP gecidi (`istek`): testler yalniz `_gonder`i degistirir, hicbir test aga cikmaz.
- Maskeleme (`maskele`): her log ve hata metni buradan gecer. Anahtar, belirtec ve
  `access_token=` gibi parcalar ekrana, loga ya da (depo HERKESE ACIK) commit'e dusmez.
- Sonuc bicimi (`basari`): Upload-Post'un senkron basari yanitiyla ayni iskelet
  (`results.<platform>.post_id`), cagiranlarin kimlik cikaricilari degismeden calisir.
- Saat ve uyku enjeksiyonu (`_UYU`, `_SAAT`, `simdi`): yoklama dongulerini testler hizla kosar.
"""
from __future__ import annotations

import re
import time
from datetime import datetime, timezone

import requests

SAGLAYICI = "ucretsiz"
HTTP_ZAMAN_ASIMI = 120

_gonder = requests.request
_UYU = time.sleep
_SAAT = time.monotonic


def simdi() -> datetime:
    return datetime.now(timezone.utc)


class YayinHatasi(RuntimeError):
    """Bu platformda yayin olmadi; metin maskelenmistir."""


class KotaHatasi(YayinHatasi):
    """Platform kotasi ya da istek siniri doldu. Ayni kosuda YENIDEN DENENMEZ."""


class KimlikHatasi(YayinHatasi):
    """Anahtar/izin yok, dusmus ya da yanlis hesaba ait."""


class AgHatasi(YayinHatasi):
    """Istek karsiya ulasti mi bilinmiyor (baglanti koptu, zaman asimi)."""


# --------------------------------------------------------------------------- maskeleme

_GIZLILER: set[str] = set()
_DESENLER = (
    re.compile(r"(access_token=)[^&\s\"']+", re.I),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=\-]{8,}", re.I),
    re.compile(r"((?:refresh_token|client_secret|access_token)[\"']?\s*[:=]\s*[\"']?)[^\s\"'&,}]+", re.I),
    re.compile(r"()\b(?:EAA|IGAA|IGQ)[A-Za-z0-9_\-]{20,}"),
    re.compile(r"()ya29\.[A-Za-z0-9_\-.]+"),
    re.compile(r"()\b1//[A-Za-z0-9_\-]{20,}"),
    re.compile(r"()GOCSPX-[A-Za-z0-9_\-]+"),
)


def gizli_kaydet(deger) -> None:
    """Bu surecte gorulen bir gizli degeri maskeleme listesine al."""
    metin = str(deger or "").strip()
    if len(metin) >= 8:
        _GIZLILER.add(metin)


def maskele(metin) -> str:
    sonuc = str(metin)
    for gizli in sorted(_GIZLILER, key=len, reverse=True):
        if gizli in sonuc:
            sonuc = sonuc.replace(gizli, "[GIZLI]")
    for desen in _DESENLER:
        sonuc = desen.sub(lambda m: m.group(1) + "[GIZLI]", sonuc)
    return sonuc


# --------------------------------------------------------------------------- HTTP

def istek(yontem: str, url: str, **kw) -> requests.Response:
    """Butun platform trafigi buradan gecer. Ag hatasi maskelenmis `AgHatasi` olur.

    `from None`: requests istisnasinin metni GET parametrelerini (Instagram'da
    access_token) iceren tam adresi tasir; zincir kesilmezse iz kaydina sizar.
    """
    kw.setdefault("timeout", HTTP_ZAMAN_ASIMI)
    try:
        return _gonder(yontem, url, **kw)
    except requests.RequestException as hata:
        raise AgHatasi(maskele(f"{type(hata).__name__}: {hata}")) from None


def json_govde(yanit) -> dict:
    try:
        govde = yanit.json()
    except ValueError:
        return {"ham": maskele(str(getattr(yanit, "text", ""))[:300])}
    return govde if isinstance(govde, dict) else {"ham": maskele(str(govde)[:300])}


# --------------------------------------------------------------------------- zaman

def zaman_coz(deger) -> datetime | None:
    """Zamanlama degerini UTC'ye cevir. Saat dilimsiz deger REDDEDILIR.

    Sahibi Kaliforniya'da, makine saati PDT; dilimsiz bir "19:00" hangi saat oldugu
    bilinmeden yayinlanmamali.
    """
    if deger is None or deger == "":
        return None
    if isinstance(deger, datetime):
        dt = deger
    else:
        try:
            dt = datetime.fromisoformat(str(deger).strip().replace("Z", "+00:00"))
        except ValueError as hata:
            raise YayinHatasi(f"zaman okunamadi: {deger!r}") from hata
    if dt.tzinfo is None:
        raise YayinHatasi(
            "zaman saat dilimsiz; ofsetle ver (ornek 2026-11-26T19:00:00-08:00 ya da ...Z)"
        )
    return dt.astimezone(timezone.utc)


def iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


# --------------------------------------------------------------------------- sonuc

def basari(platform: str, *, post_id: str, url: str | None = None, status: str = "completed",
           ek: dict | None = None, uyarilar: list[str] | None = None,
           ust: dict | None = None) -> dict:
    """Upload-Post senkron basari yanitinin iskeleti.

    Okuyanlar ve bekledikleri:
    - series_runner._publish_identifier: results.<platform>.post_id (ya da platform_post_id)
    - series_runner._async_publish_post_url: `_async_confirmation` varsa `post_url`
    - scripts/kosu_sonucu_yaz._youtube_id: results.youtube.post_id
    - AImagine-Fear/defter.yayin_kimligi: post_id, `success` False olmamali
    - uploader.publish_video._register_video: ust duzey `video_id` (yalniz YouTube)
    """
    giris = {"success": True, "post_id": str(post_id), "status": status}
    if url:
        giris["url"] = url
        giris["post_url"] = url
    giris.update(ek or {})
    govde = {
        "success": True,
        "provider": SAGLAYICI,
        "platform": platform,
        "status": status,
        "results": {platform: giris},
        "_async_confirmation": {
            "platform": platform, "request_id": None, "job_id": None, "provider": SAGLAYICI,
        },
    }
    if uyarilar:
        govde["warnings"] = [maskele(u) for u in uyarilar]
    govde.update(ust or {})
    return govde


def bekleyen_kaydet(platform: str, neden: str, request_id: str | None) -> None:
    """Sonu BILINMEYEN gonderiyi seri kosucusunun mevcut 'yeniden gonderme' yoluna bildir.

    uploader._LAST_UPLOAD_FAILURES'a `async=True` ile yazilir: series_runner bu
    platformu telafi turunda YENIDEN DENEMEZ, request_id'li alarm atar ve kalici
    modda sonraki kosuda `reconcile_async_upload` ile mutabakat yapar.
    """
    from .. import uploader

    uploader._record_async_failure(platform, maskele(neden), request_id, None)

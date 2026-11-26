"""Ucretsiz yolun yorum okumasi (Upload-Post `/uploadposts/comments`'in yerine). SALT OKUMA.

- YouTube : commentThreads.list (ust duzey yorumlar). Once YOUTUBE_API_KEY (herkese acik
            video icin yeter), yoksa kanalin yayin izni. Birim maliyeti 1.
- Instagram: /{medya}/comments (Instagram girisli anahtar, instagram_business_manage_comments).
- TikTok  : Buffer yorum okumayi SUNMUYOR; atlanir ve notlara yazilir (hata degil).

Cikti bicimi AImagine-Fear/tools/sehir_istekleri.py'nin zaten okudugu alanlardir:
id, text, author_channel_id / author / username, published_at / timestamp, _platform.
"""
from __future__ import annotations

import os

from . import ortak, profiller

YT_YORUM = "https://www.googleapis.com/youtube/v3/commentThreads"


def _yt_cagri(profil: dict):
    """(istek fonksiyonu, not). API anahtari varsa onu, yoksa yayin iznini kullanir."""
    anahtar = os.getenv("YOUTUBE_API_KEY", "").strip()
    if anahtar:
        ortak.gizli_kaydet(anahtar)
        return (lambda params: ortak.istek("GET", YT_YORUM, params={**params, "key": anahtar}, timeout=30)), None
    from . import youtube

    belirtec, kaynak = profiller.yt_belirtec(profil)
    if belirtec is None:
        return None, f"youtube: YOUTUBE_API_KEY de yayin izni de yok ({kaynak})"
    oturum = youtube.Oturum(belirtec)
    return (lambda params: oturum.cagri("GET", YT_YORUM, params=params, timeout=30)), None


def youtube_yorumlari(cagir, video_id: str, *, azami_sayfa: int, kalan: int) -> tuple[list[dict], int, str | None]:
    yorumlar: list[dict] = []
    cagri = 0
    sayfa = None
    for _ in range(azami_sayfa):
        if cagri >= kalan:
            break
        params = {"part": "snippet", "videoId": video_id, "maxResults": "100", "order": "time",
                  "textFormat": "plainText"}
        if sayfa:
            params["pageToken"] = sayfa
        try:
            r = cagir(params)
        except ortak.YayinHatasi as hata:
            return yorumlar, cagri, f"youtube {video_id}: {ortak.maskele(hata)[:120]}"
        cagri += 1
        if r.status_code == 403:  # yorumlar kapali ya da kota
            return yorumlar, cagri, f"youtube {video_id}: HTTP 403"
        if r.status_code != 200:
            return yorumlar, cagri, f"youtube {video_id}: HTTP {r.status_code}"
        govde = ortak.json_govde(r)
        for oge in govde.get("items") or []:
            ust = ((oge.get("snippet") or {}).get("topLevelComment") or {})
            oz = ust.get("snippet") or {}
            yorumlar.append({
                "id": ust.get("id") or oge.get("id"),
                "text": oz.get("textOriginal") or oz.get("textDisplay") or "",
                "author_channel_id": (oz.get("authorChannelId") or {}).get("value"),
                "authorDisplayName": oz.get("authorDisplayName"),
                "published_at": oz.get("publishedAt"),
            })
        sayfa = govde.get("nextPageToken")
        if not sayfa:
            break
    return yorumlar, cagri, None


def instagram_yorumlari(tok: str, medya_id: str, *, azami_sayfa: int, kalan: int) -> tuple[list[dict], int, str | None]:
    from . import instagram

    yorumlar: list[dict] = []
    cagri = 0
    imlec = None
    for _ in range(azami_sayfa):
        if cagri >= kalan:
            break
        params = {"fields": "id,text,timestamp,username,from", "limit": "50"}
        if imlec:
            params["after"] = imlec
        try:
            veri = instagram.cagri("GET", f"{instagram.IG_API}/{medya_id}/comments", tok, params=params)
        except ortak.YayinHatasi as hata:
            return yorumlar, cagri + 1, f"instagram {medya_id}: {ortak.maskele(hata)[:120]}"
        cagri += 1
        for y in veri.get("data") or []:
            if isinstance(y, dict):
                yorumlar.append({"id": y.get("id"), "text": y.get("text") or "", "timestamp": y.get("timestamp"),
                                 "username": y.get("username") or (y.get("from") or {}).get("username")})
        imlec = ((veri.get("paging") or {}).get("cursors") or {}).get("after")
        if not (veri.get("paging") or {}).get("next") or not imlec:
            break
    return yorumlar, cagri, None


def topla(profil: dict, gonderiler: list[tuple[str, str]], *, azami_sayfa: int = 5,
          azami_http: int = 80) -> tuple[list[dict], int, list[str]]:
    """[(platform, kimlik)] -> (yorumlar (_platform etiketli), HTTP cagri sayisi, notlar)."""
    yorumlar: list[dict] = []
    cagri = 0
    notlar: list[str] = []
    yt_cagir = None
    ig_tok = None
    tiktok_atlandi = 0
    for platform, kimlik in gonderiler:
        if cagri >= azami_http:
            notlar.append("HTTP tavani doldu; kalan gonderiler atlandi")
            break
        kalan = azami_http - cagri
        if platform == "youtube":
            if yt_cagir is None:
                yt_cagir, neden = _yt_cagri(profil)
                if yt_cagir is None:
                    notlar.append(neden)
                    yt_cagir = False
            if not yt_cagir:
                continue
            bulunan, n, neden = youtube_yorumlari(yt_cagir, kimlik, azami_sayfa=azami_sayfa, kalan=kalan)
        elif platform == "instagram":
            if ig_tok is None:
                ig_tok, kaynak = profiller.ig_belirtec(profil)
                if not ig_tok:
                    notlar.append(f"instagram: anahtar yok ({kaynak})")
                    ig_tok = ""
            if not ig_tok:
                continue
            bulunan, n, neden = instagram_yorumlari(ig_tok, kimlik, azami_sayfa=azami_sayfa, kalan=kalan)
        else:
            tiktok_atlandi += 1
            continue
        cagri += n
        if neden:
            notlar.append(neden)
        for y in bulunan:
            y["_platform"] = platform
            yorumlar.append(y)
    if tiktok_atlandi:
        notlar.append(f"tiktok: {tiktok_atlandi} gonderinin yorumu okunamaz (Buffer yorum vermiyor), atlandi")
    return yorumlar, cagri, notlar

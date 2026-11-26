"""Ucretsiz yolun olcumleri: Upload-Post post-analytics'in yerine (series/performans.py kullanir).

Hepsi SALT OKUMA. Alan adlari Upload-Post'un performans.json'a yazdigi adlarla ayni
(puanlama `views`'a bakar; digerleri kayitta durur):

- YouTube : videos.list(statistics). views, likes, comments, favorites. Once YOUTUBE_API_KEY
            (OAuth gerekmez), yoksa kanalin yayin izni.
- Instagram: /{medya}/insights (26 Kas canli olculdu, Reels): views, reach, likes, comments,
            shares, saved -> saves, total_interactions, ig_reels_avg_watch_time,
            ig_reels_video_view_total_time (+ saniye karsiliklari). `impressions` Reels'te YOK
            (API 400 veriyor); Upload-Post onu views ile dolduruyordu, uyum icin ayni yapilir.
            Upload-Post'un yazdigi IG kimlikleri de Graph medya kimligi: eski gonderiler olculur.
- TikTok  : Buffer `posts(...).metrics` (26 Kas canli: Buffer kanala bagli TikTok hesabinin
            BASKA yoldan atilmis gonderilerini de `via: network` ile listeliyor). Eslesme
            externalLink'teki TikTok video kimligiyle. Buffer kanali yoksa olcum YOK (hata degil).

Hicbir fonksiyon istisna firlatmaz: okunamayan platform `notlar`a yazilir.
"""
from __future__ import annotations

import os

from . import ortak, profiller

YT_API = "https://www.googleapis.com/youtube/v3/videos"
YT_ALANLARI = {"viewCount": "views", "likeCount": "likes", "commentCount": "comments", "favoriteCount": "favorites"}
IG_METRIKLERI = ("views", "reach", "likes", "comments", "shares", "saved", "total_interactions",
                 "ig_reels_avg_watch_time", "ig_reels_video_view_total_time")
BUFFER_ALANLARI = {"views": "views", "reactions": "likes", "comments": "comments", "shares": "shares",
                   "reach": "reach", "averageTimeWatched": "avg_watch_seconds",
                   "totalTimeWatched": "watch_time_seconds", "engagementRate": "engagement_rate"}
BUFFER_SAYFA = 50
BUFFER_AZAMI_SAYFA = 3

GONDERILER = """query($i:PostsInput!,$a:String){ posts(first:%d,after:$a,input:$i){
  edges{ node{ id externalLink sentAt metricsUpdatedAt metrics{ type value } } }
  pageInfo{ hasNextPage endCursor } } }""" % BUFFER_SAYFA


def _sayi(deger):
    try:
        sayi = float(deger)
    except (TypeError, ValueError):
        return None
    return int(sayi) if sayi.is_integer() else round(sayi, 3)


# --------------------------------------------------------------------------- YouTube

def youtube(profil: dict, kimlikler: list[str], *, api_anahtari: str | None = None) -> tuple[dict, int, list[str]]:
    """({video_id: metrikler}, cagri sayisi, notlar)."""
    kimlikler = [str(k) for k in kimlikler if k]
    if not kimlikler:
        return {}, 0, []
    anahtar = (os.getenv("YOUTUBE_API_KEY", "") if api_anahtari is None else api_anahtari).strip()
    oturum = None
    if not anahtar:
        from . import youtube as yt
        try:
            belirtec, kaynak = profiller.yt_belirtec(profil)
        except ortak.YayinHatasi as hata:
            return {}, 0, [f"youtube: {ortak.maskele(hata)}"]
        if belirtec is None:
            return {}, 0, [f"youtube: YOUTUBE_API_KEY de yayin izni de yok ({kaynak})"]
        oturum = yt.Oturum(belirtec)
    else:
        ortak.gizli_kaydet(anahtar)
    sonuc: dict[str, dict] = {}
    cagri = 0
    notlar: list[str] = []
    for bas in range(0, len(kimlikler), 50):
        parti = kimlikler[bas:bas + 50]
        params = {"part": "statistics", "id": ",".join(parti)}
        try:
            if oturum is None:
                r = ortak.istek("GET", YT_API, params={**params, "key": anahtar}, timeout=30)
            else:
                r = oturum.cagri("GET", YT_API, params=params, timeout=30)
        except ortak.YayinHatasi as hata:
            notlar.append(f"youtube: {ortak.maskele(hata)}")
            break
        cagri += 1
        if r.status_code != 200:
            notlar.append(f"youtube: HTTP {r.status_code}")
            break
        for oge in ortak.json_govde(r).get("items") or []:
            ist = oge.get("statistics") or {}
            metrik = {ad: _sayi(ist.get(alan)) for alan, ad in YT_ALANLARI.items() if _sayi(ist.get(alan)) is not None}
            if oge.get("id") and metrik:
                sonuc[str(oge["id"])] = metrik
    return sonuc, cagri, notlar


# --------------------------------------------------------------------------- Instagram

def instagram(profil: dict, kimlikler: list[str], *, butce: int = 60) -> tuple[dict, int, list[str]]:
    from . import instagram as ig

    kimlikler = [str(k) for k in kimlikler if k and str(k).isdigit()]
    if not kimlikler:
        return {}, 0, []
    tok, kaynak = profiller.ig_belirtec(profil)
    if not tok:
        return {}, 0, [f"instagram: anahtar yok ({kaynak})"]
    sonuc: dict[str, dict] = {}
    cagri = 0
    notlar: list[str] = []
    for medya_id in kimlikler:
        if cagri >= butce:
            notlar.append("instagram: cagri butcesi doldu")
            break
        cagri += 1
        try:
            veri = ig.cagri("GET", f"{ig.IG_API}/{medya_id}/insights", tok,
                            params={"metric": ",".join(IG_METRIKLERI)})
        except ig.IgHatasi as hata:
            if hata.kod in (4, 17, 32, 613):
                notlar.append(f"instagram: istek siniri ({ortak.maskele(hata)[:120]})")
                break
            notlar.append(f"instagram {medya_id}: {ortak.maskele(hata)[:160]}")
            continue
        except ortak.YayinHatasi as hata:
            notlar.append(f"instagram {medya_id}: {ortak.maskele(hata)[:160]}")
            continue
        metrik: dict = {}
        for oge in veri.get("data") or []:
            deger = ((oge.get("values") or [{}])[0] or {}).get("value")
            if deger is None:
                deger = (oge.get("total_value") or {}).get("value")
            sayi = _sayi(deger)
            if sayi is None:
                continue
            ad = "saves" if oge.get("name") == "saved" else str(oge.get("name"))
            metrik[ad] = sayi
        if "views" in metrik:
            metrik.setdefault("impressions", metrik["views"])
        if "ig_reels_avg_watch_time" in metrik:
            metrik["avg_watch_seconds"] = round(metrik["ig_reels_avg_watch_time"] / 1000, 3)
        if "ig_reels_video_view_total_time" in metrik:
            metrik["watch_time_seconds"] = round(metrik["ig_reels_video_view_total_time"] / 1000, 3)
        if metrik:
            sonuc[medya_id] = metrik
    return sonuc, cagri, notlar


# --------------------------------------------------------------------------- TikTok (Buffer)

def tiktok(profil: dict, kimlikler: list[str]) -> tuple[dict, int, list[str]]:
    from . import tiktok_buffer as tb

    kimlikler = [str(k) for k in kimlikler if k]
    if not kimlikler:
        return {}, 0, []
    anahtar, kaynak = profiller.buffer_anahtar(profil)
    kanal_adi = profil.get("buffer_tiktok")
    if not anahtar or not kanal_adi:
        return {}, 0, [f"tiktok: olcum yok (Buffer anahtari/kanali tanimsiz: {kaynak})"]
    b = tb.Buffer(anahtar)
    try:
        org = tb.organizasyon(b)
        kanal = tb.kanal_bul(b, org, kanal_adi)
    except ortak.YayinHatasi as hata:
        return {}, b.istek_sayisi, [f"tiktok: olcum yok ({ortak.maskele(hata)[:160]})"]
    aranan = set(kimlikler)
    sonuc: dict[str, dict] = {}
    notlar: list[str] = []
    imlec = None
    for _ in range(BUFFER_AZAMI_SAYFA):
        try:
            veri = b.sor(GONDERILER, {"i": {"organizationId": org, "filter": {
                "channelIds": [kanal["id"]], "status": ["sent"]},
                "sort": [{"field": "dueAt", "direction": "desc"}]}, "a": imlec})
        except ortak.YayinHatasi as hata:
            notlar.append(f"tiktok: {ortak.maskele(hata)[:160]}")
            break
        sayfa = veri.get("posts") or {}
        for kenar in sayfa.get("edges") or []:
            dugum = kenar.get("node") or {}
            metrik = {}
            for m in dugum.get("metrics") or []:
                ad = BUFFER_ALANLARI.get(str(m.get("type")))
                sayi = _sayi(m.get("value"))
                if ad and sayi is not None:
                    metrik[ad] = sayi
            if not metrik:
                continue
            for kimlik in (tb.tiktok_kimligi(dugum.get("externalLink")), f"buffer:{dugum.get('id')}"):
                if kimlik and kimlik in aranan:
                    sonuc[kimlik] = metrik
        bilgi = sayfa.get("pageInfo") or {}
        if aranan <= set(sonuc) or not bilgi.get("hasNextPage"):
            break
        imlec = bilgi.get("endCursor")
    eksik = aranan - set(sonuc)
    if eksik:
        notlar.append(f"tiktok: {len(eksik)} gonderi Buffer listesinde bulunamadi")
    return sonuc, b.istek_sayisi, notlar


def topla(profil: dict, kimlikler: dict[str, list[str]], *, butce: int = 60) -> dict:
    """{platform: {kimlik: metrikler}, 'cagri': n, 'notlar': [...]}; hic istisna firlatmaz."""
    cikti: dict = {"cagri": 0, "notlar": []}
    for platform, fonk in (("youtube", youtube), ("instagram", instagram), ("tiktok", tiktok)):
        liste = kimlikler.get(platform) or []
        if not liste:
            continue
        try:
            if platform == "instagram":
                sonuc, cagri, notlar = fonk(profil, liste, butce=max(0, butce - cikti["cagri"]))
            else:
                sonuc, cagri, notlar = fonk(profil, liste)
        except Exception as hata:  # noqa: BLE001 , olcum yayini ya da diger platformu dusurmez
            sonuc, cagri, notlar = {}, 0, [f"{platform}: {ortak.maskele(f'{type(hata).__name__}: {hata}')[:160]}"]
        cikti[platform] = sonuc
        cikti["cagri"] += cagri
        cikti["notlar"].extend(notlar)
    return cikti

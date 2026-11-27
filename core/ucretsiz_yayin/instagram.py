"""Instagram Reels'i dogrudan graph.instagram.com (Instagram girisli API) ile paylasir.

Ornek alinan canli kod: Hold_Your_City/araclar/yayinla.py:201-219 (deneme reels,
trial_params belgelerdeki v27.0 ile) ve Kick_Kesit/araclar/instagram.py.

Akis: video herkese acik adrese konur -> REELS kabi acilir -> kap FINISHED olana dek
yoklanir -> media_publish -> kalici link -> (istenirse) ilk yorum.

Sinirlar:
- Instagram'in sunucu tarafli zamanlamasi YOK. Ileri tarihli zaman: profilde Buffer IG kanali
  (`buffer_instagram`) varsa Buffer'da zamanlanir (buffer_instagram.py); yoksa REDDEDILIR,
  saatinde kosan bir is gerekir (yayinla komutu yerel kuyruga alir).
- Kabin islemesi ERROR ile biterse (cogu zaman adres cekilemedi) siradaki barindirma
  servisiyle BIR kez daha denenir. Yayinlanmamis kap gonderi degildir, mukerrer riski yok.
- media_publish'in cevabi kaybolursa gonderi olusmus olabilir: YENIDEN GONDERILMEZ,
  `ig:<profil>:<kap>` kimligiyle bekleyen kaydi yapilir, mutabakat kabin durumuna bakar.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from ..env import logger
from . import barindirma, ortak

IG_API = "https://graph.instagram.com/v23.0"
IG_DENEME_API = "https://graph.instagram.com/v27.0"  # trial_params bu surumle belgeli (HYC 22 Kas)
IG_YENILE = "https://graph.instagram.com/refresh_access_token"
YOKLAMA_SN = 10
AZAMI_BEKLEME_SN = 600
AZAMI_BARINDIRMA = 2
ZAMAN_TOLERANSI_SN = 120
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class IgHatasi(ortak.YayinHatasi):
    def __init__(self, metin: str, kod=None, alt_kod=None):
        super().__init__(metin)
        self.kod = kod
        self.alt_kod = alt_kod


def cagri(yontem: str, url: str, tok: str, *, params: dict | None = None,
          data: dict | None = None, timeout=120) -> dict:
    """Anahtar GET'te parametre, POST'ta govde olarak gider (HYC/Kick'in canli bicimi)."""
    if yontem == "GET":
        params = {**(params or {}), "access_token": tok}
    else:
        data = {**(data or {}), "access_token": tok}
    r = ortak.istek(yontem, url, params=params, data=data, timeout=timeout)
    govde = ortak.json_govde(r)
    if r.status_code >= 400 or "error" in govde:
        hata = govde.get("error", govde)
        if isinstance(hata, dict):
            mesaj = hata.get("error_user_msg") or hata.get("message") or hata
            raise IgHatasi(ortak.maskele(f"Instagram HTTP {r.status_code}: {mesaj}"),
                           kod=hata.get("code"), alt_kod=hata.get("error_subcode"))
        raise IgHatasi(ortak.maskele(f"Instagram HTTP {r.status_code}: {hata}"))
    return govde


def hesap(tok: str) -> dict:
    return cagri("GET", f"{IG_API}/me", tok, params={"fields": "user_id,username,account_type"})


def caption_kur(baslik: str, social_caption: str) -> str:
    """uploader.upload_to_platform'un Instagram kurali ile AYNI (etiket tavani 5, 2.100 hane)."""
    from ..uploader import TITLE_LIMIT, cap_instagram_hashtags

    if social_caption:
        return cap_instagram_hashtags(social_caption)[:2100]
    return cap_instagram_hashtags(str(baslik or "")[:TITLE_LIMIT])


# --------------------------------------------------------------------------- dosya uyumu

def uyumlu_mu(bilgi: dict) -> bool:
    """ffprobe ciktisi Reels kurallarina uyuyor mu (H.264, AAC <= 48 kHz, 23-60 fps, yuv420p)."""
    akislar = bilgi.get("streams") or []
    video = next((a for a in akislar if a.get("codec_type") == "video"), None)
    ses = next((a for a in akislar if a.get("codec_type") == "audio"), None)
    if not video or video.get("codec_name") != "h264":
        return False
    if video.get("pix_fmt") not in (None, "yuv420p"):
        return False
    try:
        pay, payda = str(video.get("avg_frame_rate") or "0/1").split("/")
        fps = float(pay) / float(payda or 1)
    except (ValueError, ZeroDivisionError):
        fps = 0.0
    if not 23 <= fps <= 60:
        return False
    if ses is not None:
        if ses.get("codec_name") != "aac":
            return False
        try:
            if int(ses.get("sample_rate") or 0) > 48000:
                return False
        except ValueError:
            return False
    return True


def _ffprobe(dosya: Path) -> dict | None:
    if not shutil.which("ffprobe"):
        return None
    r = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", str(dosya)],
                       capture_output=True, text=True, creationflags=NO_WINDOW, timeout=120)
    if r.returncode != 0:
        return None
    try:
        return json.loads(r.stdout)
    except ValueError:
        return None


def ig_kopya(dosya: Path, gecici_klasor: Path) -> Path:
    """Uyumluysa dosyanin kendisi; degilse HYC'nin ffmpeg ayariyla Reels kopyasi."""
    bilgi = _ffprobe(dosya)
    if bilgi is None or uyumlu_mu(bilgi):
        return dosya
    hedef = gecici_klasor / "ig.mp4"
    logger.info("Instagram: video Reels kuralina uymuyor, H.264/AAC 48 kHz kopya kodlaniyor")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(dosya), "-c:v", "libx264",
                    "-preset", "veryfast", "-b:v", "8M", "-maxrate", "12M", "-bufsize", "16M",
                    "-pix_fmt", "yuv420p", "-r", "30", "-c:a", "aac", "-b:a", "128k", "-ar", "48000",
                    "-movflags", "+faststart", str(hedef)],
                   check=True, creationflags=NO_WINDOW, timeout=900)
    return hedef


# --------------------------------------------------------------------------- yayin

def _deneme_stratejisi(deger) -> str | None:
    if deger in (None, False, ""):
        return None
    if deger is True:
        return "SS_PERFORMANCE"
    metin = str(deger).strip().upper()
    if metin not in ("SS_PERFORMANCE", "MANUAL"):
        raise ortak.YayinHatasi(f"ig_deneme {deger!r} gecersiz (True, 'SS_PERFORMANCE' ya da 'MANUAL')")
    return metin


def kap_verisi(adres: str, caption: str, sec, kapak_url: str | None = None) -> dict:
    veri = {"media_type": "REELS", "video_url": adres, "caption": caption,
            "share_to_feed": "true" if sec.ig_akisa_paylas else "false"}
    strateji = _deneme_stratejisi(sec.ig_deneme)
    if strateji:
        veri.pop("share_to_feed")  # deneme reel profilde/akista gorunmez (HYC)
        veri["trial_params"] = json.dumps({"graduation_strategy": strateji})
    kapak_url = kapak_url or sec.ig_kapak_url
    if kapak_url:
        veri["cover_url"] = kapak_url
    if sec.ig_kapak_ms is not None:
        veri["thumb_offset"] = str(int(sec.ig_kapak_ms))
    if sec.ig_kullanici_etiketleri:
        veri["user_tags"] = json.dumps([{"username": str(u).lstrip("@")}
                                        for u in sec.ig_kullanici_etiketleri])
    if sec.ig_ortak_hesaplar:
        veri["collaborators"] = json.dumps([str(u).lstrip("@") for u in sec.ig_ortak_hesaplar])
    return veri


def kap_bekle(taban: str, kap_id: str, tok: str) -> str:
    """FINISHED, ERROR, EXPIRED ya da zaman asiminda 'TIMEOUT'."""
    bas = ortak._SAAT()
    while True:
        ortak._UYU(YOKLAMA_SN)
        try:
            durum = cagri("GET", f"{taban}/{kap_id}", tok, params={"fields": "status_code,status"})
        except ortak.AgHatasi as hata:
            logger.warning(f"Instagram kap durumu okunamadi ({hata}); tekrar denenecek")
            durum = {}
        kod = str(durum.get("status_code") or "")
        if kod in ("FINISHED", "PUBLISHED"):
            return "FINISHED"
        if kod in ("ERROR", "EXPIRED"):
            logger.warning(f"Instagram kabi {kod}: {ortak.maskele(durum.get('status'))}")
            return kod
        if ortak._SAAT() - bas >= AZAMI_BEKLEME_SN:
            return "TIMEOUT"


def yayinla(video_path: Path, baslik: str, kullanici: str, social_caption: str,
            ilk_yorum: str, sec, profil: dict) -> dict | None:
    from . import profiller

    zaman = ortak.zaman_coz(sec.zaman)
    if zaman is not None and (zaman - ortak.simdi()).total_seconds() > ZAMAN_TOLERANSI_SN:
        if profiller.buffer_kanal_adi(profil, "instagram") and sec.ig_buffer is not False:
            from . import buffer_instagram
            return buffer_instagram.zamanla(video_path, baslik, social_caption, ilk_yorum, sec, profil)
        logger.error(
            "❌ INSTAGRAM sunucu tarafli zamanlama desteklemiyor; ileri tarihli gonderi icin "
            "saatinde kosan bir is gerekir (ya da profilde Buffer IG kanali). Gonderilmedi."
        )
        return None
    tok, kaynak = profiller.ig_belirtec(profil)
    if not tok:
        logger.error(f"❌ INSTAGRAM yayin anahtari yok: profil {profil['profil']}, anahtar {kaynak}")
        return None

    me = hesap(tok)
    kullanici_adi = str(me.get("username") or "")
    beklenen = profil.get("ig_kullanici")
    if beklenen and kullanici_adi.casefold() != str(beklenen).casefold():
        raise ortak.KimlikHatasi(
            f"YANLIS HESAP: Instagram anahtari @{kullanici_adi} hesabina ait, @{beklenen} bekleniyor"
        )
    hesap_id = str(me.get("user_id") or me.get("id") or "")
    if not hesap_id:
        raise ortak.KimlikHatasi("Instagram hesap kimligi okunamadi")

    caption = caption_kur(baslik, social_caption)
    uyarilar: list[str] = []
    if sec.yapay_zeka:
        uyarilar.append("Instagram API'si yapay zeka etiketini desteklemiyor; etiket konmadi")
    taban = IG_DENEME_API if _deneme_stratejisi(sec.ig_deneme) else IG_API
    kapak_url = sec.ig_kapak_url
    if not kapak_url and getattr(sec, "ig_kapak_dosya", None):
        kapak_url = barindirma.gorsel_adresi(sec.ig_kapak_dosya)
        if not kapak_url:
            uyarilar.append("Instagram kapak gorseli barindirilamadi; kapaksiz paylasildi")

    kap_id = None
    barindirma_adi = None
    with tempfile.TemporaryDirectory(prefix="ucretsiz_ig_") as gecici:
        kopya = ig_kopya(Path(video_path), Path(gecici))
        denenen = 0
        for adres, servis in barindirma.adresler(kopya):
            denenen += 1
            kap = cagri("POST", f"{taban}/{hesap_id}/media", tok,
                        data=kap_verisi(adres, caption, sec, kapak_url))
            aday = str(kap.get("id") or "")
            if not aday:
                raise ortak.YayinHatasi("Instagram kap kimligi donmedi")
            sonuc = kap_bekle(taban, aday, tok)
            if sonuc == "FINISHED":
                kap_id, barindirma_adi = aday, servis
                break
            if sonuc == "TIMEOUT":
                raise ortak.YayinHatasi(f"Instagram {AZAMI_BEKLEME_SN} sn icinde videoyu isleyemedi")
            if denenen >= AZAMI_BARINDIRMA:
                break
            logger.warning(f"Instagram kabi {sonuc} ({servis}); siradaki barindirmayla deneniyor")
    if not kap_id:
        raise ortak.YayinHatasi("Instagram videoyu isleyemedi (barindirma denemeleri bitti)")

    try:
        yayin = cagri("POST", f"{taban}/{hesap_id}/media_publish", tok, data={"creation_id": kap_id})
    except ortak.AgHatasi as hata:
        ortak.bekleyen_kaydet(
            "instagram", f"media_publish cevabi alinamadi, gonderi olusmus olabilir: {hata}",
            f"ig:{profil['profil']}:{kap_id}",
        )
        logger.error("❌ INSTAGRAM yayinin sonucu bilinmiyor; mukerrer riskine karsi yeniden gonderilmeyecek")
        return None
    medya_id = str(yayin.get("id") or "")
    if not medya_id:
        raise ortak.YayinHatasi("Instagram media_publish kimlik dondurmedi")

    link = ""
    zaman_damgasi = None
    try:
        bilgi = cagri("GET", f"{taban}/{medya_id}", tok, params={"fields": "permalink,timestamp"})
        link = str(bilgi.get("permalink") or "")
        zaman_damgasi = bilgi.get("timestamp")
    except ortak.YayinHatasi as hata:
        uyarilar.append(f"Instagram linki okunamadi: {hata}")

    ek = {
        "platform_post_id": medya_id,
        "media_id": medya_id,
        "container_id": kap_id,
        "username": kullanici_adi,
        "hosting": barindirma_adi,
        "trial": _deneme_stratejisi(sec.ig_deneme),
        "token_source": kaynak,
    }
    if zaman_damgasi:
        ek["timestamp"] = zaman_damgasi
    if ilk_yorum:
        try:
            yorum = cagri("POST", f"{taban}/{medya_id}/comments", tok, data={"message": ilk_yorum})
            ek["first_comment"] = "ok"
            ek["first_comment_id"] = yorum.get("id")
        except ortak.YayinHatasi as hata:
            ek["first_comment"] = f"ilk yorum yazilamadi: {hata}"
            uyarilar.append(ek["first_comment"])
    return ortak.basari("instagram", post_id=medya_id, url=link or None, ek=ek, uyarilar=uyarilar)


def mutabakat(profil: dict, kap_id: str) -> tuple[str, str, dict | None]:
    """Sonu bilinmeyen media_publish: kap PUBLISHED ise basari, yayinlanmamissa basarisiz."""
    from . import profiller

    tok, _ = profiller.ig_belirtec(profil)
    if not tok:
        return "pending", "Instagram anahtari yok", None
    try:
        durum = cagri("GET", f"{IG_API}/{kap_id}", tok, params={"fields": "status_code,status"})
    except ortak.YayinHatasi as hata:
        return "pending", f"kap durumu okunamadi: {hata}", None
    kod = str(durum.get("status_code") or "")
    if kod == "PUBLISHED":
        govde = ortak.basari("instagram", post_id=f"ig-container:{kap_id}",
                             ek={"container_id": kap_id, "reconciled": True})
        return "success", "kap PUBLISHED", govde
    if kod in ("FINISHED", "ERROR", "EXPIRED"):
        return "failure", f"kap {kod}, gonderi olusmadi", durum
    return "pending", f"kap durumu {kod or 'belirsiz'}", durum


def son_gonderiler(tok: str, limit: int = 25) -> list[dict]:
    """Hesabin son gonderileri (id, caption, timestamp, permalink). Bekci mutabakati icin."""
    veri = cagri("GET", f"{IG_API}/me/media", tok,
                 params={"fields": "id,caption,timestamp,permalink", "limit": str(int(limit))})
    return [m for m in veri.get("data") or [] if isinstance(m, dict)]


def caption_ile_bul(tok: str, caption: str, sonra) -> dict | None:
    """`sonra` anindan (UTC datetime) sonra ayni caption'la paylasilmis gonderi."""
    hedef = " ".join(str(caption or "").split())
    for medya in son_gonderiler(tok):
        try:
            zaman = ortak.zaman_coz(str(medya.get("timestamp") or "").replace("+0000", "+00:00"))
        except ortak.YayinHatasi:
            zaman = None
        if zaman is not None and sonra is not None and zaman < sonra:
            continue
        if " ".join(str(medya.get("caption") or "").split()) == hedef:
            return medya
    return None


def anahtar_yenile(tok: str) -> tuple[str, int]:
    """Uzun omurlu anahtari yeniler (en az 24 saatlik ve suresi dolmamis olmali)."""
    yanit = cagri("GET", IG_YENILE, tok, params={"grant_type": "ig_refresh_token"})
    yeni = str(yanit.get("access_token") or "")
    if not yeni:
        raise ortak.KimlikHatasi("Instagram anahtari yenilenemedi (access_token yok)")
    ortak.gizli_kaydet(yeni)
    return yeni, int(yanit.get("expires_in") or 0)

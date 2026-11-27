"""Ucretsiz yayin yolu: Upload-Post'un yerine gecen yayinci.

- YouTube: Data API v3 ile dogrudan (kanal basina OAuth)        -> youtube.py
- Instagram: graph.instagram.com, Instagram girisli API          -> instagram.py
- TikTok: Buffer GraphQL API'si                                  -> tiktok_buffer.py
- Video barindirma (IG ve Buffer adres ister)                     -> barindirma.py

Faz 2 (26 Kas):
- `yayinla` komutu, baska depolarin kapisi (Aksam Dizisi)          -> yayinla_komutu.py
- Yerel kuyruk + bekci: ileri saatli IG, zamanli YT ilk yorumu,
  haftalik IG anahtar yenileme (+ GitHub secret), oto mesaj        -> kuyruk.py, bekci.py,
                                                                     anahtar_yenile.py, oto_mesaj.py
- Olcum (performans.py) ve yorum okuma (sehir_istekleri.py)        -> olcum.py, yorumlar.py

Faz 3 (27 Kas):
- Ileri saatli Instagram Buffer'da zamanlanir (profilde `buffer_instagram` varsa ve kanal
  bagliysa; yoksa eskisi gibi yerel kuyruk)                          -> buffer_instagram.py
- Buffer gonderilerinin takibi: video adresi saglik kontrolu + yeniden barindirma
  (editPost), Buffer'in gonderdigi IG Reels'e ilk yorum             -> buffer_takip.py
- Ozel kapak: kapak gorseli videonun sonuna 0.3 sn eklenir, thumbnailOffset o kare
  (TikTok ve Buffer'dan giden IG)                                    -> kapak_karesi.py
- TikTok ilk yorumu API'de yok: aciklamanin sonuna eklenir (kapatilabilir)
- YouTube anahtar kelimeli acik cevap (Upload-Post AutoDM'in YouTube kolu) -> yt_oto_cevap.py

ANAHTAR (tek ortam degiskeni, VARSAYILAN KAPALI = bugunku Upload-Post davranisi):

    UCRETSIZ_YAYIN=                       # bos/yok: her sey Upload-Post (degisiklik yok)
    UCRETSIZ_YAYIN=Youtube                # AImagine profilinin uc platformu ucretsiz yoldan
    UCRETSIZ_YAYIN=aimagine/tiktok        # profil ya da kanal adi + /platform
    UCRETSIZ_YAYIN=galacticexperimet,Youtube/youtube
    UCRETSIZ_YAYIN=*                      # hepsi (ya da '*/instagram' gibi platform bazli)

`core.uploader.upload_to_platform` anahtari her cagrida okur ve secili profil/platform
icin buraya devreder. Cagri imzasi AYNI; ek ozellikler tek bir istege bagli
`yayin_secenekleri` (sozluk ya da YayinSecenekleri) ile gelir. Upload-Post yolu bu
secenekleri yok sayar.

Elle kontrol (salt okuma): `python -m core.ucretsiz_yayin kontrol [--ag]`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from ..env import logger
from . import ortak, profiller

ANAHTAR_ENV = "UCRETSIZ_YAYIN"
PLATFORMLAR = ("youtube", "instagram", "tiktok")
_KAPALI = {"0", "false", "no", "off", "kapali", "upload-post", "uploadpost"}
_HEPSI = {"*", "1", "true", "yes", "on", "hepsi", "all", "ucretsiz"}


@dataclass(frozen=True)
class YayinSecenekleri:
    """Upload-Post imzasinda olmayan, istege bagli yayin ayarlari.

    zaman: ISO metin ya da saat dilimli datetime. YouTube: private + publishAt.
        TikTok: Buffer customScheduled dueAt. Instagram: profilde Buffer IG kanali varsa
        Buffer customScheduled; yoksa graph'ta sunucu zamanlamasi YOK, reddedilir (yayinla
        komutu yerel kuyruga alir). Gecmis ya da cok yakin zaman = hemen yayin.
    kapak: YouTube kapak gorseli dosya yolu (thumbnails.set, en fazla 2 MB).
    oynatma_listesi: YouTube oynatma listesi kimligi (playlistItems.insert).
    cocuklara_yonelik: YouTube selfDeclaredMadeForKids (varsayilan False).
    yapay_zeka: None = gonderme (bugunku davranis). True/False: YouTube
        containsSyntheticMedia + TikTok isAiGenerated. Instagram API'sinde karsiligi yok.
    kategori, dil: YouTube categoryId (varsayilan profil ya da "22") ve dil kodu.
    bildirim: YouTube notifySubscribers.
    ig_deneme: True / "SS_PERFORMANCE" / "MANUAL" = deneme reels (trial_params).
    ig_akisa_paylas: share_to_feed (deneme reels'te gonderilmez).
    ig_kapak_url, ig_kapak_ms: cover_url / thumb_offset.
    ig_kapak_dosya: yerel kapak gorseli; yayin aninda barindirilir ve cover_url olur
        (ig_kapak_url verilmisse o kullanilir).
    ig_kullanici_etiketleri: Reels user_tags (kullanici adlari).
    ig_ortak_hesaplar: collaborators.
    tiktok_kapak_ms: Buffer thumbnailOffset (kapak karesi, ms).
    tiktok_kapak_dosya: TikTok kapak GORSELI. Buffer gorsel almaz; `kare_kapak` acikken
        gorsel videonun sonuna 0.3 sn eklenir ve thumbnailOffset o kareye konur.
    kare_kapak: son kare hilesi (varsayilan acik). Buffer'dan giden IG'de `ig_kapak_dosya`
        icin de gecerli; hemen paylasilan IG yerel `cover_url` kullanir, hileye gerek yok.
    tiktok_ilk_yorum_metne: TikTok'ta yorum yazma API'si yok; ilk yorum aciklamanin sonuna
        bos satirla eklenir (2.200 haneyi asarsa eklenmez, uyari).
    ig_buffer: None = ileri saatli IG icin Buffer (kanal bagliysa), False = yerel kuyruk.
    """

    zaman: object = None
    kapak: str | None = None
    oynatma_listesi: str | None = None
    cocuklara_yonelik: bool = False
    yapay_zeka: bool | None = None
    kategori: str | None = None
    dil: str | None = None
    bildirim: bool = True
    ig_deneme: object = False
    ig_akisa_paylas: bool = True
    ig_kapak_url: str | None = None
    ig_kapak_ms: int | None = None
    ig_kapak_dosya: str | None = None
    ig_kullanici_etiketleri: tuple = field(default_factory=tuple)
    ig_ortak_hesaplar: tuple = field(default_factory=tuple)
    tiktok_kapak_ms: int | None = None
    tiktok_kapak_dosya: str | None = None
    kare_kapak: bool = True
    tiktok_ilk_yorum_metne: bool = True
    ig_buffer: bool | None = None

    @classmethod
    def coz(cls, deger=None, varsayilan: dict | None = None) -> "YayinSecenekleri":
        if isinstance(deger, cls):
            return deger
        if deger is not None and not isinstance(deger, dict):
            raise ortak.YayinHatasi(f"yayin_secenekleri sozluk olmali, {type(deger).__name__} geldi")
        birlesik = {**(varsayilan or {}), **(deger or {})}
        bilinen = {f.name for f in fields(cls)}
        bilinmeyen = sorted(set(birlesik) - bilinen)
        if bilinmeyen:
            raise ortak.YayinHatasi(f"bilinmeyen yayin_secenekleri: {', '.join(bilinmeyen)}")
        for ad in ("ig_kullanici_etiketleri", "ig_ortak_hesaplar"):
            if ad in birlesik and birlesik[ad] is not None:
                birlesik[ad] = tuple(birlesik[ad])
        return cls(**birlesik)


# --------------------------------------------------------------------------- anahtar

def _profil_adi_guvenli(ad) -> str | None:
    try:
        return profiller.profil_adi(ad)
    except ortak.YayinHatasi as hata:
        logger.error(f"❌ ucretsiz yol profil ayari okunamadi: {hata}")
        return None


def secili_mi(user, platform) -> bool:
    """Bu profil + platform ucretsiz yoldan mi gidecek? Anahtar yoksa HER ZAMAN False."""
    ham = os.getenv(ANAHTAR_ENV, "").strip()
    if not ham or ham.casefold() in _KAPALI:
        return False
    hedef_profil = _profil_adi_guvenli(user) or str(user or "").strip()
    hedef_platform = str(platform or "").strip().casefold()
    for parca in ham.split(","):
        parca = parca.strip()
        if not parca:
            continue
        ad, _, plat = parca.partition("/")
        ad, plat = ad.strip(), plat.strip().casefold()
        if plat not in ("", "*") and plat != hedef_platform:
            continue
        if ad.casefold() in _HEPSI:
            return True
        cozulen = _profil_adi_guvenli(ad) or ad
        if cozulen.casefold() == hedef_profil.casefold():
            return True
    return False


def sahiplenir(request_id) -> bool:
    """Bu bekleyen kimlik ucretsiz yolun mu (Upload-Post'un degil)?"""
    return str(request_id or "").startswith(("buffer:", "ig:"))


# --------------------------------------------------------------------------- yayin

def upload_to_platform(
    video_path: Path,
    title: str,
    description: str,
    user: str,
    platform: str = "youtube",
    privacy: str = "public",
    tags: str = "",
    social_caption: str = "",
    first_comment: str = "",
    allow_duplicate_title: bool = False,
    *,
    yayin_secenekleri=None,
) -> dict | None:
    """core.uploader.upload_to_platform ile ayni imza ve ayni basari/basarisizlik anlami.

    Basari: Upload-Post senkron yanitinin iskeleti (results.<platform>.post_id ...).
    Basarisizlik: None. Sonu bilinmeyen gonderi (cevap kayboldu, Buffer kuyrugunda kaldi)
    uploader.pop_upload_failure(platform) ile `async=True` tani birakir; seri kosucusu
    onu YENIDEN GONDERMEZ.
    """
    from .. import uploader

    platform = str(platform or "").strip().lower()
    uploader._LAST_UPLOAD_FAILURES.pop(platform, None)
    video_path = Path(video_path)
    if platform not in PLATFORMLAR:
        logger.error(f"❌ Ucretsiz yol bu platformu bilmiyor: {platform!r}")
        return None
    if not video_path.exists():
        logger.error(f"❌ Video not found: {video_path}")
        return None
    try:
        profil = profiller.profil_bul(user)
        if profil is None:
            logger.error(f"❌ Ucretsiz yol: profil tanimsiz {user!r} (core/ucretsiz_yayin/profiller.py)")
            return None
        sec = YayinSecenekleri.coz(yayin_secenekleri, profil.get("secenekler"))
        ortak.zaman_coz(sec.zaman)  # bozuk/dilimsiz zaman hicbir istekten ONCE reddedilir
    except ortak.YayinHatasi as hata:
        logger.error(f"❌ {platform.upper()} ucretsiz yol ayari hatali: {hata}")
        return None

    # Mukerrer-baslik kapisi Upload-Post yoluyla AYNI fonksiyondan gecer.
    published_title = title[:uploader.TITLE_LIMIT]
    if uploader._duplicate_title_blocked(user, platform, published_title, allow_duplicate_title):
        return None

    if platform != "youtube":
        # 80 MB tavanli kopya Upload-Post'un buyuk govdeyi kesmesi yuzunden vardi. YouTube'a
        # resumable yukleme o sorunu yasamaz (4K master bozulmasin); IG ve Buffer ise videoyu
        # barindirma servisinden ceker, orada boyut siniri var.
        video_path = uploader._delivery_copy(video_path)
    ilk_yorum = uploader.clean_first_comment(first_comment)
    logger.info(f"📤 {platform.upper()} ucretsiz yol (profil {profil['profil']})")
    try:
        if platform == "youtube":
            from . import youtube
            sonuc = youtube.yayinla(video_path, published_title, description, privacy, tags,
                                    ilk_yorum, sec, profil)
        elif platform == "instagram":
            from . import instagram
            sonuc = instagram.yayinla(video_path, published_title, user, social_caption,
                                      ilk_yorum, sec, profil)
        else:
            from . import tiktok_buffer
            sonuc = tiktok_buffer.yayinla(video_path, published_title, user, social_caption,
                                          ilk_yorum, sec, profil)
    except ortak.KotaHatasi as hata:
        logger.error(f"❌ {platform.upper()} KOTA/SINIR: {ortak.maskele(hata)}")
        return None
    except ortak.KimlikHatasi as hata:
        logger.error(f"❌ {platform.upper()} IZIN/HESAP: {ortak.maskele(hata)}")
        return None
    except ortak.YayinHatasi as hata:
        logger.error(f"❌ {platform.upper()} ucretsiz yol hatasi: {ortak.maskele(hata)}")
        return None
    except Exception as hata:  # noqa: BLE001 , cagiran akis asla patlamasin (Upload-Post yolu gibi)
        logger.error(f"❌ {platform.upper()} beklenmeyen hata: {ortak.maskele(f'{type(hata).__name__}: {hata}')}")
        return None

    if sonuc:
        uploader._remember_published_title(user, platform, published_title)
        for uyari in sonuc.get("warnings") or []:
            logger.warning(f"⚠️ {platform.upper()} ucretsiz yol uyarisi: {uyari}")
        logger.info(f"✅ {platform.upper()} ucretsiz yoldan {sonuc.get('status')}: {title[:50]}...")
    return sonuc


def reconcile_async_upload(platform: str, *, request_id=None, job_id=None):
    """uploader.reconcile_async_upload'in ucretsiz yol karsiligi; belirsizlikte 'pending'."""
    kimlik = str(request_id or "")
    tur, _, kalan = kimlik.partition(":")
    profil_adi_, _, ic_kimlik = kalan.partition(":")
    profil = profiller.profil_bul(profil_adi_) if profil_adi_ else None
    if not ic_kimlik or profil is None:
        return "pending", f"cozulemeyen bekleyen kimlik: {kimlik[:80]}", None
    try:
        if tur == "buffer":
            from . import tiktok_buffer
            return tiktok_buffer.mutabakat(profil, ic_kimlik, platform=str(platform or "tiktok"))
        if tur == "ig":
            from . import instagram
            return instagram.mutabakat(profil, ic_kimlik)
    except Exception as hata:  # noqa: BLE001
        return "pending", ortak.maskele(f"mutabakat hatasi: {type(hata).__name__}: {hata}"), None
    return "pending", f"bilinmeyen bekleyen kimlik turu: {tur}", None

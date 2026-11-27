"""Upload-Post profil adi -> ucretsiz yolun kanal ayarlari ve anahtar kaynaklari.

Cagiranlar bugun `user=` olarak Upload-Post profil adini geciriyor ("Youtube",
"shad0wedhistory", ...). Arayuz degismesin diye ayni ad burada anahtar olarak kalir.

Anahtar kaynaklari (deger ASLA loglanmaz, yalniz "var/yok" soylenir):
- YouTube: ortam `YT_YAYIN_TOKEN_<KANAL>` (GitHub secret, JSON) ya da
  `secrets_local/yt_yayin_<kanal>.json` (yerel, git disi). Icerik `authorized_user`
  bicimidir (client_id, client_secret, refresh_token). Kanal basina AYRI izin; belirtec
  hangi Google projesinin istemcisiyle alindiysa kota o projeden duser.
- Instagram: ortam `IG_YAYIN_TOKEN_<KANAL>` ya da `secrets_local/ig_yayin_<kanal>.txt`
  (Instagram girisli uzun omurlu anahtar, 60 gun).
- TikTok (Buffer): ortam `BUFFER_API_KEY` (profil `buffer_anahtar_env` ile baska ad
  isteyebilir: ikinci Buffer hesabi icin `BUFFER_API_KEY_2`).
- Instagram zamanlamasi (Buffer, 27 Kas faz 3): profil `buffer_instagram` (Buffer'daki IG
  kanal adi) + `buffer_ig_anahtar_env` (yoksa TikTok'unkiyle ayni anahtar). Aksam Dizisi'nin
  TikTok'u 1. hesapta, IG'si 2. hesaba baglanacak: anahtarlar AYRI.
- Drive barindirma (istege bagli): ortam `DRIVE_BARINDIRMA_TOKEN` (JSON) ya da
  `secrets_local/drive_barindirma.json` (authorized_user, drive.file kapsamli).

Ek ya da duzeltme kod degismeden: `UCRETSIZ_YAYIN_PROFILLER` ortami bir JSON metni
ya da JSON dosya yolu olabilir; profil anahtarlari alan alan ustune yazilir.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..env import PROJECT_ROOT
from . import ortak

SECRETS_DIR = PROJECT_ROOT / "secrets_local"

# youtube_kanal_id: yuklemeden once `channels.list(mine)` ile karsilastirilir; tutmazsa
# yukleme YAPILMAZ (Kick/HYC dersi: yanlis kanala yukleme geri alinamaz).
# buffer_tiktok: Buffer'daki TikTok kanalinin adi (25 Kas salt okuma: aimagine357,
# galacticexperimet, aksam.dizisi bagli).
# ig_kullanici: verilirse IG `me.username` ile karsilastirilir; None ise yalniz kaydedilir.
VARSAYILAN_PROFILLER: dict[str, dict] = {
    "Youtube": {
        "kanal": "aimagine",
        "youtube_kanal_id": "UCCgbHTzYKYawUT6zEo0nlDg",
        # IG eski adi aimagine_._; 26 Kas anahtarinda me.username aimagine357.
        "ig_kullanici": "aimagine357",
        "buffer_tiktok": "aimagine357",
    },
    "shad0wedhistory": {
        "kanal": "shadowedhistory",
        "youtube_kanal_id": "UCUdp0KLBh4EeeSgVbwS_DhA",
        "ig_kullanici": "shad0wedhistory",
        # Ilk Buffer hesabinin 3 ucretsiz kanali dolu; bu TikTok ikinci hesapta (26 Kas bagli).
        "buffer_tiktok": "shad0wedhistory",
        "buffer_anahtar_env": "BUFFER_API_KEY_2",
    },
    "galacticexperimet": {
        "kanal": "galactic_experiment",
        "youtube_kanal_id": "UCVCRWrQYrIHW6csOsw9bDNw",
        "ig_kullanici": "galacticexperiment",
        "buffer_tiktok": "galacticexperimet",
    },
    "sentinalihsandaily": {
        "kanal": "sentinal_ihsan",
        # 31 Eki 2026'dan beri kanal IHSAN DUYGU (@theihsanduygu); profil adi Upload-Post'tan kaldi.
        "youtube_kanal_id": "UC-Aht8VqAUMTUKYRQA3agYQ",
        "ig_kullanici": "theihsanduygu",
        # Ikinci Buffer hesabinda (26 Kas). TikTok adi henuz eski: sentinal.ihsan.daily;
        # TikTok'ta ad degisirse burasi da degismeli (kontrol --ag yakalar).
        "buffer_tiktok": "sentinal.ihsan.daily",
        "buffer_anahtar_env": "BUFFER_API_KEY_2",
    },
    "TheUnfinishedai": {
        "kanal": "aksam_dizisi",
        # Kanal kimligi 25 Kas 2026 ilk YouTube izninde channels.list(mine) ile alindi.
        "youtube_kanal_id": "UCQtDZzk66Um8Oz5er8AsV1A",
        "youtube_kanal_adi": "Akşam Dizisi",
        "ig_kullanici": "aksam.dizisi",
        "buffer_tiktok": "aksam.dizisi",
        # 27 Kas: IG kanali 2. Buffer hesabina BAGLANACAK (henuz bagli degil). Bagli degilken ileri
        # saatli IG eskisi gibi yerel kuyruga duser (yayinla komutu acik bir uyari yazar).
        "buffer_instagram": "aksam.dizisi",
        "buffer_ig_anahtar_env": "BUFFER_API_KEY_2",
    },
}

# Ayni profile giden baska adlar: core/config.py'nin varsayilan galactic adi ve kanal anahtarlari.
TAKMA_ADLAR = {
    "galacticexperiment": "galacticexperimet",
    "theunfinished.ai": "TheUnfinishedai",
}


def _ek_profiller() -> dict[str, dict]:
    ham = os.getenv("UCRETSIZ_YAYIN_PROFILLER", "").strip()
    if not ham:
        return {}
    try:
        metin = Path(ham).read_text(encoding="utf-8") if not ham.lstrip().startswith("{") else ham
        veri = json.loads(metin)
    except (OSError, ValueError) as hata:
        raise ortak.YayinHatasi(f"UCRETSIZ_YAYIN_PROFILLER okunamadi: {type(hata).__name__}") from None
    if not isinstance(veri, dict):
        raise ortak.YayinHatasi("UCRETSIZ_YAYIN_PROFILLER bir JSON sozlugu olmali")
    return veri


def profiller() -> dict[str, dict]:
    birlesik = {ad: dict(ayar) for ad, ayar in VARSAYILAN_PROFILLER.items()}
    for ad, ayar in _ek_profiller().items():
        if isinstance(ayar, dict):
            birlesik.setdefault(ad, {}).update(ayar)
    for ad, ayar in birlesik.items():
        ayar.setdefault("kanal", ad.lower())
        ayar["profil"] = ad
    return birlesik


def profil_adi(ad: str) -> str | None:
    """Profil adi, takma ad ya da kanal anahtari -> gercek profil adi (buyuk/kucuk harf duyarsiz)."""
    hedef = str(ad or "").strip().casefold()
    if not hedef:
        return None
    tum = profiller()
    for profil, ayar in tum.items():
        if profil.casefold() == hedef or str(ayar.get("kanal", "")).casefold() == hedef:
            return profil
    for takma, profil in TAKMA_ADLAR.items():
        if takma.casefold() == hedef and profil in tum:
            return profil
    return None


def profil_bul(ad: str) -> dict | None:
    gercek = profil_adi(ad)
    return profiller().get(gercek) if gercek else None


def _ek(profil: dict) -> str:
    return str(profil["kanal"]).upper()


def yt_belirtec_env(profil: dict) -> str:
    return f"YT_YAYIN_TOKEN_{_ek(profil)}"


def yt_belirtec_dosya(profil: dict) -> Path:
    return SECRETS_DIR / f"yt_yayin_{profil['kanal']}.json"


def ig_belirtec_env(profil: dict) -> str:
    return f"IG_YAYIN_TOKEN_{_ek(profil)}"


def ig_belirtec_dosya(profil: dict) -> Path:
    return SECRETS_DIR / f"ig_yayin_{profil['kanal']}.txt"


def buffer_anahtar_env(profil: dict, servis: str = "tiktok") -> str:
    """Buffer anahtarinin ortam adi. Instagram kanali baska Buffer hesabinda olabilir."""
    tiktok_env = str(profil.get("buffer_anahtar_env") or "BUFFER_API_KEY")
    if servis == "instagram":
        return str(profil.get("buffer_ig_anahtar_env") or tiktok_env)
    return tiktok_env


def buffer_kanal_adi(profil: dict, servis: str = "tiktok") -> str | None:
    """Buffer'daki kanal adi: TikTok `buffer_tiktok`, Instagram `buffer_instagram` (yoksa None)."""
    ad = profil.get("buffer_instagram" if servis == "instagram" else "buffer_tiktok")
    return str(ad).strip() if ad and str(ad).strip() else None


def yt_belirtec(profil: dict) -> tuple[dict | None, str]:
    """(belirtec sozlugu ya da None, kaynak aciklamasi). Deger maskeleme listesine girer."""
    env_adi = yt_belirtec_env(profil)
    ham = os.getenv(env_adi, "").strip()
    kaynak = f"ortam {env_adi}"
    if not ham:
        dosya = yt_belirtec_dosya(profil)
        if not dosya.is_file():
            return None, f"yok ({env_adi} ya da secrets_local/{dosya.name})"
        ham = dosya.read_text(encoding="utf-8").strip()
        kaynak = f"dosya secrets_local/{dosya.name}"
    try:
        belirtec = json.loads(ham)
    except ValueError:
        raise ortak.KimlikHatasi(f"YouTube belirteci JSON degil ({kaynak})") from None
    if not isinstance(belirtec, dict):
        raise ortak.KimlikHatasi(f"YouTube belirteci sozluk degil ({kaynak})")
    for alan in ("refresh_token", "client_secret", "token"):
        ortak.gizli_kaydet(belirtec.get(alan))
    return belirtec, kaynak


def ig_belirtec(profil: dict) -> tuple[str | None, str]:
    env_adi = ig_belirtec_env(profil)
    deger = os.getenv(env_adi, "").strip()
    if deger:
        ortak.gizli_kaydet(deger)
        return deger, f"ortam {env_adi}"
    dosya = ig_belirtec_dosya(profil)
    if dosya.is_file():
        deger = dosya.read_text(encoding="utf-8").strip()
        if deger:
            ortak.gizli_kaydet(deger)
            return deger, f"dosya secrets_local/{dosya.name}"
    return None, f"yok ({env_adi} ya da secrets_local/{dosya.name})"


def buffer_anahtar(profil: dict, servis: str = "tiktok") -> tuple[str | None, str]:
    return env_anahtari(buffer_anahtar_env(profil, servis))


def env_anahtari(env_adi: str) -> tuple[str | None, str]:
    """Ortamdaki anahtar (maskeleme listesine girer) ve kaynak aciklamasi."""
    deger = os.getenv(env_adi, "").strip()
    if deger:
        ortak.gizli_kaydet(deger)
        return deger, f"ortam {env_adi}"
    return None, f"yok ({env_adi})"


DRIVE_ENV = "DRIVE_BARINDIRMA_TOKEN"


def drive_belirtec_dosya() -> Path:
    return SECRETS_DIR / "drive_barindirma.json"


def drive_belirtec() -> tuple[dict | None, str]:
    """Drive barindirma izni (authorized_user JSON) ya da None. Yoksa Drive servisi atlanir."""
    ham = os.getenv(DRIVE_ENV, "").strip()
    kaynak = f"ortam {DRIVE_ENV}"
    if not ham:
        dosya = drive_belirtec_dosya()
        if not dosya.is_file():
            return None, f"yok ({DRIVE_ENV} ya da secrets_local/{dosya.name})"
        ham = dosya.read_text(encoding="utf-8").strip()
        kaynak = f"dosya secrets_local/{dosya.name}"
    try:
        belirtec = json.loads(ham)
    except ValueError:
        return None, f"bozuk ({kaynak}, JSON degil)"
    if not isinstance(belirtec, dict) or not belirtec.get("refresh_token"):
        return None, f"bozuk ({kaynak}, refresh_token yok)"
    for alan in ("refresh_token", "client_secret", "token"):
        ortak.gizli_kaydet(belirtec.get(alan))
    return belirtec, kaynak

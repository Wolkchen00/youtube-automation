"""Instagram anahtarlarinin haftalik yenilenmesi ve GitHub secret kopyasinin guncellenmesi.

Instagram girisli uzun omurlu anahtar 60 gun yasar; en az 24 saatlik ve suresi dolmamis
anahtar `refresh_access_token` ile yeni 60 gune cekilir. Yerel bekci (bekci.py) her turda
bunu cagirir; ag istegi yalniz son yenilemeden 7 gun gectiyse atilir.

GitHub kopyasi: GitHub'da kosan kanallar (AImagine, shad0wedhistory, galactic) anahtari
IG_YAYIN_TOKEN_<KANAL> secret'indan okur. Yenilenen anahtar `gh secret set` ile oraya da
yazilir; deger KOMUT SATIRINA KONMAZ (surec listesinde gorunurdu), standart girdiden gider.
Yalniz BU KODUN yeniledigi anahtar gonderilir (durum dosyasinda `github_bekliyor`); elle
kaydedilmis mevcut anahtarlar kendiliginden GitHub'a yazilmaz.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta

from . import ortak, profiller

DEPO = os.environ.get("GITHUB_REPOSITORY", "Wolkchen00/youtube-automation")
YENILEME_ARALIGI = timedelta(days=7)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

_CALISTIR = subprocess.run


def durum_dosyasi(profil):
    return profiller.SECRETS_DIR / f"ig_yayin_{profil['kanal']}_durum.json"


def _durum_oku(profil) -> dict:
    yol = durum_dosyasi(profil)
    try:
        veri = json.loads(yol.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return veri if isinstance(veri, dict) else {}


def _durum_yaz(profil, veri: dict) -> None:
    yol = durum_dosyasi(profil)
    gecici = yol.with_name(yol.name + ".tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False), encoding="utf-8")
    os.replace(gecici, yol)


def _sahip_tokeni(depo: str = DEPO) -> str | None:
    """Bu PC'de gh'ye birden cok hesap bagli (Wolkchen00, Wolkchen0); etkin hesap baska bir
    oturumca degistirilebilir. Secret yazimi deponun SAHIBI hesabin anahtariyla yapilir.
    Bulunamazsa None: gh etkin hesapla dener."""
    sahip = depo.split("/", 1)[0]
    try:
        r = subprocess.run(["gh", "auth", "token", "--user", sahip], text=True, capture_output=True,
                           timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return None
    deger = (r.stdout or "").strip() if r.returncode == 0 else ""
    if not deger:
        return None
    ortak.gizli_kaydet(deger)
    return deger


def github_secret_yaz(ad: str, deger: str, depo: str = DEPO) -> tuple[bool, str]:
    """`gh secret set <ad> -R <depo>`; deger stdin'den. (basarili mi, maskelenmis aciklama)."""
    if not shutil.which("gh"):
        return False, "gh komutu yok"
    ortak.gizli_kaydet(deger)
    ortam = None
    sahip_tok = _sahip_tokeni(depo)
    if sahip_tok:
        ortam = dict(os.environ, GH_TOKEN=sahip_tok)
    try:
        r = _CALISTIR(["gh", "secret", "set", ad, "-R", depo], input=deger, text=True,
                      capture_output=True, timeout=90, creationflags=NO_WINDOW, env=ortam)
    except (OSError, subprocess.SubprocessError) as hata:
        return False, ortak.maskele(f"gh calismadi: {type(hata).__name__}")
    if r.returncode != 0:
        return False, ortak.maskele(f"gh cikis {r.returncode}: {(r.stderr or r.stdout or '').strip()[:200]}")
    return True, "ok"


def ig_yenile(*, github: bool = False, zorla: bool = False, yazdir=print) -> dict[str, str]:
    """Her profil icin: gerekiyorsa yenile, istenirse GitHub kopyasini yaz. {profil: sonuc}."""
    from . import instagram

    sonuclar: dict[str, str] = {}
    for ad, profil in profiller.profiller().items():
        dosya = profiller.ig_belirtec_dosya(profil)
        if not dosya.is_file():
            continue
        durum = _durum_oku(profil)
        son = durum.get("yenilendi")
        try:
            son_an = datetime.fromisoformat(son) if son else None
        except ValueError:
            son_an = None
        gerek = zorla or son_an is None or datetime.now() - son_an >= YENILEME_ARALIGI
        tok = dosya.read_text(encoding="utf-8").strip()
        ortak.gizli_kaydet(tok)
        if gerek:
            try:
                yeni, sure = instagram.anahtar_yenile(tok)
            except ortak.YayinHatasi as hata:
                sonuclar[ad] = f"yenilenemedi: {ortak.maskele(hata)}"
                yazdir(f"{ad}: {sonuclar[ad]}")
                continue
            gecici = dosya.with_name(dosya.name + ".tmp")
            gecici.write_text(yeni, encoding="utf-8")
            os.replace(gecici, dosya)
            tok = yeni
            durum = {"yenilendi": datetime.now().isoformat(timespec="seconds"),
                     "gecerlilik_gun": round(sure / 86400), "github_bekliyor": True}
            _durum_yaz(profil, durum)
            sonuclar[ad] = f"yenilendi ({durum['gecerlilik_gun']} gun)"
        else:
            sonuclar[ad] = f"gerek yok (son {son})"
        if durum.get("github_bekliyor"):
            secret = profiller.ig_belirtec_env(profil)
            if github:
                ok, aciklama = github_secret_yaz(secret, tok)
                if ok:
                    durum["github_bekliyor"] = False
                    durum["github_yazildi"] = datetime.now().isoformat(timespec="seconds")
                    _durum_yaz(profil, durum)
                    sonuclar[ad] += f"; GitHub {secret} guncellendi"
                else:
                    sonuclar[ad] += f"; GitHub {secret} YAZILAMADI ({aciklama}), sonraki turda tekrar"
            else:
                sonuclar[ad] += (f"; GitHub kopyasi eski: gh secret set {secret} -R {DEPO} "
                                 f"< secrets_local/{dosya.name}")
        yazdir(f"{ad}: {sonuclar[ad]}")
    return sonuclar

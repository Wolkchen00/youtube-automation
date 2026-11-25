"""Ucretsiz yayin yolunun elle araclari. Hicbiri gonderi ACMAZ; anahtar degeri YAZDIRMAZ.

  python -m core.ucretsiz_yayin kontrol            # anahtar acik mi, izinler var mi (ag yok)
  python -m core.ucretsiz_yayin kontrol --ag       # + salt okuma: YT kanali, IG hesabi, Buffer kanallari
  python -m core.ucretsiz_yayin baglan-yt <profil> --istemci <client_secret.json>
        # BIR KEZ: tarayicida YouTube izni (dogru kanali sec). Belirtec secrets_local/'a yazilir.
  python -m core.ucretsiz_yayin ig-kaydet <profil> # BIR KEZ: Meta panelinden alinan anahtari gizli yapistir
  python -m core.ucretsiz_yayin ig-yenile          # dosyadaki IG anahtarlarini 7 gunde bir yeniler
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime, timedelta

from . import ANAHTAR_ENV, PLATFORMLAR, ortak, profiller, secili_mi

DEPO = os.environ.get("GITHUB_REPOSITORY", "Wolkchen00/youtube-automation")


def _kontrol(ag: bool) -> int:
    print(f"anahtar {ANAHTAR_ENV} = {os.getenv(ANAHTAR_ENV, '') or '(bos: hepsi Upload-Post)'}")
    for ad, profil in profiller.profiller().items():
        yollar = ", ".join(f"{p}={'ucretsiz' if secili_mi(ad, p) else 'upload-post'}" for p in PLATFORMLAR)
        print(f"\n[{ad}] kanal={profil['kanal']}  {yollar}")
        try:
            yt, yt_kaynak = profiller.yt_belirtec(profil)
        except ortak.YayinHatasi as hata:
            yt, yt_kaynak = None, f"BOZUK ({hata})"
        ig, ig_kaynak = profiller.ig_belirtec(profil)
        bf, bf_kaynak = profiller.buffer_anahtar(profil)
        print(f"  youtube  : {'VAR' if yt else 'YOK'} , {yt_kaynak}")
        print(f"  instagram: {'VAR' if ig else 'YOK'} , {ig_kaynak}")
        print(f"  tiktok   : buffer kanali {profil.get('buffer_tiktok') or 'TANIMSIZ'}, "
              f"anahtar {'VAR' if bf else 'YOK'} ({bf_kaynak})")
        if not ag:
            continue
        if yt:
            try:
                from . import youtube
                kid, kad = youtube.kanal_dogrula(youtube.Oturum(yt), profil)
                print(f"    youtube kanali dogru: {kad} ({kid})")
            except ortak.YayinHatasi as hata:
                print(f"    youtube: {ortak.maskele(hata)}")
        if ig:
            try:
                from . import instagram
                me = instagram.hesap(ig)
                print(f"    instagram hesabi: @{me.get('username')} ({me.get('account_type')})")
            except ortak.YayinHatasi as hata:
                print(f"    instagram: {ortak.maskele(hata)}")
        if bf and profil.get("buffer_tiktok"):
            try:
                from . import tiktok_buffer as tb
                b = tb.Buffer(bf)
                kanal = tb.kanal_bul(b, tb.organizasyon(b), profil["buffer_tiktok"])
                print(f"    buffer tiktok kanali bagli: {kanal['name']} (kalan istek {b.kalan})")
            except ortak.YayinHatasi as hata:
                print(f"    buffer: {ortak.maskele(hata)}")
    return 0


def _baglan_yt(profil_adi: str, istemci: str) -> int:
    from google_auth_oauthlib.flow import InstalledAppFlow

    from . import youtube

    profil = profiller.profil_bul(profil_adi)
    if profil is None:
        sys.exit(f"profil tanimsiz: {profil_adi}")
    print("Tarayici acilacak. Videonun gidecegi KANALI sec (marka hesabi sorulursa dogru kanali).")
    print("'Google bu uygulamayi dogrulamadi' cikarsa: Gelismis > ... git (guvenli degil) > izin ver.")
    akis = InstalledAppFlow.from_client_secrets_file(istemci, list(youtube.KAPSAM))
    kimlik = akis.run_local_server(port=0, prompt="consent", access_type="offline", open_browser=True)
    belirtec = json.loads(kimlik.to_json())
    try:
        kid, kad = youtube.kanal_dogrula(youtube.Oturum(belirtec), profil)
    except ortak.YayinHatasi as hata:
        print(f"KAYDEDILMEDI: {ortak.maskele(hata)}")
        return 1
    hedef = profiller.yt_belirtec_dosya(profil)
    hedef.parent.mkdir(parents=True, exist_ok=True)
    hedef.write_text(json.dumps(belirtec), encoding="utf-8")
    print(f"tamam: {kad} ({kid}) icin izin secrets_local/{hedef.name} dosyasina yazildi")
    print("GitHub'a tasimak icin (sahibinin onayiyla):")
    print(f"  gh secret set {profiller.yt_belirtec_env(profil)} -R {DEPO} < secrets_local/{hedef.name}")
    return 0


def _durum_dosyasi(profil):
    return profiller.SECRETS_DIR / f"ig_yayin_{profil['kanal']}_durum.json"


def _ig_kaydet(profil_adi: str) -> int:
    from . import instagram

    profil = profiller.profil_bul(profil_adi)
    if profil is None:
        sys.exit(f"profil tanimsiz: {profil_adi}")
    tok = getpass.getpass("Instagram anahtarini yapistir (ekranda gorunmez): ").strip()
    if len(tok) < 50:
        sys.exit("anahtar kisa gorunuyor; tamamini kopyala")
    ortak.gizli_kaydet(tok)
    try:
        me = instagram.hesap(tok)
    except ortak.YayinHatasi as hata:
        sys.exit(f"anahtar calismadi: {ortak.maskele(hata)}")
    beklenen = profil.get("ig_kullanici")
    if beklenen and str(me.get("username", "")).casefold() != str(beklenen).casefold():
        sys.exit(f"YANLIS HESAP: anahtar @{me.get('username')} hesabina ait, @{beklenen} bekleniyor")
    hedef = profiller.ig_belirtec_dosya(profil)
    hedef.parent.mkdir(parents=True, exist_ok=True)
    hedef.write_text(tok, encoding="utf-8")
    _durum_dosyasi(profil).write_text(json.dumps({"yenilendi": datetime.now().isoformat(timespec="seconds")}),
                                      encoding="utf-8")
    print(f"tamam: @{me.get('username')} ({me.get('account_type')}) anahtari secrets_local/{hedef.name}")
    print(f"GitHub'a tasimak icin: gh secret set {profiller.ig_belirtec_env(profil)} -R {DEPO} "
          f"< secrets_local/{hedef.name}")
    return 0


def _ig_yenile() -> int:
    from . import instagram

    for ad, profil in profiller.profiller().items():
        dosya = profiller.ig_belirtec_dosya(profil)
        if not dosya.is_file():
            continue
        durum_yolu = _durum_dosyasi(profil)
        durum = json.loads(durum_yolu.read_text(encoding="utf-8")) if durum_yolu.is_file() else {}
        son = durum.get("yenilendi")
        if son and datetime.now() - datetime.fromisoformat(son) < timedelta(days=7):
            print(f"{ad}: yenilemeye gerek yok (son {son})")
            continue
        tok = dosya.read_text(encoding="utf-8").strip()
        ortak.gizli_kaydet(tok)
        try:
            yeni, sure = instagram.anahtar_yenile(tok)
        except ortak.YayinHatasi as hata:
            print(f"{ad}: yenilenemedi: {ortak.maskele(hata)}")
            continue
        dosya.write_text(yeni, encoding="utf-8")
        durum_yolu.write_text(json.dumps({"yenilendi": datetime.now().isoformat(timespec="seconds"),
                                          "gecerlilik_gun": round(sure / 86400)}), encoding="utf-8")
        print(f"{ad}: yenilendi ({round(sure / 86400)} gun). GitHub kopyasi icin: gh secret set "
              f"{profiller.ig_belirtec_env(profil)} -R {DEPO} < secrets_local/{dosya.name}")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="python -m core.ucretsiz_yayin")
    alt = p.add_subparsers(dest="komut", required=True)
    k = alt.add_parser("kontrol")
    k.add_argument("--ag", action="store_true", help="salt okuma API sorgulari da yap")
    b = alt.add_parser("baglan-yt")
    b.add_argument("profil")
    b.add_argument("--istemci", required=True, help="Google OAuth istemci dosyasi (Masaustu uygulamasi)")
    i = alt.add_parser("ig-kaydet")
    i.add_argument("profil")
    alt.add_parser("ig-yenile")
    a = p.parse_args(argv)
    if a.komut == "kontrol":
        return _kontrol(a.ag)
    if a.komut == "baglan-yt":
        return _baglan_yt(a.profil, a.istemci)
    if a.komut == "ig-kaydet":
        return _ig_kaydet(a.profil)
    return _ig_yenile()


if __name__ == "__main__":
    raise SystemExit(main())

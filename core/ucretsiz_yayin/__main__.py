"""Ucretsiz yayin yolunun elle araclari. Hicbiri gonderi ACMAZ; anahtar degeri YAZDIRMAZ.

  python -m core.ucretsiz_yayin kontrol            # anahtar acik mi, izinler var mi (ag yok)
  python -m core.ucretsiz_yayin kontrol --ag       # + salt okuma: YT kanali, IG hesabi, Buffer kanallari
  python -m core.ucretsiz_yayin baglan-yt <profil> --istemci <client_secret.json>
        # BIR KEZ: tarayicida YouTube izni (dogru kanali sec). Belirtec secrets_local/'a yazilir.
  python -m core.ucretsiz_yayin ig-kaydet <profil> # BIR KEZ: Meta panelinden alinan anahtari gizli yapistir
  python -m core.ucretsiz_yayin ig-yenile [--github] # dosyadaki IG anahtarlarini 7 gunde bir yeniler
        # --github: yenilenen anahtari GitHub secret'ina da yazar (gh secret set, deger stdin'den)

Faz 2 (yazan komutlar; hepsinin --kuru secenegi var):
  python -m core.ucretsiz_yayin yayinla --profil P --platform youtube,instagram,tiktok --video V ...
        # baska depolar icin tek kapi (yayinla_komutu.py); ileri saatli IG ve YT ilk yorumu kuyruga
  python -m core.ucretsiz_yayin bekci [--github] [--kuru]   # yerel bekcinin bir turu (bekci.py)
  python -m core.ucretsiz_yayin kuyruk [liste|yeniden ID|iptal ID]
  python -m core.ucretsiz_yayin oto-mesaj [liste|ekle ...|sil ID|kos [--kuru]]
  python -m core.ucretsiz_yayin olcum --profil P [--youtube ID] [--instagram ID] [--tiktok ID]  # salt okuma
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from datetime import datetime

from . import ANAHTAR_ENV, PLATFORMLAR, ortak, profiller, secili_mi

DEPO = os.environ.get("GITHUB_REPOSITORY", "Wolkchen00/youtube-automation")


def _kontrol(ag: bool) -> int:
    from . import bekci

    yuklenen = bekci.anahtarlari_yukle()  # yerelde Buffer anahtarlari master.env'den (deger yazilmaz)
    print(f"anahtar {ANAHTAR_ENV} = {os.getenv(ANAHTAR_ENV, '') or '(bos: hepsi Upload-Post)'}")
    if yuklenen:
        print(f"master.env'den yuklenen: {', '.join(yuklenen)}")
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
    from . import anahtar_yenile
    return anahtar_yenile.durum_dosyasi(profil)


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


def _ig_yenile(github: bool = False) -> int:
    from . import anahtar_yenile

    sonuclar = anahtar_yenile.ig_yenile(github=github)
    return 1 if any("yenilenemedi" in s or "YAZILAMADI" in s for s in sonuclar.values()) else 0


def _kuyruk(a) -> int:
    from . import bekci, kuyruk

    if a.islem == "liste":
        print(bekci.durum_metni())
        return 0
    if not a.id:
        sys.exit("is kimligi gerekli (kuyruk liste ciktisindaki id)")
    kayit = kuyruk.yeniden(a.id) if a.islem == "yeniden" else kuyruk.iptal(a.id)
    print(f"{kayit['id']}: {kayit['durum']}")
    return 0


def _oto_mesaj(a) -> int:
    from . import oto_mesaj

    if a.islem == "liste":
        for t in oto_mesaj.liste():
            cevap = t.get("cevaplanan") or {}
            belirsiz = sum(1 for c in cevap.values() if c.get("durum") != "gonderildi")
            print(f"{t['id']}  bitis {t.get('bitis')}  anahtar {','.join(t.get('anahtarlar') or [])}  "
                  f"cevaplanan {len(cevap)} (dogrulanmamis {belirsiz})  atlanan {len(t.get('atlanan') or {})}")
        return 0
    if a.islem == "sil":
        print("silindi" if oto_mesaj.sil(a.id or "") else "bulunamadi")
        return 0
    if a.islem == "kos":
        from . import bekci
        bekci.anahtarlari_yukle()
        print(json.dumps(oto_mesaj.tur(kuru=a.kuru), ensure_ascii=False))
        return 0
    dugmeler = []
    for d in a.dugme or []:
        baslik, _, url = d.partition("=")
        dugmeler.append({"title": baslik.strip(), "url": url.strip()})
    try:
        t = oto_mesaj.ekle(a.profil, a.medya, [x for x in (a.anahtar or "").split(",")], a.mesaj,
                           dugmeler=dugmeler, gun=a.gun, sablon=a.sablon)
    except ortak.YayinHatasi as hata:
        sys.exit(f"kurulamadi: {ortak.maskele(hata)}")
    print(f"takipci kuruldu: {t['id']} (bitis {t['bitis']})")
    return 0


def _olcum(a) -> int:
    from . import bekci, olcum

    bekci.anahtarlari_yukle()
    profil = profiller.profil_bul(a.profil)
    if profil is None:
        sys.exit(f"profil tanimsiz: {a.profil}")
    kimlikler = {p: list(getattr(a, p) or []) for p in PLATFORMLAR if getattr(a, p)}
    print(json.dumps(olcum.topla(profil, kimlikler), ensure_ascii=False, indent=2))
    return 0


def main(argv=None) -> int:
    from . import yayinla_komutu

    p = argparse.ArgumentParser(prog="python -m core.ucretsiz_yayin")
    alt = p.add_subparsers(dest="komut", required=True)
    k = alt.add_parser("kontrol")
    k.add_argument("--ag", action="store_true", help="salt okuma API sorgulari da yap")
    b = alt.add_parser("baglan-yt")
    b.add_argument("profil")
    b.add_argument("--istemci", required=True, help="Google OAuth istemci dosyasi (Masaustu uygulamasi)")
    i = alt.add_parser("ig-kaydet")
    i.add_argument("profil")
    y = alt.add_parser("ig-yenile")
    y.add_argument("--github", action="store_true", help="yenilenen anahtari GitHub secret'ina da yaz")
    yayinla_komutu.parser_ekle(alt)
    bk = alt.add_parser("bekci", help="yerel bekcinin bir turu (zamanlanmis gorev bunu kosar)")
    bk.add_argument("--github", action="store_true", help="yenilenen IG anahtarini GitHub'a yaz")
    bk.add_argument("--kuru", action="store_true")
    bk.add_argument("--beklemeden", action="store_true", help="10 dk icindeki isi bekleme")
    ku = alt.add_parser("kuyruk")
    ku.add_argument("islem", nargs="?", default="liste", choices=("liste", "yeniden", "iptal"))
    ku.add_argument("id", nargs="?")
    om = alt.add_parser("oto-mesaj")
    om.add_argument("islem", nargs="?", default="liste", choices=("liste", "ekle", "sil", "kos"))
    om.add_argument("id", nargs="?")
    om.add_argument("--profil", default="sentinalihsandaily")
    om.add_argument("--medya", help="Instagram medya kimligi ya da gonderi linki")
    om.add_argument("--anahtar", help="virgulle anahtar kelimeler")
    om.add_argument("--mesaj")
    om.add_argument("--dugme", action="append", help="'Baslik=https://...' (tekrarlanabilir)")
    om.add_argument("--gun", type=int, default=15)
    om.add_argument("--sablon", action="store_true", help="dugmeleri Instagram dugme sablonuyla dene")
    om.add_argument("--kuru", action="store_true")
    ol = alt.add_parser("olcum", help="salt okuma: yeni yolun olcumleri")
    ol.add_argument("--profil", required=True)
    for plat in PLATFORMLAR:
        ol.add_argument(f"--{plat}", action="append")
    a = p.parse_args(argv)
    if a.komut == "kontrol":
        return _kontrol(a.ag)
    if a.komut == "baglan-yt":
        return _baglan_yt(a.profil, a.istemci)
    if a.komut == "ig-kaydet":
        return _ig_kaydet(a.profil)
    if a.komut == "ig-yenile":
        return _ig_yenile(a.github)
    if a.komut == "yayinla":
        return yayinla_komutu.main(a)
    if a.komut == "bekci":
        from . import bekci
        ozet = bekci.tur(github=a.github, kuru=a.kuru, bekle=not a.beklemeden)
        print(json.dumps(ozet, ensure_ascii=False))
        return 0
    if a.komut == "kuyruk":
        return _kuyruk(a)
    if a.komut == "oto-mesaj":
        if a.islem == "ekle" and not (a.medya and a.anahtar and a.mesaj):
            sys.exit("oto-mesaj ekle: --medya, --anahtar ve --mesaj gerekli")
        return _oto_mesaj(a)
    return _olcum(a)


if __name__ == "__main__":
    raise SystemExit(main())

"""Yerel bekci: bu PC'de ~10 dakikada bir kosan tek tur (Windows zamanlanmis gorevi).

  python -m core.ucretsiz_yayin bekci [--github] [--kuru]

Her tur:
1. Kuyruk (kuyruk.py): saati gelen Instagram paylasimlari ve herkese acilan zamanli
   YouTube videolarinin ilk yorumlari. Saati 10 dakika icinde gelecek is icin tur o ana
   kadar bekler (zamanlanmis gorev 10 dakikada bir kostugu icin paylasim dakikasinda olur).
2. Instagram anahtarlari: son yenilemeden 7 gun gectiyse yenile; `--github` ile yenilenen
   anahtari GitHub secret'ina da yaz (anahtar_yenile.py).
3. Oto mesaj (oto_mesaj.py): kayitli gonderilerde anahtar kelimeli yorumlara ozel cevap.
4. Buffer takibi (buffer_takip.py, faz 3): Buffer'a ileri saatli kurulan TikTok/IG gonderilerinin
   video adresi sagligi (olurse yeniden barindir + editPost) ve Buffer'in gonderdigi IG Reels'e
   ilk yorum.
5. YouTube oto cevap (yt_oto_cevap.py, faz 3): anahtar kelimeli yoruma acik cevap.
6. Bitmis eski isleri temizle; `yerel_kuyruk/bekci_durum.json`'a tur ozeti yaz.

Ayni anda tek bekci kosar (bekci.lock). Anahtarlar master.env'den YALNIZ izinli adlarla
okunur, degerleri hicbir yere yazilmaz.
"""
from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from ..env import logger
from . import kuyruk, ortak, profiller

ANAHTAR_DOSYASI_ENV = "UCRETSIZ_YAYIN_ANAHTAR_DOSYASI"
VARSAYILAN_ANAHTAR_DOSYASI = Path.home() / "Desktop" / "Antigravity" / "_knowledge" / "credentials" / "master.env"
IZINLI_ANAHTARLAR = ("BUFFER_API_KEY", "BUFFER_API_KEY_2", "KIE_AI_API_KEY", "YOUTUBE_API_KEY",
                     "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
ON_PENCERE = timedelta(minutes=9)
SUREC_KILIDI_ESKIME_SN = 3600
IG_TOLERANS = timedelta(minutes=2)


# --------------------------------------------------------------------------- ortam

def anahtarlari_yukle(yol: Path | None = None) -> list[str]:
    """master.env'den izinli anahtarlari ortama al (zaten tanimli olani ezmeden). Yuklenen adlar."""
    yol = Path(os.getenv(ANAHTAR_DOSYASI_ENV, "") or yol or VARSAYILAN_ANAHTAR_DOSYASI)
    if not yol.is_file():
        return []
    yuklenen = []
    for satir in yol.read_text(encoding="utf-8").splitlines():
        ad, ayrac, deger = satir.strip().partition("=")
        ad = ad.strip()
        if not ayrac or ad not in IZINLI_ANAHTARLAR or os.getenv(ad, "").strip():
            continue
        deger = deger.strip().strip('"').strip("'")
        if deger:
            os.environ[ad] = deger
            ortak.gizli_kaydet(deger)
            yuklenen.append(ad)
    if "KIE_AI_API_KEY" in yuklenen:
        # core.env/kie_api anahtari import aninda okur; sonradan gelen degeri onlara da ver.
        from .. import env, kie_api
        env.KIE_AI_API_KEY = kie_api.KIE_AI_API_KEY = os.environ["KIE_AI_API_KEY"]
    return yuklenen


def _alarm(metin: str) -> None:
    logger.error(f"🚨 bekci: {metin}")
    if not (os.getenv("TELEGRAM_BOT_TOKEN") and os.getenv("TELEGRAM_CHAT_ID")):
        return
    try:
        from series import notifier
        notifier.send_plain_message(f"🚨 Ucretsiz yayin bekcisi: {metin}")
    except Exception as hata:  # noqa: BLE001 , alarm teslim edilemese de tur surer
        logger.warning(f"bekci alarmi gonderilemedi: {type(hata).__name__}")


# --------------------------------------------------------------------------- is yurutuculeri

def _sonraki(an=None, gecikme: timedelta = kuyruk.TEKRAR_ARALIGI) -> str:
    return kuyruk._iso((an or ortak.simdi()) + gecikme)


def _tekrar_ya_da_hata(kayit: dict, neden: str) -> dict:
    deneme = int(kayit.get("deneme") or 0) + 1
    if deneme >= kuyruk.AZAMI_DENEME:
        return kuyruk.guncelle(kayit["id"], durum="hata", deneme=deneme, son_hata=neden)
    return kuyruk.guncelle(kayit["id"], durum="bekliyor", deneme=deneme, son_hata=neden,
                           sonraki=_sonraki(gecikme=kuyruk.TEKRAR_ARALIGI * deneme))


def _ig_caption(veri: dict) -> str:
    from . import instagram
    return instagram.caption_kur(veri.get("baslik") or "", veri.get("caption") or "")


def _ig_mutabakat(kayit: dict) -> dict | None:
    """Yarida kalan / belirsiz IG isi platformda olusmus mu? Karar verdiyse guncel kayit, yoksa None."""
    from . import instagram
    from . import reconcile_async_upload

    veri = kayit.get("veri") or {}
    sonuc = kayit.get("sonuc") or {}
    if sonuc.get("request_id"):
        durum, detay, govde = reconcile_async_upload("instagram", request_id=sonuc["request_id"])
        if durum == "success":
            return kuyruk.guncelle(kayit["id"], durum="tamam", son_hata=None,
                                   sonuc={**sonuc, "mutabakat": detay, "cevap": govde})
        if durum == "failure":
            return kuyruk.guncelle(kayit["id"], durum="bekliyor", son_hata=f"mutabakat: {detay}",
                                   sonraki=_sonraki(gecikme=timedelta(0)))
    profil = profiller.profil_bul(kayit["profil"])
    tok, _ = profiller.ig_belirtec(profil) if profil else (None, "")
    if not tok:
        return None
    bas = kuyruk._zaman(kayit.get("isleniyor_bas")) or kuyruk._zaman(kayit.get("zaman"))
    try:
        medya = instagram.caption_ile_bul(tok, _ig_caption(veri), (bas - timedelta(minutes=5)) if bas else None)
    except ortak.YayinHatasi as hata:
        logger.warning(f"IG mutabakati okunamadi ({ortak.maskele(hata)})")
        return None
    if medya:
        return kuyruk.guncelle(kayit["id"], durum="tamam", son_hata=None, sonuc={
            **sonuc, "post_id": medya.get("id"), "url": medya.get("permalink"), "mutabakat": "caption eslesti"})
    if kayit.get("durum") == "isleniyor" and not sonuc.get("request_id"):
        # Kap/yayin hic olusmadi: guvenle tekrar denenir (deneme sayaci artar).
        return _tekrar_ya_da_hata(kayit, "onceki tur yarida kaldi, gonderi bulunamadi; tekrar")
    return None


def _ig_yayin(kayit: dict, kuru: bool) -> dict:
    from .. import uploader
    from . import upload_to_platform

    veri = kayit.get("veri") or {}
    an = ortak.simdi()
    en_gec = kuyruk._zaman(kayit.get("en_gec"))
    if en_gec is not None and an > en_gec:
        kuyruk.video_sil(kayit)
        return kuyruk.guncelle(kayit["id"], durum="kacti",
                               son_hata=f"saati gecti (en gec {kayit.get('en_gec')}); PAYLASILMADI")
    video = Path(veri.get("video") or "")
    if not video.is_file():
        return kuyruk.guncelle(kayit["id"], durum="hata", son_hata=f"kuyruk videosu yok: {video.name}")
    if veri.get("sha256") and kuyruk.sha256(video) != veri["sha256"]:
        return kuyruk.guncelle(kayit["id"], durum="hata", son_hata="kuyruk videosu degismis (sha256)")
    if kuru:
        logger.info(f"KURU: {kayit['id']} paylasilacakti ({kayit['profil']}, {video.name})")
        return kayit
    kuyruk.guncelle(kayit["id"], durum="isleniyor", isleniyor_bas=kuyruk._iso(an))
    secenekler = dict(veri.get("secenekler") or {})
    secenekler["zaman"] = None
    uploader._LAST_UPLOAD_FAILURES.pop("instagram", None)
    sonuc = upload_to_platform(video, veri.get("baslik") or "", "", kayit["profil"], "instagram",
                               social_caption=veri.get("caption") or "",
                               first_comment=veri.get("ilk_yorum") or "", yayin_secenekleri=secenekler)
    if sonuc:
        giris = (sonuc.get("results") or {}).get("instagram") or {}
        kuyruk.video_sil(kayit)
        bitti = kuyruk.guncelle(kayit["id"], durum="tamam", son_hata=None, sonuc={
            "post_id": giris.get("post_id"), "url": giris.get("url"),
            "first_comment": giris.get("first_comment"), "first_comment_id": giris.get("first_comment_id"),
            "uyarilar": sonuc.get("warnings") or []})
        dm = veri.get("oto_mesaj")
        if dm and giris.get("post_id"):
            try:
                from . import oto_mesaj
                oto_mesaj.ekle(kayit["profil"], giris["post_id"], dm.get("anahtar"), dm.get("mesaj"),
                               dugmeler=dm.get("dugmeler"), gun=int(dm.get("gun") or oto_mesaj.VARSAYILAN_GUN),
                               sablon=bool(dm.get("sablon")))
            except Exception as hata:  # noqa: BLE001 , gonderi yayinda; takipci kurulamadi uyarisi
                _alarm(f"{kayit['id']} paylasildi ama oto mesaj kurulamadi: {ortak.maskele(hata)}")
        return bitti
    tani = uploader.pop_upload_failure("instagram") or {}
    if tani.get("async"):
        return kuyruk.guncelle(kayit["id"], durum="belirsiz", son_hata=tani.get("reason"),
                               sonuc={"request_id": tani.get("request_id")}, sonraki=_sonraki())
    return _tekrar_ya_da_hata(kayit, "Instagram paylasimi olmadi (ayrinti bekci logunda)")


def _yt_ilk_yorum(kayit: dict, kuru: bool) -> dict:
    from . import youtube

    veri = kayit.get("veri") or {}
    profil = profiller.profil_bul(kayit["profil"])
    if profil is None:
        return kuyruk.guncelle(kayit["id"], durum="hata", son_hata=f"profil tanimsiz: {kayit['profil']}")
    belirtec, kaynak = profiller.yt_belirtec(profil)
    if belirtec is None:
        return kuyruk.guncelle(kayit["id"], durum="bekliyor", son_hata=f"YouTube izni yok ({kaynak})",
                               sonraki=_sonraki())
    oturum = youtube.Oturum(belirtec)
    video_id = str(veri.get("video_id") or "")
    durum = youtube.video_durumu(oturum, video_id)
    if durum is None:
        return kuyruk.guncelle(kayit["id"], durum="hata", son_hata=f"video yok ya da silinmis: {video_id}")
    if durum.get("privacyStatus") != "public":
        en_gec = kuyruk._zaman(kayit.get("en_gec"))
        if en_gec is not None and ortak.simdi() > en_gec:
            return kuyruk.guncelle(kayit["id"], durum="hata",
                                   son_hata=f"video hala {durum.get('privacyStatus')}; ilk yorum yazilmadi")
        return kuyruk.guncelle(kayit["id"], durum="bekliyor", sonraki=_sonraki(),
                               son_hata=f"video henuz {durum.get('privacyStatus')}")
    kanal_id = veri.get("kanal_id") or youtube.kanal_dogrula(oturum, profil)[0]
    metin = str(veri.get("metin") or "")
    mevcut = youtube.kendi_yorumu(oturum, video_id, kanal_id, metin)
    if mevcut:
        return kuyruk.guncelle(kayit["id"], durum="tamam", son_hata=None,
                               sonuc={"yorum_id": mevcut, "not": "yorum zaten vardi"})
    if kuru:
        logger.info(f"KURU: {kayit['id']} ilk yorumu yazilacakti ({video_id})")
        return kayit
    kuyruk.guncelle(kayit["id"], durum="isleniyor", isleniyor_bas=kuyruk._iso(ortak.simdi()))
    sonuc, yorum_id = youtube.ilk_yorum_yaz(oturum, video_id, kanal_id, metin)
    if yorum_id:
        return kuyruk.guncelle(kayit["id"], durum="tamam", son_hata=None, sonuc={"yorum_id": yorum_id})
    return _tekrar_ya_da_hata(kayit, sonuc)


def is_isle(kayit: dict, *, kuru: bool = False) -> dict:
    """Tek isi isle; her istisna kayda yazilir, tur durmaz."""
    try:
        if kayit.get("durum") in ("isleniyor", "belirsiz"):
            if kayit.get("tur") == "ig_yayin":
                karar = _ig_mutabakat(kayit)
                if karar is not None:
                    return karar
                if kayit.get("durum") == "isleniyor":
                    return kuyruk.guncelle(kayit["id"], durum="belirsiz", sonraki=_sonraki(),
                                           son_hata="yarida kalan paylasim dogrulanamadi; elle bak")
                return kuyruk.guncelle(kayit["id"], sonraki=_sonraki())
            # yt_ilk_yorum yazmadan once her seferinde mevcut yorumu kontrol eder: tekrar guvenli.
            kayit = kuyruk.guncelle(kayit["id"], durum="bekliyor")
        if kayit.get("tur") == "ig_yayin":
            return _ig_yayin(kayit, kuru)
        if kayit.get("tur") == "yt_ilk_yorum":
            return _yt_ilk_yorum(kayit, kuru)
        return kuyruk.guncelle(kayit["id"], durum="hata", son_hata=f"bilinmeyen tur {kayit.get('tur')}")
    except ortak.KotaHatasi as hata:
        return kuyruk.guncelle(kayit["id"], son_hata=ortak.maskele(hata), sonraki=_sonraki(gecikme=timedelta(hours=1)))
    except Exception as hata:  # noqa: BLE001 , tek is turu dusurmez
        metin = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
        logger.error(f"❌ bekci isi {kayit.get('id')}: {metin}")
        guncel = kuyruk.bul(kayit["id"]) or kayit
        if guncel.get("durum") == "isleniyor" and guncel.get("tur") == "ig_yayin":
            return kuyruk.guncelle(kayit["id"], durum="belirsiz", son_hata=metin, sonraki=_sonraki())
        return _tekrar_ya_da_hata(guncel, metin)


def _kilidi_tazele() -> None:
    """Uzun turda surec kilidi eskimis sayilmasin (baska bekci devralmasin)."""
    try:
        os.utime(kuyruk.klasor() / "bekci.lock")
    except OSError:
        pass


def kuyrugu_isle(*, kuru: bool = False, bekle: bool = True, _uyu=None) -> list[dict]:
    """Saati gelen isleri isle; ON_PENCERE icinde saati gelecek is icin o ana kadar bekle."""
    uyu = _uyu or kuyruk._UYU
    islenen: list[dict] = []
    gorulen: set[str] = set()
    while True:
        an = ortak.simdi()
        gelen = [k for k in kuyruk.zamani_gelenler(an, on_pencere=ON_PENCERE if bekle else timedelta(0))
                 if k["id"] not in gorulen]
        if not gelen:
            return islenen
        kayit = gelen[0]
        gorulen.add(kayit["id"])
        _kilidi_tazele()
        hedef = kuyruk._zaman(kayit.get("sonraki")) or an
        if kayit.get("durum") == "bekliyor" and hedef > an:
            bekleme = (hedef - an).total_seconds()
            logger.info(f"bekci: {kayit['id']} icin {int(bekleme)} sn bekleniyor")
            uyu(bekleme)
        once = kayit.get("durum")
        sonuc = is_isle(kayit, kuru=kuru)
        islenen.append(sonuc)
        if sonuc.get("durum") in ("hata", "kacti", "belirsiz") and sonuc.get("durum") != once:
            _alarm(f"{sonuc['id']} -> {sonuc['durum']}: {sonuc.get('son_hata')}")


def tur(*, github: bool = False, kuru: bool = False, bekle: bool = True, oto_mesaj: bool = True) -> dict:
    """Bekcinin bir turu. Baska bekci kosuyorsa hicbir sey yapmadan doner."""
    anahtarlari_yukle()
    ozet: dict = {"baslangic": kuyruk._iso(ortak.simdi()), "kuru": kuru}
    try:
        kilit = kuyruk.dosya_kilidi(kuyruk.klasor() / "bekci.lock", bekle_sn=0,
                                    eskime_sn=SUREC_KILIDI_ESKIME_SN)
        kilit.__enter__()
    except TimeoutError:
        logger.info("bekci: baska bir tur kosuyor, bu tur atlandi")
        return {"atlandi": "baska bekci kosuyor"}
    try:
        try:
            islenen = kuyrugu_isle(kuru=kuru, bekle=bekle and not kuru)
            ozet["kuyruk"] = {k["id"]: k.get("durum") for k in islenen}
        except Exception as hata:  # noqa: BLE001
            ozet["kuyruk_hatasi"] = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
            _alarm(f"kuyruk islenemedi: {ozet['kuyruk_hatasi']}")
        if not kuru:
            try:
                from . import anahtar_yenile
                ozet["ig_anahtar"] = anahtar_yenile.ig_yenile(github=github, yazdir=logger.info)
                for ad, metin in ozet["ig_anahtar"].items():
                    if "yenilenemedi" in metin or "YAZILAMADI" in metin:
                        _alarm(f"Instagram anahtari {ad}: {metin}")
            except Exception as hata:  # noqa: BLE001
                ozet["ig_anahtar_hatasi"] = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
        if oto_mesaj:
            try:
                from . import oto_mesaj as om
                ozet["oto_mesaj"] = om.tur(kuru=kuru)
            except Exception as hata:  # noqa: BLE001
                ozet["oto_mesaj_hatasi"] = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
        _kilidi_tazele()
        try:
            from . import buffer_takip
            ozet["buffer_takip"] = buffer_takip.tur(kuru=kuru, alarm=_alarm)
        except Exception as hata:  # noqa: BLE001
            ozet["buffer_takip_hatasi"] = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
            _alarm(f"Buffer takibi kosamadi: {ozet['buffer_takip_hatasi']}")
        if oto_mesaj:
            _kilidi_tazele()
            try:
                from . import yt_oto_cevap
                ozet["yt_oto_cevap"] = yt_oto_cevap.tur(kuru=kuru)
            except Exception as hata:  # noqa: BLE001
                ozet["yt_oto_cevap_hatasi"] = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
        if not kuru:
            try:
                from . import buffer_takip
                ozet["temizlenen"] = kuyruk.temizle() + buffer_takip.temizle()
            except Exception as hata:  # noqa: BLE001
                ozet["temizlik_hatasi"] = ortak.maskele(f"{type(hata).__name__}")
    finally:
        ozet["bitis"] = kuyruk._iso(ortak.simdi())
        try:
            kuyruk.json_yaz(kuyruk.klasor() / "bekci_durum.json", ozet)
        except OSError:
            pass
        kilit.__exit__(None, None, None)
    return ozet


def durum_metni() -> str:
    """Insan okur ozet: bekleyen isler ve son tur."""
    satirlar = []
    son = kuyruk.json_oku(kuyruk.klasor() / "bekci_durum.json", {})
    satirlar.append(f"son tur: {son.get('bitis') or 'hic kosmadi'}")
    for kayit in kuyruk.isler():
        if kayit.get("durum") in kuyruk.BITMIS and kayit.get("durum") != "hata":
            continue
        satirlar.append(f"{kayit.get('durum'):10} {kayit.get('zaman')}  {kayit.get('id')}  "
                        f"{(kayit.get('son_hata') or '')[:80]}")
    return "\n".join(satirlar)

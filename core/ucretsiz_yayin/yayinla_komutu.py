"""`python -m core.ucretsiz_yayin yayinla ...`: baska depolarin (Aksam Dizisi araci) yayin kapisi.

Baska depo bu paketi IMPORT ETMEZ; bu komutu alt surec olarak calistirir ve sonucu
`--json-cikti` dosyasindan (ya da stdout'taki son `SONUC_JSON ` satirindan) okur.

Platform davranisi (`--zaman` ileri bir an ise):
- youtube : hemen yuklenir, private + publishAt (YouTube saatinde acar). Ilk yorum zamanli
            videoya yazilamaz: yerel kuyruga girer, bekci video herkese acilinca yazar.
- tiktok  : Buffer'a customScheduled (Buffer saatinde paylasir; video adresi o ana kadar yasar).
- instagram: sunucu zamanlamasi YOK. Video kuyruk klasorune kopyalanir, bekci saatinde paylasir.
             Bu PC o saatte acik olmali (gec kalirsa `--ig-gecikme-saat` sonra paylasmaz).

Idempotens (`--kimlik`, yoksa profil + video ozeti + zaman): her platformun sonucu
`yayin_defteri.json`'a yazilir. Ayni kimlikle tekrar calistirmak biten platformu ATLAR.
Yarida kalan (`isleniyor`) ya da sonucu bilinmeyen (`belirsiz`) platform kendiliginden
tekrar GONDERILMEZ; platformda kontrol edip `--yarim-kalani-yeniden-dene` verilir.

Cikis kodu: istenen her platform tamam/zamanlandi/kuyrukta/zaten ise 0, degilse 1; arguman
hatasi 2.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import timedelta
from pathlib import Path

from ..env import logger
from . import PLATFORMLAR, YayinSecenekleri, kuyruk, ortak, profiller

SIRA = ("youtube", "tiktok", "instagram")
TAMAM_DURUMLARI = {"completed", "scheduled", "kuyrukta", "zaten"}
IG_ZAMAN_TOLERANSI = timedelta(minutes=2)


def _defter_yolu() -> Path:
    return kuyruk.klasor() / "yayin_defteri.json"


def _defter_isaretle(kimlik: str, platform: str, kayit: dict | None) -> None:
    with kuyruk.dosya_kilidi(kuyruk.klasor() / "yayin_defteri.lock"):
        defter = kuyruk.json_oku(_defter_yolu(), {})
        giris = defter.setdefault(kimlik, {})
        if kayit is None:
            giris.pop(platform, None)
        else:
            giris[platform] = {**kayit, "ts": kuyruk._iso(ortak.simdi())}
        kuyruk.json_yaz(_defter_yolu(), defter)


def _defter_oku(kimlik: str) -> dict:
    return dict(kuyruk.json_oku(_defter_yolu(), {}).get(kimlik) or {})


def _metin(deger: str | None, dosya: str | None) -> str:
    if dosya:
        return Path(dosya).read_text(encoding="utf-8").strip()
    return str(deger or "")


def _json_arg(deger: str | None) -> dict:
    if not deger:
        return {}
    metin = Path(deger).read_text(encoding="utf-8") if not deger.lstrip().startswith("{") else deger
    veri = json.loads(metin)
    if not isinstance(veri, dict):
        raise ValueError("JSON sozluk olmali")
    return veri


def _oto_mesaj_ayari(veri: dict) -> dict:
    """Kisisel_Instagram yayin.json `dm` bolumu ({anahtar, instagram: {mesaj, dugmeler}}) ya da duz
    {anahtar, mesaj, dugmeler, gun} kabul edilir."""
    if not veri:
        return {}
    ig = veri.get("instagram") if isinstance(veri.get("instagram"), dict) else {}
    sonuc = {"anahtar": list(veri.get("anahtar") or []), "mesaj": ig.get("mesaj") or veri.get("mesaj"),
             "dugmeler": ig.get("dugmeler") or veri.get("dugmeler") or [], "gun": veri.get("gun"),
             "sablon": bool(veri.get("sablon"))}
    if not sonuc["anahtar"] or not sonuc["mesaj"]:
        raise ValueError("oto mesaj ayarinda anahtar ve mesaj gerekli")
    return sonuc


def _secenekler(a) -> dict:
    sec = _json_arg(a.secenekler_json)
    if a.zaman:
        sec["zaman"] = a.zaman
    for alan, deger in (("kapak", a.kapak), ("oynatma_listesi", a.oynatma_listesi),
                        ("kategori", a.kategori), ("dil", a.dil), ("ig_deneme", a.ig_deneme),
                        ("ig_kapak_ms", a.ig_kapak_ms), ("tiktok_kapak_ms", a.tiktok_kapak_ms),
                        ("ig_kapak_dosya", a.ig_kapak_dosya)):
        if deger not in (None, ""):
            sec[alan] = deger
    if a.yapay_zeka is not None:
        sec["yapay_zeka"] = a.yapay_zeka == "evet"
    if a.cocuklara_yonelik:
        sec["cocuklara_yonelik"] = True
    if a.bildirim_yok:
        sec["bildirim"] = False
    if a.ig_etiket:
        sec["ig_kullanici_etiketleri"] = list(a.ig_etiket)
    if a.ig_ortak:
        sec["ig_ortak_hesaplar"] = list(a.ig_ortak)
    YayinSecenekleri.coz(sec)  # bilinmeyen alan / bozuk deger hicbir istekten ONCE reddedilir
    return sec


def _ozet(sonuc: dict | None, platform: str) -> dict:
    giris = ((sonuc or {}).get("results") or {}).get(platform) or {}
    return {k: giris.get(k) for k in ("post_id", "url", "publish_at", "due_at", "first_comment",
                                      "first_comment_id", "media_id", "buffer_post_id") if giris.get(k)}


def _platform_yayinla(a, platform: str, profil: dict, video: Path, sec: dict, metinler: dict,
                      kimlik: str) -> dict:
    from .. import uploader
    from . import upload_to_platform

    zaman = ortak.zaman_coz(sec.get("zaman"))
    simdi = ortak.simdi()
    if platform == "instagram" and zaman is not None and zaman - simdi > IG_ZAMAN_TOLERANSI:
        ig_sec = {k: v for k, v in sec.items() if k not in ("zaman",)}
        if ig_sec.get("ig_kapak_dosya"):
            ig_sec["ig_kapak_dosya"] = str(Path(ig_sec["ig_kapak_dosya"]).resolve())
        kayit, yeni = kuyruk.ig_ekle(
            f"{kimlik}:instagram", profil["profil"], video, metinler["baslik"], metinler["ig_caption"], zaman,
            ilk_yorum=metinler["ilk_yorum"], secenekler=ig_sec,
            gecikme_tavani=timedelta(hours=a.ig_gecikme_saat))
        if metinler.get("oto_mesaj") and yeni:
            kuyruk.guncelle(kayit["id"], veri={**kayit["veri"], "oto_mesaj": metinler["oto_mesaj"]})
        return {"durum": "kuyrukta", "kuyruk_id": kayit["id"], "zaman": kayit["zaman"],
                "en_gec": kayit.get("en_gec"), "yeni": yeni}

    uploader._LAST_UPLOAD_FAILURES.pop(platform, None)
    caption = metinler["ig_caption"] if platform == "instagram" else metinler["caption"]
    sonuc = upload_to_platform(
        video, metinler["baslik"], metinler["aciklama"], profil["profil"], platform,
        privacy=a.gizlilik, tags=a.etiketler or "", social_caption=caption,
        first_comment=metinler["ilk_yorum"], allow_duplicate_title=a.mukerrer_baslik_izin,
        yayin_secenekleri=sec)
    if not sonuc:
        tani = uploader.pop_upload_failure(platform) or {}
        if tani.get("async"):
            return {"durum": "belirsiz", "request_id": tani.get("request_id"), "neden": tani.get("reason")}
        return {"durum": "hata", "neden": "yayin olmadi (ayrinti logda)"}
    ozet = {"durum": str(sonuc.get("status") or "completed"), **_ozet(sonuc, platform)}
    if sonuc.get("warnings"):
        ozet["uyarilar"] = sonuc["warnings"]
    if platform == "youtube" and metinler["ilk_yorum"] and \
            str(ozet.get("first_comment") or "").startswith("ertelendi"):
        giris = (sonuc.get("results") or {}).get("youtube") or {}
        yayin_ani = ortak.zaman_coz(giris.get("publish_at")) or simdi
        kayit, _ = kuyruk.yt_yorum_ekle(f"{kimlik}:youtube", profil["profil"], str(giris.get("post_id")),
                                        uploader.clean_first_comment(metinler["ilk_yorum"]), yayin_ani,
                                        kanal_id=giris.get("channel_id"))
        ozet["first_comment"] = f"kuyrukta ({kayit['id']})"
    if platform == "instagram" and metinler.get("oto_mesaj") and ozet.get("post_id"):
        from . import oto_mesaj
        dm = metinler["oto_mesaj"]
        try:
            takipci = oto_mesaj.ekle(profil["profil"], ozet["post_id"], dm.get("anahtar"), dm.get("mesaj"),
                                     dugmeler=dm.get("dugmeler"), gun=int(dm.get("gun") or oto_mesaj.VARSAYILAN_GUN),
                                     sablon=bool(dm.get("sablon")))
            ozet["oto_mesaj"] = takipci["id"]
        except (ortak.YayinHatasi, ValueError) as hata:
            ozet["oto_mesaj"] = f"kurulamadi: {ortak.maskele(hata)}"
    return ozet


def _kuru_plan(platform: str, zaman, ilk_yorum: str) -> str:
    ileri = zaman is not None and zaman - ortak.simdi() > IG_ZAMAN_TOLERANSI
    if platform == "youtube":
        if not ileri:
            return "hemen yuklenir" + (", ilk yorum hemen" if ilk_yorum else "")
        return "simdi yuklenir, private + publishAt" + (", ilk yorum kuyruga (video acilinca)" if ilk_yorum else "")
    if platform == "tiktok":
        return "Buffer customScheduled" if ileri else "Buffer hemen"
    return "kuyruga girer, bekci saatinde paylasir (PC acik olmali)" if ileri else "hemen paylasilir"


def calistir(a) -> dict:
    profil = profiller.profil_bul(a.profil)
    if profil is None:
        raise SystemExit(f"profil tanimsiz: {a.profil}")
    video = Path(a.video).resolve()
    if not video.is_file() or video.stat().st_size == 0:
        raise SystemExit(f"video yok ya da bos: {video}")
    platformlar = [p.strip().lower() for p in a.platform.split(",") if p.strip()]
    bilinmeyen = [p for p in platformlar if p not in PLATFORMLAR]
    if not platformlar or bilinmeyen:
        raise SystemExit(f"gecersiz --platform: {bilinmeyen or a.platform}")
    try:
        sec = _secenekler(a)
        zaman = ortak.zaman_coz(sec.get("zaman"))
        oto = _oto_mesaj_ayari(_json_arg(a.oto_mesaj_json))
    except (ortak.YayinHatasi, ValueError, OSError) as hata:
        raise SystemExit(f"ayar hatasi: {hata}") from None
    aciklama = _metin(a.aciklama, a.aciklama_dosya)
    caption = _metin(a.caption, a.caption_dosya) or aciklama
    metinler = {"baslik": a.baslik, "aciklama": aciklama, "caption": caption,
                "ig_caption": _metin(a.ig_caption, a.ig_caption_dosya) or caption,
                "ilk_yorum": a.ilk_yorum or "", "oto_mesaj": oto or None}
    oz = kuyruk.sha256(video)
    kimlik = a.kimlik or f"{profil['profil']}:{oz[:16]}:{ortak.iso_z(zaman) if zaman else 'hemen'}"
    sonuc = {"profil": profil["profil"], "kimlik": kimlik, "video_sha256": oz,
             "zaman": ortak.iso_z(zaman) if zaman else None, "kuru": bool(a.kuru), "platformlar": {}}
    onceki = _defter_oku(kimlik)
    for platform in [p for p in SIRA if p in platformlar]:
        eski = onceki.get(platform) or {}
        if eski.get("durum") in TAMAM_DURUMLARI:
            sonuc["platformlar"][platform] = {**eski, "durum": "zaten", "onceki_durum": eski.get("durum")}
            continue
        if eski.get("durum") in ("isleniyor", "belirsiz") and not a.yarim_kalani_yeniden_dene:
            sonuc["platformlar"][platform] = {
                **eski, "durum": "durduruldu",
                "neden": f"onceki deneme {eski.get('durum')}; platformda kontrol et, sonra "
                         "--yarim-kalani-yeniden-dene"}
            continue
        if a.kuru:
            sonuc["platformlar"][platform] = {"durum": "kuru", "zaman": sonuc["zaman"],
                                              "plan": _kuru_plan(platform, zaman, metinler["ilk_yorum"])}
            continue
        _defter_isaretle(kimlik, platform, {"durum": "isleniyor"})
        try:
            ozet = _platform_yayinla(a, platform, profil, video, sec, metinler, kimlik)
        except Exception as hata:  # noqa: BLE001 , bir platform digerini dusurmesin
            metin = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
            logger.error(f"❌ {platform.upper()} yayinla komutu: {metin}")
            # YouTube yuklemesi bittikten sonra istisna gelmis olabilir: kayit 'isleniyor' KALIR.
            ozet = {"durum": "belirsiz" if platform == "youtube" else "hata", "neden": metin}
        if ozet["durum"] == "hata":
            _defter_isaretle(kimlik, platform, None)  # hic olusmadi: ayni kimlikle tekrar denenebilir
        else:
            _defter_isaretle(kimlik, platform, ozet)
        sonuc["platformlar"][platform] = ozet
    sonuc["basarili"] = all(
        (sonuc["platformlar"].get(p) or {}).get("durum") in TAMAM_DURUMLARI | {"kuru"} for p in platformlar)
    return sonuc


def parser_ekle(alt) -> None:
    y = alt.add_parser("yayinla", help="bir videoyu ucretsiz yoldan yayinla/zamanla (baska depolar icin)")
    y.add_argument("--profil", required=True, help="Upload-Post profil adi ya da kanal anahtari")
    y.add_argument("--platform", required=True, help="virgulle: youtube,instagram,tiktok")
    y.add_argument("--video", required=True)
    y.add_argument("--baslik", required=True, help="YouTube basligi (IG/TikTok'ta caption yoksa o)")
    y.add_argument("--aciklama", default="")
    y.add_argument("--aciklama-dosya")
    y.add_argument("--caption", default="", help="TikTok (ve IG) metni; bos ise aciklama")
    y.add_argument("--caption-dosya")
    y.add_argument("--ig-caption", default="", help="yalniz Instagram metni (ornek kredi satiri)")
    y.add_argument("--ig-caption-dosya")
    y.add_argument("--etiketler", default="", help="YouTube etiketleri, virgulle")
    y.add_argument("--ilk-yorum", default="")
    y.add_argument("--zaman", default="", help="saat dilimli ISO (2026-11-27T16:00:00Z); bos = hemen")
    y.add_argument("--gizlilik", default="public", choices=("public", "unlisted", "private"))
    y.add_argument("--kapak", help="YouTube kapak dosyasi (<= 2 MB)")
    y.add_argument("--ig-kapak-dosya", help="Instagram Reels kapak dosyasi (yayin aninda barindirilir)")
    y.add_argument("--oynatma-listesi")
    y.add_argument("--kategori")
    y.add_argument("--dil")
    y.add_argument("--yapay-zeka", choices=("evet", "hayir"))
    y.add_argument("--cocuklara-yonelik", action="store_true")
    y.add_argument("--bildirim-yok", action="store_true")
    y.add_argument("--ig-deneme", help="True/SS_PERFORMANCE/MANUAL: deneme reels")
    y.add_argument("--ig-etiket", action="append", help="Reels user_tags (tekrarlanabilir)")
    y.add_argument("--ig-ortak", action="append", help="Reels collaborators (tekrarlanabilir)")
    y.add_argument("--ig-kapak-ms", type=int)
    y.add_argument("--tiktok-kapak-ms", type=int)
    y.add_argument("--secenekler-json", help="YayinSecenekleri alanlari: JSON metni ya da dosya yolu")
    y.add_argument("--oto-mesaj-json", help="IG oto mesaj: {anahtar:[..], mesaj, dugmeler:[{title,url}], gun}")
    y.add_argument("--kimlik", help="idempotens kimligi (ornek seri:bolum:slot:grup)")
    y.add_argument("--ig-gecikme-saat", type=float, default=kuyruk.VARSAYILAN_GECIKME_TAVANI.total_seconds() / 3600,
                   help="IG kuyruk isi saatinden bu kadar sonra hala yapilamadiysa PAYLASILMAZ")
    y.add_argument("--mukerrer-baslik-izin", action="store_true")
    y.add_argument("--yarim-kalani-yeniden-dene", action="store_true")
    y.add_argument("--kuru", action="store_true", help="hicbir istek atma, plani yaz")
    y.add_argument("--json-cikti", help="sonuc JSON'unun yazilacagi dosya")


def main(a) -> int:
    sonuc = calistir(a)
    metin = json.dumps(sonuc, ensure_ascii=False)
    if a.json_cikti:
        Path(a.json_cikti).write_text(json.dumps(sonuc, ensure_ascii=False, indent=2), encoding="utf-8")
    for platform, ozet in sonuc["platformlar"].items():
        print(f"{platform:10} {ozet.get('durum'):11} {ozet.get('post_id') or ozet.get('kuyruk_id') or ''} "
              f"{ozet.get('neden') or ozet.get('plan') or ''}".rstrip())
    print("SONUC_JSON " + metin)
    sys.stdout.flush()
    return 0 if sonuc["basarili"] else 1

"""Ucretsiz yol, `python -m core.ucretsiz_yayin yayinla` komutu (baska depolarin kapisi).

Sinanan: ileri saatte IG kuyruga, YT zamanlanir ve ilk yorumu kuyruga, TikTok Buffer'a;
ayni kimlikle tekrar calistirmak biten platformu ATLAR; yarida kalan platform elle onay
olmadan tekrar gonderilmez; kuru kosu hicbir istek atmaz. Platform cagrilari sahte.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from core import uploader
from core import ucretsiz_yayin
from core.ucretsiz_yayin import __main__ as komut
from core.ucretsiz_yayin import kuyruk, ortak, oto_mesaj

SIMDI = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
SLOT = "2026-11-28T16:00:00Z"  # 19:00 Istanbul


class Sahte:
    def __init__(self):
        self.cagrilar = []
        self.cevaplar = {}

    def __call__(self, video, baslik, aciklama, user, platform, **kw):
        self.cagrilar.append({"platform": platform, "baslik": baslik, "aciklama": aciklama, "user": user, **kw})
        cevap = self.cevaplar.get(platform, "varsayilan")
        if isinstance(cevap, BaseException):
            raise cevap
        if callable(cevap):
            return cevap()
        if cevap != "varsayilan":
            return cevap
        zaman = ortak.zaman_coz((kw.get("yayin_secenekleri") or {}).get("zaman"))
        if platform == "youtube":
            ek = {"video_id": "YTV1", "channel_id": "UCQtDZzk66Um8Oz5er8AsV1A"}
            if zaman:
                ek.update(publish_at=ortak.iso_z(zaman), first_comment="ertelendi: video henuz herkese acik degil")
            return ortak.basari("youtube", post_id="YTV1", url="https://www.youtube.com/watch?v=YTV1",
                                status="scheduled" if zaman else "completed", ek=ek)
        if platform == "tiktok":
            return ortak.basari("tiktok", post_id="buffer:BP1", status="scheduled" if zaman else "completed",
                                ek={"buffer_post_id": "BP1"})
        return ortak.basari("instagram", post_id="IGM1", url="https://www.instagram.com/reel/I/",
                            ek={"platform_post_id": "IGM1"})

    def platformlar(self):
        return [c["platform"] for c in self.cagrilar]


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    monkeypatch.setenv("UCRETSIZ_YAYIN_KUYRUK", str(tmp_path / "kuyruk"))
    monkeypatch.setattr(ortak, "simdi", lambda: SIMDI)
    sahte = Sahte()
    monkeypatch.setattr(ucretsiz_yayin, "upload_to_platform", sahte)
    video = tmp_path / "b093_final.mp4"
    video.write_bytes(b"v" * 4096)
    kapak = tmp_path / "b093_kapak.jpg"
    kapak.write_bytes(b"\xff\xd8")
    sahte.video, sahte.kapak, sahte.tmp = video, kapak, tmp_path
    return sahte


def _kos(ortam, *ek, platform="youtube,tiktok,instagram", zaman=SLOT, kimlik="bir-kez-olsun:b093:slot"):
    cikti = ortam.tmp / "sonuc.json"
    argv = ["yayinla", "--profil", "TheUnfinishedai", "--platform", platform, "--video", str(ortam.video),
            "--baslik", "Kanca | Bir Kez Olsun 93", "--aciklama", "Aciklama\n\n#dizi #aile",
            "--ig-caption", "Aciklama\n\nHikaye yazari: @kaynak\n\n#dizi #aile",
            "--etiketler", "dizi,aile", "--ilk-yorum", "Sen olsan ne yapardin?", "--kapak", str(ortam.kapak),
            "--ig-kapak-dosya", str(ortam.kapak), "--oynatma-listesi", "PLapH44uleKHs", "--kategori", "24",
            "--json-cikti", str(cikti), *ek]
    if zaman:
        argv += ["--zaman", zaman]
    if kimlik:
        argv += ["--kimlik", kimlik]
    kod = komut.main(argv)
    return kod, json.loads(cikti.read_text(encoding="utf-8"))


def test_ileri_saat_yt_zamanlanir_tiktok_buffer_ig_kuyruga(ortam, capsys):
    kod, sonuc = _kos(ortam)
    assert kod == 0 and sonuc["basarili"]
    assert ortam.platformlar() == ["youtube", "tiktok"]  # IG simdi GONDERILMEDI
    yt = ortam.cagrilar[0]
    assert yt["yayin_secenekleri"]["zaman"] == SLOT and yt["yayin_secenekleri"]["oynatma_listesi"] == "PLapH44uleKHs"
    assert yt["yayin_secenekleri"]["kategori"] == "24" and yt["tags"] == "dizi,aile"
    assert ortam.cagrilar[1]["social_caption"] == "Aciklama\n\n#dizi #aile"  # TikTok'ta kredi satiri YOK
    p = sonuc["platformlar"]
    assert p["youtube"]["durum"] == "scheduled" and p["youtube"]["post_id"] == "YTV1"
    assert p["youtube"]["first_comment"].startswith("kuyrukta (yt_ilk_yorum:")
    assert p["tiktok"]["durum"] == "scheduled" and p["instagram"]["durum"] == "kuyrukta"
    isler = {k["tur"]: k for k in kuyruk.isler()}
    assert isler["ig_yayin"]["zaman"] == "2026-11-28T16:00:00+00:00"
    assert isler["ig_yayin"]["veri"]["caption"].count("@kaynak") == 1
    kapak_kopyasi = isler["ig_yayin"]["veri"]["secenekler"]["ig_kapak_dosya"]
    assert kapak_kopyasi.endswith("_kapak.jpg") and "videolar" in kapak_kopyasi  # kuyruga kopyalandi
    assert open(kapak_kopyasi, "rb").read() == ortam.kapak.read_bytes()
    assert isler["yt_ilk_yorum"]["veri"] == {"video_id": "YTV1", "metin": "Sen olsan ne yapardin?",
                                             "kanal_id": "UCQtDZzk66Um8Oz5er8AsV1A"}
    assert "SONUC_JSON " in capsys.readouterr().out


def test_ayni_kimlikle_tekrar_calistirmak_hicbir_seyi_yeniden_gondermez(ortam):
    _kos(ortam)
    ortam.cagrilar.clear()
    kod, sonuc = _kos(ortam)
    assert kod == 0 and ortam.cagrilar == []
    assert {p: v["durum"] for p, v in sonuc["platformlar"].items()} == {
        "youtube": "zaten", "tiktok": "zaten", "instagram": "zaten"}
    assert len(kuyruk.isler()) == 2


def test_basarisiz_platform_yeniden_denenebilir_digerleri_atlanir(ortam):
    ortam.cevaplar["tiktok"] = None
    kod, sonuc = _kos(ortam)
    assert kod == 1 and sonuc["platformlar"]["tiktok"]["durum"] == "hata"
    ortam.cevaplar.pop("tiktok")
    ortam.cagrilar.clear()
    kod, sonuc = _kos(ortam)
    assert kod == 0 and ortam.platformlar() == ["tiktok"]


def test_yarida_kalan_youtube_elle_onaysiz_tekrar_gonderilmez(ortam):
    ortam.cevaplar["youtube"] = RuntimeError("baglanti koptu")
    kod, sonuc = _kos(ortam, platform="youtube")
    assert kod == 1 and sonuc["platformlar"]["youtube"]["durum"] == "belirsiz"
    ortam.cevaplar.pop("youtube")
    ortam.cagrilar.clear()
    kod, sonuc = _kos(ortam, platform="youtube")
    assert kod == 1 and ortam.cagrilar == [] and sonuc["platformlar"]["youtube"]["durum"] == "durduruldu"
    kod, sonuc = _kos(ortam, "--yarim-kalani-yeniden-dene", platform="youtube")
    assert kod == 0 and ortam.platformlar() == ["youtube"]


def test_sonu_bilinmeyen_ig_belirsiz_kaydedilir(ortam):
    def _kayip():
        uploader._record_async_failure("instagram", "media_publish cevabi yok", "ig:TheUnfinishedai:K1", None)
        return None

    ortam.cevaplar["instagram"] = _kayip
    kod, sonuc = _kos(ortam, platform="instagram", zaman=None)
    assert kod == 1
    assert sonuc["platformlar"]["instagram"] == {"durum": "belirsiz", "request_id": "ig:TheUnfinishedai:K1",
                                                 "neden": "media_publish cevabi yok"}


def test_hemen_ig_paylasiminda_oto_mesaj_takipcisi_kurulur(ortam, monkeypatch):
    kurulan = []
    monkeypatch.setattr(oto_mesaj, "ekle", lambda *a, **k: kurulan.append((a, k)) or {"id": "TheUnfinishedai:IGM1"})
    # Kisisel_Instagram yayin.json'daki `dm` bolumu oldugu gibi verilebilir.
    dm = json.dumps({"anahtar": ["LINK"], "instagram": {"mesaj": "Link burada",
                                                        "dugmeler": [{"title": "Ac", "url": "https://x.y"}]},
                     "tiktok": {"cevaplar": ["yok sayilir"]}})
    kod, sonuc = _kos(ortam, "--oto-mesaj-json", dm, platform="instagram", zaman=None)
    assert kod == 0 and sonuc["platformlar"]["instagram"]["oto_mesaj"] == "TheUnfinishedai:IGM1"
    assert kurulan[0][0][:4] == ("TheUnfinishedai", "IGM1", ["LINK"], "Link burada")


def test_kuru_kosu_istek_atmaz_deftere_yazmaz(ortam):
    kod, sonuc = _kos(ortam, "--kuru")
    assert kod == 0 and ortam.cagrilar == [] and kuyruk.isler() == []
    assert set(v["durum"] for v in sonuc["platformlar"].values()) == {"kuru"}
    assert not (kuyruk.klasor() / "yayin_defteri.json").exists()


def test_bozuk_secenek_hicbir_istekten_once_reddedilir(ortam):
    with pytest.raises(SystemExit):
        _kos(ortam, "--secenekler-json", '{"bilinmeyen": 1}')
    with pytest.raises(SystemExit):
        _kos(ortam, zaman="2026-11-28T19:00")  # saat dilimsiz
    assert ortam.cagrilar == []


def test_kimlik_verilmezse_video_ozeti_ve_zamandan_turetilir(ortam):
    _, sonuc = _kos(ortam, kimlik=None, platform="tiktok")
    assert sonuc["kimlik"] == f"TheUnfinishedai:{kuyruk.sha256(ortam.video)[:16]}:2026-11-28T16:00:00.000Z"

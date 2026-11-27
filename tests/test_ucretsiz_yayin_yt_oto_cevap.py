"""Ucretsiz yol faz 3: YouTube anahtar kelimeli acik cevap (yt_oto_cevap.py). Hicbir test aga cikmaz.

Sinanan: eslesen yoruma comments.insert(parentId), yorum basina TEK cevap, kanalin kendi yorumu ve
zaten cevapladigi yorum atlanir, cevaplar sirayla doner, tur/gun tavani ve kota hatasi turu durdurur,
cevap kaybolursa (`belirsiz`) once kanalin cevabi aranir.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from core.ucretsiz_yayin import kuyruk, ortak, profiller, youtube, yt_oto_cevap
from core.ucretsiz_yayin import __main__ as komut
from tests._sahte_http import SahteHTTP, Yanit

SIMDI = datetime(2026, 11, 27, 18, 0, tzinfo=timezone.utc)
KANAL = "UC-Aht8VqAUMTUKYRQA3agYQ"  # sentinalihsandaily (IHSAN DUYGU)
VIDEO = "dQw4w9WgXcQ"


class Saat:
    def __init__(self):
        self.an = SIMDI

    def __call__(self):
        return self.an


@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    saat = Saat()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setattr(ortak, "simdi", saat)
    monkeypatch.setattr(profiller, "yt_belirtec", lambda p: ({"refresh_token": "1//r-0123456789abcdefghijk",
                                                              "client_id": "c", "client_secret": "GOCSPX-s"}, "test"))
    sahte.ekle("POST", "oauth2.googleapis.com/token", Yanit(200, {"access_token": "ya29.erisim-123", "expires_in": 3600}))
    sahte.saat = saat
    return sahte


def _yorum(cid, metin, yazar="UCizleyici", dakika_once=5, cevaplar=None):
    return {"id": cid, "snippet": {"topLevelComment": {"id": cid, "snippet": {
        "textOriginal": metin, "authorChannelId": {"value": yazar}, "authorDisplayName": "@i",
        "publishedAt": (SIMDI - timedelta(minutes=dakika_once)).strftime("%Y-%m-%dT%H:%M:%SZ")}}},
        "replies": {"comments": [{"id": f"{cid}.r", "snippet": {"authorChannelId": {"value": c}}} for c in (cevaplar or [])]}}


def _kur(http, yorumlar, **kw):
    takipci = yt_oto_cevap.ekle("sentinalihsandaily", f"https://youtube.com/shorts/{VIDEO}", ["LINK", "rehber"],
                                ["Link aciklamada!", "Rehber profilde."], **kw)
    if yorumlar is not None:
        http.ekle("GET", "youtube/v3/commentThreads", *[Yanit(200, {"items": y}) for y in yorumlar])
    return takipci


def _cevaplar(http):
    return [(kw["json"]["snippet"]["parentId"], kw["json"]["snippet"]["textOriginal"])
            for _, _, kw in http.bul("POST", "youtube/v3/comments")]


def test_eslesen_yoruma_tek_acik_cevap_sirayla_ve_kendi_yorumu_atlanir(http):
    http.ekle("POST", "youtube/v3/comments", Yanit(200, {"id": "R1"}), Yanit(200, {"id": "R2"}))
    _kur(http, [[_yorum("C1", "link pls"), _yorum("C2", "harika"), _yorum("C3", "LINK", yazar=KANAL),
                 _yorum("C4", "rehber?", dakika_once=3), _yorum("C5", "link", cevaplar=[KANAL])]])
    ozet = yt_oto_cevap.tur()
    assert ozet["cevaplanan"] == 2 and ozet["atlanan"] == 1  # C5: kanal zaten cevaplamis
    assert _cevaplar(http) == [("C1", "Link aciklamada!"), ("C4", "Rehber profilde.")]
    t = yt_oto_cevap.liste()[0]
    assert t["cevaplanan"]["C1"]["durum"] == "gonderildi" and t["gonderilen"] == 2
    _, _, kw = http.bul("GET", "youtube/v3/commentThreads")[0]
    assert kw["params"]["videoId"] == VIDEO and kw["params"]["part"] == "snippet,replies"
    # Sonraki turda: yoklama araligi dolmadan istek yok; dolunca ayni yorumlara ikinci cevap yok.
    assert yt_oto_cevap.tur()["yoklanan"] == 0
    http.saat.an += timedelta(minutes=16)
    yt_oto_cevap.tur()
    assert len(_cevaplar(http)) == 2
    kota = json.loads((kuyruk.klasor() / "yt_oto_cevap.json").read_text(encoding="utf-8"))["kota"]["sentinalihsandaily"]
    assert kota["cevap"] == 2 and kota["birim"] == 2 * 50 + 2  # iki liste + iki cevap


def test_takipciden_onceki_yorumlar_atlanir_eskileri_de_ile_cevaplanir(http):
    http.ekle("POST", "youtube/v3/comments", Yanit(200, {"id": "R1"}))
    _kur(http, [[_yorum("ESKI", "link", dakika_once=60 * 24)]])
    assert yt_oto_cevap.tur()["cevaplanan"] == 0 and "ESKI" in yt_oto_cevap.liste()[0]["atlanan"]
    http.kurallar = [k for k in http.kurallar if "commentThreads" not in k[1]]
    yt_oto_cevap.ekle("sentinalihsandaily", VIDEO, ["link"], ["x"], eskileri_de=True)
    yt_oto_cevap.sil(f"sentinalihsandaily:{VIDEO}")
    _kur(http, [[_yorum("ESKI2", "link", dakika_once=60 * 24)]], eskileri_de=True)
    assert yt_oto_cevap.tur()["cevaplanan"] == 1


def test_cevap_kaybolursa_kanal_cevabi_aranir_iki_cevap_yazilmaz(http):
    http.ekle("POST", "youtube/v3/comments", ortak.AgHatasi("ReadTimeout"))
    _kur(http, [[_yorum("C1", "link")], [_yorum("C1", "link", cevaplar=[KANAL])]])
    yt_oto_cevap.tur()
    assert yt_oto_cevap.liste()[0]["cevaplanan"]["C1"]["durum"] == "belirsiz"
    http.saat.an += timedelta(minutes=16)
    yt_oto_cevap.tur()
    assert yt_oto_cevap.liste()[0]["cevaplanan"]["C1"]["durum"] == "gonderildi"
    assert len(_cevaplar(http)) == 1


def test_belirsiz_cevap_kanalda_yoksa_bekleyip_bir_kez_daha_denenir(http):
    http.ekle("POST", "youtube/v3/comments", ortak.AgHatasi("ReadTimeout"), Yanit(200, {"id": "R2"}))
    _kur(http, [[_yorum("C1", "link")]])
    yt_oto_cevap.tur()
    http.saat.an += timedelta(minutes=16)
    yt_oto_cevap.tur()  # 20 dk dolmadi: tekrar yok
    assert len(_cevaplar(http)) == 1
    http.saat.an += timedelta(minutes=16)
    yt_oto_cevap.tur()
    assert len(_cevaplar(http)) == 2 and yt_oto_cevap.liste()[0]["cevaplanan"]["C1"]["durum"] == "gonderildi"


def test_kota_hatasi_profili_o_gun_durdurur(http):
    http.ekle("POST", "youtube/v3/comments", Yanit(403, {"error": {"errors": [{"reason": "quotaExceeded"}],
                                                                   "message": "quota"}}))
    _kur(http, [[_yorum("C1", "link"), _yorum("C2", "link", dakika_once=2)]])
    ozet = yt_oto_cevap.tur()
    assert "kotasi" in ozet["sinir"] and len(_cevaplar(http)) == 1
    assert yt_oto_cevap.liste()[0]["cevaplanan"] == {}  # isaret geri alindi
    http.saat.an += timedelta(minutes=16)
    assert yt_oto_cevap.tur()["yoklanan"] == 0  # ayni gun bir daha okunmaz


def test_tur_ve_gunluk_tavan(http, monkeypatch):
    monkeypatch.setattr(yt_oto_cevap, "TUR_TAVANI", 1)
    monkeypatch.setattr(yt_oto_cevap, "GUNLUK_CEVAP", 2)
    http.ekle("POST", "youtube/v3/comments", Yanit(200, {"id": "R"}))
    _kur(http, [[_yorum(f"C{i}", "link", dakika_once=10 - i) for i in range(4)]])
    assert yt_oto_cevap.tur()["cevaplanan"] == 1
    http.saat.an += timedelta(minutes=16)
    assert yt_oto_cevap.tur()["cevaplanan"] == 1
    http.saat.an += timedelta(minutes=16)
    assert yt_oto_cevap.tur()["cevaplanan"] == 0  # gunluk 2 doldu


def test_zamanli_video_yayin_anina_dek_okunmaz_ve_suresi_dolan_atlanir(http):
    yt_oto_cevap.ekle("sentinalihsandaily", VIDEO, ["link"], ["x"], baslangic="2026-11-28T16:00:00Z", gun=1)
    assert yt_oto_cevap.tur()["yoklanan"] == 0 and http.bul("GET", "commentThreads") == []
    http.saat.an = datetime(2026, 11, 30, tzinfo=timezone.utc)
    assert yt_oto_cevap.tur() == {"takipci": 0, "yoklanan": 0, "cevaplanan": 0, "atlanan": 0, "hata": 0}


def test_video_kimligi_ve_ayar_dogrulamasi():
    assert yt_oto_cevap.video_kimligi("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3") == VIDEO
    assert yt_oto_cevap.video_kimligi("https://youtu.be/dQw4w9WgXcQ") == VIDEO
    with pytest.raises(ortak.YayinHatasi):
        yt_oto_cevap.video_kimligi("https://example.com/x")
    with pytest.raises(ortak.YayinHatasi):
        yt_oto_cevap.ekle("sentinalihsandaily", VIDEO, ["link"], [])


def test_yayinla_komutu_youtube_cevaplarini_kurar(tmp_path, monkeypatch):
    from core import ucretsiz_yayin

    monkeypatch.setattr(ortak, "simdi", lambda: SIMDI)
    monkeypatch.setattr(ucretsiz_yayin, "upload_to_platform", lambda *a, **kw: ortak.basari(
        "youtube", post_id=VIDEO, status="scheduled", ek={"video_id": VIDEO, "publish_at": "2026-11-28T16:00:00.000Z"}))
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v" * 32)
    dm = json.dumps({"anahtar": ["LINK"], "youtube": {"cevaplar": ["Link aciklamada", "Bio'da"]},
                     "tiktok": {"cevaplar": ["yok sayilir"]}})
    cikti = tmp_path / "s.json"
    kod = komut.main(["yayinla", "--profil", "sentinalihsandaily", "--platform", "youtube", "--video", str(video),
                      "--baslik", "B", "--zaman", "2026-11-28T16:00:00Z", "--oto-mesaj-json", dm,
                      "--json-cikti", str(cikti)])
    yt = json.loads(cikti.read_text(encoding="utf-8"))["platformlar"]["youtube"]
    assert kod == 0 and yt["oto_cevap"] == f"sentinalihsandaily:{VIDEO}"
    t = yt_oto_cevap.liste()[0]
    assert t["cevaplar"] == ["Link aciklamada", "Bio'da"] and t["sonraki_yoklama"] == "2026-11-28T16:00:00+00:00"

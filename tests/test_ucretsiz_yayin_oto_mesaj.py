"""Ucretsiz yol, Instagram oto mesaji (Upload-Post AutoDM'in yerine). Hicbir test aga cikmaz.

Sinanan: anahtar kelime eslesmesi, yorum basina TEK mesaj, kendi yorumumuz ve 7 gunluk pencere
disi atlanir, sinir hatasinda tur durur, ag hatasinda (istek ulasmis olabilir) tekrar YOK.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from core.ucretsiz_yayin import kuyruk, ortak, oto_mesaj
from tests._sahte_http import SahteHTTP, Yanit

ANAHTAR = "IGAAoto-mesaj-anahtari-0123456789abcdef"
HESAP = "17841400000000077"
MEDYA = "18000000000000005"
SIMDI = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def http(tmp_path, monkeypatch):
    sahte = SahteHTTP()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setattr(ortak, "simdi", lambda: SIMDI)
    monkeypatch.setenv("UCRETSIZ_YAYIN_KUYRUK", str(tmp_path / "kuyruk"))
    monkeypatch.setenv("IG_YAYIN_TOKEN_SENTINAL_IHSAN", ANAHTAR)
    sahte.ekle("GET", "v23.0/me$", Yanit(200, {"user_id": HESAP, "username": "theihsanduygu"}))
    return sahte


def _yorum(yid, metin, kullanici="izleyici", saat_once=1, kimlik="U1"):
    return {"id": yid, "text": metin, "username": kullanici, "from": {"id": kimlik, "username": kullanici},
            "timestamp": (SIMDI - timedelta(hours=saat_once)).strftime("%Y-%m-%dT%H:%M:%S+0000")}


def _kur(http, yorumlar, **kw):
    http.ekle("GET", f"v23.0/{MEDYA}/comments", Yanit(200, {"data": yorumlar}))
    return oto_mesaj.ekle("sentinalihsandaily", MEDYA, ["LINK", "rehber"], "Selam! Link asagida",
                          dugmeler=[{"title": "Rehber", "url": "https://ornek.site/r"}], **kw)


def _mesajlar(http):
    return [(kw["data"]["recipient"], kw["data"]["message"]) for _, _, kw in http.bul("POST", "/messages")]


@pytest.mark.parametrize("metin,beklenen", [
    ("LINK lutfen", True), ("link?", True), ("Rehber!", True), ("linkler", False), ("bilinmeyen", False)])
def test_anahtar_kelime_ayri_kelime_olarak_eslesir(metin, beklenen):
    assert oto_mesaj.anahtar_eslesir(metin, ["link", "REHBER"]) is beklenen


def test_eslesen_yoruma_tek_ozel_mesaj_gider(http):
    _kur(http, [_yorum("Y1", "link pls"), _yorum("Y2", "harika video"),
                _yorum("Y3", "LINK", kullanici="theihsanduygu", kimlik=HESAP),   # kendi yorumumuz
                _yorum("Y4", "link", saat_once=24 * 8)])                           # 7 gunu gecmis
    http.ekle("POST", f"{HESAP}/messages", Yanit(200, {"recipient_id": "U1", "message_id": "MID1"}))
    ozet = oto_mesaj.tur()
    assert ozet["gonderilen"] == 1 and ozet["atlanan"] == 1
    mesajlar = _mesajlar(http)
    assert mesajlar == [(json.dumps({"comment_id": "Y1"}),
                         json.dumps({"text": "Selam! Link asagida\n\nRehber: https://ornek.site/r"}))]
    takipci = oto_mesaj.liste()[0]
    assert takipci["cevaplanan"]["Y1"]["durum"] == "gonderildi" and takipci["cevaplanan"]["Y1"]["mesaj_id"] == "MID1"
    assert "Y4" in takipci["atlanan"]
    # Ikinci tur: ayni yoruma ikinci mesaj GITMEZ.
    assert oto_mesaj.tur()["gonderilen"] == 0 and len(_mesajlar(http)) == 1


def test_sinir_hatasi_turu_durdurur_yorum_sonra_tekrar_denenir(http):
    _kur(http, [_yorum("Y1", "link"), _yorum("Y2", "rehber")])
    http.ekle("POST", f"{HESAP}/messages", Yanit(400, {"error": {"message": "limit", "code": 613}}))
    ozet = oto_mesaj.tur()
    assert ozet["gonderilen"] == 0 and "sinir" in ozet and len(_mesajlar(http)) == 1
    assert oto_mesaj.liste()[0]["cevaplanan"] == {}  # isaret geri alindi: sonraki turda denenir


def test_ag_hatasinda_yorum_tekrar_denenmez(http):
    _kur(http, [_yorum("Y1", "link")])
    http.ekle("POST", f"{HESAP}/messages", ortak.AgHatasi("ReadTimeout"))
    oto_mesaj.tur()
    assert oto_mesaj.liste()[0]["cevaplanan"]["Y1"]["durum"] == "belirsiz"
    oto_mesaj.tur()
    assert len(_mesajlar(http)) == 1


def test_kalici_red_yorumu_atlar(http):
    _kur(http, [_yorum("Y1", "link")])
    http.ekle("POST", f"{HESAP}/messages", Yanit(400, {"error": {"message": "outside window", "code": 10}}))
    ozet = oto_mesaj.tur()
    assert ozet["hata"] == 1 and "Y1" in oto_mesaj.liste()[0]["atlanan"]
    oto_mesaj.tur()
    assert len(_mesajlar(http)) == 1


def test_dugme_sablonu_reddedilirse_duz_metne_duser(http):
    _kur(http, [_yorum("Y1", "link")], sablon=True)
    http.ekle("POST", f"{HESAP}/messages", Yanit(400, {"error": {"message": "template", "code": 100}}),
              Yanit(200, {"message_id": "MID2"}))
    assert oto_mesaj.tur()["gonderilen"] == 1
    ilk, ikinci = [json.loads(m) for _, m in _mesajlar(http)]
    assert ilk["attachment"]["payload"]["template_type"] == "button" and "text" in ikinci


def test_suresi_dolan_takipci_okunmaz(http, monkeypatch):
    _kur(http, [_yorum("Y1", "link")], gun=1)
    monkeypatch.setattr(ortak, "simdi", lambda: SIMDI + timedelta(days=2))
    assert oto_mesaj.tur() == {"takipci": 0, "gonderilen": 0, "atlanan": 0, "hata": 0}
    assert not http.bul("GET", "/comments")


def test_saatlik_tavan(http, monkeypatch):
    monkeypatch.setattr(oto_mesaj, "SAATLIK_TAVAN", 2)
    _kur(http, [_yorum(f"Y{i}", "link", saat_once=1 + i / 100) for i in range(4)])
    http.ekle("POST", f"{HESAP}/messages", Yanit(200, {"message_id": "M"}))
    assert oto_mesaj.tur()["gonderilen"] == 2
    assert oto_mesaj.tur()["gonderilen"] == 0  # ayni saat icinde tavan dolu


def test_ekle_link_ile_medya_bulur_ve_ayni_gonderiyi_gunceller(http):
    http.ekle("GET", "v23.0/me/media", Yanit(200, {"data": [
        {"id": MEDYA, "permalink": "https://www.instagram.com/reel/ABC/"}]}))
    t1 = oto_mesaj.ekle("sentinalihsandaily", "https://www.instagram.com/reel/ABC/?igsh=x", ["link"], "m1")
    t2 = oto_mesaj.ekle("sentinalihsandaily", MEDYA, ["link"], "m2")
    assert t1["id"] == t2["id"] == f"sentinalihsandaily:{MEDYA}"
    assert [t["mesaj"] for t in oto_mesaj.liste()] == ["m2"]
    assert oto_mesaj.sil(f"sentinalihsandaily:{MEDYA}") and oto_mesaj.liste() == []
    assert ANAHTAR not in (kuyruk.klasor() / "oto_mesaj.json").read_text(encoding="utf-8")

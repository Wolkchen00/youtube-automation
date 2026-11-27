"""Ucretsiz yol faz 3: Buffer gonderilerinin takibi (buffer_takip.py, bekci her turda).

Sinanan: gonderi saatinden once adres sagligi (olen ya da dolacak adres yerel kopyadan yeniden
barindirilir, editPost), saatten sonra Buffer durumu (sent/error/48 saat), Buffer'in gonderdigi
IG Reels'e ilk yorum TEK KEZ (once mevcut yorum aranir, `isleniyor`/`belirsiz` korunur).
Hicbir test aga cikmaz.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from core.ucretsiz_yayin import barindirma, bekci, buffer_takip, kuyruk, ortak
from tests._sahte_http import SahteHTTP, Yanit, graphql_icerir

BAS = datetime(2026, 11, 27, 16, 0, tzinfo=timezone.utc)
ANAHTAR = "buffer-ikinci-hesap-0123456789abcdef02"
IG_ANAHTAR = "IGAAaksam-dizisi-anahtari-0123456789abcdef"
HESAP = "17841400000000093"
LINK = "https://www.instagram.com/reel/DQabc123/"


class Saat:
    def __init__(self):
        self.an = BAS

    def __call__(self):
        return self.an

    def ilerle(self, **kw):
        self.an += timedelta(**kw)


@pytest.fixture
def ortam(monkeypatch, tmp_path):
    saat = Saat()
    http = SahteHTTP()
    monkeypatch.setattr(ortak, "simdi", saat)
    monkeypatch.setattr(ortak, "_gonder", http)
    monkeypatch.setenv("BUFFER_API_KEY_2", ANAHTAR)
    monkeypatch.setenv("IG_YAYIN_TOKEN_AKSAM_DIZISI", IG_ANAHTAR)
    durum = {"canli": True, "yeni": [("https://kie.ornek/yeni.mp4", "kie")], "birakilan": [], "alarm": []}
    monkeypatch.setattr(barindirma, "erisilebilir", lambda url: durum["canli"])
    monkeypatch.setattr(barindirma, "adresler", lambda dosya, en_az_sure=None, sira_=None, yenilenebilir=False: (
        durum.setdefault("barindirma", []).append((dosya, en_az_sure, sira_, yenilenebilir)) or iter(list(durum["yeni"]))))
    monkeypatch.setattr(barindirma, "birak", lambda adres, servis: durum["birakilan"].append((adres, servis)))
    durum.update(saat=saat, http=http)
    return durum


def _kayit(ortam, tmp_path, *, platform="instagram", due=BAS + timedelta(days=7), servis="drive",
           adres="https://drive.usercontent.google.com/download?id=D1&export=download&confirm=t", ilk_yorum="Sen olsan?"):
    kaynak = tmp_path / "b093_kapakli.mp4"
    kaynak.write_bytes(b"k" * 50)
    video = buffer_takip.video_sakla(kaynak)
    return buffer_takip.kaydet(post_id="BIG1", profil="TheUnfinishedai", platform=platform,
                               anahtar_env="BUFFER_API_KEY_2", kanal="aksam.dizisi", due_at=ortak.iso_z(due),
                               video=video, adres=adres, servis=servis, ofset=60150, ilk_yorum=ilk_yorum,
                               caption="Kanca\n\n#dizi")


def _buffer_post(ortam, *durumlar):
    ortam["http"].ekle("POST", "api.buffer.com", *[Yanit(200, {"data": {"post": d}}) for d in durumlar],
                       kosul=graphql_icerir("post(input"))


def _tur(ortam):
    return buffer_takip.tur(alarm=ortam["alarm"].append)


# ------------------------------------------------------------------ adres sagligi

def test_saatten_once_canli_adres_icin_buffer_istegi_yok(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    assert _tur(ortam)["islenen"] == 0  # ilk denetim bir gun sonra
    ortam["saat"].ilerle(days=1, minutes=1)
    ozet = _tur(ortam)
    assert ozet["islenen"] == 1 and ortam["http"].cagrilar == []
    kayit = buffer_takip.bul("BIG1")
    assert kayit["durum"] == "bekliyor" and kayit["saglik_son"] == kuyruk._iso(ortam["saat"].an)


def test_olen_adres_yerel_kopyadan_yeniden_barindirilir_ve_editpost(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    ortam["http"].ekle("POST", "api.buffer.com", Yanit(200, {"data": {"editPost": {
        "__typename": "PostActionSuccess", "post": {"id": "BIG1", "status": "scheduled"}}}}),
        kosul=graphql_icerir("editPost"))
    ortam["canli"] = False
    ortam["saat"].ilerle(days=1, minutes=1)
    ozet = _tur(ortam)
    assert ozet["yenilenen"] == 1
    _, _, kw = ortam["http"].bul("POST", "api.buffer.com", graphql_icerir("editPost"))[0]
    assert kw["json"]["variables"]["i"] == {"id": "BIG1", "assets": [{"video": {
        "url": "https://kie.ornek/yeni.mp4", "metadata": {"thumbnailOffset": 60150}}}]}
    assert kw["headers"]["Authorization"] == f"Bearer {ANAHTAR}"
    kayit = buffer_takip.bul("BIG1")
    assert kayit["adres"] == "https://kie.ornek/yeni.mp4" and kayit["barindirma"] == "kie" and kayit["yenileme"] == 1
    assert kayit["barindirma_bitis"] == kuyruk._iso(ortam["saat"].an + timedelta(days=3))
    assert ortam["birakilan"] == [("https://drive.usercontent.google.com/download?id=D1&export=download&confirm=t", "drive")]
    dosya, en_az, _, yenilenebilir = ortam["barindirma"][0]
    assert dosya.parent == buffer_takip.video_klasoru() and yenilenebilir and en_az < timedelta(days=6)


def test_kie_adresi_gonderiden_once_dolacaksa_canliyken_de_yenilenir(ortam, tmp_path):
    _kayit(ortam, tmp_path, servis="kie", adres="https://kie.ornek/eski.mp4", due=BAS + timedelta(days=8))
    kayit = buffer_takip.bul("BIG1")
    assert kuyruk._zaman(kayit["sonraki"]) == BAS + timedelta(days=1)
    ortam["http"].ekle("POST", "api.buffer.com", Yanit(200, {"data": {"editPost": {
        "__typename": "PostActionSuccess", "post": {"id": "BIG1"}}}}), kosul=graphql_icerir("editPost"))
    ortam["yeni"] = [("https://drive.usercontent.google.com/download?id=D2&export=download&confirm=t", "drive")]
    ortam["saat"].ilerle(days=1, minutes=1)
    _tur(ortam)  # bitis BAS+3g, kalan 2 gun: henuz degil
    assert not ortam["http"].bul("POST", "api.buffer.com")
    ortam["saat"].ilerle(days=1)
    _tur(ortam)  # kalan < 1 gun: yenilenir
    kayit = buffer_takip.bul("BIG1")
    assert kayit["barindirma"] == "drive" and kayit["barindirma_bitis"] is None


def test_yerel_kopya_yoksa_bir_kez_alarm(ortam, tmp_path):
    kayit = _kayit(ortam, tmp_path)
    (buffer_takip.video_klasoru() / kayit["video"].replace("\\", "/").split("/")[-1]).unlink()
    ortam["canli"] = False
    ortam["saat"].ilerle(days=1, minutes=1)
    _tur(ortam)
    ortam["saat"].ilerle(days=1, minutes=1)
    _tur(ortam)
    assert len(ortam["alarm"]) == 1 and "yerel kopya yok" in ortam["alarm"][0]


# ------------------------------------------------------------------ saatten sonra

def test_tiktok_gonderildi_kopya_ve_drive_silinir(ortam, tmp_path):
    kayit = _kayit(ortam, tmp_path, platform="tiktok", ilk_yorum="")
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": "https://www.tiktok.com/@a/video/1",
                         "sentAt": "2026-12-04T16:00:05Z"})
    ortam["saat"].ilerle(days=7, minutes=4)
    ozet = _tur(ortam)
    assert ozet["gonderildi"] == 1 and buffer_takip.bul("BIG1")["durum"] == "tamam"
    assert not (buffer_takip.video_klasoru() / kayit["video"].replace("\\", "/").split("/")[-1]).exists()
    assert ortam["birakilan"][0][1] == "drive"


def _ig(ortam, medyalar=None, yorumlar=None, yaz=None):
    http = ortam["http"]
    http.ekle("GET", "v23.0/me$", Yanit(200, {"user_id": HESAP, "username": "aksam.dizisi"}))
    http.ekle("GET", "v23.0/me/media", Yanit(200, {"data": medyalar if medyalar is not None else [
        {"id": "MEDYA93", "permalink": LINK, "caption": "Kanca\n\n#dizi", "timestamp": "2026-12-04T16:00:04+0000"}]}))
    http.ekle("GET", "MEDYA93/comments", *([Yanit(200, {"data": y}) for y in yorumlar] if yorumlar else
                                           [Yanit(200, {"data": []})]))
    http.ekle("POST", "MEDYA93/comments", *(yaz or [Yanit(200, {"id": "YORUM1"})]))


def test_ig_gonderildi_ilk_yorum_bir_kez_yazilir(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": "https://instagram.com/p/DQabc123?igsh=x",
                         "sentAt": "2026-12-04T16:00:04Z"})
    _ig(ortam)
    ortam["saat"].ilerle(days=7, minutes=4)
    ozet = _tur(ortam)
    assert ozet["gonderildi"] == 1 and ozet["ilk_yorum"] == 1
    yazilan = ortam["http"].bul("POST", "MEDYA93/comments")
    assert len(yazilan) == 1 and yazilan[0][2]["data"]["message"] == "Sen olsan?"
    kayit = buffer_takip.bul("BIG1")
    assert kayit["durum"] == "tamam" and kayit["yorum"]["yorum_id"] == "YORUM1" and kayit["yorum"]["medya_id"] == "MEDYA93"
    ortam["saat"].ilerle(hours=1)
    _tur(ortam)
    assert len(ortam["http"].bul("POST", "MEDYA93/comments")) == 1


def test_ig_yorum_zaten_varsa_yazilmaz(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": LINK})
    _ig(ortam, yorumlar=[[{"id": "ESKI", "text": "Sen  olsan?", "from": {"id": HESAP, "username": "aksam.dizisi"}}]])
    ortam["saat"].ilerle(days=7, minutes=4)
    _tur(ortam)
    assert ortam["http"].bul("POST", "MEDYA93/comments") == []
    assert buffer_takip.bul("BIG1")["yorum"]["yorum_id"] == "ESKI"


def test_ig_yorum_cevabi_kaybolursa_once_listeye_bakilir(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": LINK})
    _ig(ortam, yorumlar=[[], [{"id": "Y7", "text": "Sen olsan?", "username": "aksam.dizisi"}]],
        yaz=[ortak.AgHatasi("ReadTimeout")])
    ortam["saat"].ilerle(days=7, minutes=4)
    _tur(ortam)
    assert buffer_takip.bul("BIG1")["yorum"]["durum"] == "belirsiz"
    ortam["saat"].ilerle(minutes=11)
    _tur(ortam)
    kayit = buffer_takip.bul("BIG1")
    assert kayit["durum"] == "tamam" and kayit["yorum"]["yorum_id"] == "Y7"
    assert len(ortam["http"].bul("POST", "MEDYA93/comments")) == 1  # ikinci yorum YAZILMADI


def test_ig_gonderi_permalink_yoksa_caption_ile_bulunur(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": None, "sentAt": "2026-12-04T16:00:04Z"})
    _ig(ortam, medyalar=[{"id": "BASKA", "permalink": "https://www.instagram.com/reel/X/", "caption": "baska",
                          "timestamp": "2026-12-04T16:00:00+0000"},
                         {"id": "MEDYA93", "permalink": LINK, "caption": "Kanca\n\n#dizi",
                          "timestamp": "2026-12-04T16:00:04+0000"}])
    ortam["saat"].ilerle(days=7, minutes=4)
    _tur(ortam)
    assert buffer_takip.bul("BIG1")["yorum"]["medya_id"] == "MEDYA93"


def test_ig_gonderi_bulunamazsa_48_saatte_vazgecilir(ortam, tmp_path):
    _kayit(ortam, tmp_path)
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": LINK, "sentAt": "2026-12-04T16:00:04Z"})
    _ig(ortam, medyalar=[])
    ortam["saat"].ilerle(days=7, minutes=4)
    _tur(ortam)
    assert buffer_takip.bul("BIG1")["durum"] == "yorum"
    ortam["saat"].ilerle(hours=49)
    _tur(ortam)
    kayit = buffer_takip.bul("BIG1")
    assert kayit["durum"] == "tamam" and kayit["yorum"]["durum"] == "kacti"
    assert any("48 saatte" in a for a in ortam["alarm"])
    assert ortam["http"].bul("POST", "MEDYA93/comments") == []


def test_buffer_hata_ve_48_saat_gecikme_alarm(ortam, tmp_path):
    _kayit(ortam, tmp_path, platform="tiktok", ilk_yorum="")
    _buffer_post(ortam, {"id": "BIG1", "status": "error", "error": {"message": "TikTok rejected"}})
    ortam["saat"].ilerle(days=7, minutes=4)
    _tur(ortam)
    assert buffer_takip.bul("BIG1")["durum"] == "hata" and "TikTok rejected" in ortam["alarm"][0]

    ortam["http"].kurallar.clear()
    buffer_takip.kaydet(post_id="BIG2", profil="TheUnfinishedai", platform="tiktok", anahtar_env="BUFFER_API_KEY_2",
                        kanal="aksam.dizisi", due_at=ortak.iso_z(ortam["saat"].an), video=None,
                        adres="https://kie.ornek/x.mp4", servis="kie")
    _buffer_post(ortam, {"id": "BIG2", "status": "scheduled"})
    ortam["saat"].ilerle(hours=49)
    _tur(ortam)
    assert buffer_takip.bul("BIG2")["durum"] == "hata" and any("48 saatte gondermedi" in a for a in ortam["alarm"])


def test_buffer_da_silinmis_gonderi_takipten_duser(ortam, tmp_path):
    _kayit(ortam, tmp_path, platform="tiktok", ilk_yorum="")
    ortam["http"].ekle("POST", "api.buffer.com", Yanit(200, {"data": {"post": None}}), kosul=graphql_icerir("post(input"))
    ortam["saat"].ilerle(days=7, minutes=4)
    _tur(ortam)
    assert buffer_takip.bul("BIG1")["durum"] == "silindi"


def test_temizlik_bitmis_kayitlarin_kopyasini_siler(ortam, tmp_path):
    kayit = _kayit(ortam, tmp_path, platform="tiktok", ilk_yorum="")
    buffer_takip.guncelle("BIG1", durum="tamam")
    assert buffer_takip.temizle() == 0
    assert not (buffer_takip.video_klasoru() / kayit["video"].replace("\\", "/").split("/")[-1]).exists()
    ortam["saat"].ilerle(days=15)
    assert buffer_takip.temizle() == 1 and buffer_takip.liste() == []


def test_bekci_turu_buffer_takibini_kosar(ortam, tmp_path, monkeypatch):
    from core.ucretsiz_yayin import anahtar_yenile

    monkeypatch.setenv("UCRETSIZ_YAYIN_ANAHTAR_DOSYASI", str(tmp_path / "yok.env"))
    monkeypatch.setattr(anahtar_yenile, "ig_yenile", lambda **kw: {})
    monkeypatch.setattr(bekci, "_alarm", ortam["alarm"].append)
    _kayit(ortam, tmp_path, platform="tiktok", ilk_yorum="")
    _buffer_post(ortam, {"id": "BIG1", "status": "sent", "externalLink": "https://www.tiktok.com/@a/video/9"})
    ortam["saat"].ilerle(days=7, minutes=4)
    ozet = bekci.tur(oto_mesaj=False, bekle=False)
    assert ozet["buffer_takip"]["gonderildi"] == 1

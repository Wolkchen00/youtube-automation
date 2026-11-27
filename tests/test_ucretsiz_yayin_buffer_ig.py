"""Ucretsiz yol faz 3: ileri saatli Instagram Buffer'da zamanlanir (buffer_instagram.py).

Sinanan: girdi bicimi (reel, akis, yapay zeka, deneme reels), IG kanali AYRI Buffer hesabinda
(BUFFER_API_KEY_2), ilk yorum Buffer'a gitmez (bekci yazar, takip kaydinda), kanal bagli degilse
yayinla komutu yerel kuyruga duser, belirsiz sonucta kuyruga DUSMEZ (mukerrer olmasin).
Hicbir test aga cikmaz.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from core import uploader
from core import ucretsiz_yayin
from core.ucretsiz_yayin import __main__ as komut
from core.ucretsiz_yayin import barindirma, buffer_instagram, buffer_takip, instagram, kuyruk, ortak
from tests._sahte_http import SahteHTTP, SahteSaat, Yanit, graphql_icerir

ANAHTAR_1 = "buffer-birinci-hesap-0123456789abcdef01"
ANAHTAR_2 = "buffer-ikinci-hesap-0123456789abcdef02"
IG_KANAL = "6b0866aaaaaaaaaaaaaaaaaa"


@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    saat = SahteSaat()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setattr(ortak, "_UYU", saat.sleep)
    monkeypatch.setattr(ortak, "_SAAT", saat.monotonic)
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    monkeypatch.setattr(instagram, "ig_kopya", lambda dosya, gecici: dosya)
    sahte.barindirma = []
    monkeypatch.setattr(barindirma, "adresler", lambda dosya, en_az_sure=None, sira_=None, yenilenebilir=False: (
        sahte.barindirma.append((dosya, en_az_sure, sira_, yenilenebilir))
        or iter([("https://drive.usercontent.google.com/download?id=D9&export=download&confirm=t", "drive")])))
    monkeypatch.setenv("UCRETSIZ_YAYIN", "TheUnfinishedai")
    monkeypatch.setenv("BUFFER_API_KEY", ANAHTAR_1)
    monkeypatch.setenv("BUFFER_API_KEY_2", ANAHTAR_2)
    uploader._LAST_UPLOAD_FAILURES.clear()
    return sahte


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "b093_final.mp4"
    yol.write_bytes(b"i" * 400)
    return yol


def _gql(veri):
    return Yanit(200, {"data": veri})


def _buffer(http, kanallar=None, olustur=None):
    kanallar = kanallar if kanallar is not None else [
        {"id": IG_KANAL, "name": "aksam.dizisi", "service": "instagram", "isDisconnected": False, "isLocked": False},
        {"id": "T1", "name": "shad0wedhistory", "service": "tiktok", "isDisconnected": False}]
    http.ekle("POST", "api.buffer.com", _gql({"account": {"organizations": [{"id": "ORG2"}]}}),
              kosul=graphql_icerir("organizations"))
    http.ekle("POST", "api.buffer.com", _gql({"channels": kanallar}), kosul=graphql_icerir("channels(input"))
    http.ekle("POST", "api.buffer.com", _gql({"posts": {"edges": []}, "dailyPostingLimits": []}),
              kosul=graphql_icerir("dailyPostingLimits"))
    http.ekle("POST", "api.buffer.com", olustur or _gql({"createPost": {"__typename": "PostActionSuccess", "post": {
        "id": "BIG1", "status": "scheduled", "dueAt": "2026-12-04T16:00:00.000Z"}}}),
        kosul=graphql_icerir("createPost"))


def _girdi(http):
    _, _, kw = http.bul("POST", "api.buffer.com", graphql_icerir("createPost"))[0]
    return kw


def _zaman(**kw):
    return (datetime.now(timezone.utc) + timedelta(**kw)).replace(microsecond=0)


def _paylas(video, sec, ilk_yorum="Sen olsan ne yapardin?"):
    return uploader.upload_to_platform(video, "Kanca | Bir Kez Olsun 93", "aciklama", user="TheUnfinishedai",
                                       platform="instagram", social_caption="Kanca\n\nHikaye: @kaynak\n\n#dizi #aile",
                                       first_comment=ilk_yorum, yayin_secenekleri=sec)


def test_ileri_saatli_ig_buffer_ikinci_hesapta_reel_olarak_zamanlanir(http, video):
    _buffer(http)
    zaman = _zaman(days=7)
    sonuc = _paylas(video, {"zaman": zaman.isoformat(), "yapay_zeka": True})
    kw = _girdi(http)
    assert kw["headers"]["Authorization"] == f"Bearer {ANAHTAR_2}"  # IG kanali 2. hesapta
    girdi = kw["json"]["variables"]["i"]
    assert girdi["channelId"] == IG_KANAL and girdi["mode"] == "customScheduled"
    assert girdi["dueAt"] == ortak.iso_z(zaman)
    assert girdi["metadata"] == {"instagram": {"type": "reel", "shouldShareToFeed": True, "isAiGenerated": True}}
    assert girdi["text"] == instagram.caption_kur("", "Kanca\n\nHikaye: @kaynak\n\n#dizi #aile")
    assert "firstComment" not in json.dumps(girdi)  # ucretsiz planda hak yok: bekci yazar
    assert sonuc["status"] == "scheduled" and sonuc["results"]["instagram"]["post_id"] == "buffer:BIG1"
    assert sonuc["results"]["instagram"]["first_comment"].startswith("bekci yazacak")
    dosya, en_az, sira, yenilenebilir = http.barindirma[0]
    assert sira == barindirma.BUFFER_SIRA and yenilenebilir and en_az > timedelta(days=6)
    kayit = buffer_takip.bul("BIG1")
    assert kayit["platform"] == "instagram" and kayit["anahtar_env"] == "BUFFER_API_KEY_2"
    assert kayit["ilk_yorum"] == "Sen olsan ne yapardin?" and kayit["caption"] == girdi["text"]
    assert kayit["barindirma"] == "drive"
    assert not http.bul("GET", "graph.instagram.com")  # IG anahtari bu yolda gerekmez


def test_deneme_reels_ortak_hesap_ve_kullanici_etiketi_uyarisi(http, video):
    _buffer(http)
    sonuc = _paylas(video, {"zaman": _zaman(days=2).isoformat(), "ig_deneme": "SS_PERFORMANCE",
                            "ig_kullanici_etiketleri": ["kaynak"], "ig_ortak_hesaplar": ["@ortak"]}, ilk_yorum="")
    meta = _girdi(http)["json"]["variables"]["i"]["metadata"]["instagram"]
    assert meta["trialReelGraduationStrategy"] == "automatic" and meta["shouldShareToFeed"] is False
    assert meta["collaborators"] == ["ortak"]
    assert any("user_tags" in u for u in sonuc["warnings"])
    assert buffer_takip.bul("BIG1")["ilk_yorum"] == ""


def test_cok_yakin_saatli_ig_de_zamanli_kalir_ilk_yorum_takipte(http, video):
    _buffer(http)
    sonuc = _paylas(video, {"zaman": _zaman(seconds=130).isoformat()})
    girdi = _girdi(http)["json"]["variables"]["i"]
    assert girdi["mode"] == "customScheduled"  # hemen paylasima donmedi
    due = datetime.fromisoformat(girdi["dueAt"].replace("Z", "+00:00"))
    assert due >= datetime.now(timezone.utc) + timedelta(minutes=2, seconds=50)
    assert sonuc["status"] == "scheduled" and buffer_takip.bul("BIG1")["ilk_yorum"] == "Sen olsan ne yapardin?"


def test_kanal_bagli_degilse_acik_mesaj_ve_gonderi_yok(http, video, caplog):
    _buffer(http, kanallar=[{"id": "T1", "name": "shad0wedhistory", "service": "tiktok"}])
    with caplog.at_level(logging.ERROR):
        assert _paylas(video, {"zaman": _zaman(days=2).isoformat()}) is None
    assert "aksam.dizisi' Instagram kanali yok" in caplog.text and "Buffer'da bagla" in caplog.text
    assert not http.bul("POST", "api.buffer.com", graphql_icerir("createPost"))
    kanal, neden = buffer_instagram.kanal_durumu(ucretsiz_yayin.profiller.profil_bul("TheUnfinishedai"))
    assert kanal is None and "Instagram kanali yok" in neden


def test_ig_buffer_kapali_ya_da_kanalsiz_profilde_eski_davranis(http, video, caplog, monkeypatch):
    with caplog.at_level(logging.ERROR):
        assert _paylas(video, {"zaman": _zaman(days=2).isoformat(), "ig_buffer": False}) is None
    assert "sunucu tarafli zamanlama" in caplog.text and http.cagrilar == []


def test_takip_kaydi_yazilamasa_da_basari_doner_mukerrer_olmasin(http, video, monkeypatch):
    _buffer(http)
    monkeypatch.setattr(buffer_takip, "kaydet", lambda **kw: (_ for _ in ()).throw(OSError("disk dolu")))
    sonuc = _paylas(video, {"zaman": _zaman(days=2).isoformat()})
    assert sonuc["status"] == "scheduled" and any("takip kaydi yazilamadi" in u for u in sonuc["warnings"])


def test_mutabakat_ig_buffer_gonderisinde_platformu_korur(http):
    http.ekle("POST", "api.buffer.com", _gql({"post": {"id": "BIG1", "status": "sent",
                                                       "externalLink": "https://www.instagram.com/reel/ABC/"}}))
    durum, _, govde = uploader.reconcile_async_upload("instagram", request_id="buffer:TheUnfinishedai:BIG1")
    assert durum == "success" and govde["platform"] == "instagram"
    assert govde["results"]["instagram"]["post_url"] == "https://www.instagram.com/reel/ABC/"
    _, _, kw = http.bul("POST", "api.buffer.com")[0]
    assert kw["headers"]["Authorization"] == f"Bearer {ANAHTAR_2}"


# ------------------------------------------------------------------ yayinla komutu: Buffer ya da kuyruk

SIMDI = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
SLOT = "2026-12-04T16:00:00Z"


class Sahte(list):
    cevap = None

    def __call__(self, video, baslik, aciklama, user, platform, **kw):
        self.append({"platform": platform, **kw})
        if self.cevap is not None:
            return self.cevap()
        return ortak.basari("instagram", post_id="buffer:BIG1", status="scheduled",
                            ek={"buffer_post_id": "BIG1", "due_at": SLOT, "hosting": "drive"})


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    monkeypatch.setattr(ortak, "simdi", lambda: SIMDI)
    sahte = Sahte()
    monkeypatch.setattr(ucretsiz_yayin, "upload_to_platform", sahte)
    sahte.durum = (({"id": IG_KANAL, "name": "aksam.dizisi"}, "bagli"))
    monkeypatch.setattr(buffer_instagram, "kanal_durumu", lambda profil: sahte.durum)
    video = tmp_path / "b093_final.mp4"
    video.write_bytes(b"v" * 64)
    sahte.video, sahte.tmp = video, tmp_path
    return sahte


def _kos(ortam, *ek):
    cikti = ortam.tmp / "sonuc.json"
    argv = ["yayinla", "--profil", "TheUnfinishedai", "--platform", "instagram", "--video", str(ortam.video),
            "--baslik", "Kanca | Bir Kez Olsun 93", "--ig-caption", "Kanca\n\n#dizi", "--ilk-yorum", "Sen olsan?",
            "--zaman", SLOT, "--kimlik", "bko:b093:ig", "--json-cikti", str(cikti), *ek]
    kod = komut.main(argv)
    return kod, json.loads(cikti.read_text(encoding="utf-8"))["platformlar"]["instagram"]


def test_komut_kanal_bagliysa_buffer_kuyruk_yok(ortam):
    kod, ig = _kos(ortam)
    assert kod == 0 and ig["durum"] == "scheduled" and ig["buffer_post_id"] == "BIG1" and ig["hosting"] == "drive"
    assert [c["platform"] for c in ortam] == ["instagram"]
    assert ortam[0]["yayin_secenekleri"]["zaman"] == SLOT and ortam[0]["first_comment"] == "Sen olsan?"
    assert kuyruk.isler() == []


def test_komut_kanal_bagli_degilse_kuyruga_duser_ve_uyarir(ortam):
    ortam.durum = (None, "Buffer'da 'aksam.dizisi' Instagram kanali yok")
    kod, ig = _kos(ortam)
    assert kod == 0 and ig["durum"] == "kuyrukta" and ortam == []
    assert "kanali hazir degil" in ig["uyarilar"][0] and "PC saatinde acik" in ig["uyarilar"][0]
    assert [k["tur"] for k in kuyruk.isler()] == ["ig_yayin"]


def test_komut_buffer_kesin_reddederse_kuyruga_belirsizse_hicbir_yere(ortam):
    ortam.cevap = lambda: None
    kod, ig = _kos(ortam)
    assert kod == 0 and ig["durum"] == "kuyrukta" and "zamanlamasi olmadi" in ig["uyarilar"][0]

    def _kayip():
        uploader._record_async_failure("instagram", "createPost cevabi yok", None, None)
        return None

    ortam.cevap = _kayip
    kod, ig = _kos(ortam, "--kimlik", "bko:b094:ig")
    assert kod == 1 and ig["durum"] == "belirsiz"
    assert len(kuyruk.isler()) == 1  # ikinci bolum kuyruga GIRMEDI (Buffer'da olusmus olabilir)


def test_komut_ig_buffer_yok_bayragi_dogrudan_kuyruk(ortam, monkeypatch):
    monkeypatch.setattr(buffer_instagram, "kanal_durumu", lambda p: (_ for _ in ()).throw(AssertionError("sorulmamali")))
    kod, ig = _kos(ortam, "--ig-buffer-yok")
    assert kod == 0 and ig["durum"] == "kuyrukta" and "uyarilar" not in ig and ortam == []


def test_komut_kuru_planda_buffer_yazar_istek_yok(ortam, monkeypatch):
    monkeypatch.setattr(buffer_instagram, "kanal_durumu", lambda p: (_ for _ in ()).throw(AssertionError("ag yok")))
    kod, ig = _kos(ortam, "--kuru")
    assert kod == 0 and ig["durum"] == "kuru" and ig["plan"].startswith("Buffer customScheduled (IG kanali aksam.dizisi")
    assert "ilk yorum bekcide" in ig["plan"]


def test_komut_kapak_ve_bayraklar_seceneklere_gecer(ortam):
    kapak = ortam.tmp / "kapak.jpg"
    kapak.write_bytes(b"\xff\xd8")
    _kos(ortam, "--ig-kapak-dosya", str(kapak), "--tiktok-kapak-dosya", str(kapak), "--kare-kapak-yok",
         "--tiktok-ilk-yorum-ekleme")
    sec = ortam[0]["yayin_secenekleri"]
    assert sec["ig_kapak_dosya"] == str(kapak.resolve()) and sec["tiktok_kapak_dosya"] == str(kapak.resolve())
    assert sec["kare_kapak"] is False and sec["tiktok_ilk_yorum_metne"] is False

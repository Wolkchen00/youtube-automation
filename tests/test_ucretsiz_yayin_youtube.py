"""Ucretsiz yol, YouTube: resumable videos.insert + kapak/oynatma listesi/ilk yorum.

Hicbir test aga cikmaz (tests/_sahte_http.py). Upload-Post'un yerine gecen yolun
cagirana verdigi sozlesme sinanir: basari = results.youtube.post_id, hata = None.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from core import uploader
from core import ucretsiz_yayin
from core.ucretsiz_yayin import ortak, youtube
from tests._sahte_http import SahteHTTP, SahteSaat, Yanit

KANAL = "UCCgbHTzYKYawUT6zEo0nlDg"  # AImagine (profil "Youtube")
OTURUM = "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&upload_id=XYZ"
GIZLI_YENILEME = "1//0refresh-token-ABCDEFGHIJKLMNOPQRSTUVWXYZ"
GIZLI_ISTEMCI = "GOCSPX-gizli-istemci-sirri"
ERISIM = "ya29.erisim-belirteci-1234567890"


def _belirtec(**ek):
    belirtec = {
        "client_id": "123-abc.apps.googleusercontent.com",
        "client_secret": GIZLI_ISTEMCI,
        "refresh_token": GIZLI_YENILEME,
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": list(youtube.KAPSAM),
    }
    belirtec.update(ek)
    return belirtec


@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    saat = SahteSaat()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setattr(ortak, "_UYU", saat.sleep)
    monkeypatch.setattr(ortak, "_SAAT", saat.monotonic)
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    monkeypatch.setattr(uploader, "channel_recent_titles", lambda u: set())
    monkeypatch.setenv("UCRETSIZ_YAYIN", "Youtube/youtube")
    monkeypatch.setenv("YT_YAYIN_TOKEN_AIMAGINE", json.dumps(_belirtec()))
    uploader._LAST_UPLOAD_FAILURES.clear()
    sahte.saat = saat
    return sahte


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "bolum.mp4"
    yol.write_bytes(b"v" * 1000)
    return yol


def _temel(http, kanal=KANAL, video_govdesi=None):
    http.ekle("POST", "oauth2.googleapis.com/token",
              Yanit(200, {"access_token": ERISIM, "expires_in": 3599}))
    http.ekle("GET", "/youtube/v3/channels",
              Yanit(200, {"items": [{"id": kanal, "snippet": {"title": "AImagine"}}]}))
    http.ekle("POST", "/upload/youtube/v3/videos", Yanit(200, {}, headers={"Location": OTURUM}))
    http.ekle("PUT", "upload_id=XYZ", Yanit(200, video_govdesi or {
        "id": "VID12345678", "status": {"uploadStatus": "uploaded", "privacyStatus": "public"}}))


def _yukle(video, **kw):
    secenek = kw.pop("yayin_secenekleri", None)
    return uploader.upload_to_platform(
        video, kw.pop("title", "Sliding over Petra"), kw.pop("description", "Aciklama #shorts"),
        user="Youtube", platform="youtube", tags=kw.pop("tags", "#fear #slide, petra"),
        first_comment=kw.pop("first_comment", ""), yayin_secenekleri=secenek, **kw)


def _insert_govdesi(http):
    return http.bul("POST", "/upload/youtube/v3/videos")[0][2]["json"]


def test_basarili_yukleme_upload_post_iskeletini_dondurur(http, video):
    _temel(http)
    sonuc = _yukle(video)

    assert sonuc["success"] is True
    assert sonuc["provider"] == "ucretsiz"
    assert sonuc["results"]["youtube"]["post_id"] == "VID12345678"
    assert sonuc["results"]["youtube"]["url"] == "https://www.youtube.com/watch?v=VID12345678"
    assert sonuc["video_id"] == "VID12345678"
    assert sonuc["status"] == "completed"
    govde = _insert_govdesi(http)
    assert govde["snippet"]["title"] == "Sliding over Petra"
    assert govde["snippet"]["tags"] == ["fear", "slide", "petra"]
    assert govde["status"]["privacyStatus"] == "public"
    assert govde["status"]["selfDeclaredMadeForKids"] is False
    assert "containsSyntheticMedia" not in govde["status"]  # bugunku davranis: gonderilmez
    assert "publishAt" not in govde["status"]
    # Oturum acma istegi resumable ve bayt boyutunu bildirir.
    _, url, kw = http.bul("POST", "/upload/youtube/v3/videos")[0]
    assert kw["params"]["uploadType"] == "resumable"
    assert kw["headers"]["X-Upload-Content-Length"] == "1000"
    assert kw["headers"]["Authorization"] == f"Bearer {ERISIM}"


def test_etiketler_hashtag_ve_virgul_bicimlerinden_ayrilir():
    assert youtube.etiketleri_ayir("#fear #slide #Fear") == ["fear", "slide"]
    assert youtube.etiketleri_ayir("a b, c ,d") == ["a b", "c", "d"]
    assert youtube.etiketleri_ayir(["#x", "y<z>"]) == ["x", "yz"]
    uzun = youtube.etiketleri_ayir(",".join(f"etiket{i:03d}" for i in range(200)))
    assert sum(len(t) for t in uzun) + len(uzun) - 1 <= 500


def test_zamanlama_private_publishAt_ve_ilk_yorum_ertelenir(http, video):
    _temel(http)
    zaman = (datetime.now(timezone.utc) + timedelta(days=1)).replace(microsecond=0)
    sonuc = _yukle(video, first_comment="Hangi sehir sirada?", yayin_secenekleri={
        "zaman": zaman.isoformat(), "cocuklara_yonelik": False, "yapay_zeka": True})

    govde = _insert_govdesi(http)
    assert govde["status"]["privacyStatus"] == "private"
    assert govde["status"]["publishAt"] == zaman.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    assert govde["status"]["containsSyntheticMedia"] is True
    assert sonuc["status"] == "scheduled"
    assert sonuc["results"]["youtube"]["publish_at"] == govde["status"]["publishAt"]
    assert not http.bul("POST", "/commentThreads")  # gizli videoya yorum yazilmaz
    assert "ertelendi" in sonuc["results"]["youtube"]["first_comment"]
    assert any("ilk yorum" in u for u in sonuc["warnings"])


def test_gecmis_zaman_hemen_herkese_acik_yayinlanir(http, video):
    _temel(http)
    gecmis = datetime.now(timezone.utc) - timedelta(hours=3)
    sonuc = _yukle(video, yayin_secenekleri={"zaman": gecmis.isoformat()})
    govde = _insert_govdesi(http)
    assert govde["status"]["privacyStatus"] == "public"
    assert "publishAt" not in govde["status"]
    assert sonuc["status"] == "completed"


def test_saat_dilimsiz_zaman_reddedilir_ve_istek_atilmaz(http, video):
    sonuc = _yukle(video, yayin_secenekleri={"zaman": "2026-12-01T19:00:00"})
    assert sonuc is None
    assert http.cagrilar == []


def test_kapak_oynatma_listesi_ve_ilk_yorum(http, video, tmp_path):
    _temel(http)
    kapak = tmp_path / "kapak.jpg"
    kapak.write_bytes(b"\xff\xd8jpeg")
    http.ekle("POST", "/thumbnails/set", Yanit(200, {"items": []}))
    http.ekle("POST", "/playlistItems", Yanit(200, {"id": "PLI1"}))
    http.ekle("POST", "/commentThreads", Yanit(200, {"id": "YORUM1"}))
    sonuc = _yukle(video, first_comment="Hangi sehir sirada?", yayin_secenekleri={
        "kapak": str(kapak), "oynatma_listesi": "PLabc"})

    giris = sonuc["results"]["youtube"]
    assert giris["thumbnail"] == "ok" and giris["playlist"] == "ok" and giris["first_comment"] == "ok"
    assert giris["first_comment_id"] == "YORUM1"
    _, _, kw = http.bul("POST", "/thumbnails/set")[0]
    assert kw["params"]["videoId"] == "VID12345678" and kw["headers"]["Content-Type"] == "image/jpeg"
    _, _, kw = http.bul("POST", "/playlistItems")[0]
    assert kw["json"]["snippet"]["playlistId"] == "PLabc"
    assert kw["json"]["snippet"]["resourceId"]["videoId"] == "VID12345678"
    _, _, kw = http.bul("POST", "/commentThreads")[0]
    assert kw["json"]["snippet"]["topLevelComment"]["snippet"]["textOriginal"] == "Hangi sehir sirada?"


def test_kapak_ve_yorum_hatasi_videoyu_kaybettirmez(http, video, tmp_path):
    _temel(http)
    kapak = tmp_path / "kapak.png"
    kapak.write_bytes(b"png")
    http.ekle("POST", "/thumbnails/set", Yanit(403, {"error": {"message": "not verified",
                                                                "errors": [{"reason": "forbidden"}]}}))
    http.ekle("POST", "/commentThreads", Yanit(403, {"error": {"message": "comments disabled",
                                                               "errors": [{"reason": "commentsDisabled"}]}}))
    sonuc = _yukle(video, first_comment="Selam", yayin_secenekleri={"kapak": str(kapak)})
    assert sonuc["results"]["youtube"]["post_id"] == "VID12345678"
    assert sonuc["results"]["youtube"]["thumbnail"].startswith("kapak eklenemedi")
    assert sonuc["results"]["youtube"]["first_comment"].startswith("ilk yorum yazilamadi")
    assert len(sonuc["warnings"]) == 2


def test_parcali_yukleme_308_ile_ilerler(http, video, monkeypatch):
    monkeypatch.setattr(youtube, "PARCA", 400)
    _temel(http)
    http.kurallar = [k for k in http.kurallar if k[0] != "PUT"]
    http.ekle("PUT", "upload_id=XYZ",
              Yanit(308, headers={"Range": "bytes=0-399"}),
              Yanit(308, headers={"Range": "bytes=0-799"}),
              Yanit(201, {"id": "VIDPARCA", "status": {"uploadStatus": "uploaded"}}))
    sonuc = _yukle(video)
    araliklar = [kw["headers"]["Content-Range"] for _, _, kw in http.bul("PUT", "upload_id=XYZ")]
    assert araliklar == ["bytes 0-399/1000", "bytes 400-799/1000", "bytes 800-999/1000"]
    assert sonuc["results"]["youtube"]["post_id"] == "VIDPARCA"


def test_gecici_hatada_kaldigi_yerden_devam_eder(http, video, monkeypatch):
    monkeypatch.setattr(youtube, "PARCA", 600)
    _temel(http)
    http.kurallar = [k for k in http.kurallar if k[0] != "PUT"]
    http.ekle("PUT", "upload_id=XYZ",
              Yanit(503, {"error": {"message": "backend"}}),          # 1. parca 503
              Yanit(308, headers={"Range": "bytes=0-299"}),           # durum sorgusu: 300 bayt var
              Yanit(308, headers={"Range": "bytes=0-899"}),           # 300'den devam
              Yanit(200, {"id": "VIDDEVAM", "status": {"uploadStatus": "uploaded"}}))
    sonuc = _yukle(video)
    araliklar = [kw["headers"]["Content-Range"] for _, _, kw in http.bul("PUT", "upload_id=XYZ")]
    assert araliklar == ["bytes 0-599/1000", "bytes */1000", "bytes 300-899/1000", "bytes 900-999/1000"]
    assert sonuc["results"]["youtube"]["post_id"] == "VIDDEVAM"
    assert http.saat.uykular  # bekleyerek devam etti


def test_401_bir_kez_yenileyip_tekrar_dener(http, video):
    _temel(http)
    http.kurallar = [k for k in http.kurallar if "channels" not in k[1]]
    http.ekle("GET", "/youtube/v3/channels",
              Yanit(401, {"error": {"message": "expired"}}),
              Yanit(200, {"items": [{"id": KANAL, "snippet": {"title": "AImagine"}}]}))
    sonuc = _yukle(video)
    assert sonuc["results"]["youtube"]["post_id"] == "VID12345678"
    assert len(http.bul("POST", "oauth2.googleapis.com/token")) == 2


def test_kota_dolunca_yeniden_denemeden_None(http, video):
    _temel(http)
    http.kurallar = [k for k in http.kurallar if "/upload/youtube/v3/videos" not in k[1]]
    http.ekle("POST", "/upload/youtube/v3/videos", Yanit(403, {"error": {
        "message": "The request cannot be completed because you have exceeded your quota.",
        "errors": [{"reason": "quotaExceeded"}]}}))
    assert _yukle(video) is None
    assert len(http.bul("POST", "/upload/youtube/v3/videos")) == 1
    assert not http.bul("PUT", "upload_id")
    assert uploader.pop_upload_failure("youtube") is None  # kesin hata: bekleyen DEGIL


def test_yanlis_kanal_belirteci_ile_yukleme_yapilmaz(http, video, caplog):
    _temel(http, kanal="UC_BASKA_KANAL_000000000")
    with caplog.at_level(logging.ERROR):
        assert _yukle(video) is None
    assert not http.bul("POST", "/upload/youtube/v3/videos")
    assert "YANLIS KANAL" in caplog.text


def test_reddedilen_video_basari_sayilmaz(http, video):
    _temel(http, video_govdesi={"id": "VIDRED", "status": {"uploadStatus": "rejected",
                                                           "rejectionReason": "duplicate"}})
    assert _yukle(video) is None


def test_izin_dusmusse_anlasilir_hata_ve_gizli_deger_loga_dusmez(http, video, caplog):
    http.ekle("POST", "oauth2.googleapis.com/token", Yanit(400, {
        "error": "invalid_grant", "error_description": f"Token {GIZLI_YENILEME} has been expired"}))
    with caplog.at_level(logging.DEBUG):
        assert _yukle(video) is None
    assert "invalid_grant" in caplog.text
    assert GIZLI_YENILEME not in caplog.text
    assert GIZLI_ISTEMCI not in caplog.text


def test_yalniz_okuma_izinli_belirtec_reddedilir(http, video, monkeypatch, caplog):
    monkeypatch.setenv("YT_YAYIN_TOKEN_AIMAGINE", json.dumps(_belirtec(scopes=[
        "https://www.googleapis.com/auth/yt-analytics.readonly",
        "https://www.googleapis.com/auth/youtube.readonly"])))
    with caplog.at_level(logging.ERROR):
        assert _yukle(video) is None
    assert http.cagrilar == []
    assert "yalniz okuma" in caplog.text


def test_belirtec_yoksa_istek_atilmaz(http, video, monkeypatch, tmp_path):
    monkeypatch.delenv("YT_YAYIN_TOKEN_AIMAGINE")
    from core.ucretsiz_yayin import profiller
    monkeypatch.setattr(profiller, "SECRETS_DIR", tmp_path / "yok")
    assert _yukle(video) is None
    assert http.cagrilar == []


def test_mukerrer_baslik_kapisi_ucretsiz_yolda_da_calisir(http, video, monkeypatch):
    monkeypatch.setattr(uploader, "channel_recent_titles",
                        lambda u: {uploader.normalize_title("Sliding over Petra")})
    assert _yukle(video) is None
    assert http.cagrilar == []
    _temel(http)
    assert _yukle(video, allow_duplicate_title=True)["results"]["youtube"]["post_id"] == "VID12345678"


def test_baslik_100_haneye_kirpilir_ve_aciklik_isaretleri_temizlenir(http, video):
    _temel(http)
    _yukle(video, title="<b>" + "x" * 150, description="a < b > c")
    govde = _insert_govdesi(http)
    assert len(govde["snippet"]["title"]) <= 100 and "<" not in govde["snippet"]["title"]
    assert govde["snippet"]["description"] == "a  b  c"


def test_maskele_bilinen_kaliplari_gizler():
    ortak.gizli_kaydet("cok-gizli-deger-12345")
    metin = ortak.maskele("x cok-gizli-deger-12345 access_token=EAAbcdefghij Bearer ya29.abcdefghijk "
                          "GOCSPX-sirsir 1//0abcdefghijklmnopqrstuvwxyz")
    for parca in ("cok-gizli-deger", "EAAbcdef", "ya29.abc", "GOCSPX-sir", "1//0abc"):
        assert parca not in metin


def test_secenek_adi_yanlissa_istek_atilmaz(http, video):
    assert _yukle(video, yayin_secenekleri={"zamann": "2026-12-01T19:00:00Z"}) is None
    assert http.cagrilar == []
    assert ucretsiz_yayin.YayinSecenekleri.coz({"kapak": "a.jpg"}).kapak == "a.jpg"


# ------------------------------------------------------------------ faz 2: bekci yardimcilari

def _oturum(http):
    http.ekle("POST", "oauth2.googleapis.com/token", Yanit(200, {"access_token": ERISIM, "expires_in": 3599}))
    return youtube.Oturum(_belirtec())


def test_video_durumu_ve_silinmis_video(http):
    oturum = _oturum(http)
    http.ekle("GET", "/youtube/v3/videos", Yanit(200, {"items": [{"id": "V1", "status": {
        "privacyStatus": "private", "publishAt": "2026-11-27T16:00:00Z"}}]}), Yanit(200, {"items": []}))
    assert youtube.video_durumu(oturum, "V1")["privacyStatus"] == "private"
    assert youtube.video_durumu(oturum, "V1") is None


def test_kendi_yorumu_kanal_ve_metinle_eslesir_sayfalar(http):
    oturum = _oturum(http)

    def _yorum(yid, kanal, metin):
        return {"id": yid, "snippet": {"topLevelComment": {"id": yid, "snippet": {
            "authorChannelId": {"value": kanal}, "textOriginal": metin}}}}

    http.ekle("GET", "/youtube/v3/commentThreads",
              Yanit(200, {"items": [_yorum("A", "UCbaska", "Sen olsan?")], "nextPageToken": "S2"}),
              Yanit(200, {"items": [_yorum("B", KANAL, "Sen  olsan?")]}))
    assert youtube.kendi_yorumu(oturum, "V1", KANAL, "Sen olsan?") == "B"
    ikinci = http.bul("GET", "/youtube/v3/commentThreads")[1][2]["params"]
    assert ikinci["pageToken"] == "S2" and ikinci["videoId"] == "V1"

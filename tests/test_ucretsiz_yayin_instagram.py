"""Ucretsiz yol, Instagram: kap -> yoklama -> media_publish -> link -> ilk yorum.

Hicbir test aga cikmaz. Barindirma (herkese acik adres) ayri sinanir; burada sabit
adres ureten saplama kullanilir.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

import pytest

from core import uploader
from core.ucretsiz_yayin import barindirma, instagram, ortak
from tests._sahte_http import SahteHTTP, SahteSaat, Yanit

IG_ANAHTAR = "IGAAgizli-instagram-anahtari-0123456789abcdef"
HESAP = "17841400000000001"


@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    saat = SahteSaat()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setattr(ortak, "_UYU", saat.sleep)
    monkeypatch.setattr(ortak, "_SAAT", saat.monotonic)
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    monkeypatch.setattr(instagram, "ig_kopya", lambda dosya, gecici: dosya)
    sahte.adresler = [("https://depo.ornek/v1.mp4", "kie"), ("https://depo2.ornek/v2.mp4", "uguu")]
    monkeypatch.setattr(barindirma, "adresler", lambda *a, **k: iter(list(sahte.adresler)))
    monkeypatch.setenv("UCRETSIZ_YAYIN", "galacticexperimet/instagram")
    monkeypatch.setenv("IG_YAYIN_TOKEN_GALACTIC_EXPERIMENT", IG_ANAHTAR)
    uploader._LAST_UPLOAD_FAILURES.clear()
    sahte.saat = saat
    return sahte


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "reel.mp4"
    yol.write_bytes(b"r" * 500)
    return yol


def _temel(http, kullanici="galacticexperiment", kap_durumlari=("IN_PROGRESS", "FINISHED"), taban="v23.0"):
    http.ekle("GET", "/me", Yanit(200, {"user_id": HESAP, "username": kullanici,
                                         "account_type": "MEDIA_CREATOR"}))
    http.ekle("POST", f"{taban}/{HESAP}/media$", Yanit(200, {"id": "KAP1"}), Yanit(200, {"id": "KAP2"}))
    http.ekle("GET", f"{taban}/KAP", *[Yanit(200, {"status_code": d, "status": d}) for d in kap_durumlari])
    http.ekle("POST", f"{taban}/{HESAP}/media_publish", Yanit(200, {"id": "MEDYA9"}))
    http.ekle("GET", f"{taban}/MEDYA9", Yanit(200, {"permalink": "https://www.instagram.com/reel/ABC/",
                                                     "timestamp": "2026-11-25T20:00:00+0000"}))


def _paylas(video, **kw):
    return uploader.upload_to_platform(
        video, kw.pop("title", "Into the fog #shorts"), "aciklama", user="galacticexperimet",
        platform="instagram", social_caption=kw.pop("social_caption", ""),
        first_comment=kw.pop("first_comment", ""), yayin_secenekleri=kw.pop("yayin_secenekleri", None))


def test_basarili_reel_upload_post_iskeleti(http, video):
    _temel(http)
    caption = "Uzun caption\n\n#a #b #c #d #e #f #g"
    sonuc = _paylas(video, social_caption=caption)

    giris = sonuc["results"]["instagram"]
    assert giris["post_id"] == "MEDYA9" and giris["platform_post_id"] == "MEDYA9"
    assert giris["post_url"] == "https://www.instagram.com/reel/ABC/"
    assert sonuc["_async_confirmation"]["platform"] == "instagram"
    _, _, kw = http.bul("POST", f"{HESAP}/media$")[0]
    veri = kw["data"]
    assert veri["media_type"] == "REELS" and veri["share_to_feed"] == "true"
    assert veri["video_url"] == "https://depo.ornek/v1.mp4"
    assert veri["caption"] == uploader.cap_instagram_hashtags(caption)
    assert veri["caption"].count("#") == 5  # etiket tavani Upload-Post yoluyla ayni
    assert veri["access_token"] == IG_ANAHTAR  # POST'ta govdede, adreste degil


def test_deneme_reels_v27_ile_ve_share_to_feed_olmadan(http, video):
    _temel(http, taban="v27.0")
    sonuc = _paylas(video, yayin_secenekleri={"ig_deneme": True, "ig_kapak_ms": 1500,
                                              "ig_kullanici_etiketleri": ["@aksam.dizisi"]})
    _, url, kw = http.bul("POST", f"{HESAP}/media$")[0]
    assert "graph.instagram.com/v27.0/" in url
    veri = kw["data"]
    assert "share_to_feed" not in veri
    assert json.loads(veri["trial_params"]) == {"graduation_strategy": "SS_PERFORMANCE"}
    assert veri["thumb_offset"] == "1500"
    assert json.loads(veri["user_tags"]) == [{"username": "aksam.dizisi"}]
    assert http.bul("POST", "v27.0/" + HESAP + "/media_publish")
    assert sonuc["results"]["instagram"]["trial"] == "SS_PERFORMANCE"


def test_manuel_deneme_stratejisi_ve_gecersiz_deger():
    sec = type("S", (), {"ig_akisa_paylas": True, "ig_deneme": "manual", "ig_kapak_url": None,
                         "ig_kapak_ms": None, "ig_kullanici_etiketleri": (), "ig_ortak_hesaplar": ()})
    assert json.loads(instagram.kap_verisi("https://x/v.mp4", "c", sec)["trial_params"]) == {
        "graduation_strategy": "MANUAL"}
    sec.ig_deneme = "HEPSINE"
    with pytest.raises(ortak.YayinHatasi):
        instagram.kap_verisi("https://x/v.mp4", "c", sec)


def test_ilk_yorum_comments_kenarina_yazilir(http, video):
    _temel(http)
    http.ekle("POST", "MEDYA9/comments", Yanit(200, {"id": "YORUM5"}))
    sonuc = _paylas(video, first_comment="Hangi gezegen sirada?")
    _, _, kw = http.bul("POST", "MEDYA9/comments")[0]
    assert kw["data"]["message"] == "Hangi gezegen sirada?"
    assert sonuc["results"]["instagram"]["first_comment_id"] == "YORUM5"


def test_ilk_yorum_hatasi_gonderiyi_dusurmez(http, video):
    _temel(http)
    http.ekle("POST", "MEDYA9/comments", Yanit(403, {"error": {"message": "permission", "code": 10}}))
    sonuc = _paylas(video, first_comment="Selam")
    assert sonuc["results"]["instagram"]["post_id"] == "MEDYA9"
    assert "yazilamadi" in sonuc["results"]["instagram"]["first_comment"]


def test_kap_error_olursa_siradaki_barindirmayla_bir_kez_daha(http, video):
    _temel(http, kap_durumlari=("ERROR", "FINISHED"))
    sonuc = _paylas(video)
    kaplar = http.bul("POST", f"{HESAP}/media$")
    assert [kw["data"]["video_url"] for _, _, kw in kaplar] == [
        "https://depo.ornek/v1.mp4", "https://depo2.ornek/v2.mp4"]
    assert sonuc["results"]["instagram"]["hosting"] == "uguu"
    _, _, kw = http.bul("POST", "media_publish")[0]
    assert kw["data"]["creation_id"] == "KAP2"


def test_kap_hic_bitmezse_None_ve_yayin_yok(http, video):
    _temel(http, kap_durumlari=("IN_PROGRESS",))
    assert _paylas(video) is None
    assert not http.bul("POST", "media_publish")
    assert sum(http.saat.uykular) >= instagram.AZAMI_BEKLEME_SN


def test_media_publish_cevabi_kaybolursa_bekleyen_kayit_yeniden_gonderim_yok(http, video):
    _temel(http)
    http.kurallar = [k for k in http.kurallar if "media_publish" not in k[1]]
    http.ekle("POST", "media_publish", ortak.AgHatasi("ReadTimeout"))
    assert _paylas(video) is None
    tani = uploader.pop_upload_failure("instagram")
    assert tani["async"] is True
    assert tani["request_id"] == "ig:galacticexperimet:KAP1"


def test_mutabakat_kap_durumuna_bakar(http):
    http.ekle("GET", "v23.0/KAP1", Yanit(200, {"status_code": "PUBLISHED"}))
    sonuc, _, govde = uploader.reconcile_async_upload("instagram", request_id="ig:galacticexperimet:KAP1")
    assert sonuc == "success"
    assert govde["results"]["instagram"]["post_id"] == "ig-container:KAP1"
    http.kurallar.clear()
    http.ekle("GET", "v23.0/KAP1", Yanit(200, {"status_code": "FINISHED"}))
    assert uploader.reconcile_async_upload("instagram", request_id="ig:galacticexperimet:KAP1")[0] == "failure"
    http.kurallar.clear()
    http.ekle("GET", "v23.0/KAP1", ortak.AgHatasi("koptu"))
    assert uploader.reconcile_async_upload("instagram", request_id="ig:galacticexperimet:KAP1")[0] == "pending"


def test_ileri_tarihli_zaman_reddedilir(http, video):
    yarin = datetime.now(timezone.utc) + timedelta(days=1)
    assert _paylas(video, yayin_secenekleri={"zaman": yarin.isoformat()}) is None
    assert http.cagrilar == []


def test_yanlis_hesap_anahtari_ile_paylasilmaz(http, video, caplog):
    _temel(http, kullanici="baska.hesap")
    with caplog.at_level(logging.ERROR):
        assert _paylas(video) is None
    assert not http.bul("POST", "/media$")
    assert "YANLIS HESAP" in caplog.text


def test_hata_metninde_anahtar_gorunmez(http, video, caplog):
    http.ekle("GET", "/me", ortak.AgHatasi(
        ortak.maskele(f"ConnectionError: https://graph.instagram.com/v23.0/me?access_token={IG_ANAHTAR}")))
    with caplog.at_level(logging.DEBUG):
        assert _paylas(video) is None
    assert IG_ANAHTAR not in caplog.text
    http.kurallar.clear()
    http.ekle("GET", "/me", Yanit(400, {"error": {"message": f"Invalid token {IG_ANAHTAR}", "code": 190}}))
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        assert _paylas(video) is None
    assert IG_ANAHTAR not in caplog.text and "Invalid token" in caplog.text


def test_istek_gecidi_ag_hatasini_maskeler(monkeypatch):
    import requests

    def _patla(*a, **k):
        raise requests.ConnectionError(f"Max retries: /me?access_token={IG_ANAHTAR}&x=1")

    monkeypatch.setattr(ortak, "_gonder", _patla)
    with pytest.raises(ortak.AgHatasi) as bilgi:
        ortak.istek("GET", "https://graph.instagram.com/v23.0/me")
    assert IG_ANAHTAR not in str(bilgi.value)
    assert bilgi.value.__cause__ is None and bilgi.value.__suppress_context__


def test_anahtar_yoksa_istek_atilmaz(http, video, monkeypatch, tmp_path):
    monkeypatch.delenv("IG_YAYIN_TOKEN_GALACTIC_EXPERIMENT")
    from core.ucretsiz_yayin import profiller
    monkeypatch.setattr(profiller, "SECRETS_DIR", tmp_path / "yok")
    assert _paylas(video) is None
    assert http.cagrilar == []


def test_reels_uyum_kontrolu():
    iyi = {"streams": [{"codec_type": "video", "codec_name": "h264", "pix_fmt": "yuv420p",
                        "avg_frame_rate": "24/1"},
                       {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100"}]}
    assert instagram.uyumlu_mu(iyi)
    kotu_ses = json.loads(json.dumps(iyi))
    kotu_ses["streams"][1]["sample_rate"] = "96000"
    assert not instagram.uyumlu_mu(kotu_ses)
    hevc = json.loads(json.dumps(iyi))
    hevc["streams"][0]["codec_name"] = "hevc"
    assert not instagram.uyumlu_mu(hevc)
    hizli = json.loads(json.dumps(iyi))
    hizli["streams"][0]["avg_frame_rate"] = "120/1"
    assert not instagram.uyumlu_mu(hizli)


# ------------------------------------------------------------------ faz 2: kapak dosyasi, mutabakat yardimcisi

def test_kapak_dosyasi_yayin_aninda_barindirilip_cover_url_olur(http, video, tmp_path, monkeypatch):
    _temel(http)
    kapak = tmp_path / "kapak.jpg"
    kapak.write_bytes(b"\xff\xd8jpeg")
    gelen = []
    monkeypatch.setattr(barindirma, "gorsel_adresi", lambda d: gelen.append(str(d)) or "https://depo.ornek/k.jpg")
    _paylas(video, yayin_secenekleri={"ig_kapak_dosya": str(kapak)})
    _, _, kw = http.bul("POST", f"{HESAP}/media$")[0]
    assert kw["data"]["cover_url"] == "https://depo.ornek/k.jpg" and gelen == [str(kapak)]


def test_kapak_barindirilamazsa_kapaksiz_paylasilir_ve_uyari(http, video, tmp_path, monkeypatch):
    _temel(http)
    monkeypatch.setattr(barindirma, "gorsel_adresi", lambda d: None)
    sonuc = _paylas(video, yayin_secenekleri={"ig_kapak_dosya": str(tmp_path / "yok.jpg")})
    _, _, kw = http.bul("POST", f"{HESAP}/media$")[0]
    assert "cover_url" not in kw["data"]
    assert any("kapak" in u for u in sonuc["warnings"])


def test_gorsel_adresi_kie_sonra_catbox_resim_turuyle(tmp_path, monkeypatch):
    sahte = SahteHTTP()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    kapak = tmp_path / "k.png"
    kapak.write_bytes(b"png")
    monkeypatch.setattr(barindirma, "_kie", lambda d: None)
    sahte.ekle("POST", "catbox.moe/user/api.php", Yanit(200, text="https://files.catbox.moe/k.png"))
    sahte.ekle("GET", "files.catbox.moe/k.png", Yanit(200, text="", headers={"Content-Type": "image/png"}))
    assert barindirma.gorsel_adresi(kapak) == "https://files.catbox.moe/k.png"
    _, _, kw = sahte.bul("POST", "catbox.moe")[0]
    assert kw["files"]["fileToUpload"][2] == "image/png"


def test_caption_ile_bul_zaman_ve_metin_eslesir(http):
    http.ekle("GET", "v23.0/me/media", Yanit(200, {"data": [
        {"id": "ESKI", "caption": "Kanca  \n\n#dizi", "timestamp": "2026-11-26T10:00:00+0000"},
        {"id": "YENI", "caption": "Kanca\n\n#dizi", "timestamp": "2026-11-27T16:01:00+0000"}]}))
    sonra = datetime(2026, 11, 27, 15, 55, tzinfo=timezone.utc)
    assert instagram.caption_ile_bul(IG_ANAHTAR, "Kanca \n\n #dizi", sonra)["id"] == "YENI"
    assert instagram.caption_ile_bul(IG_ANAHTAR, "baska metin", sonra) is None

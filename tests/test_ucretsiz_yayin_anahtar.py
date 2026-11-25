"""Ucretsiz yol: anahtar (UCRETSIZ_YAYIN), cagiran uyumu ve barindirma.

1. Anahtar yokken davranis bugunku Upload-Post yoluyla AYNI (ucretsiz yol hic cagrilmaz).
2. Ucretsiz yolun basari yaniti, bugunku okuyucularin kimlik cikaricilarindan gecer:
   series_runner._publish_identifier / _append_publish_registry, scripts/kosu_sonucu_yaz,
   AImagine-Fear/defter.yayin_kimligi.
3. Bekleyen-is mutabakati kimligin sahibine gider (ucretsiz kimlik Upload-Post'a sorulmaz).
4. Barindirma sirasi, omur filtresi ve okunamayan adresin atlanmasi.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import timedelta
from pathlib import Path
from unittest import mock

import pytest

from core import uploader
from core import ucretsiz_yayin
from core.ucretsiz_yayin import barindirma, ortak
from series import series_runner
from tests._sahte_http import SahteHTTP, Yanit

KOK = Path(__file__).resolve().parent.parent


def _modul(yol: Path, ad: str):
    spec = importlib.util.spec_from_file_location(ad, yol)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "v.mp4"
    yol.write_bytes(b"0" * 10)
    return yol


# ------------------------------------------------------------------ 1. anahtar

@pytest.mark.parametrize("deger", ["", "0", "kapali", "upload-post", "OFF"])
def test_anahtar_kapaliyken_hicbir_profil_secilmez(monkeypatch, deger):
    monkeypatch.setenv("UCRETSIZ_YAYIN", deger)
    for profil in ("Youtube", "shad0wedhistory", "galacticexperimet", "TheUnfinishedai"):
        for platform in ucretsiz_yayin.PLATFORMLAR:
            assert not ucretsiz_yayin.secili_mi(profil, platform)


def test_anahtar_profil_kanal_ve_platform_bazli(monkeypatch):
    monkeypatch.setenv("UCRETSIZ_YAYIN", "aimagine/tiktok, galacticexperiment , */instagram")
    assert ucretsiz_yayin.secili_mi("Youtube", "tiktok")
    assert not ucretsiz_yayin.secili_mi("Youtube", "youtube")
    assert ucretsiz_yayin.secili_mi("Youtube", "instagram")          # */instagram
    assert ucretsiz_yayin.secili_mi("galacticexperimet", "youtube")  # takma ad -> gercek profil
    assert ucretsiz_yayin.secili_mi("shad0wedhistory", "instagram")
    assert not ucretsiz_yayin.secili_mi("shad0wedhistory", "tiktok")
    monkeypatch.setenv("UCRETSIZ_YAYIN", "*")
    assert all(ucretsiz_yayin.secili_mi("sentinalihsandaily", p) for p in ucretsiz_yayin.PLATFORMLAR)


def test_anahtar_yokken_upload_post_yolu_aynen_calisir(monkeypatch, video):
    monkeypatch.delenv("UCRETSIZ_YAYIN", raising=False)
    monkeypatch.setattr(uploader, "UPLOAD_POST_API_KEY", "test-key")
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    monkeypatch.setattr(uploader, "channel_recent_titles", lambda u: set())
    monkeypatch.setattr(ucretsiz_yayin, "upload_to_platform",
                        mock.Mock(side_effect=AssertionError("ucretsiz yol cagrilmamaliydi")))
    gonderilen = {}

    class _Y:
        status_code = 200
        content = b"x"

        def json(self):
            return {"success": True, "results": {"youtube": {"success": True, "post_id": "UPVID"}}}

    def _post(url, **kw):
        gonderilen["url"] = url
        gonderilen["data"] = dict(kw["data"])
        return _Y()

    monkeypatch.setattr(uploader.requests, "post", _post)
    sonuc = uploader.upload_to_platform(video, "Baslik", "Aciklama", user="Youtube", platform="youtube",
                                        yayin_secenekleri={"kapak": "yok-sayilir.jpg"})
    assert gonderilen["url"] == uploader.UPLOAD_POST_URL
    assert gonderilen["data"]["user"] == "Youtube"
    assert sonuc["results"]["youtube"]["post_id"] == "UPVID"
    assert ucretsiz_yayin.upload_to_platform.call_count == 0


def test_anahtar_acikken_upload_post_anahtari_olmasa_da_ucretsiz_yol_calisir(monkeypatch, video):
    monkeypatch.setenv("UCRETSIZ_YAYIN", "Youtube")
    monkeypatch.setattr(uploader, "UPLOAD_POST_API_KEY", "")
    cagri = mock.Mock(return_value={"success": True})
    monkeypatch.setattr(ucretsiz_yayin, "upload_to_platform", cagri)
    monkeypatch.setattr(uploader.requests, "post", mock.Mock(side_effect=AssertionError("Upload-Post'a gidildi")))
    assert uploader.upload_to_platform(video, "B", "A", user="Youtube", platform="instagram",
                                       social_caption="C", first_comment="Y") == {"success": True}
    args, kwargs = cagri.call_args
    assert args[:4] == (video, "B", "A", "Youtube") and args[4] == "instagram"
    assert args[7] == "C" and args[8] == "Y"
    assert kwargs == {"yayin_secenekleri": None}


def test_tanimsiz_profil_ve_bilinmeyen_platform_None(monkeypatch, video):
    monkeypatch.setenv("UCRETSIZ_YAYIN", "*")
    assert uploader.upload_to_platform(video, "B", "A", user="bilinmeyen", platform="youtube") is None
    assert uploader.upload_to_platform(video, "B", "A", user="Youtube", platform="facebook") is None


# ------------------------------------------------------------------ 2. cagiran uyumu

def _yt():
    return ortak.basari("youtube", post_id="VIDABC", url="https://www.youtube.com/watch?v=VIDABC",
                        ek={"video_id": "VIDABC"}, ust={"video_id": "VIDABC"})


def _ig():
    return ortak.basari("instagram", post_id="1789", url="https://www.instagram.com/reel/X/",
                        ek={"platform_post_id": "1789"})


def _tt_zamanli():
    return ortak.basari("tiktok", post_id="buffer:BP2", status="scheduled", ek={"buffer_post_id": "BP2"})


def test_series_runner_kimlik_ve_registry(tmp_path, monkeypatch):
    assert series_runner._publish_identifier(_yt(), "youtube") == "VIDABC"
    assert series_runner._publish_identifier(_ig(), "instagram") == "1789"
    assert series_runner._publish_identifier(_tt_zamanli(), "tiktok") == "buffer:BP2"
    monkeypatch.setattr("series.bible.data_dir", lambda slug: tmp_path)
    series_runner._append_publish_registry("fixture", 7, "Alt", {
        "youtube": _yt(), "instagram": _ig(), "tiktok": _tt_zamanli()})
    kayit = json.loads((tmp_path / "published.json").read_text(encoding="utf-8"))[-1]
    assert kayit["results"] == {"youtube": "VIDABC", "instagram": "1789", "tiktok": "buffer:BP2"}
    assert kayit["post_urls"] == {"youtube": "https://www.youtube.com/watch?v=VIDABC",
                                  "instagram": "https://www.instagram.com/reel/X/"}
    assert "results_raw" not in kayit


def test_kosu_sonucu_yaz_iki_bicimden_youtube_kimligini_okur(tmp_path):
    kosu = _modul(KOK / "scripts" / "kosu_sonucu_yaz.py", "kosu_sonucu_yaz_ucretsiz")
    assert kosu._youtube_id({"youtube": _yt()}) == "VIDABC"          # fear-slide yayin.jsonl bicimi
    assert kosu._youtube_id({"youtube": "VIDABC"}) == "VIDABC"       # seri published.json bicimi


def test_aimagine_defteri_kimligi_okur():
    sys.path.insert(0, str(KOK / "AImagine-Fear"))
    try:
        defter = _modul(KOK / "AImagine-Fear" / "defter.py", "aimagine_defter_ucretsiz")
    finally:
        sys.path.remove(str(KOK / "AImagine-Fear"))
    assert defter.yayin_kimligi(_yt()) == "VIDABC"
    kayit = {"results": {"youtube": _yt()}}
    assert defter.kullanildi_mi(kayit) is True
    assert defter.yayin_kimligi(None) is None  # basarisiz yayin = None (kapi acilmaz)


def test_publish_video_registry_ust_duzey_video_id(tmp_path, monkeypatch):
    monkeypatch.setattr("core.config.PROJECT_ROOT", tmp_path)
    uploader._register_video("aimagine", "Baslik", _yt())
    kayit = json.loads((tmp_path / "logs" / "video_registry.json").read_text(encoding="utf-8"))
    assert kayit[-1]["youtube_video_id"] == "VIDABC"


def test_series_runner_publish_part_ucretsiz_yoldan(tmp_path, monkeypatch):
    """Seri kosucusu hic degismeden ucretsiz yolu kullanir; zorunlu platformlar dogrulanir."""
    monkeypatch.setenv("UCRETSIZ_YAYIN", "galacticexperimet")
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    monkeypatch.setattr(uploader, "channel_recent_titles", lambda u: set())
    from core.ucretsiz_yayin import instagram, tiktok_buffer, youtube
    monkeypatch.setattr(youtube, "yayinla", lambda *a, **k: _yt())
    monkeypatch.setattr(instagram, "yayinla", lambda *a, **k: _ig())
    monkeypatch.setattr(tiktok_buffer, "yayinla", lambda *a, **k: ortak.basari(
        "tiktok", post_id="771", url="https://www.tiktok.com/@g/video/771"))
    monkeypatch.setattr("series.bible.data_dir", lambda slug: tmp_path)
    monkeypatch.setattr("series.bible.episode_dir", lambda s, n: tmp_path / "yok")
    meta = mock.MagicMock()
    meta.title_for.return_value = "Title"
    meta.description_for.return_value = "Desc"
    meta.hashtags = "#a"
    meta.upload_profile = "galacticexperimet"
    meta.slug = "fixture"
    meta.platforms = ["youtube", "instagram", "tiktok"]
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0")
    ok = series_runner._publish_part(meta, 5, video, "")
    assert ok == ["youtube", "instagram", "tiktok"]
    kayit = json.loads((tmp_path / "published.json").read_text(encoding="utf-8"))[-1]
    assert kayit["results"] == {"youtube": "VIDABC", "instagram": "1789", "tiktok": "771"}


def test_series_runner_bekleyen_ucretsiz_is_telafi_turunda_yeniden_gonderilmez(tmp_path, monkeypatch):
    monkeypatch.setenv("UCRETSIZ_YAYIN", "galacticexperimet/tiktok")
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    from core.ucretsiz_yayin import tiktok_buffer
    gonderim = []

    def _tt(*a, **k):
        gonderim.append(1)
        ortak.bekleyen_kaydet("tiktok", "kuyrukta", "buffer:galacticexperimet:BP9")
        return None

    monkeypatch.setattr(tiktok_buffer, "yayinla", _tt)
    monkeypatch.setattr(series_runner, "_series_alert", mock.Mock())
    monkeypatch.setattr(series_runner.time, "sleep", mock.Mock(side_effect=AssertionError("telafi turu")))
    monkeypatch.setattr("series.bible.episode_dir", lambda s, n: tmp_path / "yok")
    meta = mock.MagicMock()
    meta.title_for.return_value = "T"
    meta.description_for.return_value = "D"
    meta.hashtags = ""
    meta.upload_profile = "galacticexperimet"
    meta.slug = "fixture"
    meta.platforms = ["tiktok"]
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0")
    assert series_runner._publish_part(meta, 5, video, "") == []
    assert gonderim == [1]
    alarm = series_runner._series_alert.call_args[0][1]
    assert "buffer:galacticexperimet:BP9" in alarm


# ------------------------------------------------------------------ 3. mutabakat yonlendirmesi

def test_upload_post_kimligi_upload_post_yoluna_gider(monkeypatch):
    monkeypatch.setattr(uploader, "UPLOAD_POST_API_KEY", "")
    assert uploader.reconcile_async_upload("tiktok", request_id="e8e8d371f3ee") == (
        "pending", "UPLOAD_POST_API_KEY tanimsiz", None)
    assert ucretsiz_yayin.sahiplenir("buffer:Youtube:1") and ucretsiz_yayin.sahiplenir("ig:Youtube:2")
    assert not ucretsiz_yayin.sahiplenir("e8e8d371f3ee") and not ucretsiz_yayin.sahiplenir(None)


def test_bozuk_ucretsiz_kimlik_pending_doner():
    assert uploader.reconcile_async_upload("tiktok", request_id="buffer:")[0] == "pending"
    assert uploader.reconcile_async_upload("tiktok", request_id="buffer:bilinmeyen:1")[0] == "pending"


# ------------------------------------------------------------------ 4. barindirma

@pytest.fixture
def depo(monkeypatch):
    sahte = SahteHTTP()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    return sahte


def test_barindirma_sirasi_ve_okunamayan_adres_atlanir(depo, video, monkeypatch):
    monkeypatch.setattr(barindirma, "_kie", lambda d: "https://tempfile.kie.ornek/v.mp4")
    depo.ekle("GET", "tempfile.kie.ornek", Yanit(200, text="<html>hata</html>",
                                                 headers={"Content-Type": "text/html"}))
    depo.ekle("POST", "uguu.se/upload", Yanit(200, {"files": [{"url": "https://u.uguu.se/abc.mp4"}]}))
    depo.ekle("GET", "u.uguu.se/abc.mp4", Yanit(206, text="", headers={"Content-Type": "video/mp4"}))
    adres, servis = next(barindirma.adresler(video))
    assert (adres, servis) == ("https://u.uguu.se/abc.mp4", "uguu")
    _, _, kw = depo.bul("GET", "u.uguu.se")[0]
    assert kw["headers"]["Range"] == "bytes=0-1023"


def test_barindirma_omur_filtresi_uzun_zamanlamada_kisa_omurlu_servisi_atlar(depo, video, monkeypatch):
    cagrilan = []
    for ad in barindirma.SAGLAYICILAR:
        monkeypatch.setitem(barindirma.SAGLAYICILAR, ad,
                            (lambda isim: lambda d: cagrilan.append(isim) or f"https://{isim}.ornek/v.mp4")(ad))
    depo.ekle("GET", ".ornek/v.mp4", Yanit(200, text="", headers={"Content-Type": "video/mp4"}))
    assert next(barindirma.adresler(video, en_az_sure=timedelta(days=5)))[1] == "catbox"
    assert cagrilan == ["catbox"]
    cagrilan.clear()
    assert next(barindirma.adresler(video, en_az_sure=timedelta(hours=30)))[1] == "kie"


def test_barindirma_sira_ortamdan_ve_bilinmeyen_servis_hatasi(monkeypatch):
    monkeypatch.setenv("UCRETSIZ_YAYIN_BARINDIRMA", "catbox,uguu")
    assert barindirma.sira() == ("catbox", "uguu")
    monkeypatch.setenv("UCRETSIZ_YAYIN_BARINDIRMA", "dropbox")
    with pytest.raises(ortak.YayinHatasi):
        barindirma.sira()


def test_kie_anahtari_yoksa_kie_atlanir(monkeypatch, video):
    from core import kie_api
    monkeypatch.setattr(kie_api, "KIE_AI_API_KEY", "")
    monkeypatch.setattr(kie_api, "upload_file_to_kie", mock.Mock(side_effect=AssertionError("cagrilmamali")))
    assert barindirma._kie(video) is None

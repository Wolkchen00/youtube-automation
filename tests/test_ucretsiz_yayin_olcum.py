"""Ucretsiz yol, olcum ve yorum okuma (Upload-Post post-analytics ve /uploadposts/comments yerine).

Alan adlari 26 Kas canli salt okuma sorgularindan alindi (IG insights, Buffer Post.metrics).
Hicbir test aga cikmaz. Sinanan ek sozlesme: anahtar bosken series/performans.py ve
sehir_istekleri.py ucretsiz yola HIC dokunmaz (bugunku Upload-Post davranisi).
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import pytest

from core.ucretsiz_yayin import olcum, ortak, profiller, yorumlar
from series import performans
from tests._sahte_http import SahteHTTP, Yanit, graphql_icerir

KOK = Path(__file__).resolve().parent.parent
IG_ANAHTAR = "IGAAolcum-anahtari-0123456789abcdef"
BUFFER_ANAHTAR = "buffer-olcum-anahtari-0123456789abcdef"
YT_ANAHTAR = "AIzaSy-olcum-anahtari-0123456789"


@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setenv("IG_YAYIN_TOKEN_GALACTIC_EXPERIMENT", IG_ANAHTAR)
    monkeypatch.setenv("BUFFER_API_KEY", BUFFER_ANAHTAR)
    monkeypatch.setenv("YOUTUBE_API_KEY", YT_ANAHTAR)
    monkeypatch.delenv("BUFFER_ORG_ID", raising=False)
    return sahte


PROFIL = profiller.profil_bul("galacticexperimet")


# ------------------------------------------------------------------ YouTube

def test_youtube_istatistikleri_api_anahtariyla_50lik_partiler(http):
    kimlikler = [f"V{i}" for i in range(51)]
    http.ekle("GET", "youtube/v3/videos", Yanit(200, {"items": [
        {"id": "V0", "statistics": {"viewCount": "120", "likeCount": "7", "commentCount": "2", "favoriteCount": "0"}}]}),
        Yanit(200, {"items": []}))
    sonuc, cagri, notlar = olcum.youtube(PROFIL, kimlikler)
    assert sonuc == {"V0": {"views": 120, "likes": 7, "comments": 2, "favorites": 0}} and cagri == 2 and not notlar
    ilk = http.bul("GET", "youtube/v3/videos")[0][2]["params"]
    assert ilk["key"] == YT_ANAHTAR and len(ilk["id"].split(",")) == 50


def test_youtube_api_anahtari_yoksa_yayin_izni_kullanilir(http, monkeypatch):
    monkeypatch.delenv("YOUTUBE_API_KEY")
    monkeypatch.setattr(profiller, "yt_belirtec", lambda p: ({
        "client_id": "c", "client_secret": "GOCSPX-x", "refresh_token": "1//r" + "x" * 30}, "test"))
    http.ekle("POST", "oauth2.googleapis.com/token", Yanit(200, {"access_token": "ya29.abc", "expires_in": 3600}))
    http.ekle("GET", "youtube/v3/videos", Yanit(200, {"items": [{"id": "V1", "statistics": {"viewCount": "5"}}]}))
    sonuc, _, _ = olcum.youtube(PROFIL, ["V1"])
    _, _, kw = http.bul("GET", "youtube/v3/videos")[0]
    assert sonuc == {"V1": {"views": 5}} and "key" not in kw["params"]
    assert kw["headers"]["Authorization"] == "Bearer ya29.abc"


# ------------------------------------------------------------------ Instagram

def _insight(ad, deger):
    return {"name": ad, "period": "lifetime", "values": [{"value": deger}]}


def test_instagram_insights_upload_post_alan_adlariyla(http):
    http.ekle("GET", "17979401484166269/insights", Yanit(200, {"data": [
        _insight("views", 2411), _insight("reach", 1495), _insight("likes", 68), _insight("comments", 1),
        _insight("shares", 3), _insight("saved", 7), _insight("total_interactions", 82),
        _insight("ig_reels_avg_watch_time", 7371), _insight("ig_reels_video_view_total_time", 11123832)]}))
    http.ekle("GET", "17000000000000002/insights", Yanit(400, {"error": {"message": "unsupported", "code": 100}}))
    sonuc, cagri, notlar = olcum.instagram(PROFIL, ["17979401484166269", "17000000000000002", "ig-container:K1"])
    assert sonuc == {"17979401484166269": {
        "views": 2411, "reach": 1495, "likes": 68, "comments": 1, "shares": 3, "saves": 7,
        "total_interactions": 82, "ig_reels_avg_watch_time": 7371, "ig_reels_video_view_total_time": 11123832,
        "impressions": 2411, "avg_watch_seconds": 7.371, "watch_time_seconds": 11123.832}}
    assert cagri == 2 and len(notlar) == 1  # kap kimligi (sayisal degil) sorulmadi
    params = http.bul("GET", "17979401484166269/insights")[0][2]["params"]
    assert params["metric"].split(",") == list(olcum.IG_METRIKLERI)


def test_instagram_istek_siniri_turu_durdurur(http):
    http.ekle("GET", "/insights", Yanit(400, {"error": {"message": "limit", "code": 4}}))
    sonuc, cagri, notlar = olcum.instagram(PROFIL, ["1", "2", "3"])
    assert sonuc == {} and cagri == 1 and "siniri" in notlar[0]


# ------------------------------------------------------------------ TikTok (Buffer)

def _buffer_temel(http, sayfalar):
    http.ekle("POST", "api.buffer.com", Yanit(200, {"data": {"account": {"organizations": [{"id": "ORG"}]}}}),
              kosul=graphql_icerir("organizations"))
    http.ekle("POST", "api.buffer.com", Yanit(200, {"data": {"channels": [
        {"id": "KANAL", "name": "galacticexperimet", "service": "tiktok"}]}}), kosul=graphql_icerir("channels("))
    http.ekle("POST", "api.buffer.com", *[Yanit(200, {"data": {"posts": s}}) for s in sayfalar],
              kosul=graphql_icerir("posts("))


def _dugum(pid, tiktok, views):
    return {"node": {"id": pid, "externalLink": f"https://www.tiktok.com/@g/video/{tiktok}",
                     "metrics": [{"type": "views", "value": views}, {"type": "reactions", "value": 3},
                                 {"type": "averageTimeWatched", "value": 10.78}]}}


def test_tiktok_buffer_metrikleri_link_kimligiyle_eslesir_ve_sayfalanir(http):
    _buffer_temel(http, [
        {"edges": [_dugum("P1", "7711539419219578143", 1341)], "pageInfo": {"hasNextPage": True, "endCursor": "C1"}},
        {"edges": [_dugum("P2", "7711087202335247646", 128593)], "pageInfo": {"hasNextPage": False}}])
    sonuc, cagri, notlar = olcum.tiktok(PROFIL, ["7711539419219578143", "7711087202335247646", "buffer:P9"])
    assert sonuc["7711539419219578143"] == {"views": 1341, "likes": 3, "avg_watch_seconds": 10.78}
    assert sonuc["7711087202335247646"]["views"] == 128593
    assert "1 gonderi" in notlar[0]
    istekler = http.bul("POST", "api.buffer.com", kosul=graphql_icerir("posts("))
    assert istekler[1][2]["json"]["variables"]["a"] == "C1"
    filtre = istekler[0][2]["json"]["variables"]["i"]["filter"]
    assert filtre == {"channelIds": ["KANAL"], "status": ["sent"]}


def test_tiktok_buffer_anahtari_yoksa_olcum_yok_hata_degil(http, monkeypatch):
    monkeypatch.delenv("BUFFER_API_KEY")
    sonuc, cagri, notlar = olcum.tiktok(PROFIL, ["771"])
    assert sonuc == {} and cagri == 0 and "olcum yok" in notlar[0] and http.cagrilar == []


def test_topla_bir_platform_patlasa_digerleri_doner(http, monkeypatch):
    monkeypatch.setattr(olcum, "instagram", mock.Mock(side_effect=RuntimeError("beklenmedik")))
    http.ekle("GET", "youtube/v3/videos", Yanit(200, {"items": [{"id": "V1", "statistics": {"viewCount": "9"}}]}))
    sonuc = olcum.topla(PROFIL, {"youtube": ["V1"], "instagram": ["1"]})
    assert sonuc["youtube"] == {"V1": {"views": 9}} and sonuc["instagram"] == {}
    assert any("beklenmedik" in n for n in sonuc["notlar"])


# ------------------------------------------------------------------ series/performans.py baglantisi

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)


class _Meta:
    upload_profile = "galacticexperimet"


def _seri(monkeypatch, tmp_path):
    (tmp_path / "published.json").write_text(json.dumps([{
        "part": 4, "subtitle": "x", "ts": (NOW - timedelta(hours=50)).isoformat(),
        "results": {"youtube": "YTV4", "instagram": "17900000000000004", "tiktok": "7711000000000000004"}}]),
        encoding="utf-8")
    monkeypatch.setattr(performans, "data_dir", lambda slug: tmp_path)
    monkeypatch.setattr(performans.SeriesMeta, "load", classmethod(lambda cls, slug: _Meta()))


def _upload_post_yok(url, **kw):
    raise AssertionError(f"Upload-Post'a gidildi: {url}")


def test_performans_anahtar_acikken_ucretsiz_olcum_upload_post_yok(monkeypatch, tmp_path):
    monkeypatch.setenv("UCRETSIZ_YAYIN", "galacticexperimet")
    _seri(monkeypatch, tmp_path)
    topla = mock.Mock(return_value={"cagri": 3, "notlar": [], "youtube": {"YTV4": {"views": 11}},
                                    "instagram": {"17900000000000004": {"views": 2411, "saves": 7}},
                                    "tiktok": {"7711000000000000004": {"views": 1341}}})
    monkeypatch.setattr(olcum, "topla", topla)
    sonuc = performans.collect_series_performance("s", now=NOW, http_get=_upload_post_yok,
                                                  upload_post_api_key="", youtube_api_key="")
    olcum_ = sonuc["parts"][0]["olcumler"][-1]
    assert olcum_["youtube"] == {"views": 11} and olcum_["instagram"] == {"views": 2411, "saves": 7}
    assert olcum_["tiktok"] == {"views": 1341} and sonuc["api_cagrilari"] == 3
    args, kw = topla.call_args
    assert args[1] == {"youtube": ["YTV4"], "instagram": ["17900000000000004"], "tiktok": ["7711000000000000004"]}


def test_performans_yalniz_secili_platform_ucretsiz_digeri_upload_post(monkeypatch, tmp_path):
    monkeypatch.setenv("UCRETSIZ_YAYIN", "galacticexperimet/tiktok")
    _seri(monkeypatch, tmp_path)
    topla = mock.Mock(return_value={"cagri": 1, "notlar": [], "tiktok": {"7711000000000000004": {"views": 5}}})
    monkeypatch.setattr(olcum, "topla", topla)
    istenen = []

    class _R:
        status_code = 200

        def __init__(self, govde):
            self.govde = govde

        def json(self):
            return self.govde

        def raise_for_status(self):
            pass

    def _get(url, **kw):
        istenen.append((url, (kw.get("params") or {}).get("platform")))
        if url == performans.UPLOAD_POST_ANALYTICS:
            return _R({"post": {"request_id": "R"}})
        return _R({"platforms": {"youtube": {"post_metrics": {"views": 1}},
                                 "instagram": {"post_metrics": {"views": 2}}}})

    performans.collect_series_performance("s", now=NOW, http_get=_get, upload_post_api_key="k",
                                          youtube_api_key="")
    assert ("tiktok" not in [p for _, p in istenen]) and topla.call_args[0][1] == {"tiktok": ["7711000000000000004"]}


def test_performans_anahtar_bosken_ucretsiz_yola_dokunmaz(monkeypatch, tmp_path):
    monkeypatch.delenv("UCRETSIZ_YAYIN", raising=False)
    _seri(monkeypatch, tmp_path)
    monkeypatch.setattr(olcum, "topla", mock.Mock(side_effect=AssertionError("ucretsiz olcum cagrilmamali")))
    sonuc = performans.collect_series_performance("s", now=NOW, http_get=_upload_post_yok,
                                                  upload_post_api_key="", youtube_api_key="")
    assert sonuc["parts"][0].get("olcumler", []) == []  # eski davranis: anahtar yok, toplanmadi


# ------------------------------------------------------------------ yorumlar + sehir istekleri

def test_yorumlar_youtube_ve_instagram_okunur_tiktok_atlanir(http, monkeypatch):
    # Anahtar ortamdan; gercek secrets_local okunmaz (conftest onu bos tmp'ye cevirir).
    monkeypatch.setenv("IG_YAYIN_TOKEN_AIMAGINE", IG_ANAHTAR)
    http.ekle("GET", "youtube/v3/commentThreads", Yanit(200, {"items": [{"id": "T1", "snippet": {"topLevelComment": {
        "id": "C1", "snippet": {"textOriginal": "Do Paris!", "authorChannelId": {"value": "UCizleyici"},
                                "authorDisplayName": "@izleyici", "publishedAt": "2026-11-26T10:00:00Z"}}}}]}))
    http.ekle("GET", "18000000000000001/comments", Yanit(200, {"data": [
        {"id": "IGC1", "text": "Tokyo please", "timestamp": "2026-11-26T11:00:00+0000", "username": "fan1"}]}))
    bulunan, cagri, notlar = yorumlar.topla(profiller.profil_bul("Youtube"), [
        ("youtube", "VID1"), ("instagram", "18000000000000001"), ("tiktok", "771")])
    assert [(y["_platform"], y["id"], y["text"]) for y in bulunan] == [
        ("youtube", "C1", "Do Paris!"), ("instagram", "IGC1", "Tokyo please")]
    assert bulunan[0]["author_channel_id"] == "UCizleyici" and bulunan[1]["username"] == "fan1"
    assert cagri == 2 and "tiktok" in notlar[0]


def _sehir_modulu():
    yol = KOK / "AImagine-Fear"
    sys.path.insert(0, str(yol))
    try:
        spec = importlib.util.spec_from_file_location("sehir_ucretsiz_olcum", yol / "tools" / "sehir_istekleri.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(yol))
    return mod


def test_sehir_istekleri_ucretsiz_yolda_upload_post_anahtari_olmadan_calisir(monkeypatch, tmp_path):
    mod = _sehir_modulu()
    monkeypatch.setenv("UCRETSIZ_YAYIN", "Youtube")
    monkeypatch.setattr(mod, "UPLOAD_POST_API_KEY", "")
    monkeypatch.setattr(mod, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(mod, "CIKTI", tmp_path / "sehir.json")
    monkeypatch.setattr(mod, "yayin_postlari", lambda *a: [("youtube", "V1"), ("instagram", "18"), ("tiktok", "7")])
    monkeypatch.setattr(mod, "yorumlari_topla", mock.Mock(side_effect=AssertionError("Upload-Post okunmamali")))
    gelen = []

    def _topla(profil, posts, **kw):
        gelen.append(posts)
        return [{"id": "C1", "text": "Paris", "_platform": "youtube", "author_channel_id": "UC1"}], 1, []

    monkeypatch.setattr(yorumlar, "topla", _topla)
    sonuc = mod.calistir(14, now=NOW, extractor=lambda c, k: [{"comment_id": "C1", "city": "Paris", "landmark": None}])
    assert gelen == [[("youtube", "V1"), ("instagram", "18"), ("tiktok", "7")]]
    assert sonuc["sehirler"][0]["sehir"] == "Paris"


def test_sehir_istekleri_anahtar_bosken_eski_yol(monkeypatch, tmp_path):
    mod = _sehir_modulu()
    monkeypatch.delenv("UCRETSIZ_YAYIN", raising=False)
    assert mod.ucretsiz_platformlar() == set()
    monkeypatch.setattr(mod, "UPLOAD_POST_API_KEY", "")
    assert mod.calistir(14, now=NOW) is None  # bugunku davranis: anahtar yok, dosya korunur

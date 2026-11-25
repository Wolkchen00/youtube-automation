"""Ucretsiz yol, TikTok (Buffer GraphQL).

Buffer'in bilinen tuzaklari: createPost bir UNION dondurur ve hata HTTP 200 + BOS
`errors` ile gelir; `__typename` bakilmazsa basarisiz paylasim basarili sanilir.
Hicbir test aga cikmaz.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

import pytest

from core import uploader
from core.ucretsiz_yayin import barindirma, ortak, tiktok_buffer
from tests._sahte_http import SahteHTTP, SahteSaat, Yanit, graphql_icerir

BUFFER_ANAHTAR = "buffer-gizli-anahtar-0123456789abcdef0123"
KANAL_ID = "6b0713178541f09ecb9fb5ed"
ORAN = {"ratelimit": '"15m"; r=146; t=115, "24h"; r=596; t=85615, "30d"; r=2996; t=2591215'}
TIKTOK_LINK = "https://www.tiktok.com/@aimagine357/video/7711501772254104846?utm_campaign=tt4d_open_api"


@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    saat = SahteSaat()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    monkeypatch.setattr(ortak, "_UYU", saat.sleep)
    monkeypatch.setattr(ortak, "_SAAT", saat.monotonic)
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    sahte.barindirma_cagrilari = []

    def _adresler(dosya, en_az_sure=None, sira_=None):
        sahte.barindirma_cagrilari.append(en_az_sure)
        return iter([("https://depo.ornek/tt.mp4", "kie")])

    monkeypatch.setattr(barindirma, "adresler", _adresler)
    monkeypatch.setenv("UCRETSIZ_YAYIN", "aimagine/tiktok")
    monkeypatch.setenv("BUFFER_API_KEY", BUFFER_ANAHTAR)
    uploader._LAST_UPLOAD_FAILURES.clear()
    sahte.saat = saat
    return sahte


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "tt.mp4"
    yol.write_bytes(b"t" * 300)
    return yol


def _gql(veri, errors=None, status=200, headers=ORAN):
    govde = {"data": veri}
    if errors is not None:
        govde["errors"] = errors
    return Yanit(status, govde, headers=headers)


def _temel(http, olustur=None, gonderi_durumlari=("sending", "sent"), bekleyen=0, kanal_ek=None):
    kanal = {"id": KANAL_ID, "name": "aimagine357", "service": "tiktok",
             "isDisconnected": False, "isLocked": False}
    kanal.update(kanal_ek or {})
    http.ekle("POST", "api.buffer.com", _gql({"account": {"organizations": [{"id": "ORG1", "name": "My"}]}}),
              kosul=graphql_icerir("organizations"))
    http.ekle("POST", "api.buffer.com", _gql({"channels": [
        kanal, {"id": "X", "name": "galacticexperimet", "service": "tiktok", "isDisconnected": False}]}),
        kosul=graphql_icerir("channels(input"))
    http.ekle("POST", "api.buffer.com", _gql({
        "posts": {"edges": [{"node": {"id": f"p{i}", "status": "scheduled"}} for i in range(bekleyen)]},
        "dailyPostingLimits": [{"channelId": KANAL_ID, "isAtLimit": False, "limit": 25}]}),
        kosul=graphql_icerir("dailyPostingLimits"))
    http.ekle("POST", "api.buffer.com", olustur or _gql({"createPost": {
        "__typename": "PostActionSuccess", "post": {"id": "BP1", "status": "sending", "dueAt": None}}}),
        kosul=graphql_icerir("createPost"))
    http.ekle("POST", "api.buffer.com", *[_gql({"post": {
        "id": "BP1", "status": d, "externalLink": TIKTOK_LINK if d == "sent" else None,
        "sentAt": "2026-11-25T20:00:00Z" if d == "sent" else None,
        "error": {"message": "TikTok rejected the video"} if d == "error" else None}})
        for d in gonderi_durumlari], kosul=graphql_icerir("post(input"))


def _paylas(video, **kw):
    return uploader.upload_to_platform(
        video, kw.pop("title", "Sliding over Petra"), "aciklama", user="Youtube", platform="tiktok",
        social_caption=kw.pop("social_caption", "Uzun caption #a"), first_comment=kw.pop("first_comment", ""),
        yayin_secenekleri=kw.pop("yayin_secenekleri", None))


def _olustur_girdisi(http):
    _, _, kw = http.bul("POST", "api.buffer.com", graphql_icerir("createPost"))[0]
    return kw["json"]["variables"]["i"]


def test_hemen_paylas_gonderilene_dek_yoklar_ve_tiktok_kimligini_dondurur(http, video):
    _temel(http)
    sonuc = _paylas(video)

    giris = sonuc["results"]["tiktok"]
    assert giris["post_id"] == "7711501772254104846"
    assert giris["post_url"] == TIKTOK_LINK
    assert giris["buffer_post_id"] == "BP1"
    girdi = _olustur_girdisi(http)
    assert girdi["mode"] == "shareNow" and "dueAt" not in girdi
    assert girdi["channelId"] == KANAL_ID
    assert girdi["text"] == "Uzun caption #a"
    assert girdi["metadata"] == {"tiktok": {"title": "Sliding over Petra"}}  # AI etiketi istenmedi
    assert girdi["assets"] == [{"video": {"url": "https://depo.ornek/tt.mp4"}}]
    assert girdi["needsApproval"] is False and girdi["schedulingType"] == "automatic"
    _, _, kw = http.bul("POST", "api.buffer.com")[0]
    assert kw["headers"]["Authorization"] == f"Bearer {BUFFER_ANAHTAR}"


def test_http200_ama_union_hatasi_basarisizdir(http, video, caplog):
    _temel(http, olustur=_gql({"createPost": {"__typename": "InvalidInputError",
                                              "message": "TikTok posts require at least one video"}}, errors=[]))
    with caplog.at_level(logging.ERROR):
        assert _paylas(video) is None
    assert "InvalidInputError" in caplog.text
    assert not http.bul("POST", "api.buffer.com", graphql_icerir("post(input"))
    assert uploader.pop_upload_failure("tiktok") is None  # kesin red, bekleyen degil


def test_limit_reached_union_hatasi(http, video):
    _temel(http, olustur=_gql({"createPost": {"__typename": "LimitReachedError",
                                              "message": "You have reached the limit"}}))
    assert _paylas(video) is None


def test_graphql_errors_dizisi_basarisizdir(http, video):
    _temel(http, olustur=_gql(None, errors=[{"message": "Variable $i got invalid value"}]))
    assert _paylas(video) is None


def test_istek_siniri_429_kota_hatasi(http, video, caplog):
    http.ekle("POST", "api.buffer.com", Yanit(429, {"errors": [{"message": "Too many requests"}]}))
    with caplog.at_level(logging.ERROR):
        assert _paylas(video) is None
    assert "KOTA/SINIR" in caplog.text
    assert len(http.cagrilar) == 1


def test_sira_dolu_ise_gonderi_acilmaz(http, video):
    _temel(http, bekleyen=10)
    assert _paylas(video) is None
    assert not http.bul("POST", "api.buffer.com", graphql_icerir("createPost"))


def test_kopuk_ya_da_olmayan_kanal(http, video, monkeypatch, caplog):
    _temel(http, kanal_ek={"isDisconnected": True})
    with caplog.at_level(logging.ERROR):
        assert _paylas(video) is None
    assert "kopuk" in caplog.text
    monkeypatch.setenv("UCRETSIZ_YAYIN", "*/tiktok")
    caplog.clear()
    with caplog.at_level(logging.ERROR):
        assert uploader.upload_to_platform(video, "t", "d", user="shad0wedhistory", platform="tiktok") is None
    assert "Buffer anahtari yok" in caplog.text or "tanimsiz" in caplog.text


def test_zamanli_gonderi_customScheduled_ve_yoklama_yok(http, video):
    zaman = (datetime.now(timezone.utc) + timedelta(hours=20)).replace(microsecond=0)
    _temel(http, olustur=_gql({"createPost": {"__typename": "PostActionSuccess", "post": {
        "id": "BP2", "status": "scheduled", "dueAt": zaman.strftime("%Y-%m-%dT%H:%M:%S.000Z")}}}))
    sonuc = _paylas(video, yayin_secenekleri={"zaman": zaman.isoformat(), "yapay_zeka": True,
                                              "tiktok_kapak_ms": 2500})
    girdi = _olustur_girdisi(http)
    assert girdi["mode"] == "customScheduled"
    assert girdi["dueAt"] == zaman.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    assert girdi["metadata"]["tiktok"]["isAiGenerated"] is True
    assert girdi["assets"][0]["video"]["metadata"] == {"thumbnailOffset": 2500}
    assert sonuc["status"] == "scheduled"
    assert sonuc["results"]["tiktok"]["post_id"] == "buffer:BP2"
    assert not http.bul("POST", "api.buffer.com", graphql_icerir("post(input"))
    # Adres en az gonderi saatine dek yasamali (barindirma omur filtresi).
    assert http.barindirma_cagrilari[0] >= timedelta(hours=19)


def test_buffer_gonderisi_error_olursa_None(http, video):
    _temel(http, gonderi_durumlari=("sending", "error"))
    assert _paylas(video) is None


def test_zaman_asiminda_bekleyen_kayit_yeniden_gonderim_yok(http, video):
    _temel(http, gonderi_durumlari=("sending",))
    assert _paylas(video) is None
    tani = uploader.pop_upload_failure("tiktok")
    assert tani["async"] is True and tani["request_id"] == "buffer:Youtube:BP1"
    assert sum(http.saat.uykular) >= tiktok_buffer.AZAMI_BEKLEME_SN


def test_createPost_cevabi_kaybolursa_bekleyen_kayit(http, video):
    _temel(http, olustur=ortak.AgHatasi("ReadTimeout"))
    assert _paylas(video) is None
    tani = uploader.pop_upload_failure("tiktok")
    assert tani["async"] is True and tani["request_id"] is None


def test_mutabakat_buffer_gonderisine_bakar(http):
    http.ekle("POST", "api.buffer.com", _gql({"post": {"id": "BP1", "status": "sent", "externalLink": TIKTOK_LINK}}))
    sonuc, _, govde = uploader.reconcile_async_upload("tiktok", request_id="buffer:Youtube:BP1")
    assert sonuc == "success" and govde["results"]["tiktok"]["post_id"] == "7711501772254104846"
    http.kurallar.clear()
    http.ekle("POST", "api.buffer.com", _gql({"post": {"id": "BP1", "status": "scheduled"}}))
    assert uploader.reconcile_async_upload("tiktok", request_id="buffer:Youtube:BP1")[0] == "pending"
    http.kurallar.clear()
    http.ekle("POST", "api.buffer.com", _gql({"post": {"id": "BP1", "status": "error",
                                                       "error": {"message": "x"}}}))
    assert uploader.reconcile_async_upload("tiktok", request_id="buffer:Youtube:BP1")[0] == "failure"


def test_ilk_yorum_tiktokta_uyari_olur_gonderi_surer(http, video):
    _temel(http)
    sonuc = _paylas(video, first_comment="Selam")
    assert sonuc["results"]["tiktok"]["post_id"] == "7711501772254104846"
    assert any("ilk yorum" in u for u in sonuc["warnings"])


def test_oran_basligi_okunur_ve_azalinca_uyarir(caplog):
    b = tiktok_buffer.Buffer(BUFFER_ANAHTAR)
    b._oran_oku(ORAN)
    assert b.kalan == {"15m": 146, "24h": 596, "30d": 2996}
    with caplog.at_level(logging.WARNING):
        b._oran_oku({"ratelimit": '"15m"; r=3; t=100, "24h"; r=400; t=10'})
    assert "15m" in caplog.text


def test_anahtar_hicbir_logda_gorunmez(http, video, caplog):
    _temel(http, olustur=_gql({"createPost": {"__typename": "UnauthorizedError",
                                              "message": f"bad key {BUFFER_ANAHTAR}"}}))
    with caplog.at_level(logging.DEBUG):
        assert _paylas(video) is None
    assert BUFFER_ANAHTAR not in caplog.text


def test_tiktok_kimligi_linkten():
    assert tiktok_buffer.tiktok_kimligi(TIKTOK_LINK) == "7711501772254104846"
    assert tiktok_buffer.tiktok_kimligi(None) is None

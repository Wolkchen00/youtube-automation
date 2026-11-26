"""Ucretsiz yol, cevap uyumu: Upload-Post cevabini okuyan her yer yeni cevapla da calisir.

Faz 1 testleri kimlik cikaricilari tek tek sinadi. Burada uctan uca akislar:
1. scripts/kosu_sonucu_yaz.py: fear-slide (yayin.jsonl) ve seri (published.json) kaniti.
2. AImagine-Fear/tools/yayinla.py: ucretsiz yoldan yayin deftere DOGRULANMIS yazilir;
   ayni video ikinci kez gitmez, ayni gun ikinci video gitmez (gunluk kanal kapisi).
3. gunluk.bugun_platforma_gitti: yalniz IG/TikTok basarisi da telafiyi kilitler.
4. series_runner gunde-1 kanal kilidi: ucretsiz yoldan yayinlanan part ayni gun ikinciyi kilitler.
5. sehir_istekleri.yayin_postlari: ucretsiz yol satirlarindan platform kimlikleri.
6. Mukerrer-baslik kapisinin onbellegi ucretsiz yayindan sonra basligi bilir.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest

from core import uploader
from core.ucretsiz_yayin import instagram, ortak, tiktok_buffer, youtube
from series import series_runner
from series.series_meta import SeriesMeta

KOK = Path(__file__).resolve().parent.parent
_GERCEK_KANAL_BASLIKLARI = uploader.channel_recent_titles
AIMAGINE = KOK / "AImagine-Fear"


def _modul(yol: Path, ad: str):
    spec = importlib.util.spec_from_file_location(ad, yol)
    modul = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modul)
    return modul


def _yt(vid="VIDABC", **ek):
    return ortak.basari("youtube", post_id=vid, url=f"https://www.youtube.com/watch?v={vid}",
                        ek={"video_id": vid, **ek}, ust={"video_id": vid})


def _ig(mid="17900011"):
    return ortak.basari("instagram", post_id=mid, url="https://www.instagram.com/reel/X/",
                        ek={"platform_post_id": mid, "media_id": mid})


def _tt(tid="7711000000000000001"):
    return ortak.basari("tiktok", post_id=tid, url=f"https://www.tiktok.com/@a/video/{tid}",
                        ek={"buffer_post_id": "BP1", "tiktok_video_id": tid})


@pytest.fixture
def ucretsiz(monkeypatch):
    """Uc platform da ucretsiz yoldan; platform modulleri sahte (ag yok)."""
    monkeypatch.setenv("UCRETSIZ_YAYIN", "*")
    monkeypatch.setattr(uploader, "_delivery_copy", lambda p: p)
    monkeypatch.setattr(uploader, "channel_recent_titles", lambda u: set())
    monkeypatch.setattr(uploader.requests, "post", mock.Mock(side_effect=AssertionError("Upload-Post'a gidildi")))
    cagrilar = []

    def _sahte(ad, sonuc):
        def _f(*a, **k):
            cagrilar.append(ad)
            return sonuc() if callable(sonuc) else sonuc
        return _f

    monkeypatch.setattr(youtube, "yayinla", _sahte("youtube", _yt))
    monkeypatch.setattr(instagram, "yayinla", _sahte("instagram", _ig))
    monkeypatch.setattr(tiktok_buffer, "yayinla", _sahte("tiktok", _tt))
    return cagrilar


# ------------------------------------------------------------------ 1. kosu_sonucu_yaz

def test_kosu_sonucu_fear_slide_ve_seri_bicimi(tmp_path):
    kosu = _modul(KOK / "scripts" / "kosu_sonucu_yaz.py", "kosu_sonucu_uyum")
    an = datetime.now(timezone.utc).isoformat()
    defter = tmp_path / "yayin.jsonl"
    defter.write_text(json.dumps({"ts_utc": an, "results": {"youtube": _yt("FEARVID"), "instagram": _ig()}})
                      + "\n", encoding="utf-8")
    cikti = tmp_path / "last_run.json"
    kosu.main(["--out", str(cikti), "--run-id", "1", "--raw-outcome", "success",
               "--since", "2020-01-01T00:00:00Z", "--yayin-jsonl", str(defter)])
    d = json.loads(cikti.read_text(encoding="utf-8"))
    assert d["outcome"] == "success" and d["youtube_id"] == "FEARVID"

    # Zamanli (scheduled) YouTube cevabi da kimlik tasir: yayin kaniti sayilir.
    zamanli = ortak.basari("youtube", post_id="ZVID", status="scheduled", ust={"video_id": "ZVID"})
    assert kosu._youtube_id({"youtube": zamanli}) == "ZVID"
    # Basarisiz platform None doner; defterde null olarak durur ve kanit sayilmaz.
    assert kosu._youtube_id({"youtube": None, "instagram": _ig()}) is None


# ------------------------------------------------------------------ 2. AImagine yayinla.py

@pytest.fixture
def yayinla_modulu(tmp_path, monkeypatch):
    sys.path.insert(0, str(AIMAGINE))
    try:
        mod = _modul(AIMAGINE / "tools" / "yayinla.py", "aimagine_yayinla_uyum")
    finally:
        sys.path.remove(str(AIMAGINE))
    from core.config import CHANNEL_PLATFORMS, UPLOAD_USERS
    monkeypatch.setattr(mod, "DEFTER", tmp_path / "yayin.jsonl")
    monkeypatch.setattr(mod, "_yukleyici", lambda: (uploader.upload_to_platform, UPLOAD_USERS, CHANNEL_PLATFORMS))
    return mod


def _kos(mod, monkeypatch, video, caption, *ek):
    monkeypatch.setattr(sys, "argv", ["yayinla.py", str(video), "--caption-file", str(caption),
                                      "--title", "Sliding over Petra", *ek])
    try:
        return mod.main()
    except SystemExit as cikis:
        return cikis.code


def test_aimagine_yayinla_ucretsiz_yoldan_deftere_dogrulanmis_yazar(yayinla_modulu, ucretsiz, tmp_path,
                                                                    monkeypatch):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x" * 64)
    caption = tmp_path / "c.txt"
    caption.write_text("Sliding over Petra\n\n#fear #slide", encoding="utf-8")
    assert _kos(yayinla_modulu, monkeypatch, video, caption) == 0
    assert ucretsiz == ["youtube", "instagram", "tiktok"]
    kayit = json.loads((tmp_path / "yayin.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert kayit["kullanildi"] is True and kayit["youtube_id"] == "VIDABC"

    # Ayni dosya ikinci kez GITMEZ (sha kapisi) ve hicbir platform cagrilmaz.
    ucretsiz.clear()
    assert "ZATEN YAYINLANDI" in str(_kos(yayinla_modulu, monkeypatch, video, caption))
    assert ucretsiz == []

    # Ayni gun BASKA bir video da gitmez (gunluk kanal kapisi dogrulanmis kaydi goruyor).
    baska = tmp_path / "v2.mp4"
    baska.write_bytes(b"y" * 64)
    assert "zaten 1 DOGRULANMIS" in str(_kos(yayinla_modulu, monkeypatch, baska, caption))
    assert ucretsiz == []


def test_aimagine_youtube_duserse_kayit_dogrulanmamis_ve_cikis_1(yayinla_modulu, ucretsiz, tmp_path, monkeypatch):
    monkeypatch.setattr(youtube, "yayinla", lambda *a, **k: None)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x" * 64)
    caption = tmp_path / "c.txt"
    caption.write_text("Petra #fear", encoding="utf-8")
    assert _kos(yayinla_modulu, monkeypatch, video, caption) == 1
    kayit = json.loads((tmp_path / "yayin.jsonl").read_text(encoding="utf-8").splitlines()[-1])
    assert kayit["kullanildi"] is False and kayit["youtube_id"] is None
    # 3. IG/TikTok gittiyse telafi kosusu ayni videoyu ikinci kez atmaz.
    sys.path.insert(0, str(AIMAGINE))
    try:
        gunluk = _modul(AIMAGINE / "tools" / "gunluk.py", "aimagine_gunluk_uyum")
    finally:
        sys.path.remove(str(AIMAGINE))
    assert gunluk.bugun_platforma_gitti([kayit], kayit["ts"][:10]) is True


# ------------------------------------------------------------------ 4. gunde-1 kanal kilidi

def test_gunde_1_kilidi_ucretsiz_yayindan_sonra_ayni_kanali_kilitler(tmp_path, monkeypatch, ucretsiz):
    monkeypatch.setattr("series.bible.data_dir", lambda slug: tmp_path)
    monkeypatch.setattr("series.bible.episode_dir", lambda s, n: tmp_path / "yok")
    a = SeriesMeta({"slug": "seri-a", "upload_profile": "galacticexperimet",
                    "platforms": ["youtube", "instagram", "tiktok"], "parts": {}})
    b = SeriesMeta({"slug": "seri-b", "upload_profile": "galacticexperimet", "parts": {}})
    baska = SeriesMeta({"slug": "seri-c", "upload_profile": "shad0wedhistory", "parts": {}})
    seriler = {m.slug: m for m in (a, b, baska)}
    monkeypatch.setattr("series.bible.all_series_dirs", lambda: dict.fromkeys(seriler, tmp_path))
    monkeypatch.setattr(SeriesMeta, "load", classmethod(lambda cls, slug: seriler.get(slug)))
    monkeypatch.setattr(SeriesMeta, "save", lambda self: None)
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0")
    assert series_runner._channel_published_today(b) is None
    ok = series_runner._publish_part(a, 3, video, "")
    assert ok == ["youtube", "instagram", "tiktok"]
    a.mark_published(3, ok)
    assert series_runner._channel_published_today(b) == "seri-a Part 3"   # ayni profil: kilitli
    assert series_runner._channel_published_today(baska) is None          # baska kanal: serbest


# ------------------------------------------------------------------ 5. sehir istekleri kimlikleri

def test_sehir_istekleri_ucretsiz_satirlardan_kimlik_cikarir(tmp_path):
    sys.path.insert(0, str(AIMAGINE))
    try:
        sehir = _modul(AIMAGINE / "tools" / "sehir_istekleri.py", "aimagine_sehir_uyum")
    finally:
        sys.path.remove(str(AIMAGINE))
    an = datetime.now(timezone.utc)
    defter = tmp_path / "yayin.jsonl"
    defter.write_text(json.dumps({"ts_utc": an.isoformat(), "kullanildi": True, "results": {
        "youtube": _yt("YTV1"), "instagram": _ig("17955"), "tiktok": _tt("7712")}}) + "\n", encoding="utf-8")
    assert sorted(sehir.yayin_postlari(defter, 14, an)) == [
        ("instagram", "17955"), ("tiktok", "7712"), ("youtube", "YTV1")]


# ------------------------------------------------------------------ 6. mukerrer-baslik onbellegi

def test_mukerrer_kapi_onbellegi_ucretsiz_yayini_gorur(monkeypatch, tmp_path, ucretsiz):
    from core.utils import normalize_title
    monkeypatch.setattr(uploader, "channel_recent_titles", _GERCEK_KANAL_BASLIKLARI)
    monkeypatch.setattr(uploader, "_channel_id_for_user", lambda u: "UCkanal")
    monkeypatch.setattr(uploader, "_titles_from_api", lambda kanal: {normalize_title("Eski Baslik")})
    monkeypatch.setitem(uploader._channel_titles_cache, "UCkanal", None)
    uploader._channel_titles_cache.pop("UCkanal")
    video = tmp_path / "v.mp4"
    video.write_bytes(b"0")
    assert uploader.upload_to_platform(video, "Yeni Baslik", "A", user="Youtube", platform="youtube")
    assert normalize_title("Yeni Baslik") in uploader._channel_titles_cache["UCkanal"]
    ucretsiz.clear()
    # Ayni kosuda ayni baslik ikinci kez: kapi onbellekten gorur, platform cagrilmaz.
    assert uploader.upload_to_platform(video, "Yeni Baslik", "A", user="Youtube", platform="youtube") is None
    assert ucretsiz == []
    uploader._channel_titles_cache.pop("UCkanal", None)

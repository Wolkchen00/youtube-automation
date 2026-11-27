"""Ucretsiz yol faz 3: son kare kapak hilesi (kapak_karesi.py) ve Buffer barindirma zinciri.

Kapak testleri ffmpeg/ffprobe varsa GERCEK kisa videolarla kosar (aga cikmaz), yoksa atlanir.
Barindirma testlerinde hicbir istek aga cikmaz (sahte HTTP).
"""
from __future__ import annotations

import json
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from fractions import Fraction

import pytest

from core.ucretsiz_yayin import barindirma, kapak_karesi, ortak, profiller
from tests._sahte_http import SahteHTTP, Yanit

FFMPEG_VAR = bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))
ffmpeg_gerekli = pytest.mark.skipif(not FFMPEG_VAR, reason="ffmpeg/ffprobe yok")


def _ff(*argv):
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *argv], check=True, capture_output=True, timeout=120)


def _renk(yol, sn: float) -> tuple[int, int, int]:
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{sn:.3f}", "-i", str(yol), "-frames:v", "1",
                        "-vf", "scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, check=True, timeout=60)
    return tuple(r.stdout[:3])


# ------------------------------------------------------------------ kapak karesi (gercek ffmpeg)

@ffmpeg_gerekli
def test_kapak_sona_eklenir_offset_kareyi_kapak_yapar_kaynak_degismez(tmp_path):
    video = tmp_path / "b093.mp4"
    _ff("-f", "lavfi", "-i", "color=c=0x203040:s=360x640:r=30:d=2", "-f", "lavfi", "-i",
        "sine=frequency=440:sample_rate=44100:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ac", "2", "-shortest", str(video))
    kapak = tmp_path / "kapak.png"
    _ff("-f", "lavfi", "-i", "color=c=red:s=360x640:d=1", "-frames:v", "1", str(kapak))
    once = video.read_bytes()

    yol, ofset = kapak_karesi.kapakli_kopya(video, kapak, tmp_path / "cikti")

    assert video.read_bytes() == once  # orijinal dokunulmadi
    kaynak, cikti = kapak_karesi.olc(video), kapak_karesi.olc(yol)
    assert (cikti["genislik"], cikti["yukseklik"], cikti["fps"], cikti["piksel"]) == (360, 640, Fraction(30), "yuv420p")
    assert cikti["ses"]["hiz"] == 44100 and cikti["ses"]["kanal"] == 2
    assert abs(cikti["sure"] - (kaynak["sure"] + kapak_karesi.PARCA_SN)) <= kapak_karesi.SURE_TOLERANSI_SN
    assert ofset == kapak_karesi.offset_ms(kaynak["sure"])
    r, g, b = _renk(yol, ofset / 1000)
    assert r > 200 and g < 40 and b < 40           # kapak karesi kirmizi
    r, g, b = _renk(yol, kaynak["sure"] - 0.4)
    assert r < 80                                   # oncesi videonun kendisi


@ffmpeg_gerekli
def test_sessiz_video_ve_farkli_en_boy_kapak_kirpilmadan_siyahla_doldurulur(tmp_path):
    video = tmp_path / "sessiz.mp4"
    _ff("-f", "lavfi", "-i", "color=c=green:s=320x568:r=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video))
    kapak = tmp_path / "genis.jpg"
    _ff("-f", "lavfi", "-i", "color=c=yellow:s=640x360:d=1", "-frames:v", "1", str(kapak))
    yol, ofset = kapak_karesi.kapakli_kopya(video, kapak, tmp_path)
    cikti = kapak_karesi.olc(yol)
    assert cikti["ses"] is None and (cikti["genislik"], cikti["yukseklik"]) == (320, 568)
    assert cikti["fps"] == Fraction(25)
    # Ust kenar siyah (doldurma), orta sari: gorsel kirpilmadi.
    r = subprocess.run(["ffmpeg", "-loglevel", "error", "-ss", f"{ofset / 1000:.3f}", "-i", str(yol), "-frames:v", "1",
                        "-vf", "crop=320:20:0:0,scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                       capture_output=True, check=True)
    assert max(r.stdout[:3]) < 40


def test_denetim_uyumsuz_kopyayi_yakalar():
    kaynak = {"genislik": 1080, "yukseklik": 1920, "fps": Fraction(30), "piksel": "yuv420p", "sar": "1:1",
              "sure": 60.0, "kodek": "h264", "ses": {"hiz": 48000, "kanal": 2, "duzen": "stereo"}}
    iyi = {**kaynak, "sure": 60.3}
    assert kapak_karesi.dogrula(kaynak, iyi) == []
    kotu = {**kaynak, "sure": 61.0, "genislik": 720, "ses": None, "fps": Fraction(25)}
    sorunlar = " ".join(kapak_karesi.dogrula(kaynak, kotu))
    assert "boyut" in sorunlar and "sure" in sorunlar and "ses" in sorunlar and "fps" in sorunlar
    assert kapak_karesi.offset_ms(60.0) == 60150


def test_komut_sesli_videoda_sessiz_ses_doldurur_ve_kaynak_sureye_kirpar(tmp_path):
    bilgi = {"genislik": 1080, "yukseklik": 1920, "fps": Fraction(30000, 1001), "piksel": "yuv420p",
             "sar": "1:1", "sure": 12.5, "kodek": "h264", "ses": {"hiz": 44100, "kanal": 1, "duzen": "mono"}}
    argv = kapak_karesi.komut(tmp_path / "v.mp4", tmp_path / "k.jpg", tmp_path / "o.mp4", bilgi)
    filtre = argv[argv.index("-filter_complex") + 1]
    assert "anullsrc=r=44100:cl=mono" in argv
    assert "atrim=duration=12.500000" in filtre and "apad" in filtre
    assert "force_original_aspect_ratio=decrease" in filtre and "pad=1080:1920" in filtre
    assert "fps=30000/1001" in filtre and "concat=n=2:v=1:a=1" in filtre
    assert argv[argv.index("-pix_fmt") + 1] == "yuv420p"


def test_kapak_dosyasi_yoksa_hata_ve_orijinal_kalir(tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    with pytest.raises(ortak.YayinHatasi):
        kapak_karesi.kapakli_kopya(video, tmp_path / "yok.jpg", tmp_path)
    assert video.read_bytes() == b"v"


# ------------------------------------------------------------------ barindirma: Buffer zinciri ve Drive

@pytest.fixture
def http(monkeypatch):
    sahte = SahteHTTP()
    monkeypatch.setattr(ortak, "_gonder", sahte)
    return sahte


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "v.mp4"
    yol.write_bytes(b"v" * 100)
    return yol


def _saglayicilar(monkeypatch, cagrilar, adresler):
    for ad in barindirma.SAGLAYICILAR:
        monkeypatch.setitem(barindirma.SAGLAYICILAR, ad,
                            lambda d, ad=ad: cagrilar.append(ad) or adresler.get(ad))
    monkeypatch.setattr(barindirma, "erisilebilir", lambda url: True)


def test_buffer_sirasinda_catbox_ve_litterbox_yok():
    assert barindirma.buffer_sira() == ("kie", "drive", "uguu")
    assert not set(barindirma.BUFFER_RED) & set(barindirma.BUFFER_SIRA)
    assert barindirma.sira() == ("kie", "uguu", "litterbox", "catbox")  # dogrudan IG degismedi


def test_uzun_ufukta_drive_kisa_ufukta_kie(monkeypatch, video):
    cagrilar = []
    _saglayicilar(monkeypatch, cagrilar, {"kie": "https://kie/v", "drive": "https://drive/v", "uguu": "https://u/v"})
    assert next(barindirma.adresler(video, timedelta(hours=20), barindirma.buffer_sira()))[1] == "kie"
    assert next(barindirma.adresler(video, timedelta(days=8), barindirma.buffer_sira()))[1] == "drive"
    assert cagrilar == ["kie", "drive"]  # 8 gunde kie ve uguu omur yuzunden hic denenmedi


def test_omru_yeten_olmazsa_yenilenebilir_kisa_omurlu_verir(monkeypatch, video):
    cagrilar = []
    _saglayicilar(monkeypatch, cagrilar, {"kie": "https://kie/v", "drive": None, "uguu": "https://u/v"})
    assert list(barindirma.adresler(video, timedelta(days=8), barindirma.buffer_sira())) == []
    cagrilar.clear()
    ilk = next(barindirma.adresler(video, timedelta(days=8), barindirma.buffer_sira(), yenilenebilir=True))
    assert ilk == ("https://kie/v", "kie") and cagrilar == ["drive", "kie"]  # once omru yeten, sonra en uzun omurlu
    an = datetime(2026, 11, 27, tzinfo=timezone.utc)
    assert barindirma.bitis("kie", an) == an + timedelta(days=3) and barindirma.bitis("drive", an) is None


def _drive_izni(tmp_path, monkeypatch, kapsam="https://www.googleapis.com/auth/drive.file"):
    monkeypatch.setattr(profiller, "SECRETS_DIR", tmp_path / "sec")
    (tmp_path / "sec").mkdir()
    (tmp_path / "sec" / "drive_barindirma.json").write_text(json.dumps({
        "client_id": "c.apps", "client_secret": "GOCSPX-gizli-istemci-0123456789",
        "refresh_token": "1//drive-yenileme-0123456789abcdefghij", "scopes": [kapsam]}), encoding="utf-8")


def test_drive_yukler_paylasir_indirme_adresi_verir_ve_siler(http, tmp_path, monkeypatch, video):
    _drive_izni(tmp_path, monkeypatch)
    http.ekle("POST", "oauth2.googleapis.com/token", Yanit(200, {"access_token": "ya29.drive-erisim-0123", "expires_in": 3599}))
    http.ekle("POST", "upload/drive/v3/files", Yanit(200, {}, headers={"Location": "https://upload.ornek/oturum1"}))
    http.ekle("PUT", "upload.ornek/oturum1", Yanit(200, {"id": "DRV1"}))
    http.ekle("POST", "drive/v3/files/DRV1/permissions", Yanit(200, {"id": "anyoneWithLink"}))
    http.ekle("DELETE", "drive/v3/files/DRV1", Yanit(204, None, text=""))
    adres = barindirma._drive(video)
    assert adres == "https://drive.usercontent.google.com/download?id=DRV1&export=download&confirm=t"
    _, _, kw = http.bul("POST", "/permissions")[0]
    assert kw["json"] == {"role": "reader", "type": "anyone"}
    _, _, kw = http.bul("POST", "upload/drive/v3/files")[0]
    assert kw["params"] == {"uploadType": "resumable"} and kw["headers"]["Authorization"] == "Bearer ya29.drive-erisim-0123"
    assert barindirma.drive_kimligi(adres) == "DRV1"
    barindirma.birak(adres, "drive")
    assert http.bul("DELETE", "drive/v3/files/DRV1")
    assert len(http.bul("POST", "oauth2.googleapis.com/token")) == 1  # erisim anahtari surec icinde saklandi


def test_drive_izni_yoksa_ya_da_yazamiyorsa_atlanir(http, tmp_path, monkeypatch, video):
    assert barindirma._drive(video) is None and http.cagrilar == []
    _drive_izni(tmp_path, monkeypatch, kapsam="https://www.googleapis.com/auth/drive.readonly")
    assert barindirma._drive(video) is None and http.cagrilar == []


def test_drive_izni_dusmusse_atlanir_anahtar_loga_dusmez(http, tmp_path, monkeypatch, video, caplog):
    _drive_izni(tmp_path, monkeypatch)
    http.ekle("POST", "oauth2.googleapis.com/token", Yanit(400, {"error": "invalid_grant"}))
    assert barindirma._drive(video) is None
    assert "1//drive-yenileme" not in caplog.text and "GOCSPX-gizli" not in caplog.text

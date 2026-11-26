"""Ucretsiz yol, yerel kuyruk ve bekci: ileri saatli IG paylasimi, zamanli YT ilk yorumu,
haftalik IG anahtar yenileme + GitHub kopyasi.

Hicbir test aga cikmaz; platform cagrilari sahte. Sinanan ana sozlesme: AYNI IS IKI KEZ
GONDERILMEZ (kimlik tekil, `isleniyor` once diske yazilir, yarida kalan is kor tekrar edilmez).
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from unittest import mock

import pytest

from core import uploader
from core import ucretsiz_yayin
from core.ucretsiz_yayin import anahtar_yenile, bekci, instagram, kuyruk, ortak, profiller, youtube

BAS = datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc)


class Saat:
    def __init__(self, an=BAS):
        self.an = an

    def __call__(self):
        return self.an

    def ilerle(self, **kw):
        self.an += timedelta(**kw)

    def uyu(self, sn):
        self.an += timedelta(seconds=sn)


@pytest.fixture
def ortam(tmp_path, monkeypatch):
    saat = Saat()
    monkeypatch.setenv("UCRETSIZ_YAYIN_KUYRUK", str(tmp_path / "kuyruk"))
    monkeypatch.setenv("UCRETSIZ_YAYIN_ANAHTAR_DOSYASI", str(tmp_path / "yok.env"))
    monkeypatch.setattr(ortak, "simdi", saat)
    monkeypatch.setattr(kuyruk, "_UYU", saat.uyu)
    monkeypatch.setattr(profiller, "SECRETS_DIR", tmp_path / "secrets")
    alarmlar = []
    monkeypatch.setattr(bekci, "_alarm", alarmlar.append)
    saat.alarmlar = alarmlar
    return saat


@pytest.fixture
def video(tmp_path):
    yol = tmp_path / "b093_final.mp4"
    yol.write_bytes(b"v" * 2048)
    return yol


def _ig_basari(mid="MEDYA1"):
    return ortak.basari("instagram", post_id=mid, url=f"https://www.instagram.com/reel/{mid}/",
                        ek={"platform_post_id": mid, "first_comment": "ok", "first_comment_id": "Y1"})


def _ig_isi(video, zaman=BAS + timedelta(hours=1), kimlik="bir-kez-olsun:b093:ig"):
    return kuyruk.ig_ekle(kimlik, "TheUnfinishedai", video, "93. Bolum", "Kanca\n\n#dizi", zaman,
                          ilk_yorum="Sen olsan ne yapardin?", secenekler={"ig_kapak_ms": 1200})


# ------------------------------------------------------------------ kuyruk temeli

def test_ayni_kimlik_ikinci_kez_eklenmez_ve_video_kopyalanir(ortam, video):
    is1, yeni1 = _ig_isi(video)
    is2, yeni2 = _ig_isi(video)
    assert yeni1 and not yeni2 and is1["id"] == is2["id"] == "ig_yayin:bir-kez-olsun:b093:ig"
    assert len(kuyruk.isler()) == 1
    kopya = kuyruk.klasor() / "videolar"
    assert len(list(kopya.iterdir())) == 1
    video.unlink()  # kaynak silinse de kuyruk kopyasi durur
    assert os.path.isfile(is1["veri"]["video"])
    assert is1["veri"]["sha256"] == kuyruk.sha256(is1["veri"]["video"])
    assert is1["en_gec"] == kuyruk._iso(BAS + timedelta(hours=1) + kuyruk.VARSAYILAN_GECIKME_TAVANI)


def test_bozuk_kuyruk_dosyasi_sessizce_sifirlanmaz(ortam):
    kuyruk.klasor().mkdir(parents=True)
    (kuyruk.klasor() / "kuyruk.json").write_text("{bozuk", encoding="utf-8")
    with pytest.raises(RuntimeError):
        kuyruk.isler()


# ------------------------------------------------------------------ IG paylasimi

class IgSahte(list):
    """upload_to_platform yerine: cagrilari kaydeder; `sonuc` verilirse cevabi o uretir."""

    sonuc = None

    def __call__(self, video, baslik, aciklama, user, platform, **kw):
        self.append({"video": video, "baslik": baslik, "user": user, "platform": platform, **kw})
        return self.sonuc(**kw) if self.sonuc else _ig_basari()


@pytest.fixture
def ig_sahte(monkeypatch):
    sahte = IgSahte()
    monkeypatch.setattr(ucretsiz_yayin, "upload_to_platform", sahte)
    return sahte


def test_saati_gelmeyen_ig_isi_bekler_gelince_bir_kez_paylasilir(ortam, video, ig_sahte):
    _ig_isi(video)
    assert bekci.kuyrugu_isle(bekle=False) == []
    assert ig_sahte == []
    ortam.ilerle(hours=1)
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["tamam"]
    assert len(ig_sahte) == 1
    cagri = ig_sahte[0]
    assert cagri["platform"] == "instagram" and cagri["user"] == "TheUnfinishedai"
    assert cagri["social_caption"] == "Kanca\n\n#dizi" and cagri["first_comment"] == "Sen olsan ne yapardin?"
    assert cagri["yayin_secenekleri"] == {"ig_kapak_ms": 1200, "zaman": None}
    kayit = kuyruk.isler()[0]
    assert kayit["sonuc"]["post_id"] == "MEDYA1"
    assert not os.path.exists(kayit["veri"]["video"])  # kopya silindi
    # Ikinci tur: tamam olan is bir daha gonderilmez.
    ortam.ilerle(minutes=10)
    assert bekci.kuyrugu_isle(bekle=False) == [] and len(ig_sahte) == 1


def test_on_pencere_icindeki_is_dakikasinda_paylasilir(ortam, video, ig_sahte):
    _ig_isi(video, zaman=BAS + timedelta(minutes=5))
    islenen = bekci.kuyrugu_isle(bekle=True)
    assert [k["durum"] for k in islenen] == ["tamam"]
    assert ortam.an == BAS + timedelta(minutes=5)  # tam saatine kadar bekledi


def test_en_gec_ani_gecen_is_paylasilmaz_kacti_olur(ortam, video, ig_sahte):
    _ig_isi(video)
    ortam.ilerle(hours=14)  # PC kapaliydi
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["kacti"] and ig_sahte == []
    assert ortam.alarmlar and "kacti" in ortam.alarmlar[0]


def test_yarida_kalan_is_platformda_varsa_tamam_yoksa_sonra_tekrar(ortam, video, ig_sahte, monkeypatch):
    kayit, _ = _ig_isi(video)
    ortam.ilerle(hours=1)
    kuyruk.guncelle(kayit["id"], durum="isleniyor", isleniyor_bas=kuyruk._iso(ortam.an))  # cokus
    monkeypatch.setattr(profiller, "ig_belirtec", lambda p: ("IGAAtest", "test"))
    bulunan = {"id": "MEDYA7", "permalink": "https://www.instagram.com/reel/M7/"}
    monkeypatch.setattr(instagram, "caption_ile_bul", lambda tok, caption, sonra: bulunan)
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["tamam"] and ig_sahte == []
    assert kuyruk.isler()[0]["sonuc"]["post_id"] == "MEDYA7"

    # Ikinci senaryo: platformda yok -> o tur GONDERILMEZ, sonraki denemede bir kez gider.
    ikinci = video.with_name("b094_final.mp4")
    ikinci.write_bytes(b"w" * 10)
    kayit2, _ = _ig_isi(ikinci, zaman=ortam.an, kimlik="bir-kez-olsun:b094:ig")
    kuyruk.guncelle(kayit2["id"], durum="isleniyor", isleniyor_bas=kuyruk._iso(ortam.an))
    monkeypatch.setattr(instagram, "caption_ile_bul", lambda tok, caption, sonra: None)
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["bekliyor"] and ig_sahte == []
    ortam.ilerle(minutes=11)
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["tamam"] and len(ig_sahte) == 1


def test_media_publish_cevabi_kaybolursa_belirsiz_ve_mutabakatla_cozulur(ortam, video, ig_sahte, monkeypatch):
    _ig_isi(video)
    ortam.ilerle(hours=1)

    def _kayip(**kw):
        uploader._record_async_failure("instagram", "media_publish cevabi yok", "ig:TheUnfinishedai:KAP3", None)
        return None

    ig_sahte.sonuc = _kayip
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["belirsiz"]
    assert kuyruk.isler()[0]["sonuc"]["request_id"] == "ig:TheUnfinishedai:KAP3"
    assert len(ig_sahte) == 1
    mutabakat = mock.Mock(return_value=("success", "kap PUBLISHED", {"ok": 1}))
    monkeypatch.setattr(ucretsiz_yayin, "reconcile_async_upload", mutabakat)
    ortam.ilerle(minutes=11)
    islenen = bekci.kuyrugu_isle(bekle=False)
    assert [k["durum"] for k in islenen] == ["tamam"]
    assert len(ig_sahte) == 1  # yeniden GONDERILMEDI
    mutabakat.assert_called_once_with("instagram", request_id="ig:TheUnfinishedai:KAP3")


def test_basarisiz_paylasim_uc_denemede_hata_ve_alarm(ortam, video, ig_sahte):
    _ig_isi(video)
    ortam.ilerle(hours=1)
    ig_sahte.sonuc = lambda **kw: None
    for _ in range(kuyruk.AZAMI_DENEME):
        bekci.kuyrugu_isle(bekle=False)
        ortam.ilerle(minutes=31)
    assert kuyruk.isler()[0]["durum"] == "hata"
    assert len(ig_sahte) == kuyruk.AZAMI_DENEME
    assert any("hata" in a for a in ortam.alarmlar)


def test_degismis_kuyruk_videosu_paylasilmaz(ortam, video, ig_sahte):
    kayit, _ = _ig_isi(video)
    with open(kayit["veri"]["video"], "ab") as f:
        f.write(b"bozuk")
    ortam.ilerle(hours=1)
    assert [k["durum"] for k in bekci.kuyrugu_isle(bekle=False)] == ["hata"] and ig_sahte == []


# ------------------------------------------------------------------ YouTube ilk yorumu

@pytest.fixture
def yt_sahte(monkeypatch):
    durum = {"privacyStatus": "private"}
    yazilan = []
    mevcut = {"id": None}
    monkeypatch.setattr(profiller, "yt_belirtec", lambda p: ({"refresh_token": "r"}, "test"))
    monkeypatch.setattr(youtube, "Oturum", lambda b: object())
    monkeypatch.setattr(youtube, "video_durumu", lambda o, vid: dict(durum))
    monkeypatch.setattr(youtube, "kendi_yorumu", lambda o, vid, kanal, metin: mevcut["id"])
    monkeypatch.setattr(youtube, "ilk_yorum_yaz",
                        lambda o, vid, kanal, metin: (yazilan.append((vid, kanal, metin)) or "ok", "YORUM9"))
    return durum, yazilan, mevcut


def test_zamanli_video_herkese_acilinca_ilk_yorum_bir_kez_yazilir(ortam, yt_sahte):
    durum, yazilan, _ = yt_sahte
    kuyruk.yt_yorum_ekle("bko:b093:youtube", "TheUnfinishedai", "VID93", "Sen olsan?", BAS + timedelta(hours=1),
                         kanal_id="UCQtDZzk66Um8Oz5er8AsV1A")
    ortam.ilerle(hours=1, minutes=1)
    assert [k["durum"] for k in bekci.kuyrugu_isle(bekle=False)] == ["bekliyor"]  # hala private
    assert yazilan == []
    durum["privacyStatus"] = "public"
    ortam.ilerle(minutes=11)
    assert [k["durum"] for k in bekci.kuyrugu_isle(bekle=False)] == ["tamam"]
    assert yazilan == [("VID93", "UCQtDZzk66Um8Oz5er8AsV1A", "Sen olsan?")]
    assert kuyruk.isler()[0]["sonuc"]["yorum_id"] == "YORUM9"
    ortam.ilerle(minutes=11)
    assert bekci.kuyrugu_isle(bekle=False) == [] and len(yazilan) == 1


def test_yorum_zaten_varsa_ikinci_kez_yazilmaz(ortam, yt_sahte):
    durum, yazilan, mevcut = yt_sahte
    durum["privacyStatus"] = "public"
    mevcut["id"] = "ESKIYORUM"
    kayit, _ = kuyruk.yt_yorum_ekle("k", "TheUnfinishedai", "VID1", "Soru?", BAS, kanal_id="UCx")
    kuyruk.guncelle(kayit["id"], durum="isleniyor")  # onceki tur yazarken coktu
    assert [k["durum"] for k in bekci.kuyrugu_isle(bekle=False)] == ["tamam"]
    assert yazilan == [] and kuyruk.isler()[0]["sonuc"]["yorum_id"] == "ESKIYORUM"


def test_video_48_saatte_acilmazsa_ilk_yorumdan_vazgecilir(ortam, yt_sahte):
    kuyruk.yt_yorum_ekle("k", "TheUnfinishedai", "VID1", "Soru?", BAS, kanal_id="UCx")
    ortam.ilerle(hours=49)
    assert [k["durum"] for k in bekci.kuyrugu_isle(bekle=False)] == ["hata"]


# ------------------------------------------------------------------ tur, kilit, ortam

def test_baska_bekci_kosarken_tur_atlanir(ortam, monkeypatch):
    kuyruk.klasor().mkdir(parents=True)
    (kuyruk.klasor() / "bekci.lock").write_text(f"{os.getpid()} simdi", encoding="utf-8")
    monkeypatch.setattr(bekci, "kuyrugu_isle", mock.Mock(side_effect=AssertionError("kosmamali")))
    assert bekci.tur(oto_mesaj=False) == {"atlandi": "baska bekci kosuyor"}


def test_sahibi_olmus_kilit_devralinir(ortam, monkeypatch):
    kilit = kuyruk.klasor() / "bekci.lock"
    kilit.parent.mkdir(parents=True)
    kilit.write_text("4242 dun", encoding="utf-8")
    eski = kilit.stat().st_mtime - 60
    os.utime(kilit, (eski, eski))
    monkeypatch.setattr(kuyruk, "surec_yasiyor", lambda pid: False)
    monkeypatch.setattr(anahtar_yenile, "ig_yenile", lambda **kw: {})
    assert "atlandi" not in bekci.tur(oto_mesaj=False)


def test_surec_yasiyor_kendi_surecini_ve_olmayani_ayirir():
    assert kuyruk.surec_yasiyor(os.getpid()) is True
    assert kuyruk.surec_yasiyor(0) is False
    assert kuyruk.surec_yasiyor(2 ** 22 + 12345) is False  # boyle bir surec yok


def test_tur_ozeti_yazar_ve_kilidi_birakir(ortam, monkeypatch):
    monkeypatch.setattr(anahtar_yenile, "ig_yenile", lambda **kw: {})
    ozet = bekci.tur(oto_mesaj=False)
    assert ozet["kuyruk"] == {} and not (kuyruk.klasor() / "bekci.lock").exists()
    assert json.loads((kuyruk.klasor() / "bekci_durum.json").read_text(encoding="utf-8"))["bitis"]


def test_anahtarlar_yalniz_izinli_adlarla_ve_ezmeden_yuklenir(tmp_path, monkeypatch):
    dosya = tmp_path / "master.env"
    dosya.write_text("BUFFER_API_KEY=buf-gizli-1234567890\nOPENAI_API_KEY=baska-gizli\n"
                     "BUFFER_API_KEY_2=\"ikinci-gizli-12345\"\n", encoding="utf-8")
    monkeypatch.setenv("UCRETSIZ_YAYIN_ANAHTAR_DOSYASI", str(dosya))
    monkeypatch.delenv("BUFFER_API_KEY", raising=False)
    monkeypatch.setenv("BUFFER_API_KEY_2", "zaten-tanimli")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert bekci.anahtarlari_yukle() == ["BUFFER_API_KEY"]
    assert os.environ["BUFFER_API_KEY"] == "buf-gizli-1234567890"
    assert os.environ["BUFFER_API_KEY_2"] == "zaten-tanimli"
    assert "OPENAI_API_KEY" not in os.environ
    assert ortak.maskele("x buf-gizli-1234567890 y") == "x [GIZLI] y"


# ------------------------------------------------------------------ IG anahtar yenileme + GitHub

@pytest.fixture
def anahtar_ortami(tmp_path, monkeypatch):
    sec = tmp_path / "secrets"
    sec.mkdir()
    monkeypatch.setattr(profiller, "SECRETS_DIR", sec)
    (sec / "ig_yayin_aksam_dizisi.txt").write_text("IGAAeski-anahtar-0123456789abcdef", encoding="utf-8")
    yenile = mock.Mock(return_value=("IGAAyeni-anahtar-0123456789abcdef", 5184000))
    monkeypatch.setattr(instagram, "anahtar_yenile", yenile)
    monkeypatch.setattr(anahtar_yenile.shutil, "which", lambda ad: "gh")
    gh = mock.Mock(return_value=mock.Mock(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(anahtar_yenile, "_CALISTIR", gh)
    monkeypatch.setattr(anahtar_yenile, "_sahip_tokeni", lambda depo=None: None)
    return sec, yenile, gh


def test_secret_yazimi_depo_sahibinin_anahtariyla_yapilir(anahtar_ortami, monkeypatch):
    sec, yenile, gh = anahtar_ortami
    monkeypatch.setattr(anahtar_yenile, "_sahip_tokeni", lambda depo=None: "gho_sahip-anahtari-123456")
    ok, _ = anahtar_yenile.github_secret_yaz("IG_YAYIN_TOKEN_AKSAM_DIZISI", "IGAAdeger-0123456789abcdef")
    assert ok
    args, kw = gh.call_args
    assert kw["env"]["GH_TOKEN"] == "gho_sahip-anahtari-123456"
    assert all("gho_" not in parca for parca in args[0])


def test_yenilenen_anahtar_github_secretina_stdin_ile_yazilir(anahtar_ortami):
    sec, yenile, gh = anahtar_ortami
    sonuc = anahtar_yenile.ig_yenile(github=True, yazdir=lambda m: None)
    assert "yenilendi (60 gun)" in sonuc["TheUnfinishedai"] and "guncellendi" in sonuc["TheUnfinishedai"]
    assert (sec / "ig_yayin_aksam_dizisi.txt").read_text(encoding="utf-8") == "IGAAyeni-anahtar-0123456789abcdef"
    args, kw = gh.call_args
    assert args[0] == ["gh", "secret", "set", "IG_YAYIN_TOKEN_AKSAM_DIZISI", "-R", anahtar_yenile.DEPO]
    assert kw["input"] == "IGAAyeni-anahtar-0123456789abcdef"
    assert all("IGAA" not in parca for parca in args[0])  # deger komut satirinda YOK
    durum = json.loads((sec / "ig_yayin_aksam_dizisi_durum.json").read_text(encoding="utf-8"))
    assert durum["github_bekliyor"] is False
    # Ikinci cagri: 7 gun dolmadi, ne yenileme ne GitHub yazimi.
    anahtar_yenile.ig_yenile(github=True, yazdir=lambda m: None)
    assert yenile.call_count == 1 and gh.call_count == 1


def test_github_yazimi_olmazsa_sonraki_turda_yalniz_yazim_tekrarlanir(anahtar_ortami):
    sec, yenile, gh = anahtar_ortami
    gh.return_value = mock.Mock(returncode=1, stdout="", stderr="HTTP 401 IGAAyeni-anahtar-0123456789abcdef")
    sonuc = anahtar_yenile.ig_yenile(github=True, yazdir=lambda m: None)
    assert "YAZILAMADI" in sonuc["TheUnfinishedai"] and "IGAAyeni" not in sonuc["TheUnfinishedai"]
    gh.return_value = mock.Mock(returncode=0, stdout="", stderr="")
    sonuc = anahtar_yenile.ig_yenile(github=True, yazdir=lambda m: None)
    assert yenile.call_count == 1 and gh.call_count == 2 and "guncellendi" in sonuc["TheUnfinishedai"]


def test_elle_kaydedilmis_anahtar_kendiliginden_githuba_yazilmaz(anahtar_ortami):
    sec, yenile, gh = anahtar_ortami
    (sec / "ig_yayin_aksam_dizisi_durum.json").write_text(
        json.dumps({"yenilendi": datetime.now().isoformat(timespec="seconds")}), encoding="utf-8")
    anahtar_yenile.ig_yenile(github=True, yazdir=lambda m: None)
    assert yenile.call_count == 0 and gh.call_count == 0

"""Ucretsiz yol, GitHub baglantisi: yayin yapan canli is akislari anahtari REPO DEGISKENINDEN okur.

Gecis gunu = tek bir repo degiskeni (vars.UCRETSIZ_YAYIN). Bu testler sunu korur:
- anahtar sabit bir degerle YAZILMAMIS (bos degisken = bugunku Upload-Post davranisi),
- her is akisi YALNIZ kendi kanalinin belirteclerini alir (profiller.py adlariyla ayni),
- TikTok icin dogru Buffer hesabinin anahtari gelir (shad0wedhistory ikinci hesapta).
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from core.ucretsiz_yayin import profiller

KOK = Path(__file__).resolve().parent.parent
IS_AKISLARI = KOK / ".github" / "workflows"

# is akisi -> (yayin yapan is, Upload-Post profili)
YAYINCILAR = {
    "fear-slide.yml": ("produce-and-publish", "Youtube"),
    "fear-slide-hazir.yml": ("publish-ready", "Youtube"),
    "dark-fact.yml": ("produce-and-publish", "shad0wedhistory"),
    "galactic-daily.yml": ("produce-and-publish", "galacticexperimet"),
}
YAYIN_KOMUTLARI = ("yayinla.py", "series.series_runner", "series.approver", "series.performans",
                   "sehir_istekleri.py")


def _is_akisi(ad):
    return yaml.safe_load((IS_AKISLARI / ad).read_text(encoding="utf-8"))


@pytest.mark.parametrize("dosya", sorted(YAYINCILAR))
def test_anahtar_repo_degiskeninden_ve_yalniz_kanalin_belirtecleri(dosya):
    is_adi, profil_adi = YAYINCILAR[dosya]
    profil = profiller.profil_bul(profil_adi)
    ortam = _is_akisi(dosya)["jobs"][is_adi]["env"]
    assert ortam["UCRETSIZ_YAYIN"] == "${{ vars.UCRETSIZ_YAYIN }}"
    beklenen = {
        "UCRETSIZ_YAYIN",
        profiller.yt_belirtec_env(profil),
        profiller.ig_belirtec_env(profil),
        profiller.buffer_anahtar_env(profil),
    }
    gizli = {ad for ad, deger in ortam.items() if str(deger).startswith("${{ secrets.")}
    assert beklenen - {"UCRETSIZ_YAYIN"} <= gizli
    for ad in gizli:
        assert ortam[ad] == "${{ secrets.%s }}" % ad  # ad ile secret adi ayni, kopyala-yapistir hatasi yok
    # Baska kanalin belirteci bu ise girmez.
    yabanci = {a for a in ortam if a.startswith(("YT_YAYIN_TOKEN_", "IG_YAYIN_TOKEN_"))} - beklenen
    assert not yabanci


def test_yayin_komutu_kosan_her_canli_is_akisi_baglanmis():
    """Zamanlanmis (cron'u acik) ve yayin komutu kosan her is akisi listede olmali."""
    eksik = []
    for yol in sorted(IS_AKISLARI.glob("*.yml")):
        veri = yaml.safe_load(yol.read_text(encoding="utf-8"))
        tetik = veri.get("on", veri.get(True)) or {}
        if not isinstance(tetik, dict) or not tetik.get("schedule"):
            continue
        metin = yol.read_text(encoding="utf-8")
        if "konsept-testi" in yol.name:  # elle kapatildi (disabled_manually), tarihli tek seferlik cronlar
            continue
        if any(k in metin for k in YAYIN_KOMUTLARI) and yol.name not in YAYINCILAR:
            eksik.append(yol.name)
    assert not eksik, f"ucretsiz yol ortami baglanmamis canli is akisi: {eksik}"

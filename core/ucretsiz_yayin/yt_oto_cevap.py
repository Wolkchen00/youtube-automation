"""YouTube anahtar kelimeli ACIK cevap (Upload-Post AutoDM'in YouTube kolu). Yoklamali.

Upload-Post'ta Kisisel_Instagram/araclar/yayinla.py `dm.youtube.cevaplar` ile bir gonderiye
"takipci" kuruyordu: yorumda anahtar kelime gecen kisiye kanal yorumun altina acik cevap
yazar (en fazla 5 metin, sirayla). Ayni ayar bicimi burada: `dm {anahtar: [..],
youtube {cevaplar: [..]}}` (yayinla komutu `--oto-mesaj-json` ile ya da elle `yt-oto-cevap ekle`).

Calisma (yerel bekci her turda, bekci.py):
- commentThreads.list (part snippet,replies; 1 birim) ile yeni ust duzey yorumlar okunur.
  Yoklama araligi videonun yasiyla seyrelir (ilk 2 gun 15 dk, 7 gune dek 1 saat, sonra 3 saat).
- Eslesen yoruma comments.insert (parentId; 50 birim) ile cevap. Yorum basina TEK cevap:
  cevaptan ONCE yorum `gonderiliyor` diske yazilir; cevap kaybolursa (`belirsiz`) sonraki
  listede kanalin cevabi aranir, varsa tamam, yoksa bir kez daha denenir.
- Kanalin kendi yorumu, kanalin zaten cevapladigi yorum ve takipci kurulmadan onceki yorumlar
  (varsayilan; `--eskileri-de` ile acilir) atlanir.
- Tavanlar: tur basina TUR_TAVANI cevap; profil basina gunde GUNLUK_CEVAP cevap ve
  GUNLUK_BIRIM kota birimi (proje gunde 10.000 birim; yukleme 1.600 yer, ona yer kalsin).
  quotaExceeded gelirse o profil o gun durur.

TikTok oto cevabi YOK: TikTok'ta yorum okuma/yazma API'si yok (Buffer da vermiyor).

Kayit: `<kuyruk>/yt_oto_cevap.json`.
  python -m core.ucretsiz_yayin yt-oto-cevap [liste|ekle|sil ID|kos [--kuru]]
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone

from ..env import logger
from . import kuyruk, ortak, profiller

YT_API = "https://www.googleapis.com/youtube/v3"
VARSAYILAN_GUN = 15
TUR_TAVANI = 10
GUNLUK_CEVAP = int(os.getenv("UCRETSIZ_YAYIN_YT_CEVAP_GUNLUK", "") or 40)
GUNLUK_BIRIM = int(os.getenv("UCRETSIZ_YAYIN_YT_CEVAP_BIRIM", "") or 2500)
LISTE_BIRIM = 1
CEVAP_BIRIM = 50
AZAMI_SAYFA = 2
AZAMI_CEVAP = 5          # Upload-Post da en fazla 5 metin aliyordu
BELIRSIZ_BEKLEME = timedelta(minutes=20)
AZAMI_DENEME = 2
ESKI_PAYI = timedelta(minutes=10)
PT = timezone(timedelta(hours=-8))  # YouTube kotasi Pasifik gece yarisinda sifirlanir (yaklasik)
_VIDEO = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/|/embed/)([A-Za-z0-9_\-]{11})")


def _dosya():
    return kuyruk.klasor() / "yt_oto_cevap.json"


def _kilit():
    return kuyruk.dosya_kilidi(kuyruk.klasor() / "yt_oto_cevap.lock")


def _oku() -> dict:
    veri = kuyruk.json_oku(_dosya(), {"takipciler": [], "kota": {}})
    veri.setdefault("takipciler", [])
    veri.setdefault("kota", {})
    return veri


def _yaz(veri: dict) -> None:
    kuyruk.json_yaz(_dosya(), veri)


def video_kimligi(deger: str) -> str:
    metin = str(deger or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_\-]{11}", metin):
        return metin
    eslesme = _VIDEO.search(metin)
    if not eslesme:
        raise ortak.YayinHatasi(f"YouTube video kimligi cozulemedi: {metin[:80]}")
    return eslesme.group(1)


def _gun(an: datetime) -> str:
    return an.astimezone(PT).strftime("%Y-%m-%d")


def ekle(profil_adi: str, video: str, anahtarlar, cevaplar, *, gun: int = VARSAYILAN_GUN,
         eskileri_de: bool = False, baslangic=None) -> dict:
    """Videoya takipci kur (varsa ayarlari gunceller, cevaplananlar korunur).

    baslangic: zamanli videoda yayin ani; yoklama o ana dek beklemez kota harcamasin."""
    profil = profiller.profil_bul(profil_adi)
    if profil is None:
        raise ortak.YayinHatasi(f"profil tanimsiz: {profil_adi}")
    if not profil.get("youtube_kanal_id"):
        raise ortak.YayinHatasi(f"profil {profil['profil']} icin youtube_kanal_id tanimsiz")
    anahtarlar = [str(a).strip() for a in (anahtarlar or []) if str(a).strip()]
    cevaplar = [str(c).strip() for c in (cevaplar or []) if str(c).strip()][:AZAMI_CEVAP]
    if not anahtarlar or not cevaplar:
        raise ortak.YayinHatasi("YouTube oto cevap icin en az bir anahtar kelime ve bir cevap metni gerekli")
    vid = video_kimligi(video)
    an = ortak.simdi()
    bas = ortak.zaman_coz(baslangic) if baslangic else None
    yeni = {"id": f"{profil['profil']}:{vid}", "profil": profil["profil"], "video_id": vid,
            "kanal_id": profil["youtube_kanal_id"], "anahtarlar": anahtarlar, "cevaplar": cevaplar,
            "eskileri_de": bool(eskileri_de), "bitis": kuyruk._iso((bas or an) + timedelta(days=int(gun))),
            "baslangic": kuyruk._iso(bas or an), "sonraki_yoklama": kuyruk._iso(bas or an)}
    with _kilit():
        veri = _oku()
        for takipci in veri["takipciler"]:
            if takipci.get("id") == yeni["id"]:
                takipci.update(yeni)
                _yaz(veri)
                return takipci
        yeni.update({"olusturma": kuyruk._iso(an), "cevaplanan": {}, "atlanan": {}, "gonderilen": 0})
        veri["takipciler"].append(yeni)
        _yaz(veri)
    return yeni


def sil(takipci_id: str) -> bool:
    with _kilit():
        veri = _oku()
        once = len(veri["takipciler"])
        veri["takipciler"] = [t for t in veri["takipciler"] if t.get("id") != takipci_id]
        _yaz(veri)
        return len(veri["takipciler"]) != once


def liste() -> list[dict]:
    return _oku()["takipciler"] if _dosya().is_file() else []


def _aralik(takipci: dict, an: datetime) -> timedelta:
    bas = kuyruk._zaman(takipci.get("baslangic")) or an
    yas = an - bas
    if yas < timedelta(days=2):
        return timedelta(minutes=15)
    if yas < timedelta(days=7):
        return timedelta(hours=1)
    return timedelta(hours=3)


def _kota_ekle(profil: str, birim: int) -> None:
    an = ortak.simdi()
    with _kilit():
        veri = _oku()
        kota = veri["kota"].get(profil) or {}
        if kota.get("gun") != _gun(an):
            kota = {"gun": _gun(an), "birim": 0, "cevap": 0}
        kota["birim"] = int(kota.get("birim") or 0) + birim
        if birim >= CEVAP_BIRIM:
            kota["cevap"] = int(kota.get("cevap") or 0) + 1
        veri["kota"][profil] = kota
        _yaz(veri)


def _kota(profil: str) -> dict:
    kota = _oku()["kota"].get(profil) or {}
    return kota if kota.get("gun") == _gun(ortak.simdi()) else {"gun": _gun(ortak.simdi()), "birim": 0, "cevap": 0}


def _isaretle(takipci_id: str, alan: str, yorum_id: str, deger, **ust) -> None:
    with _kilit():
        veri = _oku()
        for takipci in veri["takipciler"]:
            if takipci.get("id") == takipci_id:
                hedef = takipci.setdefault(alan, {})
                if deger is None:
                    hedef.pop(yorum_id, None)
                else:
                    hedef[yorum_id] = deger
                takipci.update(ust)
        _yaz(veri)


def _takipci_guncelle(takipci_id: str, **alanlar) -> None:
    with _kilit():
        veri = _oku()
        for takipci in veri["takipciler"]:
            if takipci.get("id") == takipci_id:
                takipci.update(alanlar)
        _yaz(veri)


def _hata_nedeni(yanit) -> str:
    from . import youtube

    return youtube._hata_bilgisi(yanit)[0]


def _konular(oturum, takipci: dict) -> tuple[list[dict], int, str | None]:
    """(ust duzey yorum dizileri, harcanan birim, durdurma nedeni)."""
    dizi: list[dict] = []
    birim = 0
    sayfa = None
    for _ in range(AZAMI_SAYFA):
        params = {"part": "snippet,replies", "videoId": takipci["video_id"], "maxResults": "100",
                  "order": "time", "textFormat": "plainText"}
        if sayfa:
            params["pageToken"] = sayfa
        r = oturum.cagri("GET", f"{YT_API}/commentThreads", params=params, timeout=60)
        birim += LISTE_BIRIM
        if r.status_code != 200:
            neden = _hata_nedeni(r)
            return dizi, birim, neden or f"HTTP {r.status_code}"
        govde = ortak.json_govde(r)
        dizi.extend(o for o in govde.get("items") or [] if isinstance(o, dict))
        sayfa = govde.get("nextPageToken")
        if not sayfa:
            break
    return dizi, birim, None


def _kanal_cevabi(konu: dict, kanal_id: str) -> str | None:
    for cevap in ((konu.get("replies") or {}).get("comments") or []):
        oz = cevap.get("snippet") or {}
        if ((oz.get("authorChannelId") or {}).get("value")) == kanal_id:
            return str(cevap.get("id") or "") or "var"
    return None


def _cevap_yaz(oturum, konu_id: str, metin: str):
    return oturum.cagri("POST", f"{YT_API}/comments", params={"part": "snippet"}, timeout=60,
                        json={"snippet": {"parentId": konu_id, "textOriginal": metin}})


def tur(*, kuru: bool = False) -> dict:
    """Bir tur: aktif takipcilerin yeni yorumlarini oku, eslesenlere acik cevap yaz."""
    from . import oto_mesaj, youtube

    if not _dosya().is_file():
        return {"takipci": 0}
    an = ortak.simdi()
    ozet = {"takipci": 0, "yoklanan": 0, "cevaplanan": 0, "atlanan": 0, "hata": 0}
    hak = TUR_TAVANI
    oturumlar: dict[str, object] = {}
    duran: set[str] = set()
    for takipci in _oku()["takipciler"]:
        bitis = kuyruk._zaman(takipci.get("bitis"))
        if bitis is not None and bitis < an:
            continue
        ozet["takipci"] += 1
        profil_adi = takipci.get("profil")
        sonraki = kuyruk._zaman(takipci.get("sonraki_yoklama"))
        if profil_adi in duran or (sonraki is not None and sonraki > an):
            continue
        kota = _kota(profil_adi)
        if kota.get("durdu") or int(kota.get("birim") or 0) + LISTE_BIRIM > GUNLUK_BIRIM:
            ozet.setdefault("sinir", f"{profil_adi}: gunluk kota tavani")
            duran.add(profil_adi)
            continue
        if profil_adi not in oturumlar:
            profil = profiller.profil_bul(profil_adi)
            belirtec, kaynak = profiller.yt_belirtec(profil) if profil else (None, "profil yok")
            oturumlar[profil_adi] = youtube.Oturum(belirtec) if belirtec else None
            if belirtec is None:
                logger.warning(f"yt oto cevap: {profil_adi} YouTube izni yok ({kaynak})")
        oturum = oturumlar[profil_adi]
        if oturum is None:
            continue
        ozet["yoklanan"] += 1
        try:
            konular, birim, neden = _konular(oturum, takipci)
        except ortak.YayinHatasi as hata:
            logger.warning(f"yt oto cevap: {takipci['id']} yorumlari okunamadi ({ortak.maskele(hata)})")
            ozet["hata"] += 1
            continue
        if not kuru:
            _kota_ekle(profil_adi, birim)
        if neden in youtube.KOTA_NEDENLERI:
            _kota_durdur(profil_adi)
            duran.add(profil_adi)
            ozet["sinir"] = f"{profil_adi}: YouTube kotasi ({neden})"
            continue
        if neden:
            logger.warning(f"yt oto cevap: {takipci['id']} listelenemedi ({neden})")
            ozet["hata"] += 1
            if not kuru:
                _takipci_guncelle(takipci["id"], sonraki_yoklama=kuyruk._iso(an + timedelta(hours=3)))
            continue
        if not kuru:
            _takipci_guncelle(takipci["id"], sonraki_yoklama=kuyruk._iso(an + _aralik(takipci, an)),
                              son_yoklama=kuyruk._iso(an))
        cevaplanan = dict(takipci.get("cevaplanan") or {})
        atlanan = takipci.get("atlanan") or {}
        bas = kuyruk._zaman(takipci.get("olusturma")) or an
        sira = int(takipci.get("gonderilen") or 0)
        kanal_id = takipci["kanal_id"]
        for konu in sorted(konular, key=lambda k: str(((k.get("snippet") or {}).get("topLevelComment") or {})
                                                   .get("snippet", {}).get("publishedAt") or "")):
            konu_id = str(konu.get("id") or "")
            ust = ((konu.get("snippet") or {}).get("topLevelComment") or {})
            oz = ust.get("snippet") or {}
            if not konu_id or konu_id in atlanan:
                continue
            onceki = cevaplanan.get(konu_id)
            kanalin = _kanal_cevabi(konu, kanal_id)
            if onceki:
                if onceki.get("durum") == "gonderildi":
                    continue
                if kanalin:  # belirsiz/gonderiliyor kalan cevap gercekten yazilmis
                    if not kuru:
                        _isaretle(takipci["id"], "cevaplanan", konu_id,
                                  {**onceki, "durum": "gonderildi", "cevap_id": kanalin})
                    continue
                ts = kuyruk._zaman(onceki.get("ts")) or an
                if an - ts < BELIRSIZ_BEKLEME or int(onceki.get("deneme") or 1) >= AZAMI_DENEME:
                    continue
            if ((oz.get("authorChannelId") or {}).get("value")) == kanal_id:
                continue
            if not oto_mesaj.anahtar_eslesir(oz.get("textOriginal") or oz.get("textDisplay"), takipci.get("anahtarlar")):
                continue
            if kanalin:
                if not kuru:
                    _isaretle(takipci["id"], "atlanan", konu_id, "kanal zaten cevaplamis")
                ozet["atlanan"] += 1
                continue
            zaman = kuyruk._zaman(oz.get("publishedAt"))
            if not takipci.get("eskileri_de") and zaman is not None and zaman < bas - ESKI_PAYI:
                if not kuru:
                    _isaretle(takipci["id"], "atlanan", konu_id, "takipciden once yazilmis")
                ozet["atlanan"] += 1
                continue
            kota = _kota(profil_adi)
            if hak <= 0 or int(kota.get("cevap") or 0) >= GUNLUK_CEVAP or \
                    int(kota.get("birim") or 0) + CEVAP_BIRIM > GUNLUK_BIRIM:
                ozet["sinir"] = "tur/gunluk tavan doldu; kalanlar sonraki turda"
                hak = 0
                break
            metin = takipci["cevaplar"][sira % len(takipci["cevaplar"])]
            if kuru:
                logger.info(f"KURU: {takipci['id']} yorum {konu_id} icin acik cevap yazilacakti")
                continue
            kayit = {"durum": "gonderiliyor", "ts": kuyruk._iso(ortak.simdi()), "sira": sira,
                     "kullanici": oz.get("authorDisplayName"),
                     "deneme": int((onceki or {}).get("deneme") or 0) + 1}
            _isaretle(takipci["id"], "cevaplanan", konu_id, kayit)
            try:
                r = _cevap_yaz(oturum, konu_id, metin)
            except ortak.AgHatasi as hata:
                _isaretle(takipci["id"], "cevaplanan", konu_id,
                          {**kayit, "durum": "belirsiz", "hata": ortak.maskele(hata)[:200]})
                ozet["hata"] += 1
                continue
            _kota_ekle(profil_adi, CEVAP_BIRIM)
            if r.status_code == 200:
                sira += 1
                _isaretle(takipci["id"], "cevaplanan", konu_id,
                          {**kayit, "durum": "gonderildi", "cevap_id": ortak.json_govde(r).get("id")}, gonderilen=sira)
                ozet["cevaplanan"] += 1
                hak -= 1
                continue
            neden = _hata_nedeni(r)
            _isaretle(takipci["id"], "cevaplanan", konu_id, None)
            if neden in youtube.KOTA_NEDENLERI:
                _kota_durdur(profil_adi)
                duran.add(profil_adi)
                ozet["sinir"] = f"{profil_adi}: YouTube kotasi ({neden})"
                break
            _isaretle(takipci["id"], "atlanan", konu_id, f"HTTP {r.status_code} {neden}"[:200])
            ozet["hata"] += 1
    return ozet


def _kota_durdur(profil: str) -> None:
    an = ortak.simdi()
    with _kilit():
        veri = _oku()
        kota = veri["kota"].get(profil) or {}
        if kota.get("gun") != _gun(an):
            kota = {"gun": _gun(an), "birim": 0, "cevap": 0}
        kota["durdu"] = True
        veri["kota"][profil] = kota
        _yaz(veri)

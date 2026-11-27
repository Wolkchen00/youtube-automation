"""Ertelenmis isler kuyrugu: bu PC'de kosan yerel bekcinin (bekci.py) is listesi.

Neden var:
- Instagram'in sunucu tarafli zamanlamasi YOK. Ileri saatli Reels kuyruga girer, bekci
  saatinde paylasir (video kuyruk klasorune KOPYALANIR, kaynak tasinsa da durur).
  27 Kas faz 3: profilde Buffer IG kanali bagliysa ileri saatli IG Buffer'a gider
  (buffer_instagram.py); bu kuyruk o durumda yalniz yedek yoldur.
- YouTube'da zamanli (private + publishAt) videoya yorum yazilamaz. Ilk yorum kuyruga
  girer, bekci video herkese acilinca yazar.

GitHub'da kosan kanallar (AImagine, shad0wedhistory, galactic) hemen yayinlar: ileri saat
yok, ilk yorum yayinla birlikte yazilir, bu kuyruga hic girmez. Kuyruk dosyasi bu PC'ye
ozeldir (GitHub kosusunda kaybolur), bu yuzden yalniz elle/yerelde kullanilir.

Dosya: `UCRETSIZ_YAYIN_KUYRUK` klasoru (varsayilan `<depo>/yerel_kuyruk/`, git disi):
  kuyruk.json     isler (bu modul)
  videolar/       IG isleri icin video kopyalari (is bitince silinir)
  yayin_defteri.json  `yayinla` komutunun idempotens defteri (yayinla_komutu.py)

Mukerrer gonderi emniyeti:
1. Is kimligi (`kimlik`) tekildir; ayni kimlik ikinci kez eklenmez.
2. Islenmeden ONCE durum `isleniyor` diske yazilir. Yarida kalan (`isleniyor` kalmis) is
   KOR TEKRAR EDILMEZ: once platformda var mi diye bakilir (IG son gonderiler / YT yorum
   listesi), varsa `tamam`, yoksa tekrar denenir; bakilamiyorsa `belirsiz` kalir ve elle
   `kuyruk yeniden <id>` gerekir.
3. Sonuc kimlikleri (medya/yorum kimligi) kayda yazilir.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..env import PROJECT_ROOT, logger
from . import ortak

KUYRUK_ENV = "UCRETSIZ_YAYIN_KUYRUK"
TURLER = ("ig_yayin", "yt_ilk_yorum")
BITMIS = {"tamam", "hata", "kacti", "iptal"}
AZAMI_DENEME = 3
TEKRAR_ARALIGI = timedelta(minutes=10)
# Saatinde yapilamayan (PC kapaliydi) IG paylasiminin en gec yapilabilecegi an. Gecerse is
# `kacti` olur ve PAYLASILMAZ (ertesi gunun bolumuyle ust uste binmesin). Is basina degisir.
VARSAYILAN_GECIKME_TAVANI = timedelta(hours=12)
# Zamanli YouTube videosu bu kadar sure sonra hala herkese acik degilse ilk yorumdan vazgecilir.
YT_YORUM_BEKLEME_TAVANI = timedelta(hours=48)
KILIT_BEKLEME_SN = 30
KILIT_ESKIME_SN = 120

_UYU = time.sleep


def klasor() -> Path:
    ham = os.getenv(KUYRUK_ENV, "").strip()
    return Path(ham) if ham else PROJECT_ROOT / "yerel_kuyruk"


def _dosya() -> Path:
    return klasor() / "kuyruk.json"


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds")


def _zaman(deger) -> datetime | None:
    try:
        return ortak.zaman_coz(deger)
    except ortak.YayinHatasi:
        return None


def sha256(yol: Path) -> str:
    h = hashlib.sha256()
    with open(yol, "rb") as f:
        for parca in iter(lambda: f.read(1 << 20), b""):
            h.update(parca)
    return h.hexdigest()


# --------------------------------------------------------------------------- kilit + dosya

def surec_yasiyor(pid: int) -> bool:
    """Bu kimlikli surec hala calisiyor mu? Bilinemezse True (kilit korunur).

    Windows'ta os.kill(pid, 0) SURECI OLDURUR (TerminateProcess); bu yuzden OpenProcess ile bakilir."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            tutamac = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
            if not tutamac:
                return k32.GetLastError() == 5  # erisim reddi: surec var ama baskasinin
            try:
                kod = ctypes.c_ulong()
                if not k32.GetExitCodeProcess(tutamac, ctypes.byref(kod)):
                    return True
                return kod.value == 259  # STILL_ACTIVE
            finally:
                k32.CloseHandle(tutamac)
        except Exception:  # noqa: BLE001
            return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _kilit_sahibi(yol: Path) -> int | None:
    try:
        return int(yol.read_text(encoding="utf-8").split()[0])
    except (OSError, ValueError, IndexError):
        return None


@contextlib.contextmanager
def dosya_kilidi(yol: Path, *, bekle_sn: float = KILIT_BEKLEME_SN, eskime_sn: float = KILIT_ESKIME_SN):
    """O_EXCL kilit dosyasi. Sahibi olmus surec ya da eskime_sn'den eski kilit devralinir."""
    yol.parent.mkdir(parents=True, exist_ok=True)
    bitis = time.monotonic() + bekle_sn
    while True:
        try:
            fd = os.open(str(yol), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            break
        except FileExistsError:
            try:
                yas = time.time() - yol.stat().st_mtime
            except OSError:
                continue
            sahip = _kilit_sahibi(yol)
            if yas > 5 and sahip is not None and not surec_yasiyor(sahip):
                logger.warning(f"sahibi olmus kilit devraliniyor: {yol.name} (surec {sahip})")
                with contextlib.suppress(OSError):
                    yol.unlink()
                continue
            if yas > eskime_sn:
                logger.warning(f"eskimis kilit devraliniyor: {yol.name} ({int(yas)} sn)")
                with contextlib.suppress(OSError):
                    yol.unlink()
                continue
            if time.monotonic() >= bitis:
                raise TimeoutError(f"kilit alinamadi: {yol}")
            _UYU(0.2)
    try:
        os.write(fd, f"{os.getpid()} {_iso(ortak.simdi())}".encode())
        os.close(fd)
        yield
    finally:
        with contextlib.suppress(OSError):
            yol.unlink()


def json_oku(yol: Path, varsayilan):
    try:
        return json.loads(yol.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return varsayilan
    except (OSError, ValueError) as hata:
        # Bozuk dosya SESSIZCE sifirlanmaz: bekleyen isler kaybolur, mukerrer riski dogar.
        raise RuntimeError(f"{yol.name} okunamadi ({type(hata).__name__}); elle bak") from None


def json_yaz(yol: Path, veri) -> None:
    yol.parent.mkdir(parents=True, exist_ok=True)
    gecici = yol.with_name(f"{yol.name}.{os.getpid()}.tmp")
    gecici.write_text(json.dumps(veri, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for deneme in range(5):
        try:
            os.replace(gecici, yol)
            return
        except PermissionError:  # Windows: okuyan baska surec dosyayi tutuyor olabilir
            if deneme == 4:
                raise
            _UYU(0.2)


@contextlib.contextmanager
def _duzenle():
    """Kuyrugu kilit altinda oku, degistir, yaz."""
    with dosya_kilidi(klasor() / "kuyruk.lock"):
        veri = json_oku(_dosya(), {"isler": []})
        if not isinstance(veri, dict) or not isinstance(veri.get("isler"), list):
            raise RuntimeError("kuyruk.json bicimi bozuk; elle bak")
        yield veri
        json_yaz(_dosya(), veri)


def isler() -> list[dict]:
    veri = json_oku(_dosya(), {"isler": []})
    return list(veri.get("isler") or [])


def bul(is_id: str) -> dict | None:
    return next((i for i in isler() if i.get("id") == is_id), None)


# --------------------------------------------------------------------------- ekleme

def ekle(tur: str, kimlik: str, profil: str, zaman: datetime, veri: dict, *,
         en_gec: datetime | None = None) -> tuple[dict, bool]:
    """(is, yeni_mi). Ayni kimlikli is varsa DOKUNULMAZ, eskisi doner (idempotens)."""
    if tur not in TURLER:
        raise ValueError(f"bilinmeyen is turu: {tur}")
    if not kimlik:
        raise ValueError("is kimligi bos olamaz")
    is_id = f"{tur}:{kimlik}"
    an = ortak.simdi()
    with _duzenle() as kuyruk:
        for mevcut in kuyruk["isler"]:
            if mevcut.get("id") == is_id:
                return mevcut, False
        yeni = {
            "id": is_id,
            "tur": tur,
            "profil": profil,
            "zaman": _iso(zaman),
            "en_gec": _iso(en_gec) if en_gec else None,
            "durum": "bekliyor",
            "deneme": 0,
            "sonraki": _iso(zaman),
            "olusturma": _iso(an),
            "guncelleme": _iso(an),
            "veri": veri,
            "sonuc": None,
            "son_hata": None,
            "gecmis": [],
        }
        kuyruk["isler"].append(yeni)
        return yeni, True


def ig_ekle(kimlik: str, profil: str, video: Path, baslik: str, caption: str, zaman: datetime, *,
            ilk_yorum: str = "", secenekler: dict | None = None,
            gecikme_tavani: timedelta = VARSAYILAN_GECIKME_TAVANI) -> tuple[dict, bool]:
    """Ileri saatli Reels. Video kuyruk klasorune kopyalanir; ozet (sha256) kayda girer."""
    video = Path(video)
    oz = sha256(video)
    hedef = klasor() / "videolar" / f"{hashlib.sha256(kimlik.encode()).hexdigest()[:16]}_{oz[:12]}.mp4"
    mevcut = bul(f"ig_yayin:{kimlik}")
    if mevcut is not None:
        return mevcut, False
    hedef.parent.mkdir(parents=True, exist_ok=True)
    if not hedef.is_file() or sha256(hedef) != oz:
        shutil.copy2(video, hedef)
    secenekler = dict(secenekler or {})
    secenekler.pop("zaman", None)
    kapak = Path(str(secenekler.get("ig_kapak_dosya") or ""))
    if kapak.name and kapak.is_file():
        # Kapak da kopyalanir: kaynak klasor degisse de paylasim aninda yerinde olur.
        kapak_hedef = hedef.with_name(hedef.stem + "_kapak" + kapak.suffix.lower())
        shutil.copy2(kapak, kapak_hedef)
        secenekler["ig_kapak_dosya"] = str(kapak_hedef)
    veri = {"video": str(hedef), "kaynak": str(video), "sha256": oz, "baslik": baslik,
            "caption": caption, "ilk_yorum": ilk_yorum, "secenekler": secenekler}
    return ekle("ig_yayin", kimlik, profil, zaman, veri, en_gec=zaman + gecikme_tavani)


def yt_yorum_ekle(kimlik: str, profil: str, video_id: str, metin: str, zaman: datetime, *,
                  kanal_id: str | None = None) -> tuple[dict, bool]:
    veri = {"video_id": video_id, "metin": metin, "kanal_id": kanal_id}
    return ekle("yt_ilk_yorum", kimlik, profil, zaman, veri, en_gec=zaman + YT_YORUM_BEKLEME_TAVANI)


# --------------------------------------------------------------------------- durum degisimi

def guncelle(is_id: str, **alanlar) -> dict:
    with _duzenle() as kuyruk:
        for kayit in kuyruk["isler"]:
            if kayit.get("id") == is_id:
                eski = kayit.get("durum")
                kayit.update(alanlar)
                kayit["guncelleme"] = _iso(ortak.simdi())
                if alanlar.get("durum") and alanlar["durum"] != eski:
                    kayit.setdefault("gecmis", []).append(
                        {"ts": kayit["guncelleme"], "durum": alanlar["durum"],
                         "not": ortak.maskele(str(alanlar.get("son_hata") or ""))[:200] or None})
                return dict(kayit)
    raise KeyError(is_id)


def yeniden(is_id: str) -> dict:
    """Elle: belirsiz/hata/kacti isi bekliyor'a cevir (operator platformu kontrol ettikten sonra)."""
    return guncelle(is_id, durum="bekliyor", deneme=0, sonraki=_iso(ortak.simdi()),
                    en_gec=_iso(ortak.simdi() + VARSAYILAN_GECIKME_TAVANI), son_hata=None)


def iptal(is_id: str) -> dict:
    return guncelle(is_id, durum="iptal")


def temizle(gun: int = 14) -> int:
    """Bitmis ve `gun`den eski isleri ve videolarini sil. Silinen is sayisi."""
    sinir = ortak.simdi() - timedelta(days=gun)
    silinen = 0
    with _duzenle() as kuyruk:
        kalan = []
        for kayit in kuyruk["isler"]:
            zaman = _zaman(kayit.get("guncelleme"))
            if kayit.get("durum") in BITMIS and zaman is not None and zaman < sinir:
                silinen += 1
                continue
            kalan.append(kayit)
        kuyruk["isler"] = kalan
    return silinen


def video_sil(kayit: dict) -> None:
    veri = kayit.get("veri") or {}
    for ham in (veri.get("video"), (veri.get("secenekler") or {}).get("ig_kapak_dosya")):
        yol = Path(str(ham or ""))
        if yol.name and yol.parent == klasor() / "videolar":
            with contextlib.suppress(OSError):
                yol.unlink()


# --------------------------------------------------------------------------- secim

def zamani_gelenler(an: datetime | None = None, *, on_pencere: timedelta = timedelta(0)) -> list[dict]:
    """Islenecek isler (zaman sirasiyla): `sonraki` <= an + on_pencere olan bekliyor/belirsiz isler
    ve her `isleniyor` (onceki kosu yarida kalmis, once mutabakat gerekir).

    belirsiz: gonderinin sonucu bilinmiyor (IG media_publish cevabi kayboldu). Her turda
    yalniz MUTABAKAT yapilir; gonderilmedigi kanitlanmadan yeniden gonderilmez."""
    an = an or ortak.simdi()
    secilen = []
    for kayit in isler():
        durum = kayit.get("durum")
        if durum == "isleniyor":
            secilen.append(kayit)
        elif durum in ("bekliyor", "belirsiz"):
            sonraki = _zaman(kayit.get("sonraki")) or _zaman(kayit.get("zaman"))
            if sonraki is not None and sonraki <= an + on_pencere:
                secilen.append(kayit)
    return sorted(secilen, key=lambda k: str(k.get("sonraki") or k.get("zaman")))

"""Buffer'a ileri saatli kurdugumuz gonderilerin takibi; yerel bekci her turda kosar (bekci.py).

Neden var:
- Buffer videoyu gonderi ANINDA barindirma adresinden ceker (27 Kas: kayitli kaynak adres
  degismiyor). Aksam Dizisi ~8 gun ileri zamanlar; adres o ana dek yasamali.
- Buffer ucretsiz plani Instagram ilk yorumunu yazmaz (`firstComment` hakki yok).

Her kayit icin:
1. Gonderi saatinden ONCE: gunde bir (ve adresin omru bitmeden 1 gun once) adres okunuyor mu
   bakilir. Olduyse ya da gonderiden once dolacaksa yerel kopyadan yeniden barindirilir ve
   Buffer gonderisi `editPost` ile guncellenir (yalniz assets; 27 Kas taslakta olculdu:
   dueAt ve metin aynen kalir). Bu turlar Buffer'a istek ATMAZ (yalniz adres okunur).
2. Gonderi saatinden SONRA: Buffer durumu okunur (gonderi basina 1 istek; ilk saat 10 dk,
   sonra 30 dk arayla). sent: yerel kopya ve Drive kopyasi silinir, IG ilk yorumu varsa 3.
   error: alarm. 48 saat icinde gitmezse alarm, takip biter.
3. IG ilk yorumu: Buffer'in externalLink'i (Reels adresi) /me/media permalink'leriyle
   eslestirilir (olmazsa caption + zaman). Yazmadan ONCE hesabin ayni metinli yorumu var mi
   bakilir; yazarken `isleniyor` diske yazilir; cevap kaybolursa `belirsiz` olur ve sonraki
   turda once yorum listesine bakilir (iki yorum yazilmaz). 48 saatte olmazsa vazgecilir.

PC kapaliysa is sonra yapilir (ilk yorum gec yazilir, adres yenilemesi gecikir).
Dosya: `<kuyruk>/buffer_takip.json`; videolar `<kuyruk>/buffer_videolar/` (git disi).

  python -m core.ucretsiz_yayin buffer-takip [liste|kos [--kuru]]
"""
from __future__ import annotations

import contextlib
import re
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from ..env import logger
from . import barindirma, kuyruk, ortak, profiller

SAGLIK_ARALIGI = timedelta(days=1)
YENILEME_ONCESI = timedelta(days=1)
SAAT_SONRASI_ILK = timedelta(minutes=3)
YOKLAMA_KISA = timedelta(minutes=10)
YOKLAMA_UZUN = timedelta(minutes=30)
EN_KISA = timedelta(minutes=10)
VAZGECME = timedelta(hours=48)
YORUM_AZAMI_DENEME = 3
HATA_KOPYA_OMRU = timedelta(days=3)
BITMIS = {"tamam", "hata", "silindi"}
_KISA_KOD = re.compile(r"instagram\.com/(?:[^/?#]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_\-]+)")


def _dosya() -> Path:
    return kuyruk.klasor() / "buffer_takip.json"


def video_klasoru() -> Path:
    return kuyruk.klasor() / "buffer_videolar"


def _kilit():
    return kuyruk.dosya_kilidi(kuyruk.klasor() / "buffer_takip.lock")


def _oku() -> dict:
    veri = kuyruk.json_oku(_dosya(), {"gonderiler": []})
    if not isinstance(veri, dict) or not isinstance(veri.get("gonderiler"), list):
        raise RuntimeError("buffer_takip.json bicimi bozuk; elle bak")
    return veri


def _z(deger) -> datetime | None:
    return kuyruk._zaman(deger)


def liste() -> list[dict]:
    return list(_oku()["gonderiler"]) if _dosya().is_file() else []


def bul(post_id: str) -> dict | None:
    return next((k for k in liste() if k.get("id") == post_id), None)


# --------------------------------------------------------------------------- kayit

def video_sakla(dosya) -> Path:
    """Gidecek dosyanin kopyasi: gonderi gidene dek burada durur (adres olurse yeniden barindirilir)."""
    dosya = Path(dosya)
    hedef = video_klasoru() / f"{kuyruk.sha256(dosya)[:12]}_{uuid.uuid4().hex[:8]}{dosya.suffix or '.mp4'}"
    hedef.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(dosya, hedef)
    return hedef


def _sonraki(kayit: dict, an: datetime) -> datetime:
    saat = _z(kayit.get("due_at")) or an
    bitis = _z(kayit.get("barindirma_bitis"))
    adaylar = [an + SAGLIK_ARALIGI]
    if saat > an:
        adaylar.append(saat + SAAT_SONRASI_ILK)
        if bitis is not None and bitis < saat + barindirma.OMUR_PAYI:
            adaylar.append(bitis - YENILEME_ONCESI)
    else:
        adaylar.append(an + (YOKLAMA_KISA if an - saat < timedelta(hours=1) else YOKLAMA_UZUN))
    return max(min(adaylar), an + EN_KISA)


def kaydet(*, post_id: str, profil: str, platform: str, anahtar_env: str, kanal, due_at, video,
           adres: str, servis: str, ofset: int | None = None, ilk_yorum: str = "", caption: str = "") -> dict:
    an = ortak.simdi()
    kayit = {
        "id": str(post_id), "profil": profil, "platform": platform, "anahtar_env": anahtar_env,
        "kanal": kanal, "due_at": kuyruk._iso(_z(due_at) or an), "durum": "bekliyor",
        "video": str(video) if video else None, "adres": adres, "barindirma": servis,
        "barindirma_bitis": kuyruk._iso(b) if (b := barindirma.bitis(servis, an)) else None,
        "ofset": ofset, "ilk_yorum": str(ilk_yorum or ""), "caption": str(caption or ""),
        "saglik_son": kuyruk._iso(an), "yenileme": 0, "yorum": None, "son_hata": None,
        "olusturma": kuyruk._iso(an), "guncelleme": kuyruk._iso(an), "gecmis": [],
    }
    kayit["sonraki"] = kuyruk._iso(_sonraki(kayit, an))
    with _kilit():
        veri = _oku()
        veri["gonderiler"] = [k for k in veri["gonderiler"] if k.get("id") != kayit["id"]] + [kayit]
        kuyruk.json_yaz(_dosya(), veri)
    return kayit


def guncelle(post_id: str, **alanlar) -> dict:
    with _kilit():
        veri = _oku()
        for kayit in veri["gonderiler"]:
            if kayit.get("id") == post_id:
                eski = kayit.get("durum")
                kayit.update(alanlar)
                kayit["guncelleme"] = kuyruk._iso(ortak.simdi())
                if alanlar.get("durum") and alanlar["durum"] != eski:
                    kayit.setdefault("gecmis", []).append(
                        {"ts": kayit["guncelleme"], "durum": alanlar["durum"],
                         "not": ortak.maskele(str(alanlar.get("son_hata") or ""))[:200] or None})
                kuyruk.json_yaz(_dosya(), veri)
                return dict(kayit)
    raise KeyError(post_id)


def _kopya_sil(kayit: dict) -> None:
    yol = Path(str(kayit.get("video") or ""))
    if yol.name and yol.parent == video_klasoru():
        with contextlib.suppress(OSError):
            yol.unlink()


def temizle(gun: int = 14) -> int:
    """Bitmis kayitlarin kopyalarini sil (hata olanlari 3 gun sonra); `gun`den eski bitmisleri dusur."""
    an = ortak.simdi()
    if not _dosya().is_file():
        return 0
    silinen = 0
    with _kilit():
        veri = _oku()
        kalan = []
        for kayit in veri["gonderiler"]:
            zaman = _z(kayit.get("guncelleme")) or an
            if kayit.get("durum") in BITMIS:
                if kayit.get("durum") != "hata" or an - zaman > HATA_KOPYA_OMRU:
                    _kopya_sil(kayit)
                if an - zaman > timedelta(days=gun):
                    silinen += 1
                    continue
            kalan.append(kayit)
        veri["gonderiler"] = kalan
        kuyruk.json_yaz(_dosya(), veri)
    return silinen


# --------------------------------------------------------------------------- tur

class _Baglam:
    def __init__(self, kuru: bool, alarm):
        self.kuru = kuru
        self.alarm = alarm or (lambda metin: logger.error(f"🚨 buffer takip: {metin}"))
        self._buffer: dict[str, object] = {}
        self._ig: dict[str, tuple] = {}

    def buffer(self, env_adi: str):
        from . import tiktok_buffer

        if env_adi not in self._buffer:
            anahtar, _ = profiller.env_anahtari(env_adi)
            self._buffer[env_adi] = tiktok_buffer.Buffer(anahtar) if anahtar else None
        return self._buffer[env_adi]

    def ig(self, profil_adi: str) -> tuple[str, str, str] | None:
        """(anahtar, hesap kimligi, kullanici adi) ya da None. Yanlis hesapta KimlikHatasi."""
        from . import instagram

        if profil_adi not in self._ig:
            profil = profiller.profil_bul(profil_adi)
            tok, _ = profiller.ig_belirtec(profil) if profil else (None, "")
            if not tok:
                self._ig[profil_adi] = None
            else:
                me = instagram.hesap(tok)
                kullanici = str(me.get("username") or "")
                beklenen = (profil or {}).get("ig_kullanici")
                if beklenen and kullanici.casefold() != str(beklenen).casefold():
                    raise ortak.KimlikHatasi(f"YANLIS HESAP: IG anahtari @{kullanici}, @{beklenen} bekleniyor")
                self._ig[profil_adi] = (tok, str(me.get("user_id") or me.get("id") or ""), kullanici)
        return self._ig[profil_adi]


def _yeniden_barindir(kayit: dict, an: datetime, baglam: _Baglam, neden: str) -> dict:
    from . import tiktok_buffer

    video = Path(str(kayit.get("video") or ""))
    ilk_sorun = not kayit.get("son_hata")  # ayni sorun icin her turda alarm atilmasin
    if not video.name or not video.is_file():
        if ilk_sorun:
            baglam.alarm(f"{kayit['platform']} {kayit['id']}: {neden} ve yerel kopya yok; Buffer gonderisi "
                         "saatinde video bulamayabilir (Buffer'da elle bak)")
        return guncelle(kayit["id"], saglik_son=kuyruk._iso(an), son_hata=f"{neden}; yerel kopya yok",
                        sonraki=kuyruk._iso(_sonraki(kayit, an)))
    b = baglam.buffer(kayit["anahtar_env"])
    if b is None:
        return guncelle(kayit["id"], son_hata=f"{neden}; Buffer anahtari yok ({kayit['anahtar_env']})",
                        sonraki=kuyruk._iso(an + timedelta(hours=1)))
    saat = _z(kayit["due_at"]) or an
    denenen = 0
    for adres, servis in barindirma.adresler(video, en_az_sure=max(saat - an, timedelta(0)),
                                             sira_=barindirma.buffer_sira(), yenilenebilir=True):
        denenen += 1
        try:
            tiktok_buffer.adres_degistir(b, kayit["id"], adres, kayit.get("ofset"))
        except ortak.YayinHatasi as hata:
            barindirma.birak(adres, servis)
            if tiktok_buffer.OKUNAMADI in str(hata).lower() and denenen < tiktok_buffer.AZAMI_BARINDIRMA:
                continue
            raise
        eski_adres, eski_servis = kayit.get("adres"), kayit.get("barindirma")
        yeni_bitis = barindirma.bitis(servis, an)
        guncel = guncelle(kayit["id"], adres=adres, barindirma=servis,
                          barindirma_bitis=kuyruk._iso(yeni_bitis) if yeni_bitis else None,
                          yenileme=int(kayit.get("yenileme") or 0) + 1, saglik_son=kuyruk._iso(an), son_hata=None)
        guncel = guncelle(kayit["id"], sonraki=kuyruk._iso(_sonraki(guncel, an)))
        if eski_adres != adres:
            barindirma.birak(eski_adres, eski_servis)
        logger.info(f"buffer takip: {kayit['id']} videosu {servis} uzerine tasindi ({neden})")
        return guncel
    if ilk_sorun:
        baglam.alarm(f"{kayit['platform']} {kayit['id']}: {neden}; yeniden barindirilamadi, saatte bir tekrar")
    return guncelle(kayit["id"], son_hata=f"{neden}; yeniden barindirilamadi",
                    sonraki=kuyruk._iso(an + timedelta(hours=1)))


def _saglik(kayit: dict, an: datetime, baglam: _Baglam) -> dict:
    son = _z(kayit.get("saglik_son"))
    bitis = _z(kayit.get("barindirma_bitis"))
    saat = _z(kayit["due_at"]) or an
    dolacak = bitis is not None and bitis < saat + barindirma.OMUR_PAYI and bitis - an <= YENILEME_ONCESI
    if son is not None and an - son < SAGLIK_ARALIGI and not dolacak:
        return guncelle(kayit["id"], sonraki=kuyruk._iso(_sonraki(kayit, an)))
    canli = bool(kayit.get("adres")) and barindirma.erisilebilir(kayit["adres"])
    if canli and not dolacak:
        return guncelle(kayit["id"], saglik_son=kuyruk._iso(an), sonraki=kuyruk._iso(_sonraki(kayit, an)))
    neden = "video adresi olmus" if not canli else f"video adresi {kayit.get('barindirma_bitis')} doluyor"
    if baglam.kuru:
        logger.info(f"KURU: {kayit['id']} yeniden barindirilacakti ({neden})")
        return kayit
    return _yeniden_barindir(kayit, an, baglam, neden)


def _buffer_durumu(kayit: dict, an: datetime, baglam: _Baglam) -> dict:
    from . import tiktok_buffer

    b = baglam.buffer(kayit["anahtar_env"])
    if b is None:
        return guncelle(kayit["id"], son_hata=f"Buffer anahtari yok ({kayit['anahtar_env']})",
                        sonraki=kuyruk._iso(an + timedelta(hours=1)))
    try:
        post = tiktok_buffer.gonderi(b, kayit["id"])
    except ortak.KotaHatasi:
        raise
    except ortak.YayinHatasi as hata:
        if "not found" in str(hata).lower():
            post = {}
        else:
            raise
    saat = _z(kayit["due_at"]) or an
    if not post:
        _kopya_sil(kayit)
        barindirma.birak(kayit.get("adres"), kayit.get("barindirma"))
        baglam.alarm(f"{kayit['platform']} {kayit['id']}: gonderi Buffer'da yok (elle silinmis olabilir)")
        return guncelle(kayit["id"], durum="silindi", son_hata="Buffer'da gonderi yok")
    durum = str(post.get("status") or "")
    if durum == "sent":
        _kopya_sil(kayit)
        barindirma.birak(kayit.get("adres"), kayit.get("barindirma"))
        yorum_var = kayit.get("platform") == "instagram" and bool(kayit.get("ilk_yorum"))
        return guncelle(kayit["id"], durum="yorum" if yorum_var else "tamam", son_hata=None,
                        external_link=post.get("externalLink"), sent_at=post.get("sentAt"),
                        yorum={"durum": "bekliyor", "deneme": 0} if yorum_var else None,
                        sonraki=kuyruk._iso(an))
    if durum == "error":
        mesaj = ortak.maskele(str((post.get("error") or {}).get("message") or "bilinmeyen hata"))[:300]
        baglam.alarm(f"{kayit['platform']} {kayit['id']}: Buffer gonderisi HATA verdi: {mesaj}")
        return guncelle(kayit["id"], durum="hata", son_hata=f"Buffer: {mesaj}")
    if an - saat > VAZGECME:
        baglam.alarm(f"{kayit['platform']} {kayit['id']}: Buffer 48 saatte gondermedi (durum {durum})")
        return guncelle(kayit["id"], durum="hata", son_hata=f"48 saatte gitmedi (durum {durum})")
    return guncelle(kayit["id"], son_hata=None, sonraki=kuyruk._iso(_sonraki(kayit, an)))


def kisa_kod(adres) -> str | None:
    eslesme = _KISA_KOD.search(str(adres or ""))
    return eslesme.group(1) if eslesme else None


def _medya_bul(tok: str, kayit: dict, bas: datetime) -> str | None:
    from . import instagram

    medyalar = instagram.son_gonderiler(tok, limit=25)
    kod = kisa_kod(kayit.get("external_link"))
    if kod:
        for medya in medyalar:
            if kisa_kod(medya.get("permalink")) == kod:
                return str(medya.get("id") or "") or None
    hedef = " ".join(str(kayit.get("caption") or "").split())
    if not hedef:
        return None
    for medya in medyalar:
        zaman = _z(str(medya.get("timestamp") or "").replace("+0000", "+00:00"))
        if zaman is not None and zaman < bas - timedelta(minutes=10):
            continue
        if " ".join(str(medya.get("caption") or "").split()) == hedef:
            return str(medya.get("id") or "") or None
    return None


def kendi_yorumu(tok: str, medya_id: str, hesap_id: str, kullanici: str, metin: str) -> str | None:
    """Hesabin bu gonderide ayni metinli yorumu var mi (iki ilk yorum olmasin)."""
    from . import instagram

    hedef = " ".join(str(metin or "").split())
    imlec = None
    for _ in range(3):
        params = {"fields": "id,text,username,from", "limit": "50"}
        if imlec:
            params["after"] = imlec
        veri = instagram.cagri("GET", f"{instagram.IG_API}/{medya_id}/comments", tok, params=params)
        for yorum in veri.get("data") or []:
            yazar = yorum.get("from") or {}
            ad = str(yorum.get("username") or yazar.get("username") or "")
            bizim = (hesap_id and str(yazar.get("id") or "") == hesap_id) or \
                (kullanici and ad.casefold() == kullanici.casefold())
            if bizim and " ".join(str(yorum.get("text") or "").split()) == hedef:
                return str(yorum.get("id") or "") or "var"
        imlec = ((veri.get("paging") or {}).get("cursors") or {}).get("after")
        if not (veri.get("paging") or {}).get("next") or not imlec:
            return None
    return None


def _ig_yorum(kayit: dict, an: datetime, baglam: _Baglam) -> dict:
    from . import instagram

    yorum = dict(kayit.get("yorum") or {})
    bas = _z(kayit.get("sent_at")) or _z(kayit.get("due_at")) or an
    if an - bas > VAZGECME:
        baglam.alarm(f"instagram {kayit['id']}: ilk yorum 48 saatte yazilamadi ({yorum.get('son_hata')})")
        return guncelle(kayit["id"], durum="tamam", yorum={**yorum, "durum": "kacti"},
                        son_hata="ilk yorum 48 saatte yazilamadi")
    ig = baglam.ig(kayit["profil"])
    if ig is None:
        return guncelle(kayit["id"], yorum={**yorum, "son_hata": "Instagram anahtari yok"},
                        sonraki=kuyruk._iso(an + timedelta(hours=1)))
    tok, hesap_id, kullanici = ig
    medya_id = yorum.get("medya_id") or _medya_bul(tok, kayit, bas)
    if not medya_id:
        return guncelle(kayit["id"], yorum={**yorum, "son_hata": "gonderi Instagram'da henuz bulunamadi"},
                        sonraki=kuyruk._iso(an + YOKLAMA_KISA))
    yorum["medya_id"] = medya_id
    metin = kayit["ilk_yorum"]
    mevcut = kendi_yorumu(tok, medya_id, hesap_id, kullanici, metin)
    if mevcut:
        return guncelle(kayit["id"], durum="tamam", son_hata=None,
                        yorum={**yorum, "durum": "tamam", "yorum_id": mevcut, "son_hata": None})
    if baglam.kuru:
        logger.info(f"KURU: {kayit['id']} Instagram ilk yorumu yazilacakti (medya {medya_id})")
        return kayit
    guncelle(kayit["id"], yorum={**yorum, "durum": "isleniyor", "ts": kuyruk._iso(an)})
    try:
        cevap = instagram.cagri("POST", f"{instagram.IG_API}/{medya_id}/comments", tok, data={"message": metin})
    except ortak.AgHatasi as hata:
        # Yorum yazilmis olabilir: sonraki tur once listeye bakar (iki yorum yazilmaz).
        return guncelle(kayit["id"], yorum={**yorum, "durum": "belirsiz", "son_hata": ortak.maskele(hata)[:200]},
                        sonraki=kuyruk._iso(an + YOKLAMA_KISA))
    except ortak.YayinHatasi as hata:
        deneme = int(yorum.get("deneme") or 0) + 1
        metin_hata = ortak.maskele(hata)[:200]
        if deneme >= YORUM_AZAMI_DENEME:
            baglam.alarm(f"instagram {kayit['id']}: ilk yorum {deneme} denemede yazilamadi: {metin_hata}")
            return guncelle(kayit["id"], durum="tamam", son_hata=f"ilk yorum yazilamadi: {metin_hata}",
                            yorum={**yorum, "durum": "hata", "deneme": deneme, "son_hata": metin_hata})
        return guncelle(kayit["id"], yorum={**yorum, "durum": "bekliyor", "deneme": deneme, "son_hata": metin_hata},
                        sonraki=kuyruk._iso(an + YOKLAMA_KISA * deneme))
    return guncelle(kayit["id"], durum="tamam", son_hata=None,
                    yorum={**yorum, "durum": "tamam", "yorum_id": cevap.get("id"), "son_hata": None})


def isle(kayit: dict, an: datetime, baglam: _Baglam) -> dict:
    durum = kayit.get("durum")
    if durum == "yorum":
        return _ig_yorum(kayit, an, baglam)
    saat = _z(kayit.get("due_at")) or an
    if an < saat:
        return _saglik(kayit, an, baglam)
    if baglam.kuru:
        logger.info(f"KURU: {kayit['id']} Buffer durumu okunacakti")
        return kayit
    return _buffer_durumu(kayit, an, baglam)


def tur(*, kuru: bool = False, alarm=None) -> dict:
    """Saati gelen takip kayitlarini isle. Ozet sayilari doner; istisna firlatmaz."""
    if not _dosya().is_file():
        return {"takip": 0}
    an = ortak.simdi()
    baglam = _Baglam(kuru, alarm)
    ozet = {"takip": 0, "islenen": 0, "gonderildi": 0, "ilk_yorum": 0, "yenilenen": 0, "hata": 0}
    for kayit in liste():
        if kayit.get("durum") in BITMIS:
            continue
        ozet["takip"] += 1
        sonraki = _z(kayit.get("sonraki"))
        if sonraki is not None and sonraki > an:
            continue
        ozet["islenen"] += 1
        try:
            sonuc = isle(kayit, an, baglam)
            if sonuc.get("durum") == "yorum":  # ayni turda ilk yorumu da dene
                sonuc = _ig_yorum(sonuc, an, baglam)
        except ortak.KotaHatasi as hata:
            guncelle(kayit["id"], son_hata=ortak.maskele(hata)[:200], sonraki=kuyruk._iso(an + timedelta(hours=1)))
            ozet["hata"] += 1
            continue
        except Exception as hata:  # noqa: BLE001 , tek kayit turu dusurmez
            metin = ortak.maskele(f"{type(hata).__name__}: {hata}")[:300]
            logger.error(f"❌ buffer takip {kayit.get('id')}: {metin}")
            with contextlib.suppress(KeyError, RuntimeError, OSError, TimeoutError):
                guncelle(kayit["id"], son_hata=metin, sonraki=kuyruk._iso(an + timedelta(minutes=30)))
            ozet["hata"] += 1
            continue
        if sonuc.get("durum") in ("yorum", "tamam") and kayit.get("durum") == "bekliyor":
            ozet["gonderildi"] += 1
        if (sonuc.get("yorum") or {}).get("durum") == "tamam" and (kayit.get("yorum") or {}).get("durum") != "tamam":
            ozet["ilk_yorum"] += 1
        if int(sonuc.get("yenileme") or 0) > int(kayit.get("yenileme") or 0):
            ozet["yenilenen"] += 1
        if sonuc.get("durum") == "hata":
            ozet["hata"] += 1
    return ozet


def durum_metni() -> str:
    satirlar = []
    for k in liste():
        yorum = (k.get("yorum") or {}).get("durum")
        satirlar.append(f"{k.get('durum'):9} {k.get('platform'):9} {k.get('due_at')}  {k.get('id')}  "
                        f"{k.get('barindirma')}  yorum={yorum or '-'}  {(k.get('son_hata') or '')[:70]}")
    return "\n".join(satirlar) or "takipte Buffer gonderisi yok"

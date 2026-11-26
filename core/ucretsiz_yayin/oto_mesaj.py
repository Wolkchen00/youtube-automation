"""Instagram oto mesaji (Upload-Post AutoDM'in yerine): anahtar kelimeli yoruma ozel cevap.

IHSAN DUYGU'nun (@theihsanduygu) yayin akisi bir gonderiye "takipci" kurar: yorumda anahtar
kelime gecen kisiye Instagram ozel mesaji gider (Meta "private reply": alici `comment_id`).
Bu modul yoklamalidir: yerel bekci her turda kayitli gonderilerin yorumlarini okur.

Meta sinirlari (kod bunlara gore davranir):
- Yorum basina TEK ozel cevap; yorum 7 gunden eskiyse cevap verilemez (atlanir).
- Hesap anahtari instagram_business_manage_messages izni tasimali (26 Kas: 5 hesapta var).
- Istek siniri: tur basina en fazla TUR_TAVANI, saatte SAATLIK_TAVAN mesaj (Upload-Post
  ucretli planda gunde 500 cevap veriyordu; burada temkinli tavan). Sinir hatasinda tur durur.

Cevaplanan yorumlar kayda yazilir (`cevaplanan`): ayni yoruma ikinci mesaj GITMEZ. Mesaj
gitmeden ONCE yorum `gonderiliyor` olarak isaretlenir; tur yarida kalirsa o yorum tekrar
denenmez (cift mesajdansa eksik mesaj), `liste` ciktisinda gorunur.

Kayit: `<kuyruk klasoru>/oto_mesaj.json`. Kurulum:
  python -m core.ucretsiz_yayin oto-mesaj ekle --profil sentinalihsandaily --medya <id|link> \\
      --anahtar LINK,link --mesaj "Linkin burada" --dugme "Siteye git=https://..." [--gun 15]

TikTok ve YouTube acik cevaplari (Upload-Post'ta vardi) bu surumde YOK: TikTok yorumlari
Buffer'da okunamiyor; YouTube acik cevabi istenirse comments.insert(parentId) ile eklenebilir.
"""
from __future__ import annotations

import json
import re
from datetime import timedelta

from ..env import logger
from . import kuyruk, ortak, profiller

VARSAYILAN_GUN = 15
CEVAP_PENCERESI = timedelta(days=7)
TUR_TAVANI = 20
SAATLIK_TAVAN = 60
AZAMI_SAYFA = 3
SINIR_KODLARI = {4, 17, 32, 613}


def _dosya():
    return kuyruk.klasor() / "oto_mesaj.json"


def _oku() -> dict:
    veri = kuyruk.json_oku(_dosya(), {"takipciler": [], "gonderimler": []})
    veri.setdefault("takipciler", [])
    veri.setdefault("gonderimler", [])
    return veri


def _kaydet(veri: dict) -> None:
    kuyruk.json_yaz(_dosya(), veri)


def _kilit():
    return kuyruk.dosya_kilidi(kuyruk.klasor() / "oto_mesaj.lock")


def anahtar_eslesir(metin: str, anahtarlar) -> bool:
    """Anahtar kelime yorumda ayri bir kelime olarak geciyor mu (buyuk/kucuk harf duyarsiz)."""
    govde = str(metin or "").casefold()
    for anahtar in anahtarlar or []:
        a = str(anahtar or "").strip().casefold()
        if a and re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", govde):
            return True
    return False


def _medya_coz(tok: str, medya: str) -> str:
    deger = str(medya or "").strip()
    if deger.isdigit():
        return deger
    from . import instagram
    hedef = deger.split("?")[0].rstrip("/")
    for oge in instagram.son_gonderiler(tok, limit=50):
        if str(oge.get("permalink") or "").split("?")[0].rstrip("/") == hedef:
            return str(oge["id"])
    raise ortak.YayinHatasi(f"gonderi son 50 paylasimda bulunamadi: {deger[:80]}")


def ekle(profil_adi: str, medya: str, anahtarlar, mesaj: str, *, dugmeler=None,
         gun: int = VARSAYILAN_GUN, sablon: bool = False) -> dict:
    """Gonderiye takipci kur (ayni gonderi varsa ayarlari gunceller, cevaplananlar korunur)."""
    profil = profiller.profil_bul(profil_adi)
    if profil is None:
        raise ortak.YayinHatasi(f"profil tanimsiz: {profil_adi}")
    anahtarlar = [str(a).strip() for a in (anahtarlar or []) if str(a).strip()]
    if not anahtarlar or not str(mesaj or "").strip():
        raise ortak.YayinHatasi("oto mesaj icin en az bir anahtar kelime ve mesaj gerekli")
    tok, kaynak = profiller.ig_belirtec(profil)
    if not tok:
        raise ortak.KimlikHatasi(f"Instagram anahtari yok ({kaynak})")
    medya_id = _medya_coz(tok, medya)
    an = ortak.simdi()
    yeni = {"id": f"{profil['profil']}:{medya_id}", "profil": profil["profil"], "medya_id": medya_id,
            "anahtarlar": anahtarlar, "mesaj": str(mesaj).strip(),
            "dugmeler": [dict(d) for d in (dugmeler or []) if d.get("url")], "sablon": bool(sablon),
            "bitis": kuyruk._iso(an + timedelta(days=int(gun))), "olusturma": kuyruk._iso(an)}
    with _kilit():
        veri = _oku()
        for takipci in veri["takipciler"]:
            if takipci.get("id") == yeni["id"]:
                takipci.update({k: v for k, v in yeni.items() if k != "olusturma"})
                _kaydet(veri)
                return takipci
        yeni.update({"cevaplanan": {}, "atlanan": {}})
        veri["takipciler"].append(yeni)
        _kaydet(veri)
    return yeni


def sil(takipci_id: str) -> bool:
    with _kilit():
        veri = _oku()
        once = len(veri["takipciler"])
        veri["takipciler"] = [t for t in veri["takipciler"] if t.get("id") != takipci_id]
        _kaydet(veri)
        return len(veri["takipciler"]) != once


def _mesaj_govdesi(takipci: dict, sablonla: bool) -> dict:
    metin = takipci["mesaj"]
    dugmeler = takipci.get("dugmeler") or []
    if dugmeler and sablonla:
        return {"attachment": {"type": "template", "payload": {
            "template_type": "button", "text": metin[:640],
            "buttons": [{"type": "web_url", "url": d["url"], "title": str(d.get("title") or "Ac")[:20]}
                        for d in dugmeler[:3]]}}}
    if dugmeler:
        metin = metin + "\n\n" + "\n".join(f"{d.get('title') or ''}: {d['url']}".strip(": ") for d in dugmeler)
    return {"text": metin[:1000]}


def _gonder(tok: str, hesap_id: str, yorum_id: str, takipci: dict) -> str:
    from . import instagram

    def _istek(govde):
        return instagram.cagri("POST", f"{instagram.IG_API}/{hesap_id}/messages", tok, data={
            "recipient": json.dumps({"comment_id": yorum_id}), "message": json.dumps(govde)})

    if takipci.get("sablon") and takipci.get("dugmeler"):
        try:
            return str(_istek(_mesaj_govdesi(takipci, True)).get("message_id") or "")
        except instagram.IgHatasi as hata:
            if hata.kod in SINIR_KODLARI:
                raise
            logger.warning(f"oto mesaj: dugme sablonu reddedildi ({hata}); duz metinle gonderiliyor")
    return str(_istek(_mesaj_govdesi(takipci, False)).get("message_id") or "")


def _yorumlar(tok: str, medya_id: str) -> list[dict]:
    from . import instagram

    sonuc: list[dict] = []
    sonraki = None
    for _ in range(AZAMI_SAYFA):
        params = {"fields": "id,text,timestamp,username,from", "limit": "50"}
        if sonraki:
            params["after"] = sonraki
        veri = instagram.cagri("GET", f"{instagram.IG_API}/{medya_id}/comments", tok, params=params)
        sonuc.extend(y for y in veri.get("data") or [] if isinstance(y, dict))
        sonraki = ((veri.get("paging") or {}).get("cursors") or {}).get("after")
        if not (veri.get("paging") or {}).get("next") or not sonraki:
            break
    return sonuc


def _isaretle(takipci_id: str, alan: str, yorum_id: str, deger, *, gonderim: bool = False) -> None:
    """Tek yorumun durumunu kilit altinda dosyaya yaz (ayni anda `ekle` calissa da kayip olmaz)."""
    with _kilit():
        veri = _oku()
        for takipci in veri["takipciler"]:
            if takipci.get("id") == takipci_id:
                hedef = takipci.setdefault(alan, {})
                if deger is None:
                    hedef.pop(yorum_id, None)
                else:
                    hedef[yorum_id] = deger
        if gonderim:
            veri["gonderimler"].append(kuyruk._iso(ortak.simdi()))
        _kaydet(veri)


def tur(*, kuru: bool = False) -> dict:
    """Bir tur: aktif takipcilerin yorumlarini oku, eslesenlere ozel mesaj gonder."""
    from . import instagram

    if not _dosya().is_file():
        return {"takipci": 0}
    ozet = {"takipci": 0, "gonderilen": 0, "atlanan": 0, "hata": 0}
    an = ortak.simdi()
    saat_once = an - timedelta(hours=1)
    with _kilit():
        veri = _oku()
        veri["gonderimler"] = [t for t in veri["gonderimler"] if (kuyruk._zaman(t) or saat_once) > saat_once]
        _kaydet(veri)
    hak = max(0, min(TUR_TAVANI, SAATLIK_TAVAN - len(veri["gonderimler"])))
    hesaplar: dict[str, tuple[str, str, str]] = {}
    for takipci in veri["takipciler"]:
        bitis = kuyruk._zaman(takipci.get("bitis"))
        if bitis is not None and bitis < an:
            continue
        ozet["takipci"] += 1
        profil = profiller.profil_bul(takipci.get("profil"))
        if profil is None:
            continue
        if takipci["profil"] not in hesaplar:
            tok, _ = profiller.ig_belirtec(profil)
            if not tok:
                logger.warning(f"oto mesaj: {takipci['profil']} Instagram anahtari yok")
                continue
            me = instagram.hesap(tok)
            hesaplar[takipci["profil"]] = (tok, str(me.get("user_id") or me.get("id") or ""),
                                           str(me.get("username") or ""))
        tok, hesap_id, kullanici = hesaplar[takipci["profil"]]
        cevaplanan = takipci.get("cevaplanan") or {}
        atlanan = takipci.get("atlanan") or {}
        try:
            yorumlar = _yorumlar(tok, takipci["medya_id"])
        except ortak.YayinHatasi as hata:
            logger.warning(f"oto mesaj: {takipci['id']} yorumlari okunamadi ({ortak.maskele(hata)})")
            ozet["hata"] += 1
            continue
        for yorum in sorted(yorumlar, key=lambda y: str(y.get("timestamp") or "")):
            yid = str(yorum.get("id") or "")
            if not yid or yid in cevaplanan or yid in atlanan:
                continue
            yazar = yorum.get("from") or {}
            ad = str(yorum.get("username") or yazar.get("username") or "")
            if str(yazar.get("id") or "") == hesap_id or (kullanici and ad.casefold() == kullanici.casefold()):
                continue
            if not anahtar_eslesir(yorum.get("text"), takipci.get("anahtarlar")):
                continue
            zaman = kuyruk._zaman(str(yorum.get("timestamp") or "").replace("+0000", "+00:00"))
            if zaman is not None and an - zaman > CEVAP_PENCERESI:
                _isaretle(takipci["id"], "atlanan", yid, "7 gunluk cevap penceresi gecti")
                ozet["atlanan"] += 1
                continue
            if hak <= 0:
                ozet["sinir"] = "tur/saat tavani doldu; kalanlar sonraki turda"
                break
            if kuru:
                logger.info(f"KURU: {takipci['id']} yorum {yid} icin mesaj gidecekti")
                continue
            kayit = {"durum": "gonderiliyor", "ts": kuyruk._iso(ortak.simdi()), "kullanici": ad}
            _isaretle(takipci["id"], "cevaplanan", yid, kayit)
            try:
                mesaj_id = _gonder(tok, hesap_id, yid, takipci)
            except instagram.IgHatasi as hata:
                _isaretle(takipci["id"], "cevaplanan", yid, None)
                if hata.kod in SINIR_KODLARI:
                    ozet["sinir"] = ortak.maskele(hata)[:200]
                    hak = 0
                    break
                _isaretle(takipci["id"], "atlanan", yid, ortak.maskele(hata)[:200])
                ozet["hata"] += 1
                continue
            except ortak.AgHatasi as hata:
                # Istek ulasmis olabilir: yorum isaretli kalir, TEKRAR DENENMEZ (cift mesaj olmasin).
                _isaretle(takipci["id"], "cevaplanan", yid,
                          {**kayit, "durum": "belirsiz", "hata": ortak.maskele(hata)[:200]})
                ozet["hata"] += 1
                continue
            _isaretle(takipci["id"], "cevaplanan", yid, {**kayit, "durum": "gonderildi", "mesaj_id": mesaj_id},
                      gonderim=True)
            ozet["gonderilen"] += 1
            hak -= 1
    return ozet


def liste() -> list[dict]:
    return _oku()["takipciler"] if _dosya().is_file() else []

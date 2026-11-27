"""Ileri saatli Instagram Reels'i Buffer'da zamanlar (graph.instagram.com'da sunucu zamanlamasi yok).

Faz 2'de ileri saatli IG bu PC'nin yerel kuyruguna giriyordu (PC saatinde acik olmali). Profilde
`buffer_instagram` (Buffer'daki IG kanal adi) varsa ve kanal bagliysa gonderi Buffer'a
customScheduled olarak kurulur; PC kapali olsa da Buffer saatinde paylasir. Kanal yoksa
yayinla komutu eskisi gibi yerel kuyruga duser (acik uyari yazar). Hemen paylasilan IG yine
dogrudan graph'tan gider (yerel cover_url ve aninda ilk yorum orada var).

Sema (27 Kas introspection): InstagramPostMetadataInput { type: PostType! (reel),
shouldShareToFeed: Boolean!, isAiGenerated, firstComment, collaborators, link, geolocation,
stickerFields, trialReelGraduationStrategy (automatic|manual) }; VideoAssetInput { url,
thumbnailUrl, metadata { thumbnailOffset, title } }.

27 Kas olcumleri:
- Iki ucretsiz Buffer hesabinin haklarinda `firstComment` ve `customVideoThumbnailInstagram`
  YOK. Bu yuzden ilk yorum Buffer'a VERILMEZ: bekci (buffer_takip.py) gonderi gidince graph
  API'siyle yazar. Ozel kapak: kapak_karesi.py son kare hilesi + thumbnailOffset; thumbnailUrl
  gonderilmez.
- Var olmayan kanal kimligiyle createPost (saveToDraft) `NotFoundError: Channel not found`
  dondu: type reel, shouldShareToFeed, isAiGenerated, firstComment, trialReelGraduationStrategy
  automatic, collaborators, thumbnailOffset, thumbnailUrl alanlarinin hepsi GraphQL girdi
  dogrulamasini GECIYOR (gonderi olusmadi). Hak duzeyindeki kabul (ucretsiz plan hangisini
  sessizce atar, hangisini reddeder) IG kanali baglaninca `python -m core.ucretsiz_yayin
  buffer-ig-dene` ile TASLAKTA olculmeli: bugun iki hesapta da IG kanali yok.
- Reels kullanici etiketi (user_tags) Buffer girdisinde YOK (`tagUsersInImages` yalniz
  gorsel): verilirse uyari yazilir, caption'daki @kredi satiri kalir. Etiket sart ise
  `ig_buffer: False` (yerel kuyruk, PC saatinde acik olmali).
- Instagram kabi drive ve kie adreslerinden FINISHED (barindirma.py tablosu): Buffer IG'ye
  hangi adresi verirse versin video cekilebilir.

Canli gonderi olmadan olculemeyenler: Buffer thumbnailOffset'i IG'ye thumb_offset olarak
geciriyor mu (TikTok taslaginda Buffer'in kendi kapak karesi dogru kareyi gosterdi); deneme
reels'te shouldShareToFeed (False gonderilir).
"""
from __future__ import annotations

from datetime import timedelta

from ..env import logger
from . import ortak, profiller, tiktok_buffer

DENEME_STRATEJISI = {"SS_PERFORMANCE": "automatic", "MANUAL": "manual"}
EN_YAKIN = tiktok_buffer.ZAMAN_PAYI + timedelta(minutes=1)


def kanal_durumu(profil: dict) -> tuple[dict | None, str]:
    """(Buffer IG kanali ya da None, aciklama). Ag cagrisi yapar (org + kanal listesi, 2 istek)."""
    kanal_adi = profiller.buffer_kanal_adi(profil, "instagram")
    if not kanal_adi:
        return None, "profilde buffer_instagram tanimsiz"
    anahtar, kaynak = profiller.buffer_anahtar(profil, "instagram")
    if not anahtar:
        return None, f"Buffer anahtari {kaynak}"
    try:
        b = tiktok_buffer.Buffer(anahtar)
        kanal = tiktok_buffer.kanal_bul(b, tiktok_buffer.organizasyon(b), kanal_adi, "instagram")
    except ortak.YayinHatasi as hata:
        return None, ortak.maskele(hata)
    return kanal, f"Buffer IG kanali bagli: {kanal.get('name')}"


def metadata(sec) -> tuple[dict, list[str]]:
    """Buffer `metadata.instagram` ve uyarilar."""
    from . import instagram

    meta: dict = {"type": "reel", "shouldShareToFeed": bool(sec.ig_akisa_paylas)}
    uyarilar: list[str] = []
    strateji = instagram._deneme_stratejisi(sec.ig_deneme)
    if strateji:
        meta["trialReelGraduationStrategy"] = DENEME_STRATEJISI[strateji]
        meta["shouldShareToFeed"] = False  # deneme reel takipciye/akisa gitmez (graph'ta share_to_feed yok)
    if sec.yapay_zeka is not None:
        meta["isAiGenerated"] = bool(sec.yapay_zeka)
    if sec.ig_ortak_hesaplar:
        meta["collaborators"] = [str(u).lstrip("@") for u in sec.ig_ortak_hesaplar]
    if sec.ig_kullanici_etiketleri:
        uyarilar.append("Buffer Reels kullanici etiketini (user_tags) desteklemiyor; etiket konmadi "
                        "(caption'daki @ satiri duruyor)")
    if sec.ig_kapak_url and not sec.ig_kapak_dosya:
        uyarilar.append("Buffer ucretsiz plani kapak adresi almaz; ig_kapak_url kullanilmadi "
                        "(kapak icin ig_kapak_dosya ver)")
    return meta, uyarilar


def zamanla(video_path, baslik: str, social_caption: str, ilk_yorum: str, sec, profil: dict) -> dict | None:
    from dataclasses import replace

    from . import instagram

    en_erken = ortak.simdi() + EN_YAKIN
    zaman = ortak.zaman_coz(sec.zaman)
    if zaman is None or zaman < en_erken:
        # Buffer'a giden IG her zaman ZAMANLI kalir (hemen paylasima donerse ilk yorum takibe girmez).
        sec = replace(sec, zaman=en_erken.isoformat())
    caption = instagram.caption_kur(baslik, social_caption)
    meta, uyarilar = metadata(sec)
    ek: dict = {"trial": instagram._deneme_stratejisi(sec.ig_deneme)}
    if ilk_yorum:
        ek["first_comment"] = "bekci yazacak (Buffer gonderdikten sonra)"
    logger.info(f"INSTAGRAM ileri saatli: Buffer'da zamanlaniyor (kanal {profiller.buffer_kanal_adi(profil, 'instagram')})")
    return tiktok_buffer.paylas(
        "instagram", profil, video_path, caption, {"instagram": meta}, sec,
        kapak_dosya=sec.ig_kapak_dosya, sabit_ofset=sec.ig_kapak_ms, uyarilar=uyarilar, ek=ek,
        takip_ek={"ilk_yorum": ilk_yorum or "", "caption": caption}, on_hazirlik=instagram.ig_kopya)


# --------------------------------------------------------------------------- taslak denemesi

TASLAK_OKU = """query($i:PostInput!){ post(input:$i){ id status
  metadata{ __typename ... on InstagramPostMetadata { type shouldShareToFeed isAiGenerated firstComment
    trialReelGraduationStrategy } }
  assets{ __typename ... on VideoAsset { thumbnail video { durationMs thumbnailOffset } } } } }"""


def taslak_dene(profil: dict, yazdir=print) -> list[dict]:
    """IG kanali baglaninca BIR KEZ: ucretsiz planin hangi IG alanini kabul ettigini TASLAKTA olc.

    Bos deneme videosu (ffmpeg) + kirmizi kapak karesi barindirilir; her secenek icin
    saveToDraft taslak acilir, geri okunur ve HEMEN silinir. Hicbir sey yayinlanmaz."""
    import subprocess
    import tempfile
    from pathlib import Path

    from . import barindirma, kapak_karesi

    kanal, neden = kanal_durumu(profil)
    if kanal is None:
        yazdir(f"olcum yapilmadi: {neden}")
        return []
    anahtar, _ = profiller.buffer_anahtar(profil, "instagram")
    b = tiktok_buffer.Buffer(anahtar)
    sonuclar: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="buffer_ig_dene_") as gecici:
        g = Path(gecici)
        for argv in (["-f", "lavfi", "-i", "color=c=0x203040:s=1080x1920:r=30:d=4", "-f", "lavfi", "-i",
                      "anullsrc=r=48000:cl=stereo", "-t", "4", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                      "-c:a", "aac", "-shortest", str(g / "bos.mp4")],
                     ["-f", "lavfi", "-i", "color=c=red:s=1080x1920:d=1", "-frames:v", "1", str(g / "kapak.jpg")]):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *argv], check=True, timeout=120,
                           creationflags=kapak_karesi.NO_WINDOW)
        video, ofset = kapak_karesi.kapakli_kopya(g / "bos.mp4", g / "kapak.jpg", g)
        adres, servis = next(barindirma.adresler(video, en_az_sure=None, sira_=barindirma.buffer_sira()), (None, None))
        if not adres:
            yazdir("olcum yapilmadi: deneme videosu barindirilamadi")
            return []
        kapak_url = barindirma.gorsel_adresi(g / "kapak.jpg")
        temel = {"type": "reel", "shouldShareToFeed": True, "isAiGenerated": True}
        denemeler = [("temel (reel, akis, yapay zeka etiketi, kapak karesi)", temel, {}),
                     ("+ firstComment", {**temel, "firstComment": "deneme ilk yorum?"}, {}),
                     ("+ deneme reels (automatic)", {**temel, "shouldShareToFeed": False,
                                                    "trialReelGraduationStrategy": "automatic"}, {})]
        if kapak_url:
            denemeler.append(("+ thumbnailUrl (ozel kapak gorseli)", temel, {"thumbnailUrl": kapak_url}))
        try:
            for ad, meta, video_ek in denemeler:
                girdi = tiktok_buffer.girdi(kanal["id"], "DENEME TASLAGI, yayinlanmayacak", adres,
                                            {"instagram": meta}, ortak.simdi() + timedelta(days=3), ofset)
                girdi["assets"][0]["video"].update(video_ek)
                girdi["saveToDraft"] = True
                cevap = b.sor(tiktok_buffer.OLUSTUR, {"i": girdi}).get("createPost") or {}
                kayit = {"deneme": ad, "sonuc": cevap.get("__typename"), "mesaj": ortak.maskele(cevap.get("message") or "")[:200]}
                post_id = ((cevap.get("post") or {}).get("id"))
                if post_id:
                    try:
                        okunan = b.sor(TASLAK_OKU, {"i": {"id": post_id}}).get("post") or {}
                        kayit["durum"] = okunan.get("status")
                        kayit["kalan_alanlar"] = okunan.get("metadata")
                        kayit["video"] = [(a.get("video") or {}) for a in okunan.get("assets") or []]
                    finally:
                        kayit["silindi"] = tiktok_buffer.sil(b, post_id)
                sonuclar.append(kayit)
                yazdir(f"{ad}: {kayit}")
        finally:
            barindirma.birak(adres, servis)
    return sonuclar

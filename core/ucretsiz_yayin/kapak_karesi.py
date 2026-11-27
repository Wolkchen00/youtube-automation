"""Ozel kapak icin son kare hilesi: kapak gorseli videonun SONUNA kisa bir parca olarak eklenir.

Neden: Buffer ucretsiz plani ozel kapak gorseli gondermez (`customVideoThumbnailInstagram`
hakki yok, TikTok API'si zaten yalniz kare zamani alir). Ikisi de kapak KARESINI
`thumbnailOffset` (ms) ile secer. Kapak gorselini videonun sonuna ~0.3 sn eklersek ve
offset'i o parcanin ortasina koyarsak kapak bizim gorselimiz olur.

Kurallar:
- Kaynak dosyaya DOKUNULMAZ; gecici kopya uretilir.
- Kopya kaynakla ayni cozunurluk, fps, piksel bicimi ve SAR'dadir; ses varsa kapak parcasi
  sessiz sesle doldurulur (ornekleme hizi ve kanal duzeni ayni). Kaynak sesi video suresine
  kirpilir/doldurulur, kuyruk kaymasin.
- Uretimden sonra ffprobe ile denetlenir (sure, akislar, boyut). Tutmazsa YayinHatasi:
  cagiran orijinal videoyla, kapaksiz devam eder (paylasim kapak yuzunden DUSMEZ).
- Gorsel en-boy orani farkliysa KIRPILMAZ (bolum numarasi yazisi kesilmesin), siyahla doldurulur.

Bedeli: video ~0.3 sn uzar ve dongu sonunda kapak bir an gorunur.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

from ..env import logger
from . import ortak

PARCA_SN = 0.3
SURE_TOLERANSI_SN = 0.12
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
KODLAMA_ZAMAN_ASIMI_SN = 1800
UYUMLU_PIKSEL = ("yuv420p", "yuvj420p")


def _calistir(argv: list[str], zaman_asimi: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          creationflags=NO_WINDOW, timeout=zaman_asimi)


def olc(dosya) -> dict:
    """ffprobe ozeti: genislik, yukseklik, fps, piksel, sar, sure, kodek, ses (ya da None)."""
    if not shutil.which("ffprobe"):
        raise ortak.YayinHatasi("ffprobe yok; kapak karesi eklenemez")
    r = _calistir(["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(dosya)])
    if r.returncode != 0:
        raise ortak.YayinHatasi(f"ffprobe okuyamadi: {Path(dosya).name}")
    try:
        veri = json.loads(r.stdout)
    except ValueError:
        raise ortak.YayinHatasi("ffprobe ciktisi JSON degil") from None
    akislar = veri.get("streams") or []
    video = next((a for a in akislar if a.get("codec_type") == "video"
                  and not (a.get("disposition") or {}).get("attached_pic")), None)
    if not video:
        raise ortak.YayinHatasi(f"video akisi yok: {Path(dosya).name}")
    ses = next((a for a in akislar if a.get("codec_type") == "audio"), None)
    fps_metin = str(video.get("avg_frame_rate") or "0/0")
    if fps_metin in ("0/0", "0/1"):
        fps_metin = str(video.get("r_frame_rate") or "30/1")
    try:
        fps = Fraction(fps_metin)
    except (ValueError, ZeroDivisionError):
        fps = Fraction(30)
    if not 1 <= fps <= 240:
        fps = Fraction(30)
    sure = None
    for kaynak in (video.get("duration"), (veri.get("format") or {}).get("duration")):
        try:
            sure = float(kaynak)
            break
        except (TypeError, ValueError):
            continue
    if not sure or sure <= 0:
        raise ortak.YayinHatasi("video suresi okunamadi")
    sar = str(video.get("sample_aspect_ratio") or "1:1")
    if sar in ("0:1", "N/A", ""):
        sar = "1:1"
    ses_bilgi = None
    if ses:
        kanal = int(ses.get("channels") or 2)
        ses_bilgi = {
            "kodek": ses.get("codec_name"),
            "hiz": int(ses.get("sample_rate") or 48000),
            "kanal": kanal,
            "duzen": str(ses.get("channel_layout") or ("mono" if kanal == 1 else "stereo")),
        }
    return {
        "genislik": int(video.get("width") or 0),
        "yukseklik": int(video.get("height") or 0),
        "fps": fps,
        "piksel": str(video.get("pix_fmt") or "yuv420p"),
        "sar": sar,
        "sure": sure,
        "kodek": video.get("codec_name"),
        "ses": ses_bilgi,
    }


def offset_ms(kaynak_sure: float, parca_sn: float = PARCA_SN) -> int:
    """Kapak parcasinin ortasi (ms): Buffer/TikTok/IG `thumbnailOffset` bu kareyi kapak yapar."""
    return int(round((kaynak_sure + parca_sn / 2) * 1000))


def komut(video, kapak, hedef, bilgi: dict, parca_sn: float = PARCA_SN) -> list[str]:
    g, y = bilgi["genislik"], bilgi["yukseklik"]
    fps = bilgi["fps"]
    fps_metin = f"{fps.numerator}/{fps.denominator}"
    piksel = bilgi["piksel"] if bilgi["piksel"] in UYUMLU_PIKSEL else "yuv420p"
    sar = bilgi["sar"].replace(":", "/")
    sure = f"{bilgi['sure']:.6f}"
    parca = f"{parca_sn:.3f}"
    argv = ["ffmpeg", "-loglevel", "error", "-nostdin", "-y", "-i", str(video),
            "-loop", "1", "-framerate", fps_metin, "-t", parca, "-i", str(kapak)]
    ses = bilgi.get("ses")
    if ses:
        argv += ["-f", "lavfi", "-t", parca, "-i", f"anullsrc=r={ses['hiz']}:cl={ses['duzen']}"]
    filtre = (
        f"[0:v]trim=duration={sure},setpts=PTS-STARTPTS,setsar={sar},format={piksel}[v0];"
        f"[1:v]scale={g}:{y}:force_original_aspect_ratio=decrease,"
        f"pad={g}:{y}:(ow-iw)/2:(oh-ih)/2:color=black,setsar={sar},fps={fps_metin},"
        f"format={piksel},trim=duration={parca},setpts=PTS-STARTPTS[v1];"
    )
    if ses:
        bicim = f"aformat=sample_rates={ses['hiz']}:channel_layouts={ses['duzen']}"
        filtre += (f"[0:a]{bicim},apad,atrim=duration={sure},asetpts=PTS-STARTPTS[a0];"
                   f"[2:a]{bicim},atrim=duration={parca},asetpts=PTS-STARTPTS[a1];"
                   "[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")
        haritalar = ["-map", "[v]", "-map", "[a]", "-c:a", "aac", "-b:a", "192k", "-ar", str(ses["hiz"])]
    else:
        filtre += "[v0][v1]concat=n=2:v=1:a=0[v]"
        haritalar = ["-map", "[v]"]
    return argv + ["-filter_complex", filtre, *haritalar, "-c:v", "libx264", "-preset", "veryfast",
                   "-crf", "18", "-r", fps_metin, "-pix_fmt", piksel, "-movflags", "+faststart", str(hedef)]


def dogrula(kaynak: dict, cikti: dict, parca_sn: float = PARCA_SN) -> list[str]:
    """Kopya kaynakla uyumlu mu? Sorun listesi (bos = tamam)."""
    sorunlar = []
    if (cikti["genislik"], cikti["yukseklik"]) != (kaynak["genislik"], kaynak["yukseklik"]):
        sorunlar.append(f"boyut {cikti['genislik']}x{cikti['yukseklik']} != "
                        f"{kaynak['genislik']}x{kaynak['yukseklik']}")
    if cikti["kodek"] != "h264":
        sorunlar.append(f"kodek {cikti['kodek']}")
    if abs(float(cikti["fps"]) - float(kaynak["fps"])) > 0.05:
        sorunlar.append(f"fps {float(cikti['fps']):.3f} != {float(kaynak['fps']):.3f}")
    beklenen_piksel = kaynak["piksel"] if kaynak["piksel"] in UYUMLU_PIKSEL else "yuv420p"
    if cikti["piksel"] != beklenen_piksel:
        sorunlar.append(f"piksel {cikti['piksel']} != {beklenen_piksel}")
    if bool(cikti["ses"]) != bool(kaynak["ses"]):
        sorunlar.append("ses akisi " + ("eksik" if kaynak["ses"] else "fazla"))
    beklenen = kaynak["sure"] + parca_sn
    if abs(cikti["sure"] - beklenen) > SURE_TOLERANSI_SN:
        sorunlar.append(f"sure {cikti['sure']:.3f} sn, beklenen {beklenen:.3f}")
    return sorunlar


def kapakli_kopya(video, kapak, hedef_klasor, *, parca_sn: float = PARCA_SN) -> tuple[Path, int]:
    """(kapakli kopya, thumbnailOffset ms). Olmazsa YayinHatasi (orijinale dokunulmaz)."""
    video, kapak = Path(video), Path(kapak)
    if not kapak.is_file() or kapak.stat().st_size == 0:
        raise ortak.YayinHatasi(f"kapak gorseli yok: {kapak.name}")
    if not shutil.which("ffmpeg"):
        raise ortak.YayinHatasi("ffmpeg yok; kapak karesi eklenemez")
    bilgi = olc(video)
    hedef = Path(hedef_klasor) / f"{video.stem}_kapakli.mp4"
    hedef.parent.mkdir(parents=True, exist_ok=True)
    try:
        r = _calistir(komut(video, kapak, hedef, bilgi, parca_sn), zaman_asimi=KODLAMA_ZAMAN_ASIMI_SN)
    except subprocess.TimeoutExpired:
        raise ortak.YayinHatasi("kapak karesi kodlamasi zaman asimina ugradi") from None
    if r.returncode != 0 or not hedef.is_file():
        raise ortak.YayinHatasi(f"kapak karesi eklenemedi (ffmpeg {r.returncode}): {(r.stderr or '')[-200:]}")
    sorunlar = dogrula(bilgi, olc(hedef), parca_sn)
    if sorunlar:
        try:
            hedef.unlink()
        except OSError:
            pass
        raise ortak.YayinHatasi("kapak karesi denetimi tutmadi: " + "; ".join(sorunlar))
    ofset = offset_ms(bilgi["sure"], parca_sn)
    logger.info(f"kapak karesi eklendi: {hedef.name} (+{parca_sn} sn, kapak {ofset} ms)")
    return hedef, ofset

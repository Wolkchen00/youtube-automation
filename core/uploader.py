"""
Upload-Post.com ,  Multi-Platform Video Publisher

Publishes videos to YouTube Shorts, Instagram Reels, and TikTok
via the Upload-Post.com API.
"""

import hashlib
import html
import os
import re
import time

import requests
from pathlib import Path

from .config import UPLOAD_POST_API_KEY, UPLOAD_USERS, CHANNEL_PLATFORMS, logger
from .utils import normalize_title


UPLOAD_POST_URL = "https://api.upload-post.com/api/upload"
UPLOAD_POST_STATUS_URL = "https://api.upload-post.com/api/uploadposts/status"

# Arka plan işini sonsuza dek beklemek cron koşusunu kilitler. Bu değerler modül
# düzeyinde tutulur; üretimde güvenli bir tavan verirken testler sleep/saati kolayca
# enjekte edebilir.
ASYNC_UPLOAD_CONFIRM_TIMEOUT = 600
ASYNC_UPLOAD_POLL_INTERVALS = (5, 15, 30)
ASYNC_STATUS_REQUEST_TIMEOUT = 30

_ASYNC_SLEEP = time.sleep
_ASYNC_MONOTONIC = time.monotonic
_LAST_UPLOAD_FAILURES: dict[str, dict] = {}

# Bu boyutun üzerindeki dosyalar yüklenmeden önce bitrate-kapaklı bir 'delivery'
# kopyasına çevrilir. Upload-Post büyük gövdeleri akış ortasında kesiyor
# (ConnectionReset 10054) ,  grain'li/CRF'li kaynaklar 45s'de 140MB'ı aşabiliyor;
# Shorts zaten platformda ~2-6 Mbps'e yeniden kodlanıyor, kalite kaybı görünmez.
MAX_UPLOAD_MB = 80
_DELIVERY_MAXRATE = "6500k"
_DELIVERY_BUFSIZE = "13M"



# Mukerrer-baslik kapisi. 2026-09-02'de kanalda "Next Stop: The Deep" 3, "Next Stop:
# Hell" 5 kez birikmisti: ne gunluk boru hatti ne elle yayin, hicbiri yuklemeden
# once kanala bakmiyordu. Kapi upload_to_platform icindedir cunku olculen TEK
# tikanma noktasi orasi (cagiranlar: publish_video, series_runner:336).
# Onbellek modul duzeyindedir: bir bolumun youtube/instagram/tiktok cagrilari
# arasinda yasar, boylece bolum basina en fazla 1 RSS istegi atilir.
_channel_titles_cache: dict[str, set[str] | None] = {}

YOUTUBE_FEED_URL = "https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
YOUTUBE_API_PLAYLIST_URL = "https://www.googleapis.com/youtube/v3/playlistItems"
CHANNEL_FEED_TIMEOUT = 5
CHANNEL_FEED_LOOKBACK = 25

# Upload-Post basligi bu uzunlukta kirpar. Mukerrer kapisi AYNI degeri
# kullanmali, yoksa karsilastirdigi metinle yayinladigi metin ayrisir.
TITLE_LIMIT = 100

_HASHTAG_RE = re.compile(r"(?<!\w)#\w+", re.UNICODE)
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def cap_instagram_hashtags(text, limit=5) -> str:
    """Keep the first ``limit`` unique hashtags and remove all later ones.

    Hashtags inside HTTP(S)/www URL tokens are not considered Instagram tags.
    Cleanup is deliberately conditional: when nothing is removed, the input is
    returned byte-for-byte unchanged.
    """
    value = str(text or "")
    url_spans = [match.span() for match in _URL_RE.finditer(value)]
    hashtags = [
        match
        for match in _HASHTAG_RE.finditer(value)
        if not any(start <= match.start() < end for start, end in url_spans)
    ]

    seen = set()
    removed = []
    maximum = max(0, int(limit))
    for match in hashtags:
        key = match.group(0).casefold()
        if key in seen or len(seen) >= maximum:
            removed.append(match.span())
        else:
            seen.add(key)

    if not removed:
        return value

    marker = "\x00"
    while marker in value:
        marker += "\x00"
    pieces = []
    cursor = 0
    for start, end in removed:
        pieces.extend((value[cursor:start], marker))
        cursor = end
    pieces.append(value[cursor:])

    cleaned_lines = []
    for line in "".join(pieces).splitlines(keepends=True):
        if marker not in line:
            cleaned_lines.append(line)
            continue

        if line.endswith("\r\n"):
            body, ending = line[:-2], "\r\n"
        elif line.endswith(("\n", "\r")):
            body, ending = line[:-1], line[-1]
        else:
            body, ending = line, ""
        body = body.replace(marker, "")
        body = re.sub(r"[ \t]{2,}", " ", body)
        body = re.sub(r"[ \t]+(?=[,.;:!?])", "", body).rstrip(" \t")
        if body.strip(" \t"):
            cleaned_lines.append(body + ending)

    return "".join(cleaned_lines).rstrip(" \t\r\n")


def clean_first_comment(text) -> str:
    """Normalize a safe Upload-Post first comment, or reject it completely."""
    value = str(text or "").strip()
    if not value:
        return ""
    if "#" in value:
        logger.warning(
            "First comment atlandi: hashtag Instagram'in caption + yorum sinirina girer."
        )
        return ""
    lowered = value.lower()
    if "http" in lowered or "www." in lowered:
        logger.warning("First comment atlandi: link icermemeli.")
        return ""
    value = re.sub(r"\s*[\r\n]+\s*", " ", value)
    if len(value) <= 300:
        return value
    clipped = value[:300]
    boundary = clipped.rfind(" ")
    return clipped[:boundary].rstrip() if boundary >= 0 else clipped


def _log_upload_warnings(result: dict) -> None:
    """Surface non-fatal Upload-Post warnings without changing success semantics."""
    warnings = result.get("warnings") if isinstance(result, dict) else None
    if not isinstance(warnings, list):
        return
    for warning in warnings:
        if str(warning).strip():
            logger.warning("Upload-Post warning: %s" % warning)


def _titles_from_api(channel_id: str) -> set[str] | None:
    """Son yuklemelerin normalize basliklari, Data API v3 uzerinden.

    2026-09-10'da Atom beslemesi HERKESE 404/500 vermeye basladi (bizim
    kanallarimiz, MrBeast, Google, hepsi). O gunden beri asagidaki RSS yolu
    hicbir zaman 200 donmuyor, yani mukerrer kapisi SESSIZCE kapali kaldi:
    404 bir istisna atmaz, sadece `status_code == 200` kontrolunden dusup
    None birakir. Kapi fail-open oldugu icin yayin surdu ve kimse fark etmedi.

    Her hatada None doner. None "dogrulanamadi" demektir ve kapiyi fail-open
    birakir; bu bilincli takas degismedi.
    """
    key = (os.getenv("YOUTUBE_API_KEY") or "").strip()
    if not key:
        return None
    try:
        resp = requests.get(
            YOUTUBE_API_PLAYLIST_URL,
            params={
                "part": "snippet",
                # Yukleme oynatma listesi = kanal kimliginin UC oneki UU olmusu.
                "playlistId": "UU" + channel_id[2:],
                "maxResults": CHANNEL_FEED_LOOKBACK,
                "key": key,
            },
            timeout=CHANNEL_FEED_TIMEOUT,
        )
        if resp.status_code != 200:
            logger.warning(
                "⚠️ Kanal listesi API'den alinamadi (HTTP %s); RSS'e dusuluyor."
                % resp.status_code
            )
            return None
        basliklar = {
            normalize_title(str((item.get("snippet") or {}).get("title") or ""))
            for item in (resp.json().get("items") or [])
        }
        basliklar.discard(normalize_title(""))
        return basliklar or None
    except Exception as error:  # ag, zaman asimi, JSON degil: hepsi ayni kova
        logger.warning(f"⚠️ Kanal listesi API cagrisi basarisiz: {error}")
        return None


def _remember_published_title(user: str, platform: str, title: str) -> None:
    """Add a title we just published to the cached snapshot.

    The snapshot is taken once per channel and then reused for the rest of the
    process. Without this, two episodes published in the same run both check a
    list taken BEFORE either of them existed: the second one cannot see the
    first, and an identical title goes out twice. The 2026-09-02 incident that
    put this gate here was exactly a repeated title.

    Only YouTube: that is the only platform the gate guards.
    """
    if str(platform).strip().lower() != "youtube":
        return
    channel_id = _channel_id_for_user(user)
    if not channel_id:
        return
    mevcut = _channel_titles_cache.get(channel_id)
    # None means "could not verify". Seeding a set from a single known title
    # would turn an unverified channel into a verified-looking one, so leave it.
    if isinstance(mevcut, set):
        mevcut.add(normalize_title(title))


def _channel_id_for_user(user: str) -> str | None:
    """Yukleme profilinden (ornegin 'Youtube') kanal kimligini coz."""
    from .analytics import CHANNELS  # dongusel import olmasin diye fonksiyon icinde

    hedef = str(user or "").strip().lower()
    if not hedef:
        return None
    for kanal_adi, profil in UPLOAD_USERS.items():
        if str(profil).strip().lower() == hedef:
            for kanal in CHANNELS:
                if kanal.get("name") == kanal_adi:
                    return kanal.get("channel_id")
    return None


def channel_recent_titles(user: str) -> set[str] | None:
    """Kanalin son yuklemelerinin normalize basliklari; DOGRULANAMAZSA None.

    None her zaman "kontrol edilemedi" demektir ve cagiran tarafta fail-open'a
    dusurur: bilinmeyen bir ag hatasi gunluk kanali karartmamali. Bu bilincli bir
    takas; kapi bir emniyet kemeri, kilit degil.
    """
    channel_id = _channel_id_for_user(user)
    if not channel_id:
        return None
    if channel_id in _channel_titles_cache:
        return _channel_titles_cache[channel_id]

    # API once: RSS 2026-09-10'dan beri bu kanallar icin hic 200 donmuyor.
    sonuc: set[str] | None = _titles_from_api(channel_id)
    if sonuc is not None:
        _channel_titles_cache[channel_id] = sonuc
        return sonuc

    try:
        resp = requests.get(
            YOUTUBE_FEED_URL.format(channel_id=channel_id),
            timeout=CHANNEL_FEED_TIMEOUT,
        )
        if resp.status_code == 200:
            basliklar = re.findall(
                r"<entry>.*?<title>(.*?)</title>", resp.text, re.S
            )
            if basliklar:
                # XML varliklarini coz: ham metinde "Rock &amp; Roll"
                # normalize edilince "rock amp roll" oluyor, aday baslik
                # "Rock & Roll" ise "rock roll" , mukerrer kapiyi geciyordu.
                sonuc = {normalize_title(html.unescape(b)) for b in basliklar}
    except Exception as error:  # ag, zaman asimi, bozuk XML: hepsi ayni kova
        logger.warning(f"⚠️ Kanal akisi okunamadi ({user}): {error}")
        sonuc = None

    _channel_titles_cache[channel_id] = sonuc
    return sonuc

def _content_key(video_path: Path, chunk: int = 1 << 20) -> str:
    """Short fingerprint of the file's CONTENT, for cache naming.

    Hashing a whole video would cost seconds per upload for no benefit here:
    the question is only "is this the same bytes as last time", and a re-render
    changes size and both ends of the file. So: size + first and last MB.
    A collision would need an identical size with identical head and tail,
    which a re-encode does not produce.
    """
    size = video_path.stat().st_size
    digest = hashlib.sha256(str(size).encode())
    with open(video_path, "rb") as fh:
        digest.update(fh.read(chunk))
        if size > chunk * 2:
            fh.seek(-chunk, os.SEEK_END)
            digest.update(fh.read(chunk))
    return digest.hexdigest()[:12]


def _delivery_copy(video_path: Path) -> Path:
    """Dosya MAX_UPLOAD_MB'ı aşıyorsa yükleme için sıkıştırılmış kopya döndür.

    Kaynak dosyaya dokunmaz; kopya yanına '<ad>-<icerik>_delivery.mp4' olarak
    cache'lenir. Herhangi bir hatada orijinal yol döner (yükleme yine denenir).

    Cache anahtari KAYNAGIN ICERIGI, adi degil. Eskiden yalnizca dosya adiydi:
    ayni bolum yeniden uretildiginde (duzeltme, yeniden cekim, farkli kurgu)
    dosya adi degismedigi icin ONCEKI icerigin kopyasi bulunup yukleniyordu.
    Yani YANLIS VIDEO yayinlanabiliyordu ve log "delivery hazir" diyordu."""
    try:
        size_mb = video_path.stat().st_size / (1024 * 1024)
        if size_mb <= MAX_UPLOAD_MB:
            return video_path
        delivery = video_path.parent / (
            "%s-%s_delivery.mp4" % (video_path.stem, _content_key(video_path)))
        if delivery.exists() and delivery.stat().st_size > 0:
            return delivery
        import subprocess
        cmd = [
            "ffmpeg", "-y", "-i", str(video_path),
            "-c:v", "libx264", "-crf", "26",
            "-maxrate", _DELIVERY_MAXRATE, "-bufsize", _DELIVERY_BUFSIZE,
            "-preset", "fast",
            "-c:a", "aac", "-b:a", "128k",
            "-movflags", "+faststart",
            str(delivery),
        ]
        logger.info(f"📦 {size_mb:.0f}MB > {MAX_UPLOAD_MB}MB → delivery kopyası kodlanıyor...")
        subprocess.run(cmd, capture_output=True, check=True, timeout=900)
        if delivery.exists() and delivery.stat().st_size > 0:
            new_mb = delivery.stat().st_size / (1024 * 1024)
            logger.info(f"📦 Delivery hazır: {new_mb:.0f}MB ({delivery.name})")
            return delivery
    except Exception as e:
        logger.warning(f"⚠️ Delivery kopyası üretilemedi ({e}) ,  orijinal dosya denenecek")
    return video_path


def _platform_result(body: dict, platform: str) -> dict | None:
    """Upload-Post yanıtındaki tek platforma ait sonucu bul (varsa)."""
    if not isinstance(body, dict):
        return None
    results = body.get("results")
    if isinstance(results, dict):
        entry = results.get(platform)
        if isinstance(entry, dict):
            return entry
    return None


def _body_indicates_failure(body: dict, platform: str) -> bool:
    """HTTP 200 olsa bile gövde açıkça başarısızlık bildiriyor mu?

    Muhafazakâr davranır: yalnızca success alanı AÇIKÇA False ise True döner.
    Alan yoksa (eski/farklı şema) işi bozmamak için False (başarı) kabul edilir.
    """
    if not isinstance(body, dict):
        return False
    entry = _platform_result(body, platform)
    if entry is not None and entry.get("success") is False:
        return True
    return body.get("success") is False


def _extract_error(body: dict, platform: str) -> str:
    """Yanıttan insan-okur hata mesajını çıkar (loglamak için)."""
    entry = _platform_result(body, platform) or {}
    for src in (entry, body if isinstance(body, dict) else {}):
        for k in ("error", "message", "error_message", "detail"):
            v = src.get(k)
            if v:
                return str(v)[:300]
    return str(body)[:300]


def _publication_identifier(body: dict, platform: str) -> str | None:
    """Yanıtta platforma ait gerçek yayın kimliği var mı, onu bul.

    request_id/job_id iş kimliğidir; özellikle anahtar listesine alınmaz. Böylece
    kuyruğa kabul edilen iş, platformda oluşmuş bir gönderiyle karıştırılmaz.
    """
    if not isinstance(body, dict):
        return None

    preferred_keys = (
        f"{platform}_id",
        "platform_post_id",
        "video_id",
        "post_id",
        "media_id",
        "publication_id",
        "platform_id",
        "external_id",
        "videoId",
        "postId",
        "mediaId",
        "id",
    )

    def _search(value) -> str | None:
        if isinstance(value, dict):
            for key in preferred_keys:
                found = value.get(key)
                if found is not None and not isinstance(found, (dict, list, bool)):
                    text = str(found).strip()
                    if text:
                        return text
            for nested in value.values():
                found = _search(nested)
                if found:
                    return found
        elif isinstance(value, list):
            for nested in value:
                found = _search(nested)
                if found:
                    return found
        return None

    entry = _platform_result(body, platform) or _status_platform_result(body, platform)
    found = _search(entry)
    if found:
        return found

    # Üst düzey kimlik eski senkron şemada meşrudur; buna karşılık body içindeki
    # rastgele bir nested `id` (ör. job/user id) platform yayın kimliği sayılamaz.
    for key in preferred_keys:
        value = body.get(key)
        if value is not None and not isinstance(value, (dict, list, bool)):
            text = str(value).strip()
            if text:
                return text
    return None


def _status_platform_result(body: dict, platform: str) -> dict | None:
    """Durum endpoint'inin liste şemasından ilgili platform girdisini bul."""
    if not isinstance(body, dict):
        return None
    results = body.get("results")
    if not isinstance(results, list):
        return None
    for entry in results:
        if isinstance(entry, dict) and str(entry.get("platform", "")).lower() == platform.lower():
            return entry
    return None


def _async_reference(body: dict) -> tuple[str | None, str | None]:
    """İş durumunu sorgulamak için request_id'yi, yoksa job_id'yi çıkar."""
    if not isinstance(body, dict):
        return None, None
    request_id = body.get("request_id")
    job_id = body.get("job_id")
    return (
        str(request_id).strip() if request_id else None,
        str(job_id).strip() if job_id else None,
    )


def _record_async_failure(
    platform: str,
    reason: str,
    request_id: str | None,
    job_id: str | None,
) -> None:
    """Seri koşucusunun mevcut uyarı yolunda kullanacağı tanı bağlamını sakla."""
    _LAST_UPLOAD_FAILURES[platform] = {
        "async": True,
        "reason": reason,
        "request_id": request_id,
        "job_id": job_id,
    }


def pop_upload_failure(platform: str) -> dict | None:
    """Son başarısız yüklemenin tanısını bir kez tüketilecek şekilde döndür."""
    return _LAST_UPLOAD_FAILURES.pop(platform, None)


def _status_outcome(body: dict, platform: str) -> tuple[str, str]:
    """Durum gövdesini success/failure/pending kararına indir."""
    entry = _status_platform_result(body, platform)
    entry_status = str((entry or {}).get("status") or "").lower()
    top_status = str(body.get("status") or "").lower()
    terminal_failures = {
        "failed", "error", "cancelled", "canceled", "rejected", "skipped",
    }
    terminal_states = terminal_failures | {"completed", "complete", "succeeded", "success", "published"}

    if entry is not None and entry.get("success") is True:
        return "success", "platform sonucu success=true"

    failed = body.get("failed")
    if isinstance(failed, (int, float)) and not isinstance(failed, bool) and failed >= 1:
        return "failure", f"failed={failed}"

    if entry is not None and entry.get("success") is False and entry_status in terminal_failures:
        return "failure", f"platform durumu={entry_status}"

    if entry is not None and entry.get("success") is False and (
        entry_status in terminal_states or top_status in terminal_states
    ):
        return "failure", f"terminal durumda platform success=false ({entry_status or top_status})"

    if top_status in terminal_failures:
        return "failure", f"iş durumu={top_status}"

    completed = body.get("completed")
    failed_is_zero = (
        isinstance(failed, (int, float)) and not isinstance(failed, bool) and failed == 0
    )
    platform_failed = entry is not None and entry.get("success") is False
    listed_results = body.get("results")
    platform_missing = isinstance(listed_results, list) and bool(listed_results) and entry is None
    if (
        isinstance(completed, (int, float))
        and not isinstance(completed, bool)
        and completed >= 1
        and failed_is_zero
        and not platform_failed
        and not platform_missing
    ):
        return "success", f"completed={completed}, failed=0"

    return "pending", str(body.get("message") or entry_status or top_status or "belirsiz durum")[:300]


def reconcile_async_upload(
    platform: str,
    *,
    request_id: str | None = None,
    job_id: str | None = None,
) -> tuple[str, str, dict | None]:
    """ROCK E: kalicilastirilmis BEKLEYEN bir yukleme isini TEK sorguda uzlastir.

    Kosu sinirini gecen bir ``request_id``/``job_id`` icin durum endpoint'ine tek
    kez bakar. Donus ``("success" | "failure" | "pending", detay, govde|None)``.

    BELIRSIZ HER SEY "pending" DONER (anahtar yok, is kimligi yok, ag hatasi,
    HTTP != 200, bozuk JSON, terminal olmayan durum). Cagiran bu durumda YENIDEN
    GONDERMEZ: Instagram/TikTok'a ikinci kez dusen bir gonderi, gec kalmis bir
    onaydan cok daha pahalidir.
    """
    from . import ucretsiz_yayin

    if ucretsiz_yayin.sahiplenir(request_id):
        # Ucretsiz yolun bekleyen isi (Buffer gonderisi / IG kabi): Upload-Post'a SORULMAZ.
        return ucretsiz_yayin.reconcile_async_upload(platform, request_id=request_id, job_id=job_id)
    lookup_key = "request_id" if request_id else "job_id"
    lookup_value = request_id or job_id
    if not lookup_value:
        return "pending", "bekleyen is kimligi yok", None
    if not UPLOAD_POST_API_KEY:
        return "pending", "UPLOAD_POST_API_KEY tanimsiz", None
    headers = {"Authorization": f"Apikey {UPLOAD_POST_API_KEY}"}
    try:
        response = requests.get(
            UPLOAD_POST_STATUS_URL,
            headers=headers,
            params={lookup_key: lookup_value},
            timeout=ASYNC_STATUS_REQUEST_TIMEOUT,
        )
    except Exception as exc:
        return "pending", f"durum endpoint'i sorgulanamadi: {exc}", None
    if response.status_code != 200:
        return "pending", f"durum endpoint'i HTTP {response.status_code} dondurdu", None
    try:
        body = response.json()
        if not isinstance(body, dict):
            raise ValueError("JSON koku nesne degil")
    except Exception as exc:
        return "pending", f"durum endpoint'i bozuk JSON dondurdu: {exc}", None
    outcome, detail = _status_outcome(body, platform)
    if outcome == "success":
        return "success", detail, _confirmed_async_result(body, platform, request_id, job_id)
    return outcome, detail, body


def _confirmed_publication_identifier(status_body: dict, platform: str) -> str | None:
    """YAYINLANDIĞI KANITLANMIŞ bir işin kimliği. Tek farkı `publish_id`'yi kabul eder.

    Bu alanı genel `_publication_identifier`a EKLEYEMEYİZ: o çıkarıcı, işin henüz
    kuyrukta olduğu yanıtlarda da çalışıyor (upload_to_platform, satır ~705) ve
    orada `publish_id` "platformda gönderi oluştu" değil "yükleme oturumu açıldı"
    demek olurdu; kuyruğa kabul edilen iş yayınla karıştırılamaz. Burada ise
    `_status_outcome` zaten success döndürmüş oluyor.

    Ölçülen vaka (13 Eylül 2026, galacticexperimet part 93): TikTok terminal
    yanıtı `platform_post_id`/`post_url` DEĞİL `publish_id`/`url` döndürdü,
    kimlik çıkarılamadı ve defterde TikTok null kaldı.
    """
    found = _publication_identifier(status_body, platform)
    if found:
        return found
    entry = _status_platform_result(status_body, platform) or _platform_result(status_body, platform)
    if isinstance(entry, dict):
        # `original_publish_id` BİLEREK yok: o, yayının değil yükleme oturumunun
        # kimliği ("v_pub_file~v2-1...") ve platformda bir gönderiyi göstermez.
        value = entry.get("publish_id")
        if value is not None and not isinstance(value, (dict, list, bool)):
            text = str(value).strip()
            if text:
                return text
    return None


def _confirmed_post_url(status_body: dict, platform: str) -> str | None:
    """Doğrulanmış işin platform gönderi URL'si; YALNIZ o platformun girdisinden.

    `url` anahtarı ancak platform girdisinin İÇİNDE gönderi URL'si demektir; gövde
    genelinde arandığında belge/araç bağlantılarını yakalayabilir, o yüzden arama
    burada kapsamlıdır.
    """
    entry = _status_platform_result(status_body, platform) or _platform_result(status_body, platform)
    if not isinstance(entry, dict):
        return None
    for key in ("post_url", "url"):
        value = entry.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _confirmed_async_result(
    status_body: dict,
    platform: str,
    request_id: str | None,
    job_id: str | None,
) -> dict:
    """Doğrulama kanıtını, registry'nin kimlik/URL kaydedebileceği biçimde döndür."""
    confirmed = dict(status_body)
    confirmed.setdefault("request_id", request_id)
    confirmed.setdefault("job_id", job_id)
    confirmed["_async_confirmation"] = {
        "platform": platform,
        "request_id": request_id,
        "job_id": job_id,
    }
    identifier = _confirmed_publication_identifier(status_body, platform)
    if identifier:
        # series_runner'ın mevcut kimlik çıkarıcısı publication_id'yi zaten tanır.
        confirmed.setdefault("publication_id", identifier)
    post_url = _confirmed_post_url(status_body, platform)
    if post_url:
        # Registry'nin URL arayıcısı `post_url` anahtarını tanıyor; platforma özgü
        # şekli burada, platformun bilindiği tek yerde normalleştiriyoruz.
        confirmed.setdefault("post_url", post_url)
    return confirmed


def _confirm_async_upload(
    initial_body: dict,
    platform: str,
    headers: dict,
    *,
    timeout: float | None = None,
    poll_intervals: tuple[float, ...] | list[float] | None = None,
    sleep_fn=None,
    monotonic_fn=None,
) -> dict | None:
    """Kuyruğa alınan işi terminal duruma kadar sorgula; belirsizlikte fail-closed."""
    request_id, job_id = _async_reference(initial_body)
    lookup_key = "request_id" if request_id else "job_id"
    lookup_value = request_id or job_id
    timeout = ASYNC_UPLOAD_CONFIRM_TIMEOUT if timeout is None else max(0, timeout)
    intervals = tuple(poll_intervals or ASYNC_UPLOAD_POLL_INTERVALS)
    if not intervals:
        intervals = (30,)
    sleep_fn = sleep_fn or _ASYNC_SLEEP
    monotonic_fn = monotonic_fn or _ASYNC_MONOTONIC
    started = monotonic_fn()
    poll_index = 0
    last_detail = "durum henüz alınmadı"

    logger.info(
        f"⏳ {platform.upper()} yüklemesi arka planda kabul edildi; yayın doğrulanıyor "
        f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
    )

    while True:
        try:
            response = requests.get(
                UPLOAD_POST_STATUS_URL,
                headers=headers,
                params={lookup_key: lookup_value},
                timeout=ASYNC_STATUS_REQUEST_TIMEOUT,
            )
        except Exception as exc:
            reason = f"durum endpoint'i sorgulanamadı: {exc}"
            _record_async_failure(platform, reason, request_id, job_id)
            logger.error(
                f"❌ {platform.upper()} YAYIN DOĞRULANAMADI: {reason} "
                f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
            )
            return None

        if response.status_code != 200:
            reason = f"durum endpoint'i HTTP {response.status_code} döndürdü"
            _record_async_failure(platform, reason, request_id, job_id)
            logger.error(
                f"❌ {platform.upper()} YAYIN DOĞRULANAMADI: {reason} "
                f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
            )
            return None

        try:
            status_body = response.json()
            if not isinstance(status_body, dict):
                raise ValueError("JSON kökü nesne değil")
        except Exception as exc:
            reason = f"durum endpoint'i bozuk JSON döndürdü: {exc}"
            _record_async_failure(platform, reason, request_id, job_id)
            logger.error(
                f"❌ {platform.upper()} YAYIN DOĞRULANAMADI: {reason} "
                f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
            )
            return None

        outcome, detail = _status_outcome(status_body, platform)
        last_detail = detail
        if outcome == "success":
            logger.info(
                f"✅ {platform.upper()} yayını doğrulandı: {detail} "
                f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
            )
            return _confirmed_async_result(status_body, platform, request_id, job_id)
        if outcome == "failure":
            reason = f"durum endpoint'i terminal başarısızlık bildirdi: {detail}"
            _record_async_failure(platform, reason, request_id, job_id)
            logger.error(
                f"❌ {platform.upper()} YAYIN DOĞRULANAMADI: {reason} "
                f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
            )
            return None

        elapsed = monotonic_fn() - started
        if elapsed >= timeout:
            reason = f"{timeout:g}s doğrulama zaman aşımı; son durum={last_detail}"
            _record_async_failure(platform, reason, request_id, job_id)
            logger.error(
                f"❌ {platform.upper()} YAYIN DOĞRULANAMADI: {reason} "
                f"(request_id={request_id or '-'}, job_id={job_id or '-'})"
            )
            return None

        delay = max(0.001, float(intervals[min(poll_index, len(intervals) - 1)]))
        remaining = timeout - elapsed
        sleep_fn(min(delay, remaining))
        poll_index += 1


def _duplicate_title_blocked(user: str, platform: str, published_title: str,
                             allow_duplicate_title: bool) -> bool:
    """Mukerrer-baslik kapisi: True ise yukleme YAPILMAZ. Iki yayin yolu da bunu kullanir.

    Yalniz YouTube: kanal gorunurlugumuz orada var, ve YouTube gecip IG/TikTok
    dustugunde yapilan yeniden deneme tum yayini degil sadece YouTube'u atlamali.
    Kapi, YAYINLANACAK basligi karsilastirmali. Eskiden tam `title`
    karsilastiriliyordu ama gonderilen `title[:TITLE_LIMIT]` idi: 100 haneli
    mevcut bir baslik, sonuna herhangi bir ek gelmis haliyle yeniden
    gonderildiginde tam metin listede bulunmuyor, kapi aciliyor ve video
    kirpilarak AYNI baslikla ikinci kez yayinlaniyordu.
    """
    if str(platform).strip().lower() != "youtube" or allow_duplicate_title:
        return False
    kanal_basliklari = channel_recent_titles(user)
    if kanal_basliklari is None:
        logger.warning(
            "⚠️ Kanal dogrulanamadi; mukerrer kontrolu atlandi ve yayina "
            "devam ediliyor."
        )
        return False
    if normalize_title(published_title) in kanal_basliklari:
        logger.error(
            f"❌ Mukerrer baslik: '{published_title}' bu kanalda zaten var; "
            "YouTube yuklemesi ATLANDI. Bilerek ikinci kez yayinlamak icin "
            "allow_duplicate_title=True."
        )
        return True
    return False


def upload_to_platform(
    video_path: Path,
    title: str,
    description: str,
    user: str,
    platform: str = "youtube",
    privacy: str = "public",
    tags: str = "",
    social_caption: str = "",
    first_comment: str = "",
    allow_duplicate_title: bool = False,
    *,
    yayin_secenekleri=None,
) -> dict | None:
    """Upload video to a single platform via Upload-Post.com.

    UCRETSIZ YOL: `UCRETSIZ_YAYIN` ortam degiskeni bu profil/platformu seciyorsa
    cagri core.ucretsiz_yayin'a (YouTube API, Instagram Graph, Buffer) devredilir;
    anahtar yoksa ya da bossa davranis bit bit eskisiyle ayni. `yayin_secenekleri`
    (zamanlama, kapak, oynatma listesi, deneme reels ...) yalniz o yolda kullanilir.

    social_caption (opt-in): IG/TikTok'ta post caption'i olan UZUN metin.
    Global 'description' bu iki platformda YOK sayilir; caption tavani 2.200.
    Bos birakilirsa eski davranis: caption = title.

    DIKKAT: Instagram'da `instagram_title` TEK BASINA YETMIYOR. Belgelenmis
    davranis "instagram_title, yoksa title" seklinde ama olculen davranis farkli:
    parametre kabul ediliyor, yanitta `post_title` olarak geri geliyor, Instagram'a
    ise `title` iniyor. Bu yuzden caption her iki alana da yaziliyor.
    Olcum 2026-09-22, canli kanit reel Ddj2SZ9jPWj. Bkz. tests/test_ig_caption_alani.py"""
    from . import ucretsiz_yayin

    if ucretsiz_yayin.secili_mi(user, platform):
        return ucretsiz_yayin.upload_to_platform(
            video_path, title, description, user, platform, privacy, tags,
            social_caption, first_comment, allow_duplicate_title,
            yayin_secenekleri=yayin_secenekleri,
        )

    if not UPLOAD_POST_API_KEY:
        logger.error("❌ UPLOAD_POST_API_KEY not set!")
        return None

    if not video_path.exists():
        logger.error(f"❌ Video not found: {video_path}")
        return None

    # Mukerrer-baslik kapisi (ayrintisi _duplicate_title_blocked'ta).
    published_title = title[:TITLE_LIMIT]
    if _duplicate_title_blocked(user, platform, published_title, allow_duplicate_title):
        return None

    # Büyük dosya → akış ortasında kesilme (10054). Gerekirse sıkıştırılmış kopya yükle.
    video_path = _delivery_copy(Path(video_path))

    headers = {"Authorization": f"Apikey {UPLOAD_POST_API_KEY}"}

    data = {
        "title": published_title,
        "user": user,
        "platform[]": platform,
    }
    cleaned_first_comment = clean_first_comment(first_comment)
    if cleaned_first_comment:
        data["first_comment"] = cleaned_first_comment

    if platform == "youtube":
        data["description"] = description[:5000]
        data["privacy"] = privacy
        if tags:
            data["tags"] = tags
    elif platform == "instagram":
        data["media_type"] = "REELS"
        data["share_to_feed"] = "true"
        if social_caption:
            # OLCULDU 2026-09-22: `instagram_title` TEK BASINA yetmiyor.
            # Upload-Post parametreyi kabul ediyor ve kendi yanitinda
            # `post_title` olarak caption'i geri veriyor, ama Instagram'a
            # giden metin `title` oluyor.
            # Canli kanit: reel Ddj2SZ9jPWj (21 Eyl), IG'nin og:description'i
            # "Golden Gate Bridge, into the fog #shorts" , yani gonderdigimiz
            # BASLIK. Caption'in govdesi ve alti etiketinin HICBIRI sayfada yok.
            # Bu yuzden caption'i inen alana da yaziyoruz. IG caption tavani
            # 2.200; TITLE_LIMIT=100 yalniz YouTube icindir ve burada gecersiz.
            instagram_caption = cap_instagram_hashtags(social_caption)[:2100]
            data["instagram_title"] = instagram_caption
            data["title"] = instagram_caption
        else:
            capped_title = cap_instagram_hashtags(data["title"])
            if capped_title != data["title"]:
                data["title"] = capped_title
    elif platform == "tiktok":
        data["privacy_level"] = "PUBLIC_TO_EVERYONE"
        if social_caption:
            data["tiktok_title"] = social_caption[:2100]

    MAX_UPLOAD_ATTEMPTS = 3
    UPLOAD_BACKOFF = [10, 30, 60]  # seconds between retries

    # Önceki çağrıdan kalan tanı, bu platformun yeni sonucuna sızmamalı.
    _LAST_UPLOAD_FAILURES.pop(platform, None)

    for attempt in range(MAX_UPLOAD_ATTEMPTS):
        try:
            with open(video_path, "rb") as f:
                files = {"video": (video_path.name, f, "video/mp4")}
                response = requests.post(
                    UPLOAD_POST_URL,
                    headers=headers,
                    data=data,
                    files=files,
                    timeout=300
                )

            result = response.json() if response.content else {}

            # ⚠️ Upload-Post HTTP 200 dönse BİLE gövdede başarısızlık bildirebilir
            # (ör. TikTok geçici kısıtlaması, sosyal hesap kopması). Sadece HTTP
            # koduna güvenmek, kanala hiç düşmeyen videoyu "✅ yayınlandı" gösterir.
            # Bu yüzden gövdedeki success alanını da kontrol ediyoruz.
            body_failed = _body_indicates_failure(result, platform)

            if response.status_code == 200 and not body_failed:
                request_id, job_id = _async_reference(result)
                if not _publication_identifier(result, platform) and (request_id or job_id):
                    _remember_published_title(user, platform, published_title)
                    confirmed = _confirm_async_upload(result, platform, headers)
                    if confirmed:
                        _log_upload_warnings(confirmed)
                    return confirmed
                logger.info(f"✅ {platform.upper()} uploaded: {title[:50]}...")
                _remember_published_title(user, platform, published_title)
                _log_upload_warnings(result)
                return result

            err = _extract_error(result, platform)
            if response.status_code == 200 and body_failed:
                # API isteği geçti ama platforma gerçekte düşmedi → bu koşuda yeniden
                # denemek anlamsız (TikTok 'birkaç saat sonra' der). Sessizce başarı
                # sayma; None dön ki seri bu platformu 'OK' işaretlemesin.
                logger.error(f"❌ {platform.upper()} REDDEDİLDİ (HTTP 200 ama success=false): {err}")
                return None

            logger.error(f"❌ {platform.upper()} upload error (HTTP {response.status_code}): {err}")
            # Ilk yorum emniyeti: Upload-Post belgelerine gore yorum hatasi
            # `warnings` olarak doner ve yayini dusurmez. Yine de 4xx'te istek
            # hic kabul edilmemistir (video yuklenmedi, mukerrer riski yok);
            # yorum yuzunden bir video kaybolmasin diye BIR KEZ yorumsuz denenir.
            if 400 <= response.status_code < 500 and "first_comment" in data:
                logger.warning(
                    f"⚠️ {platform.upper()} ilk yorumlu istek reddedildi, yorumsuz yeniden deneniyor"
                )
                data.pop("first_comment")
                continue
            # Don't retry on auth/client errors (4xx)
            if 400 <= response.status_code < 500:
                return None
            # Retry on server errors (5xx)
            if attempt < MAX_UPLOAD_ATTEMPTS - 1:
                wait = UPLOAD_BACKOFF[attempt]
                logger.info(f"  ⏳ Retrying in {wait}s (attempt {attempt + 2}/{MAX_UPLOAD_ATTEMPTS})...")
                time.sleep(wait)
                continue
            return None

        except (requests.exceptions.SSLError, requests.exceptions.ConnectionError) as e:
            logger.error(f"❌ Upload-Post connection error (attempt {attempt + 1}/{MAX_UPLOAD_ATTEMPTS}): {e}")
            if attempt < MAX_UPLOAD_ATTEMPTS - 1:
                wait = UPLOAD_BACKOFF[attempt]
                logger.info(f"  ⏳ SSL/Connection error, retrying in {wait}s...")
                time.sleep(wait)
                continue
            return None

        except Exception as e:
            logger.error(f"❌ Upload-Post unexpected error: {e}")
            return None

    return None


def publish_video(
    video_path: Path,
    title: str,
    description: str,
    channel_name: str,
    platforms: list[str] | None = None,
    allow_duplicate_title: bool = False
) -> dict:
    """Publish video to all configured platforms for a channel.

    Args:
        video_path: Path to the video file
        title: Video title
        description: Video description/caption
        channel_name: Channel key (e.g., "shadowedhistory", "aimagine")
        platforms: Override platform list (default: use channel config)

    Returns:
        {platform: result} dict
    """
    upload_user = UPLOAD_USERS.get(channel_name, channel_name)
    target_platforms = platforms or CHANNEL_PLATFORMS.get(channel_name, ["youtube"])

    results = {}
    for platform in target_platforms:
        logger.info(f"📤 Publishing to {platform.upper()} (user: {upload_user})...")
        result = upload_to_platform(
            video_path=video_path,
            title=title,
            description=description,
            user=upload_user,
            platform=platform,
            allow_duplicate_title=allow_duplicate_title,
        )
        results[platform] = result

    success = sum(1 for v in results.values() if v)
    logger.info(f"📊 Upload summary: {success}/{len(target_platforms)} platforms OK")

    # Track YouTube video ID in registry for auto-cleanup monitoring
    youtube_result = results.get("youtube")
    if youtube_result and isinstance(youtube_result, dict):
        _register_video(
            channel_name=channel_name,
            title=title,
            youtube_result=youtube_result,
        )

    return results


def _register_video(channel_name: str, title: str, youtube_result: dict):
    """Save video info to registry for cleanup monitoring."""
    import json
    from datetime import datetime, timezone
    from .config import PROJECT_ROOT

    registry_file = PROJECT_ROOT / "logs" / "video_registry.json"

    registry = []
    if registry_file.exists():
        try:
            registry = json.loads(registry_file.read_text(encoding="utf-8"))
        except Exception:
            registry = []

    # Extract video ID from Upload-Post response
    video_id = youtube_result.get("id") or youtube_result.get("video_id") or ""

    entry = {
        "channel": channel_name,
        "title": title,
        "youtube_video_id": video_id,
        "uploaded_at": datetime.now(timezone.utc).isoformat(),
        "status": "active",
    }

    registry.append(entry)
    registry_file.parent.mkdir(parents=True, exist_ok=True)
    registry_file.write_text(
        json.dumps(registry[-200:], ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    logger.info(f"📋 Registered video: {channel_name}/{video_id}")

"""Links, size estimates and downloads. No UI code in here."""
import re
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yt_dlp
from yt_dlp.utils import DownloadCancelled, match_filter_func, sanitize_filename

# YouTube's own audio is about 128-160 kbps, so more than 192 only makes bigger files
QUALITIES = {"Low": 96, "Medium": 128, "High": 192}
WAV_BYTES_PER_SECOND = 44100 * 2 * 2  # 44.1 kHz, stereo, 16-bit
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
LIVE_MESSAGE = "This is a live or upcoming video. Try again once it has finished."


class AppError(Exception):
    """Carries a message that is ready to show to the user."""


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    duration: float | None
    folder: str = ""  # playlist name, used as a subfolder


def tools_dir():
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS) / "bin"
    return Path(__file__).parent.parent / "vendor" / "bin"


def is_youtube_link(url):
    """True for links to one video or one playlist, not channels or searches."""
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or host not in HOSTS:
        return False
    query = parse_qs(parts.query)
    if host == "youtu.be":
        return len(parts.path) > 1
    if parts.path == "/watch":
        return "v" in query
    if parts.path == "/playlist":
        return "list" in query
    return bool(re.match(r"/(shorts|live|embed)/[\w-]+", parts.path))


def parse_links(text):
    """Split pasted text into (YouTube links, everything else), without duplicates."""
    good, bad = [], []
    for word in dict.fromkeys(re.split(r"[\s,]+", text.strip())):
        if not word:
            continue
        url = word if "://" in word else f"https://{word}"
        if is_youtube_link(url):
            good.append(url)
        else:
            bad.append(word)
    return good, bad


def estimate_bytes(items, fmt, quality):
    """Size of the saved files. Items without a known length count as zero."""
    rate = WAV_BYTES_PER_SECOND if fmt == "wav" else QUALITIES[quality] * 1000 / 8
    return round(sum(i.duration or 0 for i in items) * rate)


class _Silent:
    def debug(self, msg): pass
    info = warning = error = debug


def _options(**extra):
    tools = tools_dir()
    return {
        "quiet": True,
        "noprogress": True,
        "logger": _Silent(),
        "socket_timeout": 20,
        "retries": 5,
        "fragment_retries": 5,
        "ffmpeg_location": str(tools),
        "js_runtimes": {"deno": {"path": str(tools / "deno")}},
        **extra,
    }


def lookup(url, whole_playlist):
    """Return the Items behind a link without downloading any audio."""
    options = _options(extract_flat="in_playlist", noplaylist=not whole_playlist)
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
        if info.get("_type") != "playlist":
            if info.get("live_status") in ("is_live", "is_upcoming"):
                raise AppError(LIVE_MESSAGE)
            return [Item(info["id"], info["title"], info.get("duration"))]
        folder = safe_name(info.get("title") or "Playlist")
        items = [
            Item(e["id"], e.get("title") or e["id"], e.get("duration"), folder)
            for e in info["entries"] if e
        ]
    if not items:
        raise AppError("This playlist is empty.")
    return items


def safe_name(title):
    # file names are limited to 255 bytes; leave room for " (2).mp3"
    name = sanitize_filename(title).encode()[:200].decode(errors="ignore").strip(" .")
    return name or "Untitled"


def free_path(folder, name, ext):
    """A path that does not exist yet, so nothing already saved is overwritten."""
    path = folder / f"{name}.{ext}"
    n = 2
    while path.exists():
        path = folder / f"{name} ({n}).{ext}"
        n += 1
    return path


def download(item, destination, fmt, quality, on_progress, cancelled):
    """Save one item as audio and return its path.

    on_progress gets a fraction from 0 to 1, where 1 means converting.
    cancelled is polled; when it returns True, DownloadCancelled is raised.
    """
    def check():
        if cancelled():
            raise DownloadCancelled()

    def hook(status):
        check()
        total = status.get("total_bytes") or status.get("total_bytes_estimate")
        if status["status"] == "finished":
            on_progress(1.0)
        elif total:
            on_progress(min(status.get("downloaded_bytes", 0) / total, 0.99))

    check()
    # Work in a hidden folder on the same disk: a cancelled or failed download leaves
    # nothing behind, and the final rename can't produce a half-written file
    with tempfile.TemporaryDirectory(dir=destination, prefix=".yt-music-saver-") as tmp:
        options = _options(
            format="bestaudio/best",
            noplaylist=True,
            outtmpl=str(Path(tmp) / "audio.%(ext)s"),
            match_filter=match_filter_func("!is_live"),
            progress_hooks=[hook],
            postprocessors=[{
                "key": "FFmpegExtractAudio",
                "preferredcodec": fmt,
                "preferredquality": None if fmt == "wav" else str(QUALITIES[quality]),
            }],
            postprocessor_args={"extractaudio": ["-ar", "44100", "-ac", "2"]},
        )
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.extract_info(f"https://www.youtube.com/watch?v={item.id}")
        check()
        result = Path(tmp) / f"audio.{fmt}"
        if not result.exists():
            raise AppError(LIVE_MESSAGE)
        folder = Path(destination) / item.folder
        folder.mkdir(parents=True, exist_ok=True)
        return result.rename(free_path(folder, safe_name(item.title), fmt))


# First match wins, so specific messages come before general ones
_ERRORS = [
    ("not a bot", "YouTube is blocking this connection for now. Wait an hour or try another network."),
    ("confirm your age", "This video is age-restricted and can't be downloaded."),
    ("age-restricted", "This video is age-restricted and can't be downloaded."),
    ("private", "This video or playlist is private."),
    ("members-only", "This video is for channel members only."),
    ("join this channel", "This video is for channel members only."),
    ("country", "This video isn't available in your country."),
    ("drm", "This video is copy-protected and can't be downloaded."),
    ("live event will begin", LIVE_MESSAGE),
    ("premieres in", LIVE_MESSAGE),
    ("does not exist", "This playlist doesn't exist."),
    ("unavailable", "This video is unavailable. It may have been removed."),
    ("not available", "This video is unavailable. It may have been removed."),
    ("removed", "This video has been removed."),
    ("incomplete youtube id", "This link is cut off. Copy it again."),
    ("truncated", "This link is cut off. Copy it again."),
    ("unsupported url", "This link doesn't work. Copy it again."),
    ("http error 400", "This link doesn't work. Copy it again."),
    ("http error 404", "This link doesn't work. Copy it again."),
    ("no space left", "Your disk is full."),
    ("permission denied", "The app isn't allowed to save in this folder. Choose another one."),
    ("operation not permitted", "The app isn't allowed to save in this folder. Choose another one."),
    ("read-only file system", "The app isn't allowed to save in this folder. Choose another one."),
    ("resolve host", "Can't reach YouTube. Check your internet connection."),
    ("nodename nor servname", "Can't reach YouTube. Check your internet connection."),
    ("network is unreachable", "Can't reach YouTube. Check your internet connection."),
    ("timed out", "Can't reach YouTube. Check your internet connection."),
    ("connection", "Can't reach YouTube. Check your internet connection."),
]


def friendly_error(error):
    if isinstance(error, AppError):
        return str(error)
    text = str(error).lower()
    for needle, message in _ERRORS:
        if needle in text:
            return message
    return "Something went wrong. Click “Check for updates”, then try again."

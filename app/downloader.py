"""Links, size estimates and downloads. No UI code in here."""
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError, match_filter_func, sanitize_filename

# YouTube's own audio is about 128-160 kbps, so more than 192 only makes bigger files
QUALITIES = {"Low": 96, "Medium": 128, "High": 192}
WAV_BYTES_PER_SECOND = 44100 * 2 * 2  # 44.1 kHz, stereo, 16-bit
HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
# Words about the upload, not the song, such as "(Official Video)" or "[4K]"
_EXTRA = re.compile(
    r"\b(?:offici?al|(?:(?:music|lyrics?)\s+)?(?:video|audio|visuali[sz]er)|lyrics?|m/?v|h[dq]|4k|ncs)\b", re.I)
# Words that name a different recording, which has to stay in the name
_VERSION = re.compile(
    r"\b(?:live|remix|mix|acoustic|cover|version|edit|unplugged|instrumental|karaoke|demo|sessions?"
    r"|concert|extended|mashup|bootleg|slowed|sped)\b", re.I)
# The parts of a title that can hold them: (…), […], "| …" and a plain "Official … Video" at the end
_PART = re.compile(
    r"\s*(?:[(\[][^)\]]*[)\]]|\|[^|()\[\]]*"
    r"|(?:\s[-–—])?\s(?:offici?al\b[^()\[\]|]*|music\s+|lyrics?\s+)\b(?:video|audio|visuali[sz]er)\b[^()\[\]|]*"
    r"(?=[(\[|]|$))", re.I)
# "(feat. B)" or "ft. B", but not one in the middle of a bracket, such as "(A feat. B cover)"
_FEATURING = re.compile(
    r"\s*(?:[(\[]|(?![^(\[]*[)\]]))\b(?:ft|feat|featuring)\b\.?\s+([^()\[\]|]+?)(?:[)\]]|(?=\s+(?:[-–—(\[|]|live\b)|$))", re.I)
_MUSIC_TITLE = re.compile(r"\boffici?al\s+(?:(?:music|lyrics?)\s+)?(?:video|audio|visuali[sz]er)\b", re.I)
BLOCKED_MESSAGE = "YouTube is blocking this connection. Try another network, such as your phone's hotspot."
OFFLINE_MESSAGE = "Can't reach YouTube. Check your internet connection."
TEMPORARY = BLOCKED_MESSAGE, OFFLINE_MESSAGE  # worth another try later
UPDATE_MESSAGE = "Something went wrong. Choose “Check for Updates…” in the yt-mp3 menu, then try again."
LIVE_MESSAGE = "This is a live or upcoming video. Try again once it has finished."


class AppError(Exception):
    """Carries a message that is ready to show to the user."""


@dataclass(frozen=True)
class Item:
    id: str
    title: str
    duration: float | None
    folder: str = ""  # playlist name, used as a subfolder
    song: str = ""  # with artist: what the editor starts with, a guess for playlists
    artist: str = ""
    edited: bool = False  # the user chose song and artist, so save exactly those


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


def _as_url(word):
    return word if "://" in word else f"https://{word}"


def _words(text):
    return [word for word in re.split(r"[\s,]+", text) if word]


def parse_links(text):
    """Split pasted text into (YouTube links, everything else), without duplicates."""
    good, bad = [], []
    for word in dict.fromkeys(_words(text)):
        if is_youtube_link(_as_url(word)):
            good.append(_as_url(word))
        else:
            bad.append(word)
    return good, bad


def without_links(text, urls):
    """The pasted text minus these links from parse_links, one entry per line."""
    return "\n".join(word for word in _words(text) if _as_url(word) not in urls)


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


def _extract(url, options, download):
    """yt-dlp's details about a link. Retries as an embedded player if YouTube blocks the connection."""
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            return ydl.extract_info(url, download=download)
    except DownloadError as error:
        if "not a bot" not in str(error):
            raise
        blocked = error
    # Blocks often spare this player. It isn't the first choice because its audio is only 128 kbps
    embedded = {"youtube": {"player_client": ["web_embedded"]}}
    try:
        with yt_dlp.YoutubeDL({**options, "extractor_args": embedded}) as ydl:
            return ydl.extract_info(url, download=download)
    except DownloadError:  # often only that the video can't be embedded, which would hide the block
        raise blocked


def lookup(url):
    """Return the Items behind a link without downloading any audio.

    A link to a video that is part of a playlist gives only the video."""
    options = _options(extract_flat="in_playlist", noplaylist=True)
    info = _extract(url, options, download=False)
    if info.get("_type") != "playlist":
        if info.get("live_status") in ("is_live", "is_upcoming"):
            raise AppError(LIVE_MESSAGE)
        return [Item(info["id"], info["title"], info.get("duration"), "", *song_and_artist(info))]
    folder = safe_name(info.get("title") or "Playlist")
    items = [
        # YouTube doesn't say what kind of video these are, so the names assume music
        Item(e["id"], e.get("title") or e["id"], e.get("duration"), folder,
             *song_and_artist({**e, "categories": ["Music"]}))
        for e in info["entries"] if e
    ]
    if not items:
        raise AppError("This playlist is empty.")
    return items


def safe_name(title):
    # file names are limited to 255 bytes; leave room for " (2).mp3"
    name = sanitize_filename(title).encode()[:200].decode(errors="ignore").strip(" .")
    return name or "Untitled"


def _without_extras(title):
    def clean(part):
        if not _EXTRA.search(part[0]):
            return part[0]
        if not _VERSION.search(part[0]):
            return ""
        # "(Official Live Video at Wembley, 1985)" becomes "(Live at Wembley, 1985)"
        rest = " ".join(_EXTRA.sub("", part[0]).split()).strip(" -–—,:|()[]")
        return "" if rest.lower() == "version" else f" ({rest})"

    return _PART.sub(clean, title).strip() or title


def _is_music(info):
    return bool("Music" in (info.get("categories") or []) or info.get("track")
                or _MUSIC_TITLE.search(info.get("title") or ""))


def song_and_artist(info):
    """Names for the file and its tags, from yt-dlp's details about a video."""
    if info.get("track") and info.get("artists"):  # YouTube's own music catalogue
        return info["track"], ", ".join(info["artists"])
    title = info.get("title") or ""
    channel = re.sub(r"( - Topic|VEVO)$", "", info.get("channel") or info.get("uploader") or "")
    if not _is_music(info):
        return title, channel
    song, artist = _without_extras(title), channel
    parts = re.split(r"\s+[-–—]\s+", song, maxsplit=1)
    if len(parts) == 2 and all(parts):
        artist, song = parts
        if song.casefold() == channel.casefold():  # "Song - Artist"
            artist, song = song, artist
    guests = _FEATURING.findall(artist) + _FEATURING.findall(song)
    names = [_FEATURING.sub("", artist), *guests]
    return _FEATURING.sub("", song).strip() or song, ", ".join(n.strip() for n in names if n.strip())


def full_name(song, artist):
    return f"{song} - {artist}" if artist else song


def file_name(info):
    song, artist = song_and_artist(info)
    return safe_name(full_name(song, artist if _is_music(info) else ""))


def free_path(folder, name, ext):
    """A path that does not exist yet, so nothing already saved is overwritten."""
    path = folder / f"{name}.{ext}"
    n = 2
    while path.exists():
        path = folder / f"{name} ({n}).{ext}"
        n += 1
    return path


def _convert(source, result, fmt, quality, names, cancelled):
    """Run ffmpeg. yt-dlp could do it, but then a long video can't be cancelled while it converts."""
    codec = [] if fmt == "wav" else ["-codec:a", "libmp3lame", "-b:a", f"{QUALITIES[quality]}k"]
    tags = []
    for key, value in zip(("title", "artist"), names):
        tags += ["-metadata", f"{key}={value}".replace("\0", "")]
    process = subprocess.Popen(
        [tools_dir() / "ffmpeg", "-v", "error", "-i", source, "-vn", *codec, "-ar", "44100", "-ac", "2", *tags, result],
        stdin=subprocess.DEVNULL, stderr=subprocess.PIPE)
    while True:
        try:
            problem = process.communicate(timeout=0.2)[1]
            break
        except subprocess.TimeoutExpired:
            if cancelled():
                process.kill()
                process.communicate()
                raise DownloadCancelled()
    if process.returncode:
        raise RuntimeError(problem.decode(errors="replace"))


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
    with tempfile.TemporaryDirectory(dir=destination, prefix=".yt-mp3-") as tmp:
        options = _options(
            # 93 is a small video with the same 128 kbps sound as the HD ones, for when there is no audio alone
            format="bestaudio/93/best",
            noplaylist=True,
            outtmpl=tmp.replace("%", "%%") + "/audio.%(ext)s",  # yt-dlp reads % as a code
            match_filter=match_filter_func("!is_live"),
            progress_hooks=[hook],
        )
        info = _extract(f"https://www.youtube.com/watch?v={item.id}", options, download=True)
        check()
        source = next(Path(tmp).glob("audio.*"), None)
        if not source:
            raise AppError(LIVE_MESSAGE)
        result = Path(tmp) / f"result.{fmt}"
        names = (item.song, item.artist) if item.edited else song_and_artist(info)
        _convert(source, result, fmt, quality, names, cancelled)
        folder = Path(destination) / item.folder
        folder.mkdir(parents=True, exist_ok=True)
        name = safe_name(full_name(*names)) if item.edited else file_name(info)
        return result.rename(free_path(folder, name, fmt))


# First match wins, so specific messages come before general ones
_ERRORS = [
    ("not a bot", BLOCKED_MESSAGE),
    ("rate-limited", BLOCKED_MESSAGE),
    ("error 429", BLOCKED_MESSAGE),
    ("captcha", BLOCKED_MESSAGE),
    ("requested format", UPDATE_MESSAGE),  # YouTube changed, and yt-dlp can't find the audio anymore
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
    ("no such file", "The save folder is missing. Choose it again."),
    ("permission denied", "The app isn't allowed to save in this folder. Choose another one."),
    ("operation not permitted", "The app isn't allowed to save in this folder. Choose another one."),
    ("read-only file system", "The app isn't allowed to save in this folder. Choose another one."),
    ("resolve host", OFFLINE_MESSAGE),
    ("nodename nor servname", OFFLINE_MESSAGE),
    ("network is unreachable", OFFLINE_MESSAGE),
    ("timed out", OFFLINE_MESSAGE),
    ("connection", OFFLINE_MESSAGE),
]


def friendly_error(error):
    if isinstance(error, AppError):
        return str(error)
    text = str(error).lower()
    for needle, message in _ERRORS:
        if needle in text:
            return message
    return UPDATE_MESSAGE

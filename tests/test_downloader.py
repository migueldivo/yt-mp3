import json
import subprocess
import time
import wave

import pytest
from yt_dlp.utils import DownloadCancelled, DownloadError

from app import downloader
from app.downloader import AppError, Item


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=aqz-KE-bpKQ",
    "https://youtu.be/aqz-KE-bpKQ?si=abc",
    "https://music.youtube.com/watch?v=aqz-KE-bpKQ&list=PL1",
    "https://www.youtube.com/playlist?list=PL1",
    "https://m.youtube.com/shorts/aqz-KE-bpKQ",
])
def test_accepts_videos_and_playlists(url):
    assert downloader.is_youtube_link(url)


@pytest.mark.parametrize("url", [
    "https://vimeo.com/1", "https://youtube.com.evil.com/watch?v=1", "file:///etc/passwd",
    "https://www.youtube.com/@channel", "https://www.youtube.com/", "https://youtu.be/", "https://[bad",
])
def test_rejects_everything_else(url):
    assert not downloader.is_youtube_link(url)


def test_parse_links_splits_and_removes_duplicates():
    text = " youtu.be/a \nhttps://youtu.be/b, youtu.be/a\nhello\n"
    assert downloader.parse_links(text) == (["https://youtu.be/a", "https://youtu.be/b"], ["hello"])
    assert downloader.parse_links("  \n") == ([], [])


def test_without_links():
    text = "youtu.be/a, https://youtu.be/b\n\nhello"
    assert downloader.without_links(text, ["https://youtu.be/a"]) == "https://youtu.be/b\nhello"
    assert downloader.without_links(text, []) == "youtu.be/a\nhttps://youtu.be/b\nhello"


def test_estimate():
    items = [Item("a", "A", 3600), Item("b", "B", None)]
    assert downloader.estimate_bytes(items, "mp3", "Medium") == 57_600_000
    assert downloader.estimate_bytes(items, "wav", "Low") == 635_040_000


def test_names_stay_inside_the_folder(tmp_path):
    for title in ["../../etc", "..", "/", "", ".hidden", "é" * 300]:
        name = downloader.safe_name(title)
        path = tmp_path / f"{name}.mp3"
        path.touch()
        assert path.parent == tmp_path and "/" not in name and not name.startswith(".")


def test_free_path_never_overwrites(tmp_path):
    (tmp_path / "Song.mp3").touch()
    (tmp_path / "Song (2).mp3").touch()
    assert downloader.free_path(tmp_path, "Song", "mp3").name == "Song (3).mp3"


@pytest.mark.parametrize("raw, expected", [
    ("Sign in to confirm you’re not a bot", "blocking"),
    ("Sign in to confirm your age", "age-restricted"),
    ("Private video. Sign in if you've been granted access", "private"),
    ("The uploader has not made this video available in your country", "country"),
    ("Video unavailable", "unavailable"),
    ("Failed to resolve host", "internet"),
    ("[Errno 28] No space left on device", "disk"),
    ("Unsupported URL: https://x", "Copy it again"),
    ("something new", "Check for Updates"),
    ("This content isn't available, try again later. The current session has been rate-limited by YouTube", "blocking"),
    ("Unable to download API page: HTTP Error 429: Too Many Requests", "blocking"),
    ("Video unavailable. YouTube is requiring a captcha challenge before playback", "blocking"),
    ("Requested format is not available. Use --list-formats", "Check for Updates"),
    ("[Errno 2] No such file or directory: '/Volumes/Gone/.yt-mp3-x'", "folder is missing"),
])
def test_friendly_errors(raw, expected):
    assert expected in downloader.friendly_error(DownloadError(raw))


def test_app_errors_are_shown_as_they_are():
    assert downloader.friendly_error(AppError("Plain words")) == "Plain words"


@pytest.mark.parametrize("problem, clients", [
    ("Sign in to confirm you’re not a bot", [None, ["web_embedded"]]),
    ("Private video", [None]),
])
def test_only_a_block_is_retried_with_another_player(monkeypatch, problem, clients):
    used = []

    def extract_info(ydl, url, download):
        used.append(ydl.params.get("extractor_args", {}).get("youtube", {}).get("player_client"))
        if used[-1]:
            return {"id": "a", "title": "Song"}
        raise DownloadError(problem)

    monkeypatch.setattr(downloader.yt_dlp.YoutubeDL, "extract_info", extract_info)
    if len(clients) == 2:
        assert downloader.lookup("https://youtu.be/a")[0].title == "Song"
    else:
        with pytest.raises(DownloadError):
            downloader.lookup("https://youtu.be/a")
    assert used == clients


def test_a_failed_second_try_does_not_hide_the_block(monkeypatch):
    def extract_info(ydl, url, download):
        embedded = "extractor_args" in ydl.params
        raise DownloadError("Video unavailable" if embedded else "Sign in to confirm you’re not a bot")

    monkeypatch.setattr(downloader.yt_dlp.YoutubeDL, "extract_info", extract_info)
    with pytest.raises(DownloadError) as error:
        downloader.lookup("https://youtu.be/a")
    assert downloader.friendly_error(error.value) == downloader.BLOCKED_MESSAGE


@pytest.fixture
def youtube(monkeypatch):
    """Every video is one second of silence."""
    def extract(url, options, download):
        with wave.open(options["outtmpl"] % {"ext": "wav"}, "wb") as audio:
            audio.setparams((1, 2, 8000, 0, "NONE", ""))
            audio.writeframes(bytes(16000))
        return {"title": "A - Song (Official Video)", "channel": "A", "categories": ["Music"]}

    monkeypatch.setattr(downloader, "_extract", extract)


@pytest.mark.skipif(not (downloader.tools_dir() / "ffmpeg").exists(), reason="run packaging/tools.sh first")
def test_download_names_tags_and_never_overwrites(youtube, tmp_path):
    tmp_path = tmp_path / "100%(live) a%%b"  # yt-dlp has its own meaning for these
    tmp_path.mkdir()

    def save(item, fmt="mp3"):
        return downloader.download(item, tmp_path, fmt, "Low", lambda part: None, lambda: False)

    def details(path):
        probe = [downloader.tools_dir() / "ffprobe", "-v", "error", "-of", "json", "-show_format", "-show_streams", path]
        return json.loads(subprocess.check_output(probe))

    first = save(Item("a", "x", 1))
    assert first == tmp_path / "Song - A.mp3" and save(Item("a", "x", 1)) == tmp_path / "Song - A (2).mp3"
    sound = details(first)
    assert (sound["format"]["tags"]["title"], sound["format"]["tags"]["artist"]) == ("Song", "A")
    assert (sound["streams"][0]["codec_name"], sound["streams"][0]["bit_rate"]) == ("mp3", "96000")

    edited = save(Item("a", "x", 1, "My playlist", "Mine", "Me", True), "wav")
    assert edited == tmp_path / "My playlist" / "Mine - Me.wav"
    sound = details(edited)
    assert (sound["format"]["tags"]["title"], sound["format"]["tags"]["artist"]) == ("Mine", "Me")
    assert (sound["streams"][0]["sample_rate"], sound["streams"][0]["channels"]) == ("44100", 2)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["My playlist", "Song - A (2).mp3", "Song - A.mp3"]


@pytest.mark.parametrize("script, error", [("exec sleep 30", DownloadCancelled), ("echo No space left >&2; exit 1", RuntimeError)])
def test_a_conversion_can_be_cancelled_or_fail(youtube, tmp_path, monkeypatch, script, error):
    tools, music = tmp_path / "tools", tmp_path / "music"
    tools.mkdir()
    music.mkdir()
    (tools / "ffmpeg").write_text(f"#!/bin/sh\ntouch '{tools}/started'\n{script}\n")
    (tools / "ffmpeg").chmod(0o755)
    monkeypatch.setattr(downloader, "tools_dir", lambda: tools)
    start = time.time()
    with pytest.raises(error) as problem:
        downloader.download(Item("a", "A", 1), music, "mp3", "Low", print, (tools / "started").exists)
    assert time.time() - start < 5 and not list(music.iterdir())
    assert error is DownloadCancelled or downloader.friendly_error(problem.value) == "Your disk is full."


def test_cancel_saves_nothing(tmp_path):
    with pytest.raises(DownloadCancelled):
        downloader.download(Item("a", "A", 1), tmp_path, "mp3", "Low", print, lambda: True)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("title, song, artist", [
    ("Rick Astley - Never Gonna Give You Up (Official Video) (4K Remaster)", "Never Gonna Give You Up", "Rick Astley"),
    ("Calvin Harris, Dua Lipa - One Kiss (Official Video)", "One Kiss", "Calvin Harris, Dua Lipa"),
    ("Luis Fonsi - Despacito ft. Daddy Yankee", "Despacito", "Luis Fonsi, Daddy Yankee"),
    ("A feat. B - Song (feat. C) [Official Audio]", "Song", "A, B, C"),
    ("Queen – Bohemian Rhapsody (Official Video Remastered)", "Bohemian Rhapsody", "Queen"),
    ("Jay-Z - 99 Problems | Official Video", "99 Problems", "Jay-Z"),
    ("A - Song (Official Visualiser)", "Song", "A"),
    ("A - Song (Offical Audio) [HD]", "Song", "A"),
    ("A - Song Official Music Video", "Song", "A"),
    ("A - Song - Official Video (4K)", "Song", "A"),
    ("A - Song (Official Remix)", "Song (Remix)", "A"),
    ("A - Song (Cover Version) [Official Video]", "Song (Cover Version)", "A"),
    ("A - Song (Live Video)", "Song (Live)", "A"),
    ("A - Song (Live at Wembley Stadium, London, 12 July 1986) (Official Video)",
     "Song (Live at Wembley Stadium, London, 12 July 1986)", "A"),
    ("A - Song (Official Live Video at Wembley, 1986)", "Song (Live at Wembley, 1986)", "A"),
    ("A - Song ft. B - Live in Paris 12/07/2019 | Official Video", "Song - Live in Paris 12/07/2019", "A, B"),
    ("A - Song feat. B Live at Glastonbury 2019", "Song Live at Glastonbury 2019", "A, B"),
    ("A - Song | Live at Glastonbury 2019", "Song | Live at Glastonbury 2019", "A"),
    ("A - Song (B feat. C acoustic cover)", "Song (B feat. C acoustic cover)", "A"),
    ("A - The Official Song", "The Official Song", "A"),
    ("Lana Del Rey - Video Games", "Video Games", "Lana Del Rey"),
    ("A - Song (B Remix)", "Song (B Remix)", "A"),
    ("Hello - The Channel", "Hello", "The Channel"),
    ("Hello (Lyrics)", "Hello", "The Channel"),
    ("(Official Video)", "(Official Video)", "The Channel"),
    ("Left and Right", "Left and Right", "The Channel"),
])
def test_song_and_artist_from_a_music_title(title, song, artist):
    info = {"title": title, "channel": "The Channel", "categories": ["Music"]}
    assert downloader.song_and_artist(info) == (song, artist)


def test_song_and_artist_from_other_details():
    catalogue = {"title": "x", "track": "Song - Live", "artists": ["A", "B"], "channel": "A - Topic"}
    assert downloader.song_and_artist(catalogue) == ("Song - Live", "A, B")
    film = {"title": "Big Buck Bunny - Short Film", "channel": "Blender", "categories": ["Film & Animation"]}
    assert downloader.song_and_artist(film) == ("Big Buck Bunny - Short Film", "Blender")
    assert downloader.song_and_artist({"title": "Song", "channel": "A - Topic", "categories": ["Music"]}) == ("Song", "A")
    assert downloader.song_and_artist({}) == ("", "")


def test_file_name():
    song = {"title": "A/B - Song (Live in Rome, 2019) [Official Video]", "channel": "A", "categories": ["Entertainment"]}
    assert downloader.file_name(song) == "Song (Live in Rome, 2019) - A⧸B"
    assert downloader.file_name({"title": "x", "track": "Song", "artists": ["A", "B"]}) == "Song - A, B"
    film = {"title": "Big Buck Bunny - Short Film", "channel": "Blender", "categories": ["Film & Animation"]}
    assert downloader.file_name(film) == "Big Buck Bunny - Short Film"

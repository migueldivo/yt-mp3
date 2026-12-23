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
    ("something new", "Check for updates"),
])
def test_friendly_errors(raw, expected):
    assert expected in downloader.friendly_error(DownloadError(raw))


def test_app_errors_are_shown_as_they_are():
    assert downloader.friendly_error(AppError("Plain words")) == "Plain words"


def test_cancel_saves_nothing(tmp_path):
    with pytest.raises(DownloadCancelled):
        downloader.download(Item("a", "A", 1), tmp_path, "mp3", "Low", print, lambda: True)
    assert not list(tmp_path.iterdir())

import hashlib
import io
import json
import sys
import zipfile

import pytest

from app import updater


def wheel(files):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return data.getvalue()


@pytest.fixture
def pypi(tmp_path, monkeypatch):
    """A fake PyPI with yt-dlp 9999.1.2. Edit pages[url] to break it."""
    files = {
        "yt-dlp": wheel({"yt_dlp/__init__.py": "NEW = True"}),
        "yt-dlp-ejs": wheel({"yt_dlp_ejs/__init__.py": ""}),
    }
    pages = {}
    for name, data in files.items():
        info = {"version": "9999.1.2", "requires_python": ">=3.11",
                "requires_dist": ['yt-dlp-ejs==1.0.0; extra == "default"']}
        url = {"filename": "x-py3-none-any.whl", "url": name,
               "digests": {"sha256": hashlib.sha256(data).hexdigest()}}
        page = json.dumps({"info": info, "urls": [url]}).encode()
        pages[f"https://pypi.org/pypi/{name}/json"] = page
        pages[f"https://pypi.org/pypi/{name}/1.0.0/json"] = page
        pages[name] = data
    monkeypatch.setattr(updater, "FOLDER", tmp_path / "updates")
    monkeypatch.setattr(updater, "_get", pages.__getitem__)
    monkeypatch.setattr(updater, "_broken", None)
    monkeypatch.setattr(sys, "path", sys.path[:])
    before = {k: v for k, v in sys.modules.items() if k.startswith("yt_dlp")}
    yield pages
    updater._forget_yt_dlp()
    sys.modules.update(before)


def test_update_is_used_after_restart(pypi):
    release = updater.latest_release()
    assert not updater.FOLDER.exists()  # checking alone installs nothing
    updater.install(release)
    assert updater.is_downloaded(release)
    updater._forget_yt_dlp()
    updater.activate()
    import yt_dlp
    assert yt_dlp.NEW


def test_damaged_download_is_refused(pypi):
    pypi["yt-dlp"] += b"x"
    release = updater.latest_release()
    with pytest.raises(updater.UpdateError):
        updater.install(release)
    assert not list(updater.FOLDER.iterdir())


def test_broken_update_falls_back_to_bundled_copy(pypi):
    broken = updater.FOLDER / "9999.1.2" / "yt_dlp"
    broken.mkdir(parents=True)
    (broken / "__init__.py").write_text("raise ImportError")
    updater._forget_yt_dlp()
    updater.activate()
    import yt_dlp
    assert yt_dlp.YoutubeDL
    with pytest.raises(updater.UpdateError):
        updater.latest_release()


def test_old_versions(pypi):
    (updater.FOLDER / "2020.1.1").mkdir(parents=True)
    path = sys.path[:]
    updater.activate()
    assert sys.path == path
    assert updater.parse("2026.12.1") > updater.parse("2026.9.30")


def test_newer_python_needed(pypi):
    url = "https://pypi.org/pypi/yt-dlp/json"
    pypi[url] = pypi[url].replace(b">=3.11", b">=3.99")
    with pytest.raises(updater.UpdateError):
        updater.latest_release()

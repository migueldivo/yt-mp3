"""Keeps yt-dlp current without rebuilding the app.

Newer releases are unpacked into Application Support and put ahead of the bundled
copy at the next launch. pip can't be used: a packaged app has no Python to run it.
"""
import hashlib
import io
import json
import re
import shutil
import ssl
import sys
import tempfile
import urllib.request
import zipfile
from importlib.metadata import version as package_version
from pathlib import Path

import certifi

FOLDER = Path.home() / "Library/Application Support/yt-music-saver/yt-dlp"
_broken = None  # a downloaded version that failed to load in this run


class UpdateError(Exception):
    """Carries a message that is ready to show to the user."""


def parse(version):
    return tuple(int(part) for part in version.split("."))


def _downloaded():
    """Downloaded versions, newest first."""
    if not FOLDER.exists():
        return []
    names = [p.name for p in FOLDER.iterdir() if re.fullmatch(r"\d+(\.\d+)+", p.name)]
    return sorted(names, key=parse, reverse=True)


def _forget_yt_dlp():
    for name in [m for m in sys.modules if m.split(".")[0] in ("yt_dlp", "yt_dlp_ejs")]:
        del sys.modules[name]


def activate():
    """Use the newest downloaded yt-dlp. Call before anything imports yt_dlp."""
    global _broken
    versions = _downloaded()
    for old in versions[1:]:
        shutil.rmtree(FOLDER / old, ignore_errors=True)
    if not versions or parse(versions[0]) <= parse(package_version("yt-dlp")):
        return
    path = str(FOLDER / versions[0])
    sys.path.insert(0, path)
    try:
        import yt_dlp  # noqa: F401
        import yt_dlp_ejs  # noqa: F401
    except Exception:
        _broken = versions[0]
        sys.path.remove(path)
        _forget_yt_dlp()


def _get(url):
    context = ssl.create_default_context(cafile=certifi.where())
    with urllib.request.urlopen(url, timeout=30, context=context) as response:
        return response.read()


def _release(package, version=None):
    path = f"{package}/{version}" if version else package
    return json.loads(_get(f"https://pypi.org/pypi/{path}/json"))


def _unpack(release, folder):
    wheel = next(f for f in release["urls"] if f["filename"].endswith("-none-any.whl"))
    data = _get(wheel["url"])
    if hashlib.sha256(data).hexdigest() != wheel["digests"]["sha256"]:
        raise UpdateError("The update was damaged on the way. Try again.")
    zipfile.ZipFile(io.BytesIO(data)).extractall(folder)


def latest_release():
    """PyPI's record of a newer yt-dlp, or None if up to date. Installs nothing."""
    from yt_dlp.version import __version__ as running

    release = _release("yt-dlp")
    latest = release["info"]["version"]
    if parse(latest) <= parse(running):
        return None
    needs = re.search(r">=3\.(\d+)", release["info"]["requires_python"] or "")
    if latest == _broken or (needs and int(needs[1]) > sys.version_info.minor):
        raise UpdateError("The latest update needs a newer version of this app.")
    return release


def is_downloaded(release):
    return release["info"]["version"] in _downloaded()


def install(release):
    """Download exactly this release, from latest_release(). A restart switches to it."""
    if is_downloaded(release):
        return
    # yt-dlp only accepts the exact yt-dlp-ejs version that it names
    ejs = next(m[1] for r in release["info"]["requires_dist"]
               if (m := re.match(r"yt-dlp-ejs==([\d.]+)", r)))
    FOLDER.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=FOLDER, prefix="new-") as tmp:
        ready = Path(tmp) / "ready"
        _unpack(release, ready)
        _unpack(_release("yt-dlp-ejs", ejs), ready)
        # only complete downloads get a version name
        ready.rename(FOLDER / release["info"]["version"])

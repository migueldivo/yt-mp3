import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
NAME = "yt-music-saver"
VERSION = "1.0.0"

# A future yt-dlp may import standard modules that today's doesn't, so ship them all
unwanted = {"antigravity", "ensurepip", "idlelib", "test", "this", "tkinter", "turtle", "turtledemo", "venv"}
stdlib = []
for name in sorted(sys.stdlib_module_names - unwanted):
    try:
        stdlib += collect_submodules(name, filter=lambda n: ".test" not in n) or [name]
    except Exception:
        pass  # listed by Python but not present on macOS

ejs_data, _, ejs_modules = collect_all("yt_dlp_ejs")

analysis = Analysis(
    [str(ROOT / "app" / "main.py")],
    pathex=[str(ROOT)],
    binaries=[(str(ROOT / "vendor" / "bin" / tool), "bin") for tool in ("ffmpeg", "ffprobe", "deno")],
    datas=ejs_data + copy_metadata("yt-dlp") + [(str(ROOT / "THIRD_PARTY.md"), ".")],
    hiddenimports=stdlib + ejs_modules + collect_submodules("yt_dlp"),
    # mutagen is GPL and only needed for formats this app doesn't offer
    excludes=["mutagen", "PySide6.QtNetwork", "PySide6.QtQml", "PySide6.QtQuick", *unwanted],
)
exe = EXE(PYZ(analysis.pure), analysis.scripts, exclude_binaries=True, name=NAME, console=False)
files = COLLECT(exe, analysis.binaries, analysis.datas, name=NAME)
BUNDLE(
    files,
    name=f"{NAME}.app",
    version=VERSION,
    bundle_identifier="io.github.migueldivo.yt-music-saver",
    info_plist={"LSMinimumSystemVersion": "13.0", "NSHighResolutionCapable": True},
)

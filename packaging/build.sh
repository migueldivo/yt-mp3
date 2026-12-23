#!/bin/bash
# Builds dist/yt-music-saver.app and a .dmg for this Mac's CPU.
set -euo pipefail
cd "$(dirname "$0")/.."
./packaging/tools.sh
.venv/bin/pyinstaller --noconfirm --log-level WARN packaging/app.spec
codesign --verify --deep --strict dist/yt-music-saver.app

case "$(uname -m)" in x86_64) CPU=Intel ;; arm64) CPU=AppleSilicon ;; esac
rm -rf build/dmg
mkdir -p build/dmg
cp -R dist/yt-music-saver.app build/dmg/
ln -s /Applications build/dmg/Applications
hdiutil create -ov -quiet -volname yt-music-saver -srcfolder build/dmg -format UDZO "dist/yt-music-saver-$CPU.dmg"
ls -lh dist/*.dmg

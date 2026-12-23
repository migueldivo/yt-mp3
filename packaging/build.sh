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
cp -R packaging/licenses build/dmg/Licenses
cp LICENSE THIRD_PARTY.md build/dmg/Licenses/
hdiutil create -ov -quiet -volname yt-music-saver -srcfolder build/dmg -format UDZO "dist/yt-music-saver-$CPU.dmg"
# The LGPL asks for these next to the .dmg wherever it is published
cp vendor/src/ffmpeg.tar.xz dist/ffmpeg-9.1.tar.xz
cp vendor/src/lame.tar.gz dist/lame-4.1.tar.gz
ls -lh dist/*.dmg dist/*.tar.*

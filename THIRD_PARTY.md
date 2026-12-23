# Third-party software

yt-music-saver itself is under the [MIT license](LICENSE). The packaged app also includes the
software below, each under its own license. None of it was modified.

The full license texts are in [packaging/licenses](packaging/licenses). They also come with the
app: in the `Licenses` folder of the `.dmg`, and inside the app in `Contents/Resources/licenses`, where
the Python packages keep theirs next to it in folders ending in `.dist-info`.

## LGPL software

This app uses FFmpeg, LAME, Qt and PySide6. These libraries and their use are covered by the GNU
Lesser General Public License (LGPL). You may change them, use your own versions in the app, and
reverse engineer the app to debug such changes.

| Program | License | Source code |
|---|---|---|
| FFmpeg 9.1, built without GPL or non-free parts | [LGPL 2.1](packaging/licenses/LGPL-2.1.txt) or later | [ffmpeg-9.1.tar.xz](https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz) |
| [LAME](https://lame.sourceforge.io/) 4.1, built into FFmpeg | [LGPL 2](packaging/licenses/LAME-LGPL-2.0.txt) or later | [lame-4.1.tar.gz](https://downloads.sourceforge.net/project/lame/lame/4.1/lame-4.1.tar.gz) |
| Qt 6.11.3 | [LGPL 3](packaging/licenses/LGPL-3.0.txt), which adds to the [GPL 3](packaging/licenses/GPL-3.0.txt) | [Qt 6.11.3](https://download.qt.io/official_releases/qt/6.11/6.11.3/submodules/) |
| PySide6 and Shiboken 6.11.3 | [LGPL 3](packaging/licenses/LGPL-3.0.txt), which adds to the [GPL 3](packaging/licenses/GPL-3.0.txt) | [PySide6 6.11.3](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.11.3-src/) |

The FFmpeg and LAME source archives are also attached to each release, next to the `.dmg`.

To use your own FFmpeg or LAME, change [packaging/tools.sh](packaging/tools.sh), which has the exact
build commands, and run `packaging/build.sh`. Or replace `ffmpeg` and `ffprobe` in
`Contents/Frameworks/bin`. Qt and PySide6 are separate files in `Contents/Frameworks` and can be
replaced the same way. After changing an app, sign it again with
`codesign --force --deep --sign - yt-music-saver.app`.

FFmpeg and Qt include code from libjpeg: this software is based in part on the work of the
Independent JPEG Group. Other code inside Qt is listed in
[Qt-third-party.txt](packaging/licenses/Qt-third-party.txt).

## Other software

| Program | License |
|---|---|
| Deno 2.9.10 | [MIT](packaging/licenses/Deno.txt). It includes [V8](packaging/licenses/V8.txt) (BSD) and the packages in its [Cargo.lock](https://github.com/denoland/deno/blob/v2.9.10/Cargo.lock) |
| Python 3.13 | [PSF License](packaging/licenses/Python.txt), including the code built into Python |
| OpenSSL 3, SQLite, bzip2, liblzma, inside Python | [Apache 2.0](packaging/licenses/OpenSSL.txt), [public domain](packaging/licenses/SQLite.txt), [bzip2](packaging/licenses/bzip2.txt), [0BSD](packaging/licenses/liblzma.txt) |
| yt-dlp | Unlicense |
| yt-dlp-ejs | Unlicense, MIT and ISC |
| Brotli, charset-normalizer, urllib3 | MIT |
| idna, websockets | BSD |
| PyCryptodome | BSD and public domain |
| requests | Apache 2.0 |
| certifi | MPL 2.0, [source code](https://github.com/certifi/python-certifi) |
| PyInstaller's launcher | GPL 2 or later, with an [exception](packaging/licenses/PyInstaller.txt) that allows its use in any app. Its helper scripts are Apache 2.0 |

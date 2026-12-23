# Third-party software

The packaged app includes these programs, each under its own license.

| Program | License | Source |
|---|---|---|
| FFmpeg 9.1 (unmodified, LGPL build, no GPL parts) | LGPL 2.1 or later | https://ffmpeg.org/releases/ffmpeg-9.1.tar.xz |
| LAME 4.1 (unmodified) | LGPL 2 or later | https://downloads.sourceforge.net/project/lame/lame/4.1/lame-4.1.tar.gz |
| Qt 6 and PySide6 | LGPL 3 | https://download.qt.io/official_releases/ |
| Deno | MIT | https://github.com/denoland/deno |
| yt-dlp and yt-dlp-ejs | Unlicense (yt-dlp-ejs also includes MIT and ISC code) | https://github.com/yt-dlp |
| Python | PSF License | https://www.python.org |
| Brotli, certifi, PyCryptodome, requests, urllib3, websockets | MIT, MPL 2.0, BSD and Apache 2.0 | https://pypi.org |

`packaging/tools.sh` contains the exact commands used to build FFmpeg and LAME.

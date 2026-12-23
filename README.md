# yt-music-saver

A small Mac app that saves the audio of YouTube videos and playlists as MP3 or WAV files.

- Add one link, several links or a playlist
- See the size before you download, for each format and quality
- Choose where the files go

Use it only for videos you have the right to download. YouTube's Terms of Service limit
downloading, and most videos are protected by copyright.

To install the app, see [INSTALL.md](INSTALL.md).

## Development

Needs macOS 13 or newer, Xcode Command Line Tools and [uv](https://docs.astral.sh/uv/).

```sh
uv venv --python 3.13 .venv
uv pip install -r requirements-dev.txt
./packaging/tools.sh                   # builds ffmpeg, fetches Deno (about 10 minutes, once)
.venv/bin/python -m app.main           # run
.venv/bin/python -m pytest             # test
./packaging/build.sh                   # make the .app and .dmg for this Mac's CPU
```

YouTube changes often, and yt-dlp releases follow. The app downloads new yt-dlp versions
from PyPI by itself and uses them from the next launch.

Licenses of the included software are listed in [THIRD_PARTY.md](THIRD_PARTY.md).

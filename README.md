# yt-mp3

A small Mac app that saves the audio of YouTube videos and playlists as MP3 or WAV files.

- Add one link, several links or a playlist
- See the size before you download, for each format and quality
- Remove tracks you don't want, and edit the song and artist names
- Save songs for later, and find any that couldn't be downloaded there too
- Choose where the files go
- Songs are named "Song - Artist", and both names are filled in for your music app

Use it only for videos you have the right to download. YouTube's Terms of Service limit
downloading, and most videos are protected by copyright.

## Download

**[Download yt-mp3](https://github.com/migueldivo/yt-mp3/releases/latest)**, choosing the file for your
Mac, then follow the [install guide](INSTALL.md).

| Your Mac | File |
|---|---|
| Apple Silicon (M1 or later) | `yt-mp3-AppleSilicon.dmg` |
| Intel | `yt-mp3-Intel.dmg` |

Not sure which you have? Open the Apple menu → **About This Mac**. Next to **Chip** or **Processor**,
an Apple Silicon Mac shows "Apple M1" or similar, and an Intel Mac shows "Intel".

The app needs macOS 13 or newer. It has been tested on macOS 26 (Intel and M3) and macOS 15 (M1 Pro).
macOS 13 and 14 should work, but haven't been tested.

<details>
<summary>Check your download (optional)</summary>

Run `shasum -a 256` followed by the file's path in Terminal. For version 1.0.1 it should show:

| File | SHA-256 |
|---|---|
| `yt-mp3-AppleSilicon.dmg` | `baf3daf66a15058fd7d1fce7bf96d667a163fe1f6d82b94e0e97f124866f5545` |
| `yt-mp3-Intel.dmg` | `318298b402b4b7e4f566e7bd0210fbecc3731696fabb933891185019071c2ce3` |

</details>

## Why not use an online converter?

Some online converters are fine, but it is hard to tell which. The FBI has
[warned](https://www.cbsnews.com/amp/colorado/news/fbi-online-file-converter-malware-steal-private-information)
that some free converter and MP3 download tools hide malware in the files they return, and
harmful ads have [spread ransomware](https://techradar.com/news/malvertising-campaign-infects-popular-youtube-to-mp3-conversion-site)
through a YouTube to MP3 site.

This app avoids the middleman:

- **Made on your Mac.** The audio comes straight from YouTube and is converted on your computer.
- **No ads, account or tracking.** The app has no analytics, and your links are sent only to YouTube.
- **No history.** It remembers only your settings, such as your save folder and format, and the songs
  in your Saved for later list.
- **Open source.** You can read all the code here and build the app yourself.

What to know:

- YouTube still sees your IP address and which videos you request, as with any visit.
- Each time it opens, the app checks [PyPI](https://pypi.org/project/yt-dlp/) for a new version of
  yt-dlp, the open source downloader it uses. It asks before installing one, and you can skip it.
  You are trusting the yt-dlp project as well as this one.
- The app isn't registered with Apple, so your Mac can't confirm who made it. Only install a copy
  you got from this repository or built yourself.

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

After changing a version in `packaging/tools.sh`, or if one of its downloads was interrupted, delete `vendor/`.
Otherwise the old files are used.

YouTube changes often, and yt-dlp releases follow. The app offers new yt-dlp versions from
PyPI and, if the user agrees, uses them from the next launch.

To publish a release, run `./packaging/build.sh` on an Intel Mac and on an Apple Silicon Mac, update the
checksums above, and attach both `.dmg` files and both source archives
(`ffmpeg-9.1.tar.xz` and `lame-4.1.tar.gz`) from `dist/`. The LGPL requires the source code.

## License

[MIT](LICENSE). The included software has its own licenses, listed in
[THIRD_PARTY.md](THIRD_PARTY.md).

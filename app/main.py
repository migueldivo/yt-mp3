import sys

from PySide6.QtWidgets import QApplication

from app import updater


def self_test(url, folder):
    """Check a packaged build without the window: main --self-test URL FOLDER"""
    import yt_dlp
    from app import downloader

    print("yt-dlp", yt_dlp.version.__version__, "from", yt_dlp.__file__)
    release = updater.latest_release()
    if release:
        updater.install(release)
    print("newer yt-dlp:", release and release["info"]["version"])
    item = downloader.lookup(url, False)[0]
    for fmt in ("mp3", "wav"):
        path = downloader.download(item, folder, fmt, "Low", lambda part: None, lambda: False)
        print(path, path.stat().st_size, "estimated", downloader.estimate_bytes([item], fmt, "Low"))


def main():
    updater.activate()  # must run before anything imports yt_dlp
    if sys.argv[1:2] == ["--self-test"]:
        return self_test(*sys.argv[2:4])
    from app.window import Window

    app = QApplication(sys.argv)
    app.setApplicationName("yt-music-saver")
    window = Window()
    window.show()
    window.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

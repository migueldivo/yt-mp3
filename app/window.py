import threading
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, QSignalBlocker, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QFont, QIcon, QPalette, QShortcut
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGroupBox,
    QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QRadioButton, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from yt_dlp.utils import DownloadCancelled

from app import downloader, updater

NOTICE = (
    "Only download videos you have the right to download, such as your own, "
    "Creative Commons ones, or ones you have permission to use.\n\n"
    "YouTube's Terms of Service limit downloading, and most videos are protected by "
    "copyright. You are responsible for how you use this app."
)
UPDATE_READY = "Update ready. Quit and reopen the app to use it"
RELEASE_NOTES = "https://github.com/yt-dlp/yt-dlp/releases"


def format_size(size):
    if size >= 1e9:
        return f"{size / 1e9:.1f} GB"
    return f"{max(size / 1e6, 0.1):.1f} MB" if size < 1e7 else f"{size / 1e6:.0f} MB"


def format_length(seconds):
    if not seconds:
        return "–"
    minutes, seconds = divmod(round(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


class Signals(QObject):
    """Carries results from background threads to the window."""
    looked_up = Signal(int, list, list)  # request number, items, problems
    progress = Signal(int, float)  # row, 0 to 1
    item_done = Signal(int, str)  # row, error message or ""
    finished = Signal()
    update_found = Signal(object, bool)  # release, whether the user asked
    updated = Signal(str, bool)  # message, show it even if the user didn't ask


class TrackEditor(QDialog):
    """Asks for the names that go into the file name and its tags."""

    def __init__(self, parent, item):
        super().__init__(parent)
        self.setWindowTitle("Edit track")
        self.setMinimumWidth(420)
        self.song = QLineEdit(item.song or item.title)
        self.artist = QLineEdit(item.artist)
        hint = QLabel("The file will be named “Song - Artist”, or just the song if there is no artist.")
        hint.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        save = buttons.button(QDialogButtonBox.Save)
        self.song.textChanged.connect(lambda text: save.setEnabled(bool(text.strip())))
        form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.addRow("Song:", self.song)
        form.addRow("Artist:", self.artist)
        form.addRow(hint)
        form.addRow(buttons)

    def names(self):
        return self.song.text().strip(), self.artist.text().strip()


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("yt-mp3", "yt-mp3")
        self.items = []
        self.problems = []
        self.found = {}  # (url, whole playlist) -> items, so links are looked up once
        # Kept apart from the items, which are looked up again whenever the links change
        self.removed = set()  # (url, whole playlist, video id) of unwanted playlist tracks
        self.edits = {}  # (video id, playlist folder) -> edited item
        self.request = 0
        self.folder = self.settings.value("folder", "")
        self.cancel = threading.Event()
        self.worker = None
        self.failed = 0

        self.signals = Signals()
        self.signals.looked_up.connect(self.show_items)
        self.signals.progress.connect(self.show_progress)
        self.signals.item_done.connect(self.show_item_done)
        self.signals.finished.connect(self.show_finished)
        self.signals.update_found.connect(self.offer_update)
        self.signals.updated.connect(self.show_update)

        self.build()
        self.typing = QTimer(self, singleShot=True, interval=600)
        self.typing.timeout.connect(self.look_up)
        self.links.textChanged.connect(self.links_changed)
        self.playlists.toggled.connect(self.links_changed)
        self.formats.buttonClicked.connect(self.settings_changed)
        self.qualities.buttonClicked.connect(self.settings_changed)
        self.show_folder()
        self.settings_changed()

    # Layout

    def build(self):
        self.setWindowTitle("yt-mp3")
        self.resize(640, 760)

        self.links = QPlainTextEdit(tabChangesFocus=True)
        self.links.setPlaceholderText(
            "Paste a video or playlist link here, for example\n"
            "https://www.youtube.com/watch?v=…\n\n"
            "For several links, put each one on its own line")
        palette = self.links.palette()  # the default hint is too faint to read
        hint = palette.color(QPalette.Text)
        hint.setAlphaF(0.65)
        palette.setColor(QPalette.PlaceholderText, hint)
        self.links.setPalette(palette)
        self.links.setAccessibleName("YouTube links")
        self.links.setFixedHeight(104)
        self.playlists = QCheckBox("If a video is part of a playlist, get the whole playlist")
        self.link_box = QGroupBox("1. YouTube links")
        box = QVBoxLayout(self.link_box)
        box.addWidget(self.links)
        clear = QPushButton("Clear links")
        clear.clicked.connect(self.clear_links)
        link_row = QHBoxLayout()
        link_row.addWidget(self.playlists, 1)
        link_row.addWidget(clear)
        box.addLayout(link_row)

        self.formats, format_row = self.choices(
            [("mp3", "MP3 (small files)"), ("wav", "WAV (very large files)")],
            self.settings.value("format", "mp3"))
        self.qualities, self.quality_row = self.choices(
            [(name, f"{name} ({kbps} kbps)") for name, kbps in downloader.QUALITIES.items()],
            self.settings.value("quality", "Medium"))
        # Not a label: long paths would be cut off or stretch the window
        self.folder_label = QLineEdit(readOnly=True, frame=False)
        self.folder_label.setStyleSheet("background: transparent")
        self.folder_label.setAccessibleName("Save folder")
        change = QPushButton("Choose…")
        change.setAccessibleName("Choose the save folder")
        change.clicked.connect(self.choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_label, 1)
        folder_row.addWidget(change)
        self.settings_box = QGroupBox("2. Settings")
        form = QFormLayout(self.settings_box)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setVerticalSpacing(12)
        form.addRow("Format:", format_row)
        form.addRow("Audio quality:", self.quality_row)
        form.addRow("Save in:", folder_row)

        self.size = QLabel()
        big = QFont(self.size.font())
        big.setPointSize(22)
        self.size.setFont(big)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignTop)
        self.detail.setMinimumHeight(2 * self.detail.fontMetrics().lineSpacing())
        self.main_button = QPushButton("Download")
        self.main_button.setDefault(True)
        self.main_button.setMinimumWidth(120)
        self.main_button.clicked.connect(self.download_or_cancel)
        summary = QHBoxLayout()
        summary.addWidget(self.size, 1)
        summary.addWidget(self.main_button)

        self.bar = QProgressBar(maximum=1000, textVisible=False)
        self.bar.setAccessibleName("Download progress")
        self.table = QTreeWidget(rootIsDecorated=False, columnCount=5)
        self.table.setHeaderLabels(["Title", "Length", "Size", "Status", ""])
        self.table.setAccessibleName("Items to download")
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.build_track_buttons()

        self.show_files = QPushButton("Show in Finder")
        self.show_files.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.folder)))
        self.update_button = QPushButton("Check for updates")
        self.update_button.clicked.connect(lambda: self.check_updates(True))
        self.update_label = QLabel()
        footer = QHBoxLayout()
        footer.addWidget(self.show_files)
        footer.addWidget(self.update_label, 1, Qt.AlignRight)
        footer.addWidget(self.update_button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(16)
        layout.addWidget(self.link_box)
        layout.addWidget(self.settings_box)
        layout.addLayout(summary)
        layout.addWidget(self.detail)
        layout.addWidget(self.bar)
        layout.addWidget(self.table, 1)
        layout.addLayout(footer)

    def build_track_buttons(self):
        """One pencil and trash can, moved to whichever track the mouse is over."""
        self.track_buttons = QWidget(self.table.viewport())
        self.track_buttons.setStyleSheet("QToolButton { border: none }")
        row = QHBoxLayout(self.track_buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        # These are the names of Apple's own symbols, which Qt gets from macOS
        for icon, label, action in (("pencil", "Edit song and artist", self.edit_track),
                                    ("trash", "Remove from the list", self.remove_track)):
            button = QToolButton(autoRaise=True, icon=QIcon.fromTheme(icon), toolTip=label)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _=False, action=action: action(
                self.table.itemAt(self.track_buttons.geometry().center())))
            row.addWidget(button)
        self.track_buttons.hide()
        self.table.header().setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.header().resizeSection(4, self.track_buttons.sizeHint().width() + 8)

        self.table.setMouseTracking(True)
        self.table.verticalScrollBar().valueChanged.connect(self.track_buttons.hide)
        self.table.viewport().installEventFilter(self)
        for key, action in ((Qt.Key_Return, self.edit_track), (Qt.Key_Backspace, self.remove_track),
                            (Qt.Key_Delete, self.remove_track)):
            QShortcut(key, self.table, lambda action=action: action(self.table.currentItem()),
                      context=Qt.WidgetShortcut)

    def choices(self, options, selected):
        """A row of radio buttons. Each button keeps its value as the object name."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        group = QButtonGroup(row)
        for value, label in options:
            button = QRadioButton(label, objectName=value)
            group.addButton(button)
            layout.addWidget(button)
            button.setChecked(value == selected)
        layout.addStretch()
        return group, row

    def start(self):
        """Things that happen once the window is visible."""
        if not self.settings.value("notice_seen", False, type=bool):
            QMessageBox.information(self, "Before you start", NOTICE)
            self.settings.setValue("notice_seen", True)
        self.check_updates(False)

    # Settings

    @property
    def format(self):
        return self.formats.checkedButton().objectName()

    @property
    def quality(self):
        return self.qualities.checkedButton().objectName()

    def settings_changed(self):
        self.settings.setValue("format", self.format)
        self.settings.setValue("quality", self.quality)
        self.quality_row.setEnabled(self.format == "mp3")
        self.show_summary()

    def show_folder(self):
        self.folder_label.setText(self.folder or "You'll choose a folder when you download")
        self.folder_label.setToolTip(self.folder)
        self.show_files.setEnabled(bool(self.folder))

    def choose_folder(self):
        start = self.folder or str(Path.home() / "Music")
        folder = QFileDialog.getExistingDirectory(self, "Choose where to save your audio", start)
        if folder:
            self.folder = folder
            self.settings.setValue("folder", folder)
            self.show_folder()
        return bool(folder)

    # Editing the list

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseMove:
            self.show_track_buttons(self.table.itemAt(event.position().toPoint()))
        elif event.type() in (QEvent.Leave, QEvent.Resize):
            self.track_buttons.hide()
        return super().eventFilter(watched, event)

    def show_track_buttons(self, line):
        # Rows must keep their numbers during a download. A line with a parent is an error message
        if self.worker or not line or line.parent():
            self.track_buttons.hide()
            return
        area = self.table.visualItemRect(line)
        header = self.table.header()
        self.track_buttons.setGeometry(
            header.sectionViewportPosition(4), area.y(), header.sectionSize(4), area.height())
        self.track_buttons.show()

    def edit_track(self, line):
        row = self.table.indexOfTopLevelItem(line) if line else -1
        if self.worker or row < 0:
            return
        item = self.items[row]
        editor = TrackEditor(self, item)
        if not editor.exec():
            return
        song, artist = editor.names()
        item = replace(item, title=downloader.full_name(song, artist), song=song, artist=artist, edited=True)
        self.items[row] = self.edits[item.id, item.folder] = item
        line.setText(0, item.title)
        line.setToolTip(0, item.title)
        line.setText(3, "")  # a file that is already saved keeps its old names

    def remove_track(self, line):
        row = self.table.indexOfTopLevelItem(line) if line else -1
        if self.worker or row < 0:
            return
        self.track_buttons.hide()
        item = self.items.pop(row)
        self.table.takeTopLevelItem(row)
        self.edits.pop((item.id, item.folder), None)
        whole = self.playlists.isChecked()
        text = self.links.toPlainText()
        sources = [url for url in downloader.parse_links(text)[0]
                   if any((i.id, i.folder) == (item.id, item.folder) for i in self.found.get((url, whole), []))]
        if item.folder:
            self.removed.update((url, whole, item.id) for url in sources)
        else:
            with QSignalBlocker(self.links):  # the other tracks don't need another lookup
                self.links.setPlainText(downloader.without_links(text, sources))
        self.bar.setValue(0)
        self.show_summary()

    # Links and sizes

    def clear_links(self):
        self.removed.clear()
        self.edits.clear()
        self.links.clear()
        self.links.setFocus()

    def links_changed(self):
        self.request += 1  # results of older lookups are now ignored
        self.items = []
        self.problems = []
        self.track_buttons.hide()
        self.table.clear()
        self.bar.setValue(0)
        self.main_button.setEnabled(False)
        has_text = bool(self.links.toPlainText().strip())
        self.size.setText("Checking links…" if has_text else "Add a link to see the size")
        self.detail.clear()
        self.typing.start()

    def look_up(self):
        links, bad = downloader.parse_links(self.links.toPlainText())
        whole = self.playlists.isChecked()
        request = self.request
        # Pasting a playlist again later brings back all its tracks
        self.removed = {track for track in self.removed if track[0] in links}
        removed = set(self.removed)
        problems = [f"Not a YouTube video or playlist link: {word}" for word in bad]

        def work():
            items = []
            for url in links:
                if request != self.request:
                    return
                try:
                    if (url, whole) not in self.found:
                        self.found[url, whole] = downloader.lookup(url, whole)
                    items += [i for i in self.found[url, whole] if (url, whole, i.id) not in removed]
                except Exception as error:
                    problems.append(f"{downloader.friendly_error(error)} ({url})")
            self.signals.looked_up.emit(request, list(dict.fromkeys(items)), problems)

        threading.Thread(target=work, daemon=True).start()

    def show_items(self, request, items, problems):
        if request != self.request:
            return
        self.items = [self.edits.get((i.id, i.folder), i) for i in items]
        self.problems = problems
        for item in self.items:
            row = QTreeWidgetItem([item.title, format_length(item.duration), "", ""])
            row.setToolTip(0, item.title)
            row.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
            row.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
            self.table.addTopLevelItem(row)
        self.show_summary()

    def show_summary(self):
        self.main_button.setEnabled(bool(self.items))
        if self.items:
            total = downloader.estimate_bytes(self.items, self.format, self.quality)
            unknown = sum(not i.duration for i in self.items)
            self.size.setText(f"About {format_size(total)}" if total else "Size unknown")
            count = "1 file" if len(self.items) == 1 else f"{len(self.items)} files"
            lines = [f"{count}, {format_length(sum(i.duration or 0 for i in self.items))} in total"]
            if unknown and total:
                lines.append(f"Not counting {unknown} with an unknown length")
            for n, item in enumerate(self.items):
                size = downloader.estimate_bytes([item], self.format, self.quality)
                self.table.topLevelItem(n).setText(2, format_size(size) if size else "–")
        else:
            lines = []
            has_text = bool(self.links.toPlainText().strip())
            self.size.setText("Nothing to download" if has_text else "Add a link to see the size")
        lines += self.problems[:3]
        if len(self.problems) > 3:
            lines.append(f"and {len(self.problems) - 3} more links with problems")
        self.detail.setText("\n".join(lines))

    # Downloading

    def download_or_cancel(self):
        if self.worker:
            self.cancel.set()
            self.main_button.setEnabled(False)
            self.main_button.setText("Cancelling…")
            return
        if not Path(self.folder or "/missing").is_dir() and not self.choose_folder():
            return
        self.cancel.clear()
        self.failed = 0
        self.set_busy(True)
        for n in range(len(self.items)):
            line = self.table.topLevelItem(n)
            line.takeChildren()  # reasons from an earlier attempt
            line.setText(3, "Waiting")
        # Plain values, so the thread never reads from the window
        self.worker = threading.Thread(
            target=self.download_all, daemon=True,
            args=(list(self.items), self.folder, self.format, self.quality))
        self.worker.start()

    def download_all(self, items, folder, fmt, quality):
        for row, item in enumerate(items):
            error = ""
            try:
                downloader.download(
                    item, folder, fmt, quality,
                    lambda part, row=row: self.signals.progress.emit(row, part),
                    self.cancel.is_set)
            except DownloadCancelled:
                break
            except Exception as problem:
                error = downloader.friendly_error(problem)
            self.signals.item_done.emit(row, error)
        self.signals.finished.emit()

    def set_busy(self, busy):
        self.link_box.setEnabled(not busy)
        self.settings_box.setEnabled(not busy)
        self.track_buttons.hide()
        self.main_button.setEnabled(True)
        self.main_button.setText("Cancel" if busy else "Download")

    def show_progress(self, row, part):
        self.table.topLevelItem(row).setText(3, "Converting…" if part == 1 else f"{part:.0%}")
        self.bar.setValue(round(1000 * (row + part * 0.9) / len(self.items)))

    def show_item_done(self, row, error):
        line = self.table.topLevelItem(row)
        line.setText(3, "Failed" if error else "Saved")
        if error:
            self.failed += 1
            line.setToolTip(3, error)
            reason = QTreeWidgetItem(line, [error])
            reason.setFirstColumnSpanned(True)
            line.setExpanded(True)
        self.table.scrollToItem(line)
        self.bar.setValue(round(1000 * (row + 1) / len(self.items)))

    def show_finished(self):
        self.worker = None
        self.set_busy(False)
        saved = 0
        for n in range(len(self.items)):
            line = self.table.topLevelItem(n)
            saved += line.text(3) == "Saved"
            if line.text(3) not in ("Saved", "Failed"):
                line.setText(3, "Cancelled")
        if self.cancel.is_set():
            self.bar.setValue(0)
            self.size.setText("Cancelled")
        else:
            self.size.setText("Finished with problems" if self.failed else "Done")
        text = f"Saved {saved} of {len(self.items)} in {self.folder}"
        self.detail.setText(text)

    def closeEvent(self, event):
        if self.worker:
            answer = QMessageBox.question(
                self, "Quit", "A download is still running. Stop it and quit?")
            if answer != QMessageBox.Yes:
                event.ignore()
                return
            self.cancel.set()
            if self.worker:  # it may have finished while the question was open
                self.worker.join(5)
        event.accept()

    # Updates

    def check_updates(self, asked):
        def work():
            release = updater.latest_release()
            if not release:
                self.signals.updated.emit("Everything is up to date", asked)
            elif updater.is_downloaded(release):
                self.signals.updated.emit(UPDATE_READY, True)
            else:
                self.signals.update_found.emit(release, asked)

        self.run_update(work, asked)

    def offer_update(self, release, asked):
        """Install only if the user agrees. A skipped version isn't offered again at launch."""
        version = release["info"]["version"]
        skipped = not asked and self.settings.value("skipped_update") == version
        if skipped or not self.confirm_update(release):
            self.settings.setValue("skipped_update", version)
            self.show_update("Update available", True)
            return

        def work():
            updater.install(release)
            self.signals.updated.emit(UPDATE_READY, True)

        self.show_update("Updating…", True)
        self.run_update(work, True)

    def confirm_update(self, release):
        released = datetime.fromisoformat(release["urls"][0]["upload_time_iso_8601"])
        box = QMessageBox(self)
        box.setWindowTitle("Update available")
        box.setTextFormat(Qt.RichText)  # for the link
        box.setText(f"yt-dlp {release['info']['version']} is available")
        box.setInformativeText(
            "<p>yt-dlp is the part of this app that downloads from YouTube. Updates keep it "
            "working when YouTube changes.</p>"
            f"<p>Released on {released:%B} {released.day}, {released.year}. "
            f"<a href='{RELEASE_NOTES}'>See what's new</a></p>"
            "<p>If you skip it, you can still get it with “Check for updates”.</p>")
        update = box.addButton("Update", QMessageBox.AcceptRole)
        # The default, so pressing Return while pasting a link can't install anything
        box.setDefaultButton(box.addButton("Skip for now", QMessageBox.RejectRole))
        box.exec()
        return box.clickedButton() is update

    def run_update(self, work, asked):
        self.update_button.setEnabled(False)

        def safely():
            try:
                work()
            except updater.UpdateError as error:
                self.signals.updated.emit(str(error), asked)
            except Exception:
                self.signals.updated.emit("Couldn't update. Is the internet working?", asked)

        threading.Thread(target=safely, daemon=True).start()

    def show_update(self, message, show):
        self.update_button.setEnabled(True)
        if show:
            self.update_label.setText(message)

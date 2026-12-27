import json
import random
import threading
from dataclasses import asdict, replace
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QSettings, QSignalBlocker, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QFont, QIcon, QPalette, QShortcut
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
    QHeaderView, QLabel, QLineEdit, QMenuBar, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QRadioButton, QStackedWidget, QTabBar, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from yt_dlp.utils import DownloadCancelled

from app import downloader, updater
from app.downloader import Item

NOTICE = (
    "Only download videos you have the right to download, such as your own, "
    "Creative Commons ones, or ones you have permission to use.\n\n"
    "YouTube's Terms of Service limit downloading, and most videos are protected by "
    "copyright. You are responsible for how you use this app."
)
PAUSE = 5, 10  # seconds between songs, as yt-dlp advises, so YouTube is less likely to block us
LOOK_AROUND = 3000  # milliseconds before the table returns to the song that is downloading
STOPPED = "Stopped early. "  # starts the message about links that weren't checked because of a block
NOT_A_LINK = "Not a YouTube video or playlist link: "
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


def format_count(files):
    return "1 file" if files == 1 else f"{files} files"


class Signals(QObject):
    """Carries results from background threads to the window."""
    # Both are sent after every link, so its tracks show up while the rest are checked
    looked_up = Signal(int, list, list, int, int)  # request number, new items, all problems, links checked, links
    later_found = Signal(list, list, str, bool)  # new items, all problems, links to leave in the field, finished
    progress = Signal(int, float)  # place in the batch, 0 to 1
    item_done = Signal(int, str)  # place in the batch, error message or ""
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


class SettingsForm(QWidget):
    """Format, quality and folder. Both tabs have one, and they always show the same choices."""

    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.formats, format_row = self.choices(
            "format", [("mp3", "MP3 (small files)"), ("wav", "WAV (very large files)")])
        self.qualities, self.quality_row = self.choices(
            "quality", [(name, f"{name} ({kbps} kbps)") for name, kbps in downloader.QUALITIES.items()])
        # Not a label: long paths would be cut off or stretch the window
        self.folder_label = QLineEdit(readOnly=True, frame=False)
        self.folder_label.setStyleSheet("background: transparent")
        self.folder_label.setAccessibleName("Save folder")
        change = QPushButton("Choose…")
        change.setAccessibleName("Choose the save folder")
        change.clicked.connect(owner.choose_folder)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder_label, 1)
        folder_row.addWidget(change)
        form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignLeft)  # in line with the field above and the table below
        form.addRow("Format:", format_row)
        form.addRow("Audio quality:", self.quality_row)
        form.addRow("Save in:", folder_row)

    def choices(self, setting, options):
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
        layout.addStretch()
        group.buttonClicked.connect(lambda button: self.owner.choose(setting, button.objectName()))
        return group, row

    def show_choices(self):
        for button in self.formats.buttons() + self.qualities.buttons():
            if button.objectName() in (self.owner.format, self.owner.quality):
                button.setChecked(True)
        self.quality_row.setEnabled(self.owner.format == "mp3")
        self.folder_label.setText(self.owner.folder or "You'll choose a folder when you download")
        self.folder_label.setToolTip(self.owner.folder)


class TrackList(QWidget):
    """A tab: a way to add links, the settings, the tracks, and their total size with a download button."""

    def __init__(self, owner, name, button_text, empty_text, clear, actions):
        """empty_text is a function. Each action is (icon, label, keys, function of a row number)."""
        super().__init__()
        self.owner = owner
        self.button_text = button_text
        self.empty_text = empty_text
        self.items = []
        self.problems = []  # links that didn't work
        self.checking = ""  # shown instead of the size while there are links to check
        self.saved = set()  # (item, folder, format, quality), so nothing is saved twice

        self.size = QLabel()
        big = QFont(self.size.font())
        big.setPointSize(22)
        self.size.setFont(big)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setAlignment(Qt.AlignTop)
        self.button = QPushButton(button_text)
        self.button.setMinimumWidth(120)
        self.button.clicked.connect(lambda: owner.download_or_cancel(self))
        self.show_files = QPushButton("Show in Finder")
        self.show_files.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(owner.folder)))
        self.show_files.hide()  # until something is saved
        self.clear_button = QPushButton("Clear list")
        self.clear_button.clicked.connect(clear)
        self.summary = QHBoxLayout()
        self.summary.addWidget(self.size, 1)
        self.summary.addWidget(self.clear_button)
        self.summary.addWidget(self.show_files)
        self.summary.addWidget(self.button)

        self.progress = QWidget()  # only there during a download
        self.bar = QProgressBar(maximum=1000, textVisible=False)
        self.bar.setAccessibleName("Download progress")
        self.count = QLabel()
        row = QHBoxLayout(self.progress)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(12)
        row.addWidget(self.bar, 1)
        row.addWidget(self.count)
        self.progress.hide()
        self.table = QTreeWidget(rootIsDecorated=False, columnCount=5)
        self.table.setHeaderLabels(["Title", "Length", "Size", "Status", ""])
        self.table.setAccessibleName(name)
        self.table.header().setStretchLastSection(False)
        self.table.header().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.header().setSectionResizeMode(0, QHeaderView.Stretch)
        # Measure only the rows in view: every change measures again, which froze long playlists
        self.table.header().setResizeContentsPrecision(0)
        self.build_track_buttons(actions)

        self.current = None  # the row that is downloading, which the table keeps in view
        self.following = False
        # Someone who scrolls away gets a moment to look around
        self.look_around = QTimer(self, singleShot=True, interval=LOOK_AROUND)
        self.look_around.timeout.connect(self.show_current)
        self.table.verticalScrollBar().valueChanged.connect(self.scrolled)

    def lay_out(self, links, settings):
        bottom = QVBoxLayout()
        bottom.setSpacing(4)
        bottom.addLayout(self.summary)
        bottom.addWidget(self.detail)
        bottom.addWidget(self.progress)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addWidget(links)
        layout.addWidget(settings)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)

    def build_track_buttons(self, actions):
        """One set of buttons, moved to whichever track the mouse is over."""
        self.track_buttons = QWidget(self.table.viewport())
        self.track_buttons.setStyleSheet("QToolButton { border: none }")
        row = QHBoxLayout(self.track_buttons)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        # The icon names are those of Apple's own symbols, which Qt gets from macOS
        for icon, label, keys, action in actions:
            button = QToolButton(autoRaise=True, icon=QIcon.fromTheme(icon), toolTip=label)
            button.setAccessibleName(label)
            button.clicked.connect(lambda _=False, action=action: self.act(
                action, self.table.itemAt(self.track_buttons.geometry().center())))
            row.addWidget(button)
            for key in keys:
                QShortcut(key, self.table, lambda action=action: self.act(action, self.table.currentItem()),
                          context=Qt.WidgetShortcut)
        self.track_buttons.hide()
        self.table.header().setSectionResizeMode(4, QHeaderView.Fixed)
        self.table.header().resizeSection(4, self.track_buttons.sizeHint().width() + 8)
        self.table.setMouseTracking(True)
        self.table.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.MouseMove:
            self.show_track_buttons(self.table.itemAt(event.position().toPoint()))
        elif event.type() in (QEvent.Leave, QEvent.Resize):
            self.track_buttons.hide()
        return super().eventFilter(watched, event)

    def usable(self, line):
        """Rows must keep their numbers during a download. A saved track is finished,
        and a line with a parent is an error message."""
        return bool(line) and not (self.owner.worker or line.parent() or line.isDisabled())

    def show_track_buttons(self, line):
        if not self.usable(line):
            self.track_buttons.hide()
            return
        area = self.table.visualItemRect(line)
        header = self.table.header()
        self.track_buttons.setGeometry(
            header.sectionViewportPosition(4), area.y(), header.sectionSize(4), area.height())
        self.track_buttons.show()

    def act(self, action, line):
        if self.usable(line):
            action(self.table.indexOfTopLevelItem(line))

    # Following the download

    def follow(self, row):
        self.current = row
        if row is None:
            self.look_around.stop()
        elif not self.look_around.isActive():
            self.show_current()

    def show_current(self):
        if self.current is not None:
            self.following = True
            self.table.scrollToItem(self.table.topLevelItem(self.current), QTreeWidget.PositionAtCenter)
            self.following = False

    def scrolled(self):
        self.track_buttons.hide()
        if self.current is not None and not self.following:
            self.look_around.start()

    # Rows

    def add(self, item, status="", error=""):
        self.items.append(item)
        line = QTreeWidgetItem([item.title, format_length(item.duration), "", ""])
        line.setToolTip(0, item.title)
        line.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        line.setTextAlignment(2, Qt.AlignRight | Qt.AlignVCenter)
        self.table.addTopLevelItem(line)
        self.set_status(len(self.items) - 1, status, error)

    def take(self, row):
        self.track_buttons.hide()
        self.table.takeTopLevelItem(row)
        return self.items.pop(row)

    def clear(self):
        self.track_buttons.hide()
        self.items = []
        self.problems = []
        self.table.clear()
        self.show_files.hide()
        self.clear_button.setEnabled(False)

    def rename(self, row, item):
        self.items[row] = item
        line = self.table.topLevelItem(row)
        line.setText(0, item.title)
        line.setToolTip(0, item.title)

    def set_status(self, row, status, error=""):
        """Show a status, and below the track the reason if it failed."""
        line = self.table.topLevelItem(row)
        line.takeChildren()  # the reason from an earlier attempt
        line.setText(3, status)
        line.setToolTip(3, error)
        if error:
            reason = QTreeWidgetItem(line, [error])
            reason.setFirstColumnSpanned(True)
            line.setExpanded(True)

    def status(self, row):
        """What set_status was given."""
        line = self.table.topLevelItem(row)
        return line.text(3), line.toolTip(3)

    def unsaved(self):
        output = self.owner.output
        return [row for row, item in enumerate(self.items) if (item, *output) not in self.saved]

    # Sizes

    def show_summary(self):
        self.show_files.hide()  # it belongs to the last download's result, which this replaces
        folder, fmt, quality = self.owner.output
        rows = set(self.unsaved())
        for row, item in enumerate(self.items):
            line = self.table.topLevelItem(row)
            size = downloader.estimate_bytes([item], fmt, quality)
            line.setText(2, format_size(size) if size else "–")
            if row not in rows:
                self.set_status(row, "Saved")
            elif line.isDisabled():  # saved, but not with the settings chosen now
                self.set_status(row, "")
            line.setDisabled(row not in rows)
        if not self.owner.worker:
            self.button.setEnabled(bool(rows) and not self.checking)
            self.clear_button.setEnabled(bool(self.items))

        items = [self.items[row] for row in rows]
        saved = len(self.items) - len(items)
        lines = []
        if items:
            total = downloader.estimate_bytes(items, fmt, quality)
            unknown = sum(not i.duration for i in items)
            self.size.setText(f"About {format_size(total)}" if total else "Size unknown")
            lines.append(f"{format_count(len(items))}, {format_length(sum(i.duration or 0 for i in items))} in total")
            if unknown and total:
                lines.append(f"Not counting {unknown} with an unknown length")
        else:
            self.size.setText("Everything is saved" if saved else self.empty_text())
        if self.checking:
            self.size.setText(self.checking)
        if saved:
            lines.append(f"{format_count(saved)} already saved")
        lines += self.problems[:3]
        if len(self.problems) > 3:
            lines.append(f"and {len(self.problems) - 3} more links with problems")
        self.detail.setText("\n".join(lines))


class Window(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = QSettings("yt-mp3", "yt-mp3")
        self.found = {}  # url -> items, so links are looked up once
        # Kept apart from the items, which are looked up again whenever the links change
        self.removed = set()  # (url, video id) of unwanted playlist tracks
        self.edits = {}  # (video id, playlist folder) -> edited item
        self.request = 0
        self.one_request = threading.Lock()  # link checks and downloads run in threads, but YouTube gets one at a time
        self.folder = self.settings.value("folder", "")
        self.format = self.settings.value("format", "mp3")
        self.quality = self.settings.value("quality", "Medium")
        self.cancel = threading.Event()
        self.worker = None
        self.active = None  # the list that is downloading
        self.batch = []  # its rows that are downloading
        self.done = self.failed = 0  # how many of those

        self.signals = Signals()
        self.signals.looked_up.connect(self.show_items)
        self.signals.later_found.connect(self.add_later)
        self.signals.progress.connect(self.show_progress)
        self.signals.item_done.connect(self.show_item_done)
        self.signals.finished.connect(self.show_finished)
        self.signals.update_found.connect(self.offer_update)
        self.signals.updated.connect(self.show_update)

        self.build()
        self.typing = QTimer(self, singleShot=True, interval=600)
        self.typing.timeout.connect(self.look_up)
        self.links.textChanged.connect(self.links_changed)
        saved = self.settings.value("later", "[]")
        try:
            items = [Item(**item) for item in json.loads(saved)]
        except (TypeError, ValueError):  # damaged, or from a newer version of the app
            self.settings.setValue("later_unreadable", saved)
            items = []
        for item in items:
            self.later.add(item)
        self.settings_changed()
        self.later_changed()

    # Layout

    def build(self):
        self.setWindowTitle("yt-mp3")
        self.resize(640, 720)

        remove_keys = Qt.Key_Backspace, Qt.Key_Delete
        self.main = TrackList(
            self, "Items to download", "Download",
            lambda: "Nothing to download" if self.links.toPlainText().strip() else "Add a link to see the size",
            self.clear_main,
            [("clock", "Save for later (⌘L)", ["Ctrl+L"], lambda row: self.save_for_later([row])),
             ("pencil", "Edit song and artist", [Qt.Key_Return], lambda row: self.edit_track(self.main, row)),
             ("trash", "Remove from the list", remove_keys, self.remove_track)])
        self.later = TrackList(
            self, "Saved for later", "Download all", lambda: "Nothing saved for later", self.clear_later,
            [("arrow.down.circle", "Download this song (⌘D)", ["Ctrl+D"], lambda row: self.download(self.later, [row])),
             ("pencil", "Edit song and artist", [Qt.Key_Return], lambda row: self.edit_track(self.later, row)),
             ("trash", "Remove from the list", remove_keys, self.remove_later)])

        # Not a QTabWidget, which draws a frame around its pages
        self.tabs = QTabBar(drawBase=False)
        self.tabs.setAccessibleName("Lists")
        pages = QStackedWidget()
        self.tabs.currentChanged.connect(pages.setCurrentIndex)
        self.build_main()
        self.build_later()
        for tracks in (self.main, self.later):
            pages.addWidget(tracks)
            self.tabs.addTab("Download")  # later_changed names the second one
        self.update_label = QLabel()
        self.update_label.hide()
        self.build_menu()
        self.darken_hints()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 12, 20, 20)
        layout.setSpacing(16)
        layout.addWidget(self.tabs, 0, Qt.AlignHCenter)
        layout.addWidget(pages, 1)
        layout.addWidget(self.update_label)

    def build_menu(self):
        self.menu_bar = QMenuBar()  # without a parent, so macOS shows it for every window
        self.update_action = QAction("Check for Updates…", self)
        self.update_action.setMenuRole(QAction.ApplicationSpecificRole)  # moves it to the yt-mp3 menu
        self.update_action.triggered.connect(lambda: self.check_updates(True))
        self.menu_bar.addMenu("yt-mp3").addAction(self.update_action)

    def build_main(self):
        self.links = QPlainTextEdit(tabChangesFocus=True)
        self.links.setPlaceholderText(
            "Paste a video or playlist link here, for example\n"
            "https://www.youtube.com/watch?v=…\n\n"
            "For several links, put each one on its own line")
        self.links.setAccessibleName("YouTube links")
        self.links.setFixedHeight(88)
        self.link_box = QWidget()
        box = QVBoxLayout(self.link_box)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(8)
        box.addWidget(QLabel("YouTube links"))
        box.addWidget(self.links)

        self.main_settings = SettingsForm(self)
        self.main.lay_out(self.link_box, self.main_settings)

    def build_later(self):
        self.later_links = QLineEdit(placeholderText="Paste video or playlist links here")
        self.later_links.setAccessibleName("YouTube links to save for later")
        self.later_links.returnPressed.connect(self.look_up_later)
        self.add_button = QPushButton("Add")
        self.add_button.clicked.connect(self.look_up_later)
        self.add_box = QWidget()
        row = QHBoxLayout(self.add_box)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.later_links, 1)
        row.addWidget(self.add_button)

        self.later_settings = SettingsForm(self)
        self.later.lay_out(self.add_box, self.later_settings)

    def darken_hints(self):
        hint = QApplication.palette().color(QPalette.Text)
        hint.setAlphaF(0.65)  # the default hint is too faint to read
        for field in (self.links, self.later_links):
            palette = field.palette()
            palette.setColor(QPalette.PlaceholderText, hint)
            field.setPalette(palette)

    def changeEvent(self, event):
        if event.type() == QEvent.PaletteChange:  # macOS switched to dark or light
            self.darken_hints()
        super().changeEvent(event)

    def start(self):
        """Things that happen once the window is visible."""
        if not self.settings.value("notice_seen", False, type=bool):
            QMessageBox.information(self, "Before you start", NOTICE)
            self.settings.setValue("notice_seen", True)
        self.check_updates(False)

    # Settings

    @property
    def output(self):
        """Folder, format and quality. WAV has no quality, so changing it makes no new file."""
        return self.folder, self.format, self.quality if self.format == "mp3" else ""

    def choose(self, setting, value):
        """Change the format, quality or folder."""
        setattr(self, setting, value)
        self.settings.setValue(setting, value)
        self.settings_changed()

    def settings_changed(self):
        self.main_settings.show_choices()
        self.later_settings.show_choices()
        self.main.show_summary()
        self.later.show_summary()

    def choose_folder(self):
        start = self.folder or str(Path.home() / "Music")
        folder = QFileDialog.getExistingDirectory(self, "Choose where to save your audio", start)
        if folder:
            self.choose("folder", folder)
        return bool(folder)

    # Editing the lists

    def edit_track(self, tracks, row):
        item = tracks.items[row]
        editor = TrackEditor(self, item)
        if not editor.exec():
            return
        song, artist = editor.names()
        item = replace(item, title=downloader.full_name(song, artist), song=song, artist=artist, edited=True)
        tracks.rename(row, item)
        if tracks is self.main:
            self.edits[item.id, item.folder] = item
        else:
            self.keep_later()

    def remove_track(self, row):
        self.take_tracks([row])
        self.main.show_summary()

    def take_tracks(self, rows):
        """Remove tracks from the main list, and make sure their links don't bring them back."""
        items = [self.main.take(row) for row in sorted(rows, reverse=True)]
        gone = {(item.id, item.folder) for item in items}
        for key in gone:
            self.edits.pop(key, None)
        text = self.links.toPlainText()
        videos = []  # links to only one of these tracks, not to a playlist
        for url in downloader.parse_links(text)[0]:
            for item in self.found.get(url, []):
                if (item.id, item.folder) in gone:
                    if item.folder:
                        self.removed.add((url, item.id))
                    else:
                        videos.append(url)
        if videos:
            with QSignalBlocker(self.links):  # the other tracks don't need another lookup
                self.links.setPlainText(downloader.without_links(text, videos))

    # Saved for later

    def save_for_later(self, rows):
        """Move tracks from the main list, with what is known about why they aren't saved."""
        self.put_later([(self.main.items[row], *self.main.status(row)) for row in rows])
        self.take_tracks(rows)
        self.main.show_summary()
        self.later_changed()

    def put_later(self, tracks):
        """Each track is (item, status, error)."""
        rows = {(item.id, item.folder): row for row, item in enumerate(self.later.items)}
        for item, status, error in tracks:
            row = rows.setdefault((item.id, item.folder), len(self.later.items))
            if row == len(self.later.items):
                self.later.add(item, status, error)
            elif item.edited:  # keep the names the user typed last
                self.later.rename(row, item)

    def keep_later(self):
        """Remember the list for the next launch, without what is already saved."""
        items = [asdict(self.later.items[row]) for row in self.later.unsaved()]
        self.settings.setValue("later", json.dumps(items))

    def later_changed(self):
        self.keep_later()
        count = len(self.later.items)
        self.tabs.setTabText(1, f"Saved for later ({count})" if count else "Saved for later")
        self.later.show_summary()

    def remove_later(self, row):
        self.later.take(row)
        self.later_changed()

    def clear_later(self):
        count = format_count(len(self.later.items))
        answer = QMessageBox.question(self, "Clear list", f"Remove {count} from Saved for later? You can't undo this.")
        if answer == QMessageBox.Yes:
            self.later.clear()
            self.later_changed()

    def look_up_later(self):
        text = self.later_links.text()
        links, bad = downloader.parse_links(text)
        if not links and not bad:
            return
        self.later_links.setEnabled(False)
        self.add_button.setEnabled(False)
        self.add_button.setText("Checking…")

        def work():
            problems, done = [NOT_A_LINK + word for word in bad], []

            def send(items, finished):
                # Links that didn't work stay in the field, to fix or try again
                rest = downloader.without_links(text, done).replace("\n", " ")
                self.signals.later_found.emit(items, list(problems), rest, finished)

            for url, found, worked, _ in self.check(links, problems):
                if worked:
                    done.append(url)
                send(found, False)
            send([], True)

        threading.Thread(target=work, daemon=True).start()

    def add_later(self, items, problems, rest, finished):
        self.put_later([(item, "", "") for item in items])
        self.later.problems = problems
        self.later_links.setText(rest)
        if finished:
            self.later_links.setEnabled(True)
            self.add_button.setEnabled(True)
            self.add_button.setText("Add")
        self.later_changed()

    # Links

    def clear_main(self):
        self.removed.clear()
        self.edits.clear()
        self.main.saved.clear()
        with QSignalBlocker(self.links):  # there may be tracks without links, after a download
            self.links.clear()
        self.links_changed()
        self.links.setFocus()

    def empty_links(self):
        """Make room for new links after a download. Links that a block kept from being checked stay."""
        stopped = any(problem.startswith(STOPPED) for problem in self.main.problems)
        links = downloader.parse_links(self.links.toPlainText())[0] if stopped else []
        with QSignalBlocker(self.links):  # the finished tracks stay in the table
            self.links.setPlainText("\n".join(url for url in links if url not in self.found))
        self.removed.clear()  # pasting a playlist again brings back all its tracks

    def links_changed(self):
        self.request += 1  # results of older lookups are now ignored
        self.main.clear()
        self.main.button.setEnabled(False)
        has_text = bool(self.links.toPlainText().strip())
        self.main.checking = "Checking links…" if has_text else ""
        self.main.size.setText(self.main.checking or self.main.empty_text())
        self.main.detail.clear()
        self.typing.start()

    def find(self, url):
        """The items behind a link, and what went wrong if there are none. Runs in a thread."""
        try:
            if url not in self.found:
                self.found[url] = downloader.lookup(url)
            return self.found[url], ""
        except Exception as error:
            message = downloader.friendly_error(error)
            again = " Then paste it again." if message in downloader.TEMPORARY else ""
            return [], f"{message}{again} ({url})"

    def check(self, links, problems, wanted=lambda: True):
        """Find the links one at a time, and stop when YouTube blocks two in a row. Runs in a thread.

        Also stops when wanted() is no longer true.
        Yields (link, items, whether it worked, whether it was the last), and adds to the problems."""
        blocked = 0
        for n, url in enumerate(links, 1):
            with self.one_request:
                if not wanted():
                    return
                found, problem = self.find(url)
            if problem:
                problems.append(problem)
            blocked = blocked + 1 if problem.startswith(downloader.BLOCKED_MESSAGE) else 0
            left = len(links) - n
            if blocked == 2 and left:
                problems.insert(0, f"{STOPPED}{left} of {len(links)} links not checked. Paste them again later")
            yield url, found, not problem, blocked == 2 or not left
            if blocked == 2:
                return

    def look_up(self):
        links, bad = downloader.parse_links(self.links.toPlainText())
        request = self.request
        # Pasting a playlist again later brings back all its tracks
        self.removed = {track for track in self.removed if track[0] in links}
        removed = set(self.removed)
        problems = [NOT_A_LINK + word for word in bad]

        self.show_items(request, [], problems, 0, len(links))

        def work():
            seen = set()  # a track can be behind several links
            checks = self.check(links, problems, lambda: request == self.request)
            for n, (url, found, _, last) in enumerate(checks, 1):
                items = [i for i in dict.fromkeys(found) if i not in seen and (url, i.id) not in removed]
                seen.update(items)
                self.signals.looked_up.emit(request, items, list(problems), len(links) if last else n, len(links))

        threading.Thread(target=work, daemon=True).start()

    def show_items(self, request, items, problems, checked, total):
        if request != self.request:
            return
        self.main.checking = f"Checking link {checked + 1} of {total}…" if checked < total else ""
        for item in items:
            self.main.add(self.edits.get((item.id, item.folder), item))
        self.main.problems = problems
        self.main.show_summary()

    # Downloading

    def download_or_cancel(self, tracks):
        if self.worker:
            self.cancel.set()
            tracks.button.setEnabled(False)
            tracks.button.setText("Cancelling…")
        else:
            self.download(tracks)

    def download(self, tracks, rows=None):
        """Download these rows, or everything in the list that isn't saved yet."""
        if not Path(self.folder or "/missing").is_dir() and not self.choose_folder():
            return
        self.batch = rows or tracks.unsaved()
        if not self.batch:  # it is all saved in the folder that was just chosen
            return
        self.active = tracks
        self.done = self.failed = 0
        self.cancel.clear()
        tracks.show_summary()  # instead of the last download's result
        self.show_count()
        tracks.bar.setValue(0)
        tracks.progress.show()
        for row in self.batch:
            tracks.set_status(row, "Waiting")
        # Plain values, so the thread never reads from the window
        self.worker = threading.Thread(
            target=self.download_all, daemon=True,
            args=([tracks.items[row] for row in self.batch], self.output))
        self.set_busy(True)
        tracks.look_around.stop()
        tracks.follow(self.batch[0])
        self.worker.start()

    def download_all(self, items, output):
        blocked = 0  # songs in a row
        for n, item in enumerate(items):
            if n and self.cancel.wait(random.uniform(*PAUSE)):
                break
            error = ""
            try:
                with self.one_request:
                    downloader.download(
                        item, *output,
                        lambda part, n=n: self.signals.progress.emit(n, part),
                        self.cancel.is_set)
            except DownloadCancelled:
                break
            except Exception as problem:
                error = downloader.friendly_error(problem)
            self.signals.item_done.emit(n, error)
            # One can be a video that only fails during a block because it can't be embedded
            blocked = blocked + 1 if error == downloader.BLOCKED_MESSAGE else 0
            if blocked == 2:
                break
        self.signals.finished.emit()

    def set_busy(self, busy):
        for box in (self.link_box, self.main_settings, self.later_settings, self.add_box,
                    self.main.clear_button, self.later.clear_button):
            box.setEnabled(not busy)
        for tracks in (self.main, self.later):
            tracks.track_buttons.hide()
            tracks.button.setEnabled(tracks is self.active)
            tracks.button.setText("Cancel" if busy and tracks is self.active else tracks.button_text)

    def show_count(self):
        """The text next to the progress bar."""
        failed = f", {self.failed} failed" if self.failed else ""
        self.active.count.setText(f"{self.done} of {len(self.batch)} downloaded{failed}")

    def show_progress(self, n, part):
        self.active.set_status(self.batch[n], "Converting…" if part == 1 else f"{part:.0%}")
        self.active.bar.setValue(round(1000 * (n + part * 0.9) / len(self.batch)))

    def show_item_done(self, n, error):
        tracks, row = self.active, self.batch[n]
        line = tracks.table.topLevelItem(row)
        tracks.set_status(row, "Failed" if error else "Saved", error)
        if error:
            self.failed += 1
        else:
            self.done += 1
            tracks.saved.add((tracks.items[row], *self.output))
            line.setDisabled(True)
            if tracks is self.later:
                self.keep_later()
        self.show_count()
        if n + 1 < len(self.batch):
            tracks.follow(self.batch[n + 1])
        tracks.bar.setValue(round(1000 * (n + 1) / len(self.batch)))

    def show_finished(self):
        tracks, cancelled = self.active, self.cancel.is_set()
        self.worker = None
        self.set_busy(False)
        tracks.follow(None)
        tracks.progress.hide()
        unsaved = set(tracks.unsaved())
        failed = [row for row in self.batch if row in unsaved]
        not_tried = [row for row in failed if tracks.status(row)[0] != "Failed"]
        for row in not_tried:
            tracks.set_status(row, "Cancelled" if cancelled else "Not tried")
        saved = len(self.batch) - len(failed)
        text = f"Saved {saved} of {len(self.batch)} in {self.folder}"
        if not_tried and not cancelled:
            text = f"Stopped early. {downloader.BLOCKED_MESSAGE}\n{text}"

        if tracks is self.main:
            # The others fail for a reason that trying again later won't change
            again = [row for row in failed if row in not_tried or tracks.status(row)[1] in downloader.TEMPORARY]
            if again:
                self.save_for_later(again)
                text += f"\nMoved {format_count(len(again))} to Saved for later"
            self.empty_links()
        else:
            for row in reversed(self.batch):
                if row not in unsaved:
                    tracks.take(row)
            tracks.saved.clear()
        self.main.show_summary()
        self.later_changed()
        tracks.show_files.setVisible(saved > 0)
        tracks.size.setText("Cancelled" if cancelled else "Finished with problems" if failed else "Done")
        tracks.detail.setText(text)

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
                QApplication.processEvents()  # its last results, so the rest is saved for later
            if self.worker:
                self.show_finished()
        self.settings.sync()
        event.accept()

    # Updates

    def check_updates(self, asked):
        self.show_update("Checking for updates…", asked)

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
            "<p>If you skip it, you can still get it with “Check for Updates…” in the yt-mp3 menu.</p>")
        update = box.addButton("Update", QMessageBox.AcceptRole)
        # The default, so pressing Return while pasting a link can't install anything
        box.setDefaultButton(box.addButton("Skip for now", QMessageBox.RejectRole))
        box.exec()
        return box.clickedButton() is update

    def run_update(self, work, asked):
        self.update_action.setEnabled(False)

        def safely():
            try:
                work()
            except updater.UpdateError as error:
                self.signals.updated.emit(str(error), asked)
            except Exception:
                self.signals.updated.emit("Couldn't update. Is the internet working?", asked)

        threading.Thread(target=safely, daemon=True).start()

    def show_update(self, message, show):
        self.update_action.setEnabled(True)
        if show:
            self.update_label.setText(message)
            self.update_label.show()

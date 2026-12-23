import os
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QToolButton

from app import downloader, updater, window
from app.downloader import AppError, Item


@pytest.fixture
def win(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(window, "QSettings", lambda *a: QSettings(ini, QSettings.IniFormat))
    monkeypatch.setattr(downloader, "lookup", lambda url, whole: [Item("a", "A", 60), Item("b", "B", 60)])
    win = window.Window()
    win.folder = str(tmp_path)
    win.wait = lambda done: wait(app, done)
    return win


def wait(app, done):
    end = time.time() + 5
    while not done():
        assert time.time() < end, "timed out"
        app.processEvents()


def test_size_follows_settings_and_a_failed_item_can_be_retried(win, monkeypatch):
    assert not win.main_button.isEnabled()
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.items)
    assert win.size.text() == "About 1.9 MB"
    win.formats.buttons()[1].click()
    assert win.size.text() == "About 21 MB"
    assert not win.quality_row.isEnabled()

    def fail_on_b(item, *args):
        if item.id == "b":
            raise AppError("No luck")

    monkeypatch.setattr(downloader, "download", fail_on_b)
    for _ in range(2):  # the second try must not repeat the old reason
        win.main_button.click()
        win.wait(lambda: not win.worker)
        first, second = win.table.topLevelItem(0), win.table.topLevelItem(1)
        assert (first.text(3), second.text(3)) == ("Saved", "Failed")
        assert second.childCount() == 1 and second.child(0).text(0) == "No luck"
    assert win.detail.text().startswith("Saved 1 of 2")


def test_cancel_stops_the_rest(win, monkeypatch):
    def until_cancelled(item, folder, fmt, quality, on_progress, cancelled):
        while not cancelled():
            time.sleep(0.01)
        raise downloader.DownloadCancelled()

    monkeypatch.setattr(downloader, "download", until_cancelled)
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.items)
    win.main_button.click()
    assert win.main_button.text() == "Cancel" and not win.link_box.isEnabled()
    win.main_button.click()
    win.wait(lambda: not win.worker)
    assert win.table.topLevelItem(1).text(3) == "Cancelled"
    assert win.link_box.isEnabled() and win.main_button.text() == "Download"


def test_updates_need_consent_and_a_skipped_one_is_not_offered_again(win, monkeypatch):
    release = {"info": {"version": "9999.1.2"}}
    offers, installed = [], []
    answer = False

    def confirm(release):
        offers.append(release)
        return answer

    monkeypatch.setattr(updater, "latest_release", lambda: release)
    monkeypatch.setattr(updater, "is_downloaded", lambda release: False)
    monkeypatch.setattr(updater, "install", installed.append)
    monkeypatch.setattr(win, "confirm_update", confirm)

    def check(asked):
        win.check_updates(asked)
        win.wait(win.update_button.isEnabled)

    check(False)
    check(False)  # the next launch
    assert len(offers) == 1 and not installed
    assert win.update_label.text() == "Update available"

    answer = True
    check(True)
    assert len(offers) == 2 and installed == [release]
    assert win.update_label.text() == window.UPDATE_READY

    release = {"info": {"version": "9999.1.3"}}
    check(False)  # a newer version is offered again
    assert len(offers) == 3


def test_long_folder_does_not_stretch_the_window(win):
    win.folder = "/Users/someone/" + "x" * 200
    win.show_folder()
    assert win.minimumSizeHint().width() <= 640
    assert win.folder_label.toolTip() == win.folder


def titles(win):
    shown = [win.table.topLevelItem(n).text(0) for n in range(win.table.topLevelItemCount())]
    assert shown == [i.title for i in win.items]
    return shown


def rename(monkeypatch, song, artist):
    monkeypatch.setattr(window.TrackEditor, "exec", lambda editor: True)
    monkeypatch.setattr(window.TrackEditor, "names", lambda editor: (song, artist))


VIDEO, PLAYLIST = "https://youtu.be/a", "https://www.youtube.com/playlist?list=P"


@pytest.fixture
def mixed(win, monkeypatch):
    """A video that is also in a playlist, the playlist, and later perhaps another video."""
    found = {
        VIDEO: [Item("a", "A", 60)],
        PLAYLIST: [Item("a", "A", 60, "P"), Item("b", "B", 60, "P"), Item("c", "C", 60, "P")],
        "https://youtu.be/d": [Item("d", "D", 60)],
    }
    monkeypatch.setattr(downloader, "lookup", lambda url, whole: found[url])
    win.links.setPlainText(f"{VIDEO}\n{PLAYLIST}")
    win.wait(lambda: win.items)
    assert titles(win) == ["A", "A", "B", "C"]
    return win


def test_removing_a_video_removes_its_link_only(mixed):
    request = mixed.request
    mixed.remove_track(mixed.table.topLevelItem(0))
    assert titles(mixed) == ["A", "B", "C"] and mixed.items[0].folder == "P"
    assert mixed.links.toPlainText() == PLAYLIST
    assert mixed.request == request and not mixed.typing.isActive()  # no new lookup
    assert mixed.detail.text().startswith("3 files")


def test_removed_and_edited_tracks_stay_that_way_when_links_change(mixed, monkeypatch):
    mixed.remove_track(mixed.table.topLevelItem(2))
    assert mixed.links.toPlainText() == f"{VIDEO}\n{PLAYLIST}"
    rename(monkeypatch, "Song", "Me")
    mixed.edit_track(mixed.table.topLevelItem(2))
    mixed.links.appendPlainText("https://youtu.be/d")
    mixed.wait(lambda: mixed.items)
    assert titles(mixed) == ["A", "A", "Song - Me", "D"]

    downloads = []
    monkeypatch.setattr(downloader, "download", lambda item, *args: downloads.append(item))
    mixed.main_button.click()
    mixed.remove_track(mixed.table.topLevelItem(0))  # not during a download
    mixed.wait(lambda: not mixed.worker)
    assert [i.id for i in downloads] == ["a", "a", "c", "d"]
    assert (downloads[2].song, downloads[2].artist, downloads[2].edited) == ("Song", "Me", True)

    mixed.clear_links()
    assert not mixed.links.toPlainText() and not titles(mixed)
    mixed.links.setPlainText(PLAYLIST)
    mixed.wait(lambda: mixed.items)
    assert titles(mixed) == ["A", "B", "C"]


def test_removing_everything_leaves_nothing_to_download(win, monkeypatch):
    monkeypatch.setattr(downloader, "lookup", lambda url, whole: [Item("a", "A", 60)])
    win.links.setPlainText("youtu.be/a, https://www.youtube.com/watch?v=a")  # the same video twice
    win.wait(lambda: win.items)
    win.remove_track(win.table.topLevelItem(0))
    assert not win.links.toPlainText() and not win.main_button.isEnabled()
    assert win.size.text() == "Add a link to see the size"


def test_mouse_and_keyboard_reach_the_right_track(mixed, monkeypatch):
    mixed.show()
    view = mixed.table.viewport()
    pencil, trash = mixed.track_buttons.findChildren(QToolButton)

    def hover(row, x=50):
        area = mixed.table.visualItemRect(mixed.table.topLevelItem(row))
        QTest.mouseMove(view, QPoint(x, area.center().y()))
        mixed.wait(mixed.track_buttons.isVisible)

    assert not mixed.track_buttons.isVisible()
    rename(monkeypatch, "Song", "")
    hover(3)
    QTest.mouseClick(pencil, Qt.LeftButton)
    assert titles(mixed) == ["A", "A", "B", "Song"]
    hover(2)
    QTest.mouseClick(trash, Qt.LeftButton)
    assert titles(mixed) == ["A", "A", "Song"] and not mixed.track_buttons.isVisible()
    hover(2, 51)  # the next track moved under the mouse, which then moves a little
    mixed.table.setCurrentItem(mixed.table.topLevelItem(1))
    QTest.keyClick(mixed.table, Qt.Key_Backspace)
    assert titles(mixed) == ["A", "Song"]


def test_editor_starts_with_the_names_and_needs_a_song(win):
    editor = window.TrackEditor(win, Item("a", "Video title", 60, "", " Song ", "Artist"))
    assert editor.names() == ("Song", "Artist")
    save = editor.findChild(QDialogButtonBox).button(QDialogButtonBox.Save)
    editor.song.setText("  ")
    assert not save.isEnabled()
    assert window.TrackEditor(win, Item("a", "Video title", 60)).names() == ("Video title", "")

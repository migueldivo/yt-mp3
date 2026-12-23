import os
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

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

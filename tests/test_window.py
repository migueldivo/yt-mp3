import os
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from app import downloader, window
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

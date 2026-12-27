import os
import threading
import time

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QToolButton

from app import downloader, updater, window
from app.downloader import AppError, Item


@pytest.fixture
def win(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    ini = str(tmp_path / "settings.ini")
    monkeypatch.setattr(window, "QSettings", lambda *a: QSettings(ini, QSettings.IniFormat))
    monkeypatch.setattr(downloader, "lookup", lambda url: [Item("a", "A", 60), Item("b", "B", 60)])
    monkeypatch.setattr(window, "PAUSE", (0, 0))
    win = window.Window()
    win.folder = str(tmp_path)
    win.wait = lambda done: wait(app, done)
    return win


def wait(app, done):
    end = time.time() + 5
    while not done():
        assert time.time() < end, "timed out"
        app.processEvents()


def later(win):
    lines = [win.later.table.topLevelItem(n) for n in range(win.later.table.topLevelItemCount())]
    assert [line.text(0) for line in lines] == [i.title for i in win.later.items]
    return [(line.text(0), line.text(3)) for line in lines]


def test_size_follows_settings_and_a_failed_item_can_be_retried(win, monkeypatch):
    assert not win.main.button.isEnabled()
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    assert win.main.size.text() == "About 1.9 MB"
    win.main_settings.formats.buttons()[1].click()
    assert win.main.size.text() == "About 21 MB"
    assert not win.main_settings.quality_row.isEnabled()

    def fail_on_b(item, *args):
        if item.id == "b":
            raise AppError("No luck")

    monkeypatch.setattr(downloader, "download", fail_on_b)
    for saved in ("Saved 1 of 2", "Saved 0 of 1"):  # the second try skips A and doesn't repeat the old reason
        win.main.button.click()
        win.wait(lambda: not win.worker)
        first, second = win.main.table.topLevelItem(0), win.main.table.topLevelItem(1)
        assert (first.text(3), second.text(3)) == ("Saved", "Failed")
        assert second.childCount() == 1 and second.child(0).text(0) == "No luck"
        assert win.main.detail.text().startswith(saved)
        assert first.isDisabled() and not second.isDisabled() and not win.later.items


def test_cancel_stops_the_rest(win, monkeypatch):
    def until_cancelled(item, folder, fmt, quality, on_progress, cancelled):
        while not cancelled():
            time.sleep(0.01)
        raise downloader.DownloadCancelled()

    monkeypatch.setattr(downloader, "download", until_cancelled)
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    assert win.main.progress.isHidden()
    win.main.button.click()
    assert win.main.button.text() == "Cancel" and not win.link_box.isEnabled()
    assert not win.main.progress.isHidden() and win.later.progress.isHidden()
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert later(win) == [("A", "Cancelled"), ("B", "Cancelled")]
    assert win.main.progress.isHidden() and win.main.show_files.isHidden()  # nothing was saved
    assert not win.main.items and not win.links.toPlainText()
    assert win.link_box.isEnabled() and win.main.button.text() == "Download"


def test_cancel_does_not_wait_for_the_pause(win, monkeypatch):
    monkeypatch.setattr(window, "PAUSE", (60, 60))
    monkeypatch.setattr(downloader, "download", lambda *args: None)
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    win.main.button.click()
    win.wait(lambda: win.main.table.topLevelItem(0).text(3) == "Saved")
    assert win.worker and win.main.table.topLevelItem(1).text(3) == "Waiting"
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert later(win) == [("B", "Cancelled")]


def test_two_blocked_songs_in_a_row_stop_the_rest(win, monkeypatch):
    tried = []

    def blocked_on_x(item, *args):
        tried.append(item.id)
        if item.id == "x":
            raise downloader.DownloadError("Sign in to confirm you’re not a bot")

    monkeypatch.setattr(downloader, "download", blocked_on_x)
    # Identical tracks are merged, so give each its own folder
    monkeypatch.setattr(downloader, "lookup", lambda url: [
        Item(i, i, 60, str(n)) for n, i in enumerate("xaxxb")])
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert tried == list("xaxx")
    assert later(win) == [("x", "Failed"), ("x", "Failed"), ("x", "Failed"), ("b", "Not tried")]
    assert win.later.table.topLevelItem(0).child(0).text(0) == downloader.BLOCKED_MESSAGE
    assert titles(win) == ["a"] and win.main.table.topLevelItem(0).isDisabled()
    assert "Moved 4 files" in win.main.detail.text() and win.tabs.tabText(1) == "Saved for later (4)"
    assert win.main.size.text() == "Finished with problems"
    assert win.main.detail.text().startswith("Stopped early.") and "Saved 1 of 5" in win.main.detail.text()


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
        win.wait(win.update_action.isEnabled)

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
    win.settings_changed()
    assert win.minimumSizeHint().width() <= 640
    assert win.main_settings.folder_label.toolTip() == win.folder


def titles(win):
    shown = [win.main.table.topLevelItem(n).text(0) for n in range(win.main.table.topLevelItemCount())]
    assert shown == [i.title for i in win.main.items]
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
    monkeypatch.setattr(downloader, "lookup", lambda url: found[url])
    win.links.setPlainText(f"{VIDEO}\n{PLAYLIST}")
    win.wait(lambda: win.main.items and not win.main.checking)
    assert titles(win) == ["A", "A", "B", "C"]
    return win


def test_removing_a_video_removes_its_link_only(mixed):
    request = mixed.request
    mixed.remove_track(0)
    assert titles(mixed) == ["A", "B", "C"] and mixed.main.items[0].folder == "P"
    assert mixed.links.toPlainText() == PLAYLIST
    assert mixed.request == request and not mixed.typing.isActive()  # no new lookup
    assert mixed.main.detail.text().startswith("3 files")


def test_removed_and_edited_tracks_stay_that_way_when_links_change(mixed, monkeypatch):
    mixed.remove_track(2)
    assert mixed.links.toPlainText() == f"{VIDEO}\n{PLAYLIST}"
    rename(monkeypatch, "Song", "Me")
    mixed.edit_track(mixed.main, 2)
    mixed.links.appendPlainText("https://youtu.be/d")
    mixed.wait(lambda: mixed.main.items and not mixed.main.checking)
    assert titles(mixed) == ["A", "A", "Song - Me", "D"]

    downloads = []
    monkeypatch.setattr(downloader, "download", lambda item, *args: downloads.append(item))
    mixed.main.button.click()
    mixed.remove_track(0)  # not during a download
    mixed.wait(lambda: not mixed.worker)
    assert [i.id for i in downloads] == ["a", "a", "c", "d"]
    assert (downloads[2].song, downloads[2].artist, downloads[2].edited) == ("Song", "Me", True)

    mixed.clear_main()
    assert not mixed.links.toPlainText() and not titles(mixed)
    mixed.links.setPlainText(PLAYLIST)
    mixed.wait(lambda: mixed.main.items and not mixed.main.checking)
    assert titles(mixed) == ["A", "B", "C"]


def test_removing_everything_leaves_nothing_to_download(win, monkeypatch):
    monkeypatch.setattr(downloader, "lookup", lambda url: [Item("a", "A", 60)])
    win.links.setPlainText("youtu.be/a, https://www.youtube.com/watch?v=a")  # the same video twice
    win.wait(lambda: win.main.items and not win.main.checking)
    win.remove_track(0)
    assert not win.links.toPlainText() and not win.main.button.isEnabled()
    assert win.main.size.text() == "Add a link to see the size"


def test_mouse_and_keyboard_reach_the_right_track(mixed, monkeypatch):
    mixed.show()
    view = mixed.main.table.viewport()
    later, pencil, trash = mixed.main.track_buttons.findChildren(QToolButton)

    def hover(row, x=50):
        area = mixed.main.table.visualItemRect(mixed.main.table.topLevelItem(row))
        QTest.mouseMove(view, QPoint(x, area.center().y()))
        mixed.wait(mixed.main.track_buttons.isVisible)

    assert not mixed.main.track_buttons.isVisible()
    rename(monkeypatch, "Song", "")
    hover(3)
    QTest.mouseClick(pencil, Qt.LeftButton)
    assert titles(mixed) == ["A", "A", "B", "Song"]
    hover(2)
    QTest.mouseClick(trash, Qt.LeftButton)
    assert titles(mixed) == ["A", "A", "Song"] and not mixed.main.track_buttons.isVisible()
    hover(2, 51)  # the next track moved under the mouse, which then moves a little
    mixed.main.table.setCurrentItem(mixed.main.table.topLevelItem(1))
    QTest.keyClick(mixed.main.table, Qt.Key_Backspace)
    assert titles(mixed) == ["A", "Song"]


def test_editor_starts_with_the_names_and_needs_a_song(win):
    editor = window.TrackEditor(win, Item("a", "Video title", 60, "", " Song ", "Artist"))
    assert editor.names() == ("Song", "Artist")
    save = editor.findChild(QDialogButtonBox).button(QDialogButtonBox.Save)
    editor.song.setText("  ")
    assert not save.isEnabled()
    assert window.TrackEditor(win, Item("a", "Video title", 60)).names() == ("Video title", "")


def test_a_saved_track_is_finished_until_the_settings_change(win, monkeypatch):
    downloads = []
    monkeypatch.setattr(downloader, "download", lambda item, folder, fmt, *args: downloads.append((item.id, fmt)))
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert not win.main.show_files.isHidden() and win.later.show_files.isHidden()
    first = win.main.table.topLevelItem(0)
    win.main.show_track_buttons(first)
    assert win.main.track_buttons.isHidden()
    win.main.act(win.remove_track, first)
    assert titles(win) == ["A", "B"] and not win.main.button.isEnabled()

    win.links.appendPlainText("https://youtu.be/b")  # the list is looked up again
    assert win.main.show_files.isHidden()
    win.wait(lambda: win.main.items and not win.main.checking)
    assert win.main.table.topLevelItem(0).isDisabled() and not win.main.button.isEnabled()

    win.main_settings.formats.buttons()[1].click()
    first = win.main.table.topLevelItem(0)
    assert not first.isDisabled() and first.text(3) == "" and win.main.button.isEnabled()
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert downloads == [("a", "mp3"), ("b", "mp3"), ("a", "wav"), ("b", "wav")]


def test_saving_for_later_survives_a_restart_and_new_links(mixed, monkeypatch):
    rename(monkeypatch, "Söng", "Me")
    mixed.edit_track(mixed.main, 2)
    mixed.save_for_later([0, 2])  # a video, and a track of the playlist
    assert titles(mixed) == ["A", "C"] and later(mixed) == [("A", ""), ("Söng - Me", "")]
    assert mixed.links.toPlainText() == PLAYLIST
    mixed.links.appendPlainText("https://youtu.be/d")
    mixed.wait(lambda: mixed.main.items and not mixed.main.checking)
    assert titles(mixed) == ["A", "C", "D"]

    again = window.Window()
    assert again.later.items == mixed.later.items and again.later.items[1].edited
    assert again.tabs.tabText(1) == "Saved for later (2)"


def test_saving_a_song_again_keeps_the_edited_names(mixed, monkeypatch):
    mixed.put_later([(Item("a", "A", 60), "", "")])
    rename(monkeypatch, "Song", "Me")
    mixed.edit_track(mixed.main, 0)
    mixed.save_for_later([0])
    assert later(mixed) == [("Song - Me", "")]
    mixed.put_later([(Item("a", "A", 60), "", "")])  # an unedited copy doesn't undo that
    assert later(mixed) == [("Song - Me", "")]
    assert window.Window().later.items[0].artist == "Me"


def test_a_long_playlist_does_not_measure_every_row(win):
    for tracks in (win.main, win.later):
        assert tracks.table.header().resizeContentsPrecision() == 0


def test_tracks_show_up_while_other_links_are_checked(win, monkeypatch):
    allowed = threading.Semaphore(0)

    def lookup(url):
        assert allowed.acquire(timeout=5)
        return [Item(url[-1], url[-1], 60)]

    monkeypatch.setattr(downloader, "lookup", lookup)
    links = " ".join(f"https://youtu.be/{i}" for i in "abc")
    win.links.setPlainText(links)
    allowed.release()
    win.wait(lambda: win.main.items)
    assert titles(win) == ["a"] and win.main.size.text() == "Checking link 2 of 3…"
    allowed.release()
    win.wait(lambda: len(win.main.items) == 2)
    win.remove_track(0)  # the rest still arrive, and Download waits for them
    assert titles(win) == ["b"] and not win.main.button.isEnabled()
    assert win.main.size.text() == "Checking link 3 of 3…"
    allowed.release()
    win.wait(win.main.button.isEnabled)
    assert titles(win) == ["b", "c"] and win.main.size.text().startswith("About")

    win.found.clear()
    win.later_links.setText(links)
    win.look_up_later()
    allowed.release()
    win.wait(lambda: win.later.items)
    assert [title for title, _ in later(win)] == ["a"] and not win.add_button.isEnabled()
    assert win.later_links.text().split() == links.split()[1:]
    allowed.release(2)
    win.wait(win.add_button.isEnabled)
    assert [title for title, _ in later(win)] == ["a", "b", "c"] and not win.later_links.text()


def test_youtube_gets_one_request_at_a_time(win, monkeypatch):
    calls, busy = [], threading.Lock()

    def request(name):
        assert busy.acquire(blocking=False), "two at once"
        calls.append(name)
        time.sleep(0.2)
        busy.release()

    def lookup(url):
        request(url[-1])
        return [Item(url[-1], url[-1], 60)]

    monkeypatch.setattr(downloader, "lookup", lookup)
    monkeypatch.setattr(downloader, "download", lambda item, *args: request(item.id))
    win.put_later([(Item(i, i, 60), "", "") for i in "xy"])
    win.typing.setInterval(0)
    win.later_links.setText("https://youtu.be/z")
    win.look_up_later()
    for text in ("a", "ab", "abc"):  # links pasted one after another
        win.links.setPlainText("\n".join(f"https://youtu.be/{i}" for i in text))
        win.wait(lambda: win.main.checking.startswith("Checking link "))
    win.download(win.later)
    win.wait(lambda: not (win.main.checking or win.worker) and win.add_button.isEnabled())
    assert [title for title, _ in later(win)] == ["z"]  # x and y are saved
    assert titles(win) == ["a", "b", "c"] and sorted(calls) == list("abcxyz")
    assert not win.main.problems and not win.later.problems


def test_hints_stay_readable_when_the_colors_change(win):
    app, before = QApplication.instance(), QApplication.palette()
    try:
        for color in ("#222222", "#eeeeee"):
            app.setPalette(QPalette(QColor(color)))
            app.processEvents()
            for field in (win.links, win.later_links):
                palette = field.palette()
                hint, background = palette.color(QPalette.PlaceholderText), palette.color(QPalette.Base)
                assert abs(hint.lightness() - background.lightness()) > 200
    finally:
        app.setPalette(before)


def test_checking_stops_after_two_blocked_links_in_a_row(win, monkeypatch):
    tried = []

    def lookup(url):
        tried.append(url[-1])
        if url[-1] in "xyz":
            raise downloader.DownloadError("Sign in to confirm you’re not a bot")
        return [Item(url[-1], url[-1], 60)]

    monkeypatch.setattr(downloader, "lookup", lookup)
    links = [f"https://youtu.be/{i}" for i in "xayzbc"]
    win.links.setPlainText("\n".join(links))
    win.wait(lambda: win.main.items and not win.main.checking)
    assert tried == list("xayz") and titles(win) == ["a"] and win.main.button.isEnabled()
    assert "Stopped early. 2 of 6 links not checked" in win.main.detail.text()
    assert win.links.toPlainText().split() == links
    monkeypatch.setattr(downloader, "download", lambda *args: None)
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert win.links.toPlainText().split() == [url for url in links if url[-1] != "a"]  # still to check

    tried.clear()
    win.later_links.setText(" ".join(links))
    win.look_up_later()
    win.wait(win.add_button.isEnabled)
    assert tried == list("xyz") and [title for title, _ in later(win)] == ["a"]  # a was already known
    assert win.later_links.text().split() == [url for url in links if url[-1] != "a"]


def test_the_links_box_is_emptied_after_a_download(mixed, monkeypatch):
    def fail_on_b(item, *args):
        if item.id == "b":
            raise AppError("No luck")

    monkeypatch.setattr(downloader, "download", fail_on_b)
    mixed.remove_track(3)
    mixed.main.button.click()
    mixed.wait(lambda: not mixed.worker)
    assert not mixed.links.toPlainText() and titles(mixed) == ["A", "A", "B"]
    assert mixed.main.button.isEnabled()  # B can be tried again

    mixed.links.setPlainText(PLAYLIST)
    mixed.wait(lambda: mixed.main.items and not mixed.main.checking)
    assert titles(mixed) == ["A", "B", "C"] and mixed.main.table.topLevelItem(0).isDisabled()
    mixed.main.button.click()
    mixed.wait(lambda: not mixed.worker)
    mixed.main.clear_button.click()  # with the links already gone
    assert not titles(mixed) and mixed.main.size.text() == "Add a link to see the size"


def test_the_main_list_can_be_cleared(mixed):
    mixed.main.clear_button.click()
    assert not titles(mixed) and not mixed.links.toPlainText()
    assert not mixed.main.clear_button.isEnabled() and not mixed.main.button.isEnabled()


@pytest.mark.parametrize("text", ['[{"id": "a"', '[{"id": "a", "title": "A", "duration": 1, "new": 1}]', "5"])
def test_an_unreadable_list_does_not_stop_the_app(win, text):
    win.settings.setValue("later", text)
    again = window.Window()
    assert not again.later.items and again.settings.value("later_unreadable") == text
    again.put_later([(Item("a", "A", 60), "", "")])
    again.later_changed()
    assert [i.id for i in window.Window().later.items] == ["a"]


def test_adding_links_to_download_later(mixed, monkeypatch):
    found = downloader.lookup

    def lookup(url):
        if "broken" in url:
            raise AppError("No luck")
        return found(url)

    monkeypatch.setattr(downloader, "lookup", lookup)
    mixed.later_links.setText(f"{PLAYLIST}\nhttps://youtu.be/d https://youtu.be/broken hello")
    for _ in range(2):  # adding the same songs again changes nothing
        mixed.look_up_later()
        assert not mixed.add_button.isEnabled()
        mixed.wait(mixed.add_button.isEnabled)
        assert [title for title, _ in later(mixed)] == ["A", "B", "C", "D"]
        assert mixed.later_links.text().split() == ["https://youtu.be/broken", "hello"]
        assert "No luck" in mixed.later.detail.text() and "hello" in mixed.later.detail.text()
        mixed.later_links.setText(mixed.later_links.text() + " " + PLAYLIST)
    assert titles(mixed) == ["A", "A", "B", "C"]


def test_downloading_from_saved_for_later(mixed, monkeypatch):
    downloads = []

    def fail_on_b(item, *args):
        downloads.append(item.id)
        if item.id == "b":
            raise AppError("No luck")

    monkeypatch.setattr(downloader, "download", fail_on_b)
    mixed.save_for_later([1, 2, 3])
    mixed.download(mixed.later, [2])
    assert mixed.later.button.text() == "Cancel" and not mixed.main.button.isEnabled()
    assert not mixed.add_box.isEnabled() and not mixed.later.clear_button.isEnabled()
    mixed.wait(lambda: not mixed.worker)
    assert downloads == ["c"] and later(mixed) == [("A", ""), ("B", "")]
    assert mixed.main.button.isEnabled() and mixed.later.detail.text().startswith("Saved 1 of 1")

    mixed.later.button.click()
    mixed.wait(lambda: not mixed.worker)
    assert downloads == ["c", "a", "b"] and later(mixed) == [("B", "Failed")]
    assert mixed.later.table.topLevelItem(0).child(0).text(0) == "No luck"
    assert [i.id for i in window.Window().later.items] == ["b"]


def test_clearing_the_list_asks_first(mixed, monkeypatch):
    mixed.save_for_later([0])
    answers = [window.QMessageBox.No, window.QMessageBox.Yes]
    monkeypatch.setattr(window.QMessageBox, "question", lambda *args: answers.pop(0))
    mixed.later.clear_button.click()
    assert len(later(mixed)) == 1
    mixed.later.clear_button.click()
    assert not later(mixed) and not mixed.later.clear_button.isEnabled() and not mixed.later.button.isEnabled()
    assert not window.Window().later.items


def test_quitting_saves_the_rest_for_later(win, monkeypatch):
    monkeypatch.setattr(window, "PAUSE", (60, 60))
    monkeypatch.setattr(downloader, "download", lambda *args: None)
    monkeypatch.setattr(window.QMessageBox, "question", lambda *args: window.QMessageBox.Yes)
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    win.main.button.click()
    win.close()
    assert [i.id for i in window.Window().later.items] == ["b"]


def test_the_table_follows_the_download_and_counts_songs(win, monkeypatch):
    monkeypatch.setattr(downloader, "lookup", lambda url: [Item(str(n), str(n), 60) for n in range(100)])
    win.main.look_around.setInterval(300)
    reached = 0

    def wait_at_60(item, folder, fmt, quality, on_progress, cancelled):
        nonlocal reached
        reached = int(item.id)
        if reached == 1:
            raise AppError("No luck")
        while reached == 60 and not cancelled():
            time.sleep(0.01)
        if cancelled():
            raise downloader.DownloadCancelled()

    monkeypatch.setattr(downloader, "download", wait_at_60)
    win.show()
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    win.main.button.click()

    def in_view():
        table = win.main.table
        return table.viewport().rect().contains(table.visualItemRect(table.topLevelItem(60)))

    win.wait(lambda: win.main.count.text() == "59 of 100 downloaded, 1 failed")
    assert in_view()
    for place in (0, win.main.table.verticalScrollBar().maximum()):
        win.main.table.verticalScrollBar().setValue(place)
        assert not in_view()
        win.wait(in_view)

    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert win.main.progress.isHidden()
    win.main.table.verticalScrollBar().setValue(0)
    assert not win.main.look_around.isActive()  # free to scroll again


def test_both_tabs_change_the_same_settings(win, monkeypatch):
    outputs = []
    monkeypatch.setattr(downloader, "download", lambda item, folder, fmt, quality, *args: outputs.append((fmt, quality)))
    win.links.setPlainText("https://youtu.be/a")
    win.wait(lambda: win.main.items and not win.main.checking)
    win.save_for_later([0])
    win.later_settings.qualities.buttons()[2].click()
    assert win.main_settings.qualities.checkedButton().objectName() == "High"
    win.later.button.click()
    win.wait(lambda: not win.worker)
    win.main_settings.formats.buttons()[1].click()
    assert win.later_settings.formats.checkedButton().objectName() == "wav"
    assert not win.later_settings.quality_row.isEnabled()
    win.main.button.click()
    win.wait(lambda: not win.worker)
    assert outputs == [("mp3", "High"), ("wav", "")]
    again = window.Window()
    assert (again.format, again.quality) == ("wav", "High")

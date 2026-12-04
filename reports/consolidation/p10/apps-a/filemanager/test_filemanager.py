"""Real-runtime tests for the multi-window file manager.

The app is started on a temp folder created here; every assertion is about files on disk,
real X11 windows (xdotool search) or the app's own log of what each window listed.
"""

from __future__ import annotations

import re
import time
from pathlib import Path

import pytest

from harness import wait_for

APP = Path(__file__).parent / "app.py"
APP_ID = "cleanroom.filemanager"

# main window 760x560
NAME_INPUT = (126, 116)
KIND_SELECT = (288, 116)
KIND_FOLDER = (265, 196)
CREATE = (396, 116)
ROW = lambda i: 233 + 37 * i  # noqa: E731  y of table row i (0-based)
NAME_CELL = lambda i: (60, ROW(i))  # noqa: E731
OPEN_BTN = lambda i: (638, ROW(i))  # noqa: E731
DELETE_BTN = lambda i: (691, ROW(i))  # noqa: E731
CONFIRM = (538, 321)
CANCEL = (433, 321)
# folder windows 640x460
F_NAME_INPUT = (126, 116)
F_OPEN_BTN = lambda i: (518, ROW(i))  # noqa: E731
F_DELETE_BTN = lambda i: (571, ROW(i))  # noqa: E731
F_CONFIRM = (478, 281)  # confirm modal, centred in 640x460


class FM:
    def __init__(self, env, xdo, start_app, tmp_path, seed=True):
        self.xdo, self.env = xdo, env
        self.root = tmp_path / "root"
        self.root.mkdir()
        if seed:
            (self.root / "docs").mkdir()
            (self.root / "docs" / "inner.txt").write_text("inner")
            (self.root / "readme.txt").write_text("hello")
        self.proc = start_app(APP, str(self.root))
        self.main = self.proc.wait_window("File Manager")
        self.log_path = env.root / "state" / APP_ID / "log" / "fm.log"
        wait_for(lambda: self.listed(str(self.root)), 45, "first listing of the root")
        wait_for(lambda: self.ready("main"), 45, "main page loaded in the window")
        self.use(self.main)

    def use(self, wid):
        self.xdo.run("windowraise", wid)
        self.xdo.focus(wid)
        self.wid = wid

    def click(self, xy, **kw):
        self.xdo.click(self.wid, *xy, **kw)

    def listed(self, path):
        if not self.log_path.exists():
            return []
        return [ln for ln in self.log_path.read_text().splitlines() if ln.startswith(f"listed {path} ")]

    def ready(self, window_id):
        return self.log_path.exists() and f"page ready window={window_id}" in self.log_path.read_text()

    def pages_ready(self):
        if not self.log_path.exists():
            return 0
        return len(set(re.findall(r"page ready window=(\S+)", self.log_path.read_text())))

    def folder_windows(self):
        return self.proc.xdo_search("Folder:")

    def create(self, name):
        self.click(NAME_INPUT)
        self.xdo.key("ctrl+a")
        self.xdo.type(name)
        self.xdo.key("Return")


@pytest.fixture
def fm(env, xdo, start_app, tmp_path):
    return FM(env, xdo, start_app, tmp_path)


def test_main_window_lists_the_root_through_native_filesystem(fm):
    line = fm.listed(str(fm.root))[0]
    assert "entries=2" in line  # docs/ and readme.txt


def test_create_file(fm):
    fm.create("notes.txt")
    wait_for(lambda: (fm.root / "notes.txt").is_file(), 15, "file created")
    assert (fm.root / "notes.txt").read_text() == ""
    wait_for(lambda: any("entries=3" in ln for ln in fm.listed(str(fm.root))), 15, "table refreshed")


def test_create_folder_via_kind_select(fm):
    fm.click(KIND_SELECT)
    time.sleep(0.5)
    fm.click(KIND_FOLDER)
    fm.create("newdir")
    wait_for(lambda: (fm.root / "newdir").is_dir(), 15, "folder created")


def test_create_rejects_duplicate_and_path_tricks(fm):
    before = sorted(p.name for p in fm.root.iterdir())
    for bad in ("readme.txt", "../escape.txt", "a/b.txt", ".."):
        fm.create(bad)
        time.sleep(0.6)  # negative check: give a wrong write time to land
    assert sorted(p.name for p in fm.root.iterdir()) == before
    assert not (fm.root.parent / "escape.txt").exists()
    fm.create("ok.txt")  # the form still works after the rejections
    wait_for(lambda: (fm.root / "ok.txt").is_file(), 15, "valid create after rejections")


def test_rename_by_inline_edit(fm):
    # rows are sorted folders first: row 0 = docs, row 1 = readme.txt
    fm.click(NAME_CELL(1), repeat=2)
    time.sleep(0.4)
    fm.xdo.key("ctrl+a")
    fm.xdo.type("renamed.txt")
    fm.xdo.key("Return")
    wait_for(lambda: (fm.root / "renamed.txt").is_file(), 15, "renamed on disk")
    assert not (fm.root / "readme.txt").exists()
    assert (fm.root / "renamed.txt").read_text() == "hello"  # content moved, not recreated


def test_rename_cannot_overwrite_existing(fm):
    fm.create("other.txt")
    wait_for(lambda: (fm.root / "other.txt").exists(), 15, "other.txt")
    time.sleep(0.8)
    # rows now: docs, other.txt, readme.txt -> rename other.txt (row 1) to readme.txt
    fm.click(NAME_CELL(1), repeat=2)
    time.sleep(0.4)
    fm.xdo.key("ctrl+a")
    fm.xdo.type("readme.txt")
    fm.xdo.key("Return")
    time.sleep(1.0)
    assert (fm.root / "other.txt").exists() and (fm.root / "readme.txt").read_text() == "hello"


def test_delete_needs_confirmation(fm):
    fm.click(DELETE_BTN(1))  # readme.txt
    time.sleep(0.8)
    assert (fm.root / "readme.txt").exists()  # modal open, nothing happened yet
    fm.click(CANCEL)
    time.sleep(0.8)
    assert (fm.root / "readme.txt").exists()
    fm.click(DELETE_BTN(1))
    time.sleep(0.8)
    fm.click(CONFIRM)
    wait_for(lambda: not (fm.root / "readme.txt").exists(), 15, "file deleted")
    assert (fm.root / "docs" / "inner.txt").exists()


def test_delete_folder_removes_its_contents(fm):
    fm.click(DELETE_BTN(0))  # docs
    time.sleep(0.8)
    fm.click(CONFIRM)
    wait_for(lambda: not (fm.root / "docs").exists(), 15, "folder deleted")


def test_open_folder_in_new_window(fm):
    assert fm.folder_windows() == []
    fm.click(OPEN_BTN(0))  # docs
    wid = wait_for(lambda: fm.folder_windows(), 45, "second window")[0]
    assert wid != fm.main
    wait_for(lambda: fm.listed(str(fm.root / "docs")), 30, "new window lists docs")
    assert "entries=1" in fm.listed(str(fm.root / "docs"))[0]
    # the main window is still there
    assert fm.proc.xdo_search("File Manager")


def test_new_window_works_independently_and_siblings_refresh(fm):
    fm.click(OPEN_BTN(0))
    w1 = wait_for(lambda: fm.folder_windows(), 45, "window 1")[0]
    wait_for(lambda: fm.pages_ready() == 2, 30, "window 1 page loaded")
    fm.use(fm.main)
    fm.click(OPEN_BTN(0))  # a second window on the same folder
    wait_for(lambda: len(fm.folder_windows()) == 2, 45, "window 2")
    w2 = [w for w in fm.folder_windows() if w != w1][0]
    wait_for(lambda: fm.pages_ready() == 3, 30, "window 2 page loaded")
    wait_for(lambda: len({re.search(r"window=(\S+)", ln).group(1) for ln in fm.listed(str(fm.root / "docs"))}) == 2,
             30, "both windows listed docs")
    # create a file from window 2 -> it must land in docs/, and window 1 must refresh by itself
    fm.use(w2)
    fm.create("from-w2.txt")
    wait_for(lambda: (fm.root / "docs" / "from-w2.txt").is_file(), 15, "file created in the folder window")
    assert not (fm.root / "from-w2.txt").exists()
    ids = {re.search(r"window=(\S+)", ln).group(1) for ln in fm.listed(str(fm.root / "docs")) if "entries=2" in ln}
    wait_for(lambda: len({re.search(r"window=(\S+)", ln).group(1)
                          for ln in fm.listed(str(fm.root / "docs")) if "entries=2" in ln}) == 2,
             15, "both windows re-listed with 2 entries")


def test_delete_in_folder_window(fm):
    fm.click(OPEN_BTN(0))
    w = wait_for(lambda: fm.folder_windows(), 45, "folder window")[0]
    wait_for(lambda: fm.pages_ready() == 2, 30, "folder page loaded")
    fm.use(w)
    fm.click(F_DELETE_BTN(0))
    time.sleep(0.8)
    fm.click(F_CONFIRM)
    wait_for(lambda: not (fm.root / "docs" / "inner.txt").exists(), 15, "file deleted from the folder window")
    assert (fm.root / "docs").is_dir() and (fm.root / "readme.txt").exists()


def test_screenshot_two_windows(fm, shots):
    fm.click(OPEN_BTN(0))
    w = wait_for(lambda: fm.folder_windows(), 45, "folder window")[0]
    wait_for(lambda: fm.pages_ready() == 2, 30, "folder page loaded")
    fm.xdo.run("windowmove", w, "640", "300")  # place the new window below-right so both are visible
    time.sleep(1.0)  # paint wait
    fm.xdo.screenshot(shots / "filemanager.png")

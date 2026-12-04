"""Real-runtime tests for the settings app (real window, xdotool input, settings.json on disk)."""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from harness import wait_for

APP = Path(__file__).parent / "app.py"
APP_ID = "cleanroom.settings"
TITLE = "Settings"

THEME_SWITCH = (55, 92)
NAME = (320, 162)
EMAIL = (320, 234)
PAGE_SIZE = (300, 307)
NOTIF_SWITCH = (55, 347)
SAVE = (71, 387)
RESET = (157, 387)


class Ctx:
    def __init__(self, env, xdo, proc):
        self.env, self.xdo, self.proc = env, xdo, proc
        self.wid = proc.wait_window(TITLE)
        xdo.focus(self.wid)
        self.file = env.config(APP_ID) / "settings.json"
        ready = env.root / "state" / APP_ID / "page-ready"
        wait_for(ready.exists, 45, "page loaded in the window")

    def click(self, xy, **kw):
        self.xdo.click(self.wid, *xy, **kw)

    def fill(self, xy, text):
        self.click(xy)
        self.xdo.key("ctrl+a")
        self.xdo.type(text)

    def stored(self):
        return json.loads(self.file.read_text())

    def pixel(self, x=500, y=500):
        out = subprocess.run(
            ["import", "-display", self.env.display, "-window", "root", "-crop", f"1x1+{x}+{y}", "-depth", "8", "txt:-"],
            capture_output=True, text=True, check=True,
        ).stdout
        return tuple(int(c) for c in out.splitlines()[1].split("(")[1].split(")")[0].split(","))


def start(env, xdo, start_app, **kw):
    return Ctx(env, xdo, start_app(APP, **kw))


def test_nothing_written_until_the_user_acts(env, xdo, start_app):
    c = start(env, xdo, start_app)
    assert not c.file.exists()
    assert sum(c.pixel()) > 600  # light theme: white background


def test_save_valid_values(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.fill(NAME, "Alice Example")
    c.fill(EMAIL, "alice@example.test")
    c.fill(PAGE_SIZE, "50")
    c.click(NOTIF_SWITCH)  # turn notifications off
    c.click(SAVE)
    wait_for(lambda: c.file.exists(), 15, "settings.json written")
    assert c.stored() == {
        "display_name": "Alice Example", "email": "alice@example.test", "page_size": 50, "notifications": False,
    }
    assert oct(c.file.stat().st_mode & 0o777) == "0o600"


def test_invalid_email_is_rejected_and_nothing_written(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.fill(EMAIL, "not-an-email")
    c.xdo.key("Return")
    time.sleep(1.0)  # negative check: a wrong write would land within this time
    assert not c.file.exists()
    # fixing the field lets the same form save
    c.fill(EMAIL, "bob@example.test")
    c.xdo.key("Return")
    wait_for(lambda: c.file.exists(), 15, "write after fix")
    assert c.stored()["email"] == "bob@example.test"


def test_short_name_is_rejected(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.fill(NAME, "A")
    c.xdo.key("Return")
    time.sleep(1.0)
    assert not c.file.exists()


def test_page_size_never_leaves_range(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.fill(PAGE_SIZE, "9999")
    c.xdo.key("Return")
    time.sleep(1.5)
    if c.file.exists():  # the control clamps; if it let it through, Python must have refused
        assert 5 <= c.stored()["page_size"] <= 200


def test_theme_switch_applies_live_and_persists(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.click(THEME_SWITCH)
    wait_for(lambda: c.file.exists() and c.stored().get("theme") == "dark", 15, "theme saved")
    wait_for(lambda: sum(c.pixel()) < 200, 15, "dark background on screen")
    c.proc.stop()
    c2 = start(env, xdo, start_app)  # restart: the stored theme is applied at startup
    wait_for(lambda: sum(c2.pixel()) < 200, 15, "dark background after restart")
    c2.click(THEME_SWITCH)
    wait_for(lambda: c2.stored().get("theme") == "light", 15, "theme saved back")
    wait_for(lambda: sum(c2.pixel()) > 600, 15, "light background")


def test_values_survive_restart(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.fill(NAME, "Carol")
    c.fill(PAGE_SIZE, "77")
    c.xdo.key("Return")
    wait_for(lambda: c.file.exists() and c.stored().get("page_size") == 77, 15, "saved")
    c.proc.stop()
    c2 = start(env, xdo, start_app)
    c2.xdo.key("Return")  # submit unchanged: the form must have been loaded with the stored values
    time.sleep(1.0)
    before = c2.file.stat().st_mtime_ns
    c2.fill(EMAIL, "c@example.test")
    c2.xdo.key("Return")
    wait_for(lambda: c2.file.stat().st_mtime_ns != before, 15, "second save")
    assert c2.stored()["display_name"] == "Carol" and c2.stored()["page_size"] == 77


def test_corrupt_file_is_set_aside(env, xdo, start_app):
    d = env.config(APP_ID)
    d.mkdir(parents=True)
    (d / "settings.json").write_text("{not json")
    c = start(env, xdo, start_app)
    c.click(SAVE)
    wait_for(lambda: c.stored().get("page_size") == 25, 15, "defaults saved after corrupt file")
    assert list(d.glob("settings.json.corrupt-*")), "corrupt file must be kept aside"


def test_hand_edited_bad_values_fall_back_to_defaults(env, xdo, start_app):
    d = env.config(APP_ID)
    d.mkdir(parents=True)
    (d / "settings.json").write_text(json.dumps({"page_size": "lots", "display_name": "x", "theme": "neon"}))
    c = start(env, xdo, start_app)
    c.click(SAVE)
    wait_for(lambda: c.stored().get("page_size") == 25, 15, "saved with defaults")
    s = c.stored()
    assert s["display_name"] == "Anonymous" and s["theme"] == "neon"  # app never applied the invalid theme
    assert sum(c.pixel()) > 600  # still the light theme


def test_reset_restores_saved_values(env, xdo, start_app):
    c = start(env, xdo, start_app)
    c.fill(NAME, "Temp Name")
    c.click(RESET)
    time.sleep(0.8)
    c.click(SAVE)
    wait_for(lambda: c.file.exists(), 15, "saved")
    assert c.stored()["display_name"] == "Anonymous"


def test_screenshot(env, xdo, start_app, shots):
    c = start(env, xdo, start_app)
    c.fill(EMAIL, "alice@example.test")
    c.click(THEME_SWITCH)
    wait_for(lambda: c.file.exists() and c.stored().get("theme") == "dark", 15, "theme")
    time.sleep(1.0)  # paint wait
    xdo.screenshot(shots / "settings.png")

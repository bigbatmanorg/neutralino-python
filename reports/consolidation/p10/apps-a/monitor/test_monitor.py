"""Real-runtime tests for the live monitor: Start/Cancel clicked in the real window; assertions on the
JSONL event log the job writes, on the real pixels of the chart/progress area, and on process cleanup."""

from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path

from harness import wait_for

APP = Path(__file__).parent / "app.py"
APP_ID = "cleanroom.monitor"
TITLE = "Live monitor"
START = (70, 100)
CANCEL = (160, 100)
CHART_REGION = "780x260+90+230"
PROGRESS_END = (850, 141)  # right end of the progress bar


class Mon:
    def __init__(self, env, xdo, start_app, steps, interval):
        self.env, self.xdo = env, xdo
        self.proc = start_app(APP, MONITOR_STEPS=str(steps), MONITOR_INTERVAL=str(interval))
        self.wid = self.proc.wait_window(TITLE)
        xdo.focus(self.wid)
        self.events_path = env.data(APP_ID) / "monitor-events.jsonl"
        wait_for(lambda: any(e["ev"] == "page_ready" for e in self._all()), 45, "page loaded in the window")

    def _all(self):
        if not self.events_path.exists():
            return []
        return [json.loads(ln) for ln in self.events_path.read_text().splitlines()]

    def events(self):
        return [e for e in self._all() if e["ev"] != "page_ready"]

    def of(self, kind):
        return [e for e in self.events() if e["ev"] == kind]

    def click(self, xy):
        self.xdo.click(self.wid, *xy)

    def crop_hash(self, region=CHART_REGION):
        raw = subprocess.run(
            ["import", "-display", self.env.display, "-window", "root", "-crop", region, "-depth", "8", "rgb:-"],
            capture_output=True, check=True,
        ).stdout
        return hashlib.md5(raw).hexdigest()  # noqa: S324 - change detection only

    def pixel(self, x, y):
        out = subprocess.run(
            ["import", "-display", self.env.display, "-window", "root", "-crop", f"1x1+{x}+{y}", "-depth", "8", "txt:-"],
            capture_output=True, text=True, check=True,
        ).stdout
        return tuple(int(c) for c in out.splitlines()[1].split("(")[1].split(")")[0].split(","))


def test_job_runs_to_completion(env, xdo, start_app, shots):
    m = Mon(env, xdo, start_app, steps=15, interval=0.05)
    assert m.events() == []  # idle until the user starts it
    m.click(START)
    wait_for(lambda: m.of("done"), 30, "job finished")
    ticks = m.of("tick")
    assert [t["i"] for t in ticks] == list(range(1, 16))
    assert all(0 < t["mem"] < 100 for t in ticks)
    assert len(m.of("start")) == 1 and not m.of("cancelled")
    wait_for(lambda: m.pixel(*PROGRESS_END) != (233, 236, 239) and m.pixel(*PROGRESS_END)[2] > 200
             and m.pixel(*PROGRESS_END)[0] < 100, 15, "progress bar filled on screen")


def test_chart_updates_live_then_cancel_stops_everything(env, xdo, start_app, shots):
    m = Mon(env, xdo, start_app, steps=200, interval=0.1)
    before = m.crop_hash()
    m.click(START)
    wait_for(lambda: len(m.of("tick")) >= 8, 30, "ticks arriving")
    h1 = m.crop_hash()
    wait_for(lambda: len(m.of("tick")) >= 16, 30, "more ticks")
    time.sleep(0.4)  # let the chart repaint
    h2 = m.crop_hash()
    assert before != h1 != h2, "the chart in the window did not change while the job ran"
    xdo.screenshot(shots / "monitor-running.png")

    m.click(CANCEL)
    wait_for(lambda: m.of("cancelled"), 15, "cancel acknowledged by the job")
    n = len(m.of("tick"))
    assert 16 <= n < 200
    assert m.of("cancelled")[0]["last"] == n
    # events must have stopped: no tick appears after the cancel, over a window long enough for ~15 ticks
    time.sleep(1.5)
    assert len(m.of("tick")) == n and not m.of("done")
    time.sleep(0.6)  # chart settled
    s1 = m.crop_hash()
    time.sleep(1.0)
    assert m.crop_hash() == s1, "chart still moving after cancel"
    xdo.screenshot(shots / "monitor.png")


def test_start_again_after_cancel_and_double_start_guard(env, xdo, start_app):
    m = Mon(env, xdo, start_app, steps=200, interval=0.1)
    m.click(START)
    m.click(START)  # a second click while running must not start a second job
    wait_for(lambda: len(m.of("tick")) >= 5, 30, "ticks")
    assert len(m.of("start")) == 1
    m.click(CANCEL)
    wait_for(lambda: m.of("cancelled"), 15, "cancelled")
    time.sleep(0.8)  # Start button re-enabled
    m.click(START)
    wait_for(lambda: len(m.of("start")) == 2, 15, "second run started")
    ticks = m.events()
    second = ticks[ticks.index(m.of("start")[1]) + 1:]
    wait_for(lambda: len(m.of("tick")) > len([e for e in ticks if e["ev"] == "tick"]) + 2, 15, "second run ticks")
    assert second[0]["ev"] == "tick" and second[0]["i"] == 1  # a fresh run restarts at 1


def test_cancel_without_job_does_nothing(env, xdo, start_app):
    m = Mon(env, xdo, start_app, steps=50, interval=0.1)
    m.click(CANCEL)
    time.sleep(0.8)
    assert m.events() == []


def test_closing_the_app_mid_job_leaves_no_process(env, xdo, start_app):
    m = Mon(env, xdo, start_app, steps=500, interval=0.1)
    m.click(START)
    wait_for(lambda: len(m.of("tick")) >= 3, 30, "ticks")
    kids = m.proc.snapshot_children()
    assert kids, "expected the runtime as a child process"
    rc = m.proc.stop()
    assert rc == 0, f"app exit status {rc}"
    assert not [p for p in kids if Path(f"/proc/{p}").exists()]

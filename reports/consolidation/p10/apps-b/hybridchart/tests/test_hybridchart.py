"""Real runtime tests: Python UI + hand-written SVG chart component on a private Xvfb."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

from conftest import read_jsonl, screenshot, wait_for, xdotool

APP_DIR = Path(__file__).resolve().parents[1]
SHOTS = APP_DIR / "evidence"
SERIES_VALUES = [12, 30, 21, 7, 26]


def kinds(events, kind):
    return [e["data"] for e in events if e["kind"] == kind]


def start(cmd, env, cwd, log: Path):
    out = open(log, "wb")
    return subprocess.Popen(cmd, env=env, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                            start_new_session=True)


def stop(proc: subprocess.Popen) -> int:
    """Ctrl-C the app (the documented way to end run()) and return its exit code."""
    if proc.poll() is None:
        os.kill(proc.pid, signal.SIGINT)
    try:
        return proc.wait(30)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(10)
        raise


def click_bar(display, events, index):
    rendered = kinds(events, "rendered")[-1]
    wid = xdotool(display, "search", "--sync", "--onlyvisible", "--name", "Hybrid Chart")
    wid = wid.splitlines()[0]
    geo = xdotool(display, "getwindowgeometry", "--shell", wid)
    pos = dict(line.split("=") for line in geo.splitlines())
    bar = rendered["bars"][index]
    x = int(pos["X"]) + int(bar["cx"])
    y = int(pos["Y"]) + int(bar["bottom"])
    xdotool(display, "mousemove", "--sync", str(x), str(y))
    xdotool(display, "click", "1")


def run_and_interact(cmd, cwd, app_env, display, tmp_path, shot: Path | None):
    events_file = tmp_path / "events.jsonl"
    env = {**app_env, "HYBRIDCHART_EVENTS": str(events_file)}
    proc = start(cmd, env, cwd, tmp_path / "app.log")
    try:
        # 1. the component mounted in the page and reported its real layout to Python
        wait_for(lambda: kinds(read_jsonl(events_file), "rendered"), 90, "rendered event", proc)
        first = kinds(read_jsonl(events_file), "rendered")[0]
        assert first["count"] == 5 and first["total"] == sum(SERIES_VALUES)
        assert first["selected"] is None
        assert first["rect"]["width"] > 300 and first["rect"]["height"] > 200

        # 2. a real X11 click on bar 2 reaches Python as a "select" event
        click_bar(display, read_jsonl(events_file), 1)
        sel = wait_for(lambda: kinds(read_jsonl(events_file), "select"), 30, "select event", proc)
        assert sel[0] == {"index": 1, "label": "Tue", "value": 30}

        # 3. Python pushed the selection back (update) and the page answered the command
        reply = wait_for(lambda: kinds(read_jsonl(events_file), "selection-reply"), 30, "command reply", proc)
        assert reply[0] == {"index": 1, "label": "Tue", "value": 30}
        wait_for(lambda: [r for r in kinds(read_jsonl(events_file), "rendered") if r["selected"] == 1],
                 30, "re-render with selection", proc)

        # 4. a second click on another bar
        click_bar(display, read_jsonl(events_file), 4)
        wait_for(lambda: [s for s in kinds(read_jsonl(events_file), "select") if s["index"] == 4],
                 30, "second select", proc)
        assert not kinds(read_jsonl(events_file), "component-error")
        if shot is not None:
            wait_for(lambda: [r for r in kinds(read_jsonl(events_file), "rendered") if r["selected"] == 4],
                     30, "re-render with selection 4", proc)
            shot.parent.mkdir(exist_ok=True)
            screenshot(display, shot)
    finally:
        code = stop(proc)
    print((tmp_path / "app.log").read_text(errors="replace")[-3000:])
    assert code == 0, f"app exit code {code}"


def test_source_app(app_env, display, tmp_path):
    run_and_interact([sys.executable, "app.py"], APP_DIR, app_env, display, tmp_path,
                     SHOTS / "hybridchart.png")


def test_portable_build_runs(app_env, display, tmp_path):
    out = tmp_path / "dist"
    build = subprocess.run(
        [str(Path(sys.executable).parent / "neutralino"), "build", "--project", str(APP_DIR), "--out", str(out)],
        env=app_env, capture_output=True, text=True, timeout=300,
    )
    print(build.stdout, build.stderr)
    assert build.returncode == 0
    built = out
    manifest = json.loads((built / "manifest.json").read_text())
    assert (built / "app" / "components" / "barchart.mjs").is_file()
    assert (built / "app" / "styles.css").is_file()
    assert (built / "vendor" / "neutralino").is_dir() and (built / "run.sh").is_file()
    assert manifest["entry"] == "app.py"
    # the built app runs with the target Python and no SDK on sys.path from the venv
    env = {**app_env, "PYTHON": shutil.which("python3") or sys.executable}
    run_and_interact(["sh", str(built / "run.sh")], built, env, display, tmp_path, None)

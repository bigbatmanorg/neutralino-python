"""Build test (npm ci + vite build) and real-runtime tests of the React page <-> Python bridge."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import read_jsonl, screenshot, wait_for, xdotool

APP_DIR = Path(__file__).resolve().parents[1]
WEB = APP_DIR / "web"


def kinds(events, kind):
    return [e["data"] for e in events if e["kind"] == kind]


@pytest.fixture(scope="module")
def built_frontend():
    """The documented build: npm ci (offline cache) + vite build -> web/dist."""
    if not (WEB / "node_modules").is_dir():
        subprocess.run(["npm", "ci", "--prefer-offline", "--no-audit", "--no-fund"], cwd=WEB,
                       check=True, timeout=300)
    subprocess.run(["npm", "run", "build"], cwd=WEB, check=True, timeout=300)
    return WEB / "dist"


def test_build_output(built_frontend):
    html = (built_frontend / "index.html").read_text()
    # official client by a classic script tag, copied unchanged
    assert '<script src="neutralino.js"></script>' in html
    assert (built_frontend / "neutralino.js").read_bytes() == (WEB / "public" / "neutralino.js").read_bytes()
    # relative asset URLs only, no CDN
    srcs = re.findall(r'(?:src|href)="([^"]+)"', html)
    assert srcs and all(not s.startswith(("/", "http:", "https:")) for s in srcs), srcs
    bundle = next((built_frontend / "assets").glob("*.js")).read_text()
    assert "https://" not in re.sub(r"https://(react\.dev|reactjs\.org)[^\"'` ]*", "", bundle)
    # the canonical bridge is bundled (its RPC event name is in the bundle)
    assert "neutralino.sdk.rpc.v1" in bundle


def click(display, layout, name):
    wid = xdotool(display, "search", "--sync", "--onlyvisible", "--name", "React Bridge").splitlines()[0]
    pos = dict(line.split("=") for line in xdotool(display, "getwindowgeometry", "--shell", wid).splitlines())
    xdotool(display, "mousemove", "--sync", str(int(pos["X"]) + layout[name]["x"]),
            str(int(pos["Y"]) + layout[name]["y"]))
    xdotool(display, "click", "1")


def test_call_stream_cancel(built_frontend, app_env, display, tmp_path):
    events_file = tmp_path / "events.jsonl"
    ev = lambda: read_jsonl(events_file)  # noqa: E731
    env = {**app_env, "REACTBRIDGE_EVENTS": str(events_file)}
    log = open(tmp_path / "app.log", "wb")
    proc = subprocess.Popen([sys.executable, "app.py"], cwd=APP_DIR, env=env, stdout=log,
                            stderr=subprocess.STDOUT, start_new_session=True)
    try:
        # call: the page invoked greet and displayed/reported Python's answer
        greeted = wait_for(lambda: kinds(ev(), "page:greeted"), 90, "greet result on the page", proc)
        assert kinds(ev(), "greet-called") == [{"name": "React"}]
        assert greeted[0]["text"].startswith("Hello, React! (from Python 3.")
        layout = wait_for(lambda: kinds(ev(), "page:layout"), 30, "layout", proc)[0]

        # stream: a real click starts it; Python yields items; a click on Stop leaves the loop
        click(display, layout, "start")
        wait_for(lambda: len(kinds(ev(), "stream-item")) >= 10, 30, "10 stream items", proc)
        click(display, layout, "stop")
        closed = wait_for(lambda: kinds(ev(), "stream-closed"), 30, "Python generator closed", proc)[0]
        assert closed["n"] == 1000 and 10 <= closed["sent"] < 1000
        ended = wait_for(lambda: kinds(ev(), "page:stream-ended"), 30, "page stream end", proc)[0]
        assert ended["stopped"] is True and ended["result"] == "CANCELLED"
        assert 10 <= ended["received"] <= closed["sent"]
        sent_at_close = closed["sent"]

        # long call: progress reaches the page; the page aborts its signal; Python sees ctx.cancelled
        click(display, layout, "run")
        wait_for(lambda: kinds(ev(), "job-started"), 30, "job started", proc)
        shot_dir = APP_DIR / "evidence"
        shot_dir.mkdir(exist_ok=True)
        # let some progress through before cancelling (wait on Python's step marker, not on time)
        wait_for(lambda: [s for s in kinds(ev(), "job-step") if s["done"] >= 100], 30, "100 steps", proc)
        screenshot(display, shot_dir / "reactbridge.png")
        click(display, layout, "cancel")
        cancelled = wait_for(lambda: kinds(ev(), "job-cancelled"), 30, "Python saw ctx.cancelled", proc)[0]
        assert 0 < cancelled["at"] < 400
        job = wait_for(lambda: kinds(ev(), "page:job-ended"), 30, "page job end", proc)[0]
        assert job["error"] == "CANCELLED"
        assert job["progress"]["total"] == 400 and 0 < job["progress"]["current"] <= 400
        assert not kinds(ev(), "job-finished")
        # the cancelled generator stayed stopped
        assert len(kinds(ev(), "stream-item")) == sent_at_close
    finally:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGINT)
        code = proc.wait(30)
        print((tmp_path / "app.log").read_text(errors="replace")[-3000:])
    assert code == 0

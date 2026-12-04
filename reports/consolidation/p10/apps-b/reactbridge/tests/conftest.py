"""Shared fixtures: a private Xvfb display and a private HOME/XDG environment."""

from __future__ import annotations

import json
import os
import select
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

VENV_BIN = Path(sys.executable).parent
RUNTIME = subprocess.run(
    [str(VENV_BIN / "neutralino"), "runtime", "path"], capture_output=True, text=True, check=True
).stdout.strip()


@pytest.fixture(scope="session")
def display():
    """Start Xvfb on a free display number; yield ':N'; kill exactly that PID."""
    r, w = os.pipe()
    proc = subprocess.Popen(
        ["Xvfb", "-displayfd", str(w), "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
        pass_fds=(w,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    os.close(w)
    ready, _, _ = select.select([r], [], [], 20)
    assert ready, "Xvfb did not report a display within 20 s"
    num = os.read(r, 32).decode().strip()
    os.close(r)
    print(f"Xvfb pid={proc.pid} display=:{num}")
    yield f":{num}"
    proc.send_signal(signal.SIGTERM)
    proc.wait(10)


@pytest.fixture
def app_env(display, tmp_path):
    home = tmp_path / "home"
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith(("XDG_", "WAYLAND_", "NEUTRALINO_")) and k not in ("DISPLAY",)
    }
    env.update(
        HOME=str(home),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_DATA_HOME=str(home / ".local/share"),
        XDG_STATE_HOME=str(home / ".local/state"),
        XDG_RUNTIME_DIR=str(tmp_path / "xdg-run"),
        DISPLAY=display,
        GDK_BACKEND="x11",
        NEUTRALINO_RUNTIME=RUNTIME,
        PATH=f"{VENV_BIN}:{os.environ['PATH']}",
    )
    for key in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR"):
        Path(env[key]).mkdir(parents=True, exist_ok=True)
    os.chmod(env["XDG_RUNTIME_DIR"], 0o700)
    return env


def wait_for(predicate, timeout: float, what: str, proc: subprocess.Popen | None = None):
    """Poll a condition (files written by another process) with a deadline."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        if proc is not None and proc.poll() is not None:
            raise AssertionError(f"process exited ({proc.returncode}) while waiting for {what}")
        time.sleep(0.1)
    raise AssertionError(f"timed out after {timeout}s waiting for {what}")


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def xdotool(display: str, *args: str) -> str:
    return subprocess.run(
        ["xdotool", *args], env={**os.environ, "DISPLAY": display}, capture_output=True,
        text=True, check=True, timeout=30,
    ).stdout.strip()


def screenshot(display: str, out: Path) -> None:
    subprocess.run(["import", "-display", display, "-window", "root", str(out)], check=True, timeout=30)

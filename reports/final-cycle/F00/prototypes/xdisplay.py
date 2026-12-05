"""Private Xvfb display + isolated environment for F00 native probes.

Children get DISPLAY=:N, GDK_BACKEND=x11, no WAYLAND_DISPLAY and no session
D-Bus address (otherwise GTK opens windows on the user's live desktop), a
private HOME/cache, and the pinned runtime from .upstream (hash-checked by the
SDK's own tests; here it is used as given via NEUTRALINO_RUNTIME).
The Xvfb process is stopped by its recorded PID only.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path

REPO = Path(__file__).resolve().parents[4]
RUNTIME = REPO / ".upstream" / "core-bin" / "neutralino-linux_x64"


@contextlib.contextmanager
def private_display(size: str = "1600x1000x24") -> Iterator[dict[str, str]]:
    home = Path(tempfile.mkdtemp(prefix="f00-home-"))
    proc = subprocess.Popen(
        ["Xvfb", "-displayfd", "1", "-screen", "0", size, "-nolisten", "tcp"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )
    try:
        assert proc.stdout is not None
        num = proc.stdout.readline().decode().strip()  # Xvfb prints the display when ready
        if not num:
            raise RuntimeError("Xvfb did not report a display")
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS")
        }
        env.update(
            DISPLAY=f":{num}",
            GDK_BACKEND="x11",
            HOME=str(home),
            XDG_RUNTIME_DIR=str(home),
            NEUTRALINO_PYTHON_CACHE=str(home / "cache"),
            NEUTRALINO_RUNTIME=str(RUNTIME),
            LIBGL_ALWAYS_SOFTWARE="1",
        )
        yield env
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        shutil.rmtree(home, ignore_errors=True)


def screenshot(env: dict[str, str], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["import", "-window", "root", str(out)], env=env, check=True)


def wait_for(fn, timeout: float, what: str):  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while True:
        v = fn()
        if v:
            return v
        if time.monotonic() > end:
            raise TimeoutError(what)
        time.sleep(0.05)

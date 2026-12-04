"""Test harness: private Xvfb, private HOME/XDG, real app subprocess, xdotool helpers.

Everything is driven from outside the app process (real window, real input events)
and observed through files on disk or X11 windows.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

VENV_PY = os.environ.get("CLEANROOM_PY", sys.executable)
REAL_RUNTIME_CACHE = Path.home() / ".cache" / "neutralino-python" / "runtime"


def wait_for(cond, timeout=30.0, what="condition", interval=0.1):
    """Poll `cond` until truthy; deadline-bound (there is no event API for X11 windows or files)."""
    end = time.monotonic() + timeout
    while True:
        try:
            r = cond()
        except Exception:  # noqa: BLE001 - condition may fail while the app starts
            r = None
        if r:
            return r
        if time.monotonic() > end:
            raise TimeoutError(f"timed out after {timeout}s waiting for {what}")
        time.sleep(interval)


class Xvfb:
    def __init__(self) -> None:
        r, w = os.pipe()
        self.proc = subprocess.Popen(
            ["Xvfb", "-displayfd", str(w), "-screen", "0", "1280x800x24", "-nolisten", "tcp"],
            pass_fds=[w], stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        )
        os.close(w)
        with os.fdopen(r) as f:
            self.display = ":" + f.readline().strip()

    def stop(self) -> None:
        self.proc.terminate()
        self.proc.wait(10)


def children_of(pid: int) -> set[int]:
    """All descendants of pid (walks /proc), used to prove no runtime outlives a test."""
    kids: dict[int, list[int]] = {}
    for p in Path("/proc").iterdir():
        if p.name.isdigit():
            try:
                stat = (p / "stat").read_text().rsplit(")", 1)[1].split()
                kids.setdefault(int(stat[1]), []).append(int(p.name))
            except OSError:
                pass
    out, todo = set(), [pid]
    while todo:
        for c in kids.get(todo.pop(), []):
            if c not in out:
                out.add(c)
                todo.append(c)
    return out


class Env:
    """A private HOME/XDG tree (runtime cache copied in, mode 0700) and the X display."""

    def __init__(self, display: str, root: Path | None = None) -> None:
        self.root = Path(root or tempfile.mkdtemp(prefix="cleanroom-home-"))
        self.display = display
        for d in ("data", "config", "state", "cache"):
            (self.root / d).mkdir(parents=True, exist_ok=True)
        cache = self.root / "cache" / "neutralino-python"
        if not cache.exists():
            cache.mkdir(mode=0o700)
            shutil.copytree(REAL_RUNTIME_CACHE, cache / "runtime")
            for p in [cache, *cache.rglob("*")]:
                if p.is_dir():
                    p.chmod(0o700 | (p.stat().st_mode & 0o055))
                    os.chmod(p, p.stat().st_mode & ~0o022)

    def env(self, **extra: str) -> dict[str, str]:
        e = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY",)}
        e.update(
            DISPLAY=self.display, GDK_BACKEND="x11", HOME=str(self.root),
            XDG_DATA_HOME=str(self.root / "data"), XDG_CONFIG_HOME=str(self.root / "config"),
            XDG_STATE_HOME=str(self.root / "state"), XDG_CACHE_HOME=str(self.root / "cache"),
            PYTHONUNBUFFERED="1", **extra,
        )
        return e

    def data(self, app_id: str) -> Path:
        return self.root / "data" / app_id

    def config(self, app_id: str) -> Path:
        return self.root / "config" / app_id


class AppProc:
    """The real app: `python app.py` as a subprocess. Stopped by PID (SIGINT, then SIGKILL)."""

    def __init__(self, env: Env, script: Path, *args: str, **extra_env: str) -> None:
        self.env = env
        self.log = env.root / f"{script.parent.name}-{int(time.time()*1000)}.log"
        self.logf = open(self.log, "wb")
        self.proc = subprocess.Popen(
            [VENV_PY, str(script), *args], cwd=script.parent, env=env.env(**extra_env),
            stdout=self.logf, stderr=subprocess.STDOUT,
        )
        self.seen_children: set[int] = set()

    def alive(self) -> bool:
        return self.proc.poll() is None

    def snapshot_children(self) -> set[int]:
        self.seen_children |= children_of(self.proc.pid)
        return self.seen_children

    def wait_window(self, name: str, timeout=45.0) -> str:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if not self.alive():
                raise RuntimeError(f"app exited early (rc={self.proc.returncode}):\n{self.read_log()}")
            found = self.xdo_search(name)
            if found:
                return found[0]
            time.sleep(0.1)
        raise TimeoutError(f"timed out after {timeout}s waiting for window {name!r}")

    def xdo_search(self, name: str) -> list[str]:
        r = subprocess.run(["xdotool", "search", "--name", name], env=self.env.env(),
                           capture_output=True, text=True)
        return r.stdout.split()

    def read_log(self) -> str:
        self.logf.flush()
        return self.log.read_text(errors="replace")[-4000:]

    def stop(self) -> int | None:
        self.snapshot_children()
        if self.alive():
            self.proc.send_signal(signal.SIGINT)
            try:
                self.proc.wait(20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(10)
        self.logf.close()
        # kill leftovers of this app only, by PID
        for pid in self.seen_children:
            if Path(f"/proc/{pid}").exists():
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        return self.proc.returncode


class Xdo:
    def __init__(self, env: Env) -> None:
        self.e = env.env()

    def run(self, *a: str) -> str:
        return subprocess.run(["xdotool", *a], env=self.e, capture_output=True, text=True, check=True).stdout

    def focus(self, wid: str) -> None:
        self.run("windowfocus", "--sync", wid)

    def click(self, wid: str, x: int, y: int, button: int = 1, repeat: int = 1) -> None:
        self.run("mousemove", "--window", wid, str(x), str(y))
        self.run("click", "--repeat", str(repeat), "--delay", "80", str(button))

    def type(self, text: str) -> None:
        self.run("type", "--delay", "30", "--", text)

    def key(self, *keys: str) -> None:
        self.run("key", "--delay", "40", *keys)

    def geometry(self, wid: str) -> tuple[int, int, int, int]:
        out = self.run("getwindowgeometry", "--shell", wid)
        d = dict(line.split("=") for line in out.split())
        return int(d["X"]), int(d["Y"]), int(d["WIDTH"]), int(d["HEIGHT"])

    def screenshot(self, path: Path) -> None:
        subprocess.run(["import", "-window", "root", str(path)], env=self.e, check=True)

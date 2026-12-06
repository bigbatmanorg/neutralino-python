"""The Designer's actual preview: the project run as a separate, owned child.

Started only with explicit approval from the page (``approved`` literally
true). The child runs in its own process group; stopping it ends that group
only. The screenshot is of the child's own window, found on X11 by
``_NET_WM_PID`` within the child's process group, never of the whole screen.
Process isolation here is lifecycle, not security: the project runs with the
user's rights (spec 11).
"""

from __future__ import annotations

import base64
import contextlib
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import IO, Any

from ..errors import RpcError

__all__ = ["LOG_TAIL", "AppRun", "window_of_group"]

LOG_TAIL = 8192
INTERPRETERS = ("uv", "current")


class AppRun:
    """At most one running preview of the open project."""

    def __init__(self, *, interpreter: str = "uv") -> None:
        if interpreter not in INTERPRETERS:
            raise ValueError(f"interpreter must be one of {INTERPRETERS}")
        self.interpreter = interpreter
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._log: IO[bytes] | None = None
        self._logdir: tempfile.TemporaryDirectory[str] | None = None

    def argv(self, root: Path) -> list[str]:
        del root
        if self.interpreter == "current":
            return [sys.executable, "app.py"]
        return ["uv", "run", "app.py"]

    def start(self, root: Path, *, approved: Any) -> dict[str, Any]:
        from ..development.processes import spawn

        if approved is not True:
            raise RpcError("NOT_ALLOWED", "running the project needs the user's approval")
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                raise RpcError("CONFLICT", "the project is already running; stop it first")
            argv = self.argv(root)
            if shutil.which(argv[0]) is None:
                raise RpcError("NOT_FOUND", f"{argv[0]} is not on PATH")
            self._close_log()
            self._logdir = tempfile.TemporaryDirectory(prefix="neutralino-designer-")
            path = Path(self._logdir.name) / "app.log"
            self._log = path.open("w+b")
            env = {**os.environ, "PYTHONUNBUFFERED": "1"}
            proc = spawn_logged(spawn, argv, root, env, self._log)
            self._proc = proc
            return {"pid": proc.pid}

    def state(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            if proc is None:
                return {"running": False, "pid": None, "exit_code": None, "log_tail": ""}
            code = proc.poll()
            return {
                "running": code is None,
                "pid": proc.pid,
                "exit_code": code,
                "log_tail": self._tail(),
            }

    def _tail(self) -> str:
        if self._log is None:
            return ""
        with open(self._log.name, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL))
            return f.read().decode("utf-8", "replace")[-LOG_TAIL:]

    def stop(self) -> dict[str, Any]:
        from ..development.processes import stop_group

        with self._lock:
            proc = self._proc
            if proc is None:
                return {"exit_code": None}
            code = stop_group(proc, grace=3.0)
            return {"exit_code": code}

    def screenshot(self) -> dict[str, Any]:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                raise RpcError("NOT_FOUND", "the project is not running")
            pgid = proc.pid
        if sys.platform != "linux" or not os.environ.get("DISPLAY"):
            raise RpcError("UNSUPPORTED", "screenshots of the app window need X11 (DISPLAY)")
        for tool in ("xprop", "xwininfo", "import"):
            if shutil.which(tool) is None:
                raise RpcError(
                    "UNSUPPORTED",
                    f"screenshots need {tool} (x11-utils and ImageMagick) on PATH",
                )
        wid = window_of_group(pgid)
        if wid is None:
            raise RpcError("NOT_FOUND", "the app has no window yet")
        out = subprocess.run(
            ["import", "-window", wid, "png:-"], capture_output=True, timeout=30, check=False
        )
        if out.returncode != 0 or out.stdout[:8] != b"\x89PNG\r\n\x1a\n":
            raise RpcError("INTERNAL", f"import failed: {out.stderr.decode(errors='replace')}")
        width, height = struct.unpack(">II", out.stdout[16:24])
        return {
            "png_base64": base64.b64encode(out.stdout).decode("ascii"),
            "width": width,
            "height": height,
        }

    def close(self) -> None:
        """Stop the child (if any) and remove its log."""
        self.stop()
        with self._lock:
            self._close_log()

    def _close_log(self) -> None:
        if self._log is not None:
            self._log.close()
            self._log = None
        if self._logdir is not None:
            self._logdir.cleanup()
            self._logdir = None


def spawn_logged(
    spawn: Any, argv: list[str], cwd: Path, env: dict[str, str], log: IO[bytes]
) -> subprocess.Popen[bytes]:
    """``processes.spawn`` with stdout and stderr into ``log``."""
    if sys.platform == "win32":  # pragma: no cover - Windows deferred (owner, 2026-12-06)
        return spawn(argv, cwd, env)
    return subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        start_new_session=True,
    )


# ---------------------------------------------------------------- X11 lookup
def _xprop(*args: str) -> str:
    return subprocess.run(
        ["xprop", *args], capture_output=True, text=True, timeout=10, check=False
    ).stdout


def _xwininfo_children() -> str:
    return subprocess.run(
        ["xwininfo", "-root", "-children"], capture_output=True, text=True, timeout=10, check=False
    ).stdout


def _top_windows() -> list[str]:
    """Top-level windows: the window manager's client list, or (no window
    manager, e.g. a bare Xvfb) the root window's children."""
    clients = _xprop("-root", "_NET_CLIENT_LIST")
    if "#" in clients:
        return re.findall(r"0x[0-9a-fA-F]+", clients.split("#", 1)[1])
    return re.findall(r"^\s+(0x[0-9a-fA-F]+)\s", _xwininfo_children(), re.MULTILINE)


def _window_pid(wid: str) -> int | None:
    m = re.search(r"=\s*(\d+)", _xprop("-id", wid, "_NET_WM_PID"))
    return int(m.group(1)) if m else None


def _ppid(pid: int) -> int | None:
    with contextlib.suppress(OSError, ValueError, IndexError):
        stat = Path(f"/proc/{pid}/stat").read_text()
        return int(stat.rsplit(")", 1)[1].split()[1])
    return None


def _descends_from(pid: int, ancestor: int) -> bool:
    for _ in range(64):  # bounded: no loops on a reused pid
        if pid == ancestor:
            return True
        parent = _ppid(pid)
        if parent is None or parent <= 1:
            return False
        pid = parent
    return False


def window_of_group(root_pid: int) -> str | None:
    """The first top-level window whose process is ``root_pid`` or one of its
    descendants (the SDK starts the runtime in its own session, so the window's
    process is not in the child's process group)."""
    for wid in _top_windows():
        pid = _window_pid(wid)
        if pid is not None and _descends_from(pid, root_pid):
            return wid
    return None

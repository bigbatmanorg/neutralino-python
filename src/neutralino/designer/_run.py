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
import threading
from pathlib import Path
from typing import IO, Any

from ..errors import RpcError

__all__ = ["LOG_KEEP", "LOG_TAIL", "AppRun", "covering_windows", "window_of_group"]

LOG_TAIL = 8192  # what state() returns
LOG_KEEP = 64 * 1024  # what is kept in memory; nothing is written to disk
INTERPRETERS = ("uv", "current")


class AppRun:
    """At most one running preview of the open project."""

    def __init__(self, *, interpreter: str = "uv") -> None:
        if interpreter not in INTERPRETERS:
            raise ValueError(f"interpreter must be one of {INTERPRETERS}")
        self.interpreter = interpreter
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._buf = bytearray()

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
            env = {**os.environ, "PYTHONUNBUFFERED": "1"}
            proc = spawn_logged(spawn, argv, root, env)
            self._proc = proc
            buf = self._buf = bytearray()  # each run its own: an old drain never mixes in
            if proc.stdout is not None:
                threading.Thread(
                    target=self._drain,
                    args=(proc.stdout, buf),
                    name="designer-app-log",
                    daemon=True,
                ).start()
            return {"pid": proc.pid}

    def _drain(self, pipe: IO[bytes], buf: bytearray) -> None:
        """Keep only the last ``LOG_KEEP`` bytes of the child's output."""
        with pipe:
            while chunk := os.read(pipe.fileno(), 65536):
                with self._lock:
                    buf += chunk
                    if len(buf) > LOG_KEEP:
                        del buf[: len(buf) - LOG_KEEP]

    def buffered_bytes(self) -> int:
        with self._lock:
            return len(self._buf)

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
        return bytes(self._buf[-LOG_TAIL:]).decode("utf-8", "replace")[-LOG_TAIL:]

    def stop(self) -> dict[str, Any]:
        from ..development.processes import stop_group

        with self._lock:
            proc = self._proc
            if proc is None:
                return {"exit_code": None}
            if proc.poll() is not None:
                # Reaped: its pid (and group id) may already belong to someone else.
                return {"exit_code": proc.returncode}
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
        if covering_windows(wid):
            raise RpcError(
                "CONFLICT",
                "another window covers the app window; bring the app to the front and try again",
            )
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
        """Stop the child (if any)."""
        self.stop()


def spawn_logged(
    spawn: Any, argv: list[str], cwd: Path, env: dict[str, str]
) -> subprocess.Popen[bytes]:
    """``processes.spawn`` with stdout and stderr into one pipe."""
    if sys.platform == "win32":  # pragma: no cover - Windows deferred (owner, 2026-12-06)
        return spawn(argv, cwd, env)
    return subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )


# ---------------------------------------------------------------- X11 lookup
def _x11_text(argv: list[str]) -> str:
    """stdout of an X11 query tool (window names may hold any bytes)."""
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=10,
        check=False,
    ).stdout


def _xprop(*args: str) -> str:
    return _x11_text(["xprop", *args])


def _xwininfo_children() -> str:
    return _x11_text(["xwininfo", "-root", "-children"])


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
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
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


def _stacking() -> list[str]:
    """Top-level windows from bottom to top."""
    stacked = _xprop("-root", "_NET_CLIENT_LIST_STACKING")
    if "#" in stacked:
        return re.findall(r"0x[0-9a-fA-F]+", stacked.split("#", 1)[1])
    return _top_windows()  # xwininfo lists the root's children bottom to top


def _geometry(wid: str) -> tuple[int, int, int, int] | None:
    """(x, y, width, height) on the screen of a viewable window, else None."""
    out = _x11_text(["xwininfo", "-id", wid])
    if "IsViewable" not in out:
        return None
    vals: dict[str, int] = {}
    for key, name in (
        ("Absolute upper-left X", "x"),
        ("Absolute upper-left Y", "y"),
        ("Width", "w"),
        ("Height", "h"),
    ):
        m = re.search(rf"^\s*{key}:\s*(-?\d+)", out, re.MULTILINE)
        if m is None:
            return None
        vals[name] = int(m.group(1))
    return vals["x"], vals["y"], vals["w"], vals["h"]


def covering_windows(wid: str) -> list[str]:
    """Viewable windows stacked above ``wid`` that overlap it."""
    order = _stacking()
    if wid not in order:
        return []
    mine = _geometry(wid)
    if mine is None:
        return []
    x, y, w, h = mine
    out: list[str] = []
    for other in order[order.index(wid) + 1 :]:
        g = _geometry(other)
        if g is None:
            continue
        ox, oy, ow, oh = g
        if ox < x + w and x < ox + ow and oy < y + h and y < oy + oh:
            out.append(other)
    return out


def window_of_group(root_pid: int) -> str | None:
    """The first top-level window whose process is ``root_pid`` or one of its
    descendants (the SDK starts the runtime in its own session, so the window's
    process is not in the child's process group)."""
    for wid in _top_windows():
        pid = _window_pid(wid)
        if pid is not None and _descends_from(pid, root_pid):
            return wid
    return None

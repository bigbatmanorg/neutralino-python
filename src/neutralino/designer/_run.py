"""The Designer's actual preview: the project run as a separate, owned child.

Started only with explicit approval from the page (``approved`` literally
true). The preview is a ``run`` job of ``development.jobs.JobManager``: the
child runs in its own process group; stopping it interrupts, terminates, then
kills that group only, never a reaped pid. The screenshot is of the child's
own window, found on X11 by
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
from collections.abc import Collection
from pathlib import Path
from typing import Any

from ..development.jobs import INTERPRETERS, LOG_KEEP_BYTES, JobManager, command
from ..errors import RpcError

__all__ = ["LOG_KEEP", "LOG_TAIL", "AppRun", "covering_windows", "window_of_group"]

LOG_TAIL = 8192  # what state() returns
LOG_KEEP = LOG_KEEP_BYTES  # what is kept in memory; nothing is written to disk


class AppRun:
    """At most one running preview of the open project: a thin wrapper over a
    ``run`` job of ``jobs`` (the Designer's job manager)."""

    def __init__(self, *, interpreter: str = "uv", jobs: JobManager | None = None) -> None:
        if interpreter not in INTERPRETERS:
            raise ValueError(f"interpreter must be one of {INTERPRETERS}")
        self.interpreter = interpreter
        self.jobs = jobs if jobs is not None else JobManager(interpreter=interpreter)
        self._lock = threading.Lock()
        self._job: str | None = None

    def argv(self, root: Path) -> list[str]:
        return command("run", root, self.interpreter)

    def start(self, root: Path, *, approved: Any) -> dict[str, Any]:
        if approved is not True:
            raise RpcError("NOT_ALLOWED", "running the project needs the user's approval")
        with self._lock:
            if self._job is not None and self.jobs.get(self._job)["exit_code"] is None:
                raise RpcError("CONFLICT", "the project is already running; stop it first")
            # one running app at a time: a run job started from the Jobs panel too
            if any(j["kind"] == "run" and j["exit_code"] is None for j in self.jobs.list()):
                raise RpcError("CONFLICT", "a run job is already running; cancel it in Jobs first")
            job = self.jobs.start("run", root, self.argv(root))
            self._job = job["id"]
            return {"pid": job["pid"]}

    @property
    def job_id(self) -> str | None:
        return self._job

    def buffered_bytes(self) -> int:
        with self._lock:
            return 0 if self._job is None else self.jobs.buffered_bytes(self._job)

    def state(self) -> dict[str, Any]:
        with self._lock:
            if self._job is None:
                return {"running": False, "pid": None, "exit_code": None, "log_tail": ""}
            job = self.jobs.get(self._job)
            return {
                "running": job["exit_code"] is None,
                "pid": job["pid"],
                "exit_code": job["exit_code"],
                "log_tail": self.jobs.tail(self._job, LOG_TAIL),
            }

    def stop(self) -> dict[str, Any]:
        with self._lock:
            job_id = self._job
        if job_id is None:
            return {"exit_code": None}
        # An ended job is returned as it is: its pid may belong to someone else.
        return {"exit_code": self.jobs.cancel(job_id)["exit_code"]}

    def screenshot(self) -> dict[str, Any]:
        with self._lock:
            job = None if self._job is None else self.jobs.get(self._job)
            if job is None or job["exit_code"] is not None:
                raise RpcError("NOT_FOUND", "the project is not running")
            pgid = int(job["pid"])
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
        covering = covering_windows(wid, ignore=set(windows_of_group(pgid)))
        if covering:
            raise RpcError(
                "CONFLICT",
                "another window covers the app window; bring the app to the front and try again",
                {"window": wid, "covering": covering},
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


def covering_windows(wid: str, ignore: Collection[str] = ()) -> list[str]:
    """Viewable windows stacked above ``wid`` that overlap it, except those in
    ``ignore`` (the app's own windows: a popup of the app is part of its look)."""
    order = _stacking()
    if wid not in order:
        return []
    mine = _geometry(wid)
    if mine is None:
        return []
    x, y, w, h = mine
    out: list[str] = []
    for other in order[order.index(wid) + 1 :]:
        if other in ignore:
            continue
        g = _geometry(other)
        if g is None:
            continue
        ox, oy, ow, oh = g
        if ox < x + w and x < ox + ow and oy < y + h and y < oy + oh:
            out.append(other)
    return out


def windows_of_group(root_pid: int) -> list[str]:
    """Top-level windows whose process is ``root_pid`` or one of its descendants
    (the SDK starts the runtime in its own session, so the window's process is
    not in the child's process group)."""
    out: list[str] = []
    for wid in _top_windows():
        pid = _window_pid(wid)
        if pid is not None and _descends_from(pid, root_pid):
            out.append(wid)
    return out


def window_of_group(root_pid: int) -> str | None:
    """The app's main window: its largest viewable top-level window (without a
    window manager a small helper window of the runtime can come first), else
    the first one."""
    wins = windows_of_group(root_pid)
    best: tuple[int, str] | None = None
    for wid in wins:
        g = _geometry(wid)
        if g is not None and (best is None or g[2] * g[3] > best[0]):
            best = (g[2] * g[3], wid)
    if best is not None:
        return best[1]
    return wins[0] if wins else None

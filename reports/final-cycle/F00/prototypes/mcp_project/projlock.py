"""F00-06 prototype: project-scoped cross-process lock (stdlib only).

Two implementations are kept side by side so the probe can compare them:

* ``ProjectLock`` - an OS lock on ``<root>/.neutralino/lock``: ``fcntl.flock``
  on POSIX, ``msvcrt.locking`` on one byte on Windows. The kernel releases it
  when the holder dies, so a killed holder never leaves a stale lock. An owner
  record (``lock.owner``) is informational only (diagnostics in errors).
* ``ExclusiveFileLock`` - an ``O_CREAT | O_EXCL`` lock file with an owner
  record. Portable everywhere but survives a killed holder; it needs a stale
  check (PID liveness), which is racy (PID reuse) and not used by the engine.
"""

from __future__ import annotations

import contextlib
import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any

META_DIR = ".neutralino"


class LockTimeout(Exception):
    def __init__(self, path: Path, owner: dict[str, Any] | None) -> None:
        super().__init__(f"project lock {path} is held by another process")
        self.path = path
        self.owner = owner


def _owner_record() -> dict[str, Any]:
    return {"pid": os.getpid(), "host": socket.gethostname(), "acquired": time.time()}


def _read_owner(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return None


if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]

    LOCK_KIND = "msvcrt.locking"
else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)

    LOCK_KIND = "fcntl.flock"


class ProjectLock:
    """Exclusive, process-safe lock scoped to one project directory."""

    def __init__(self, root: Path, timeout: float = 10.0) -> None:
        meta = root / META_DIR
        meta.mkdir(exist_ok=True)
        self.path = meta / "lock"
        self.owner_path = meta / "lock.owner"
        self.timeout = timeout
        self._fd: int | None = None

    def acquire(self) -> None:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(self.path, flags, 0o644)
        deadline = time.monotonic() + self.timeout
        delay = 0.002
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                os.close(fd)
                raise LockTimeout(self.path, _read_owner(self.owner_path))
            time.sleep(delay)  # polled: neither API offers a portable timed wait
            delay = min(delay * 2, 0.05)
        self._fd = fd
        tmp = self.owner_path.with_name(f"lock.owner.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(_owner_record()), "utf-8")
        tmp.replace(self.owner_path)

    def release(self) -> None:
        if self._fd is None:
            return
        with contextlib.suppress(FileNotFoundError):
            self.owner_path.unlink()
        _unlock(self._fd)
        os.close(self._fd)
        self._fd = None

    def __enter__(self) -> ProjectLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":  # signal 0 does not exist there; probe a handle
        import ctypes

        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # pyright: ignore
        if not handle:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))  # pyright: ignore
        ctypes.windll.kernel32.CloseHandle(handle)  # pyright: ignore
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class ExclusiveFileLock:
    """Comparison only: O_EXCL lock file. ``break_stale`` enables a PID check."""

    def __init__(self, root: Path, timeout: float = 10.0, *, break_stale: bool = False) -> None:
        meta = root / META_DIR
        meta.mkdir(exist_ok=True)
        self.path = meta / "lock.excl"
        self.timeout = timeout
        self.break_stale = break_stale
        self.broke_stale = 0

    def acquire(self) -> None:
        deadline = time.monotonic() + self.timeout
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
        while True:
            try:
                fd = os.open(self.path, flags, 0o644)
            except FileExistsError:
                owner = _read_owner(self.path)
                if self.break_stale and owner and not _pid_alive(int(owner.get("pid", -1))):
                    # Racy by construction: two waiters can both decide it is stale.
                    with contextlib.suppress(FileNotFoundError):
                        self.path.unlink()
                    self.broke_stale += 1
                    continue
                if time.monotonic() >= deadline:
                    raise LockTimeout(self.path, owner) from None
                time.sleep(0.01)
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(json.dumps(_owner_record()))
            return

    def release(self) -> None:
        with contextlib.suppress(FileNotFoundError):
            self.path.unlink()

    def __enter__(self) -> ExclusiveFileLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()

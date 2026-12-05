"""F00-04 prototype: Windows ConPTY session (pywinpty 3.1.2) with explicit ownership.

Same interface as pty_session.PtySession (start/resize/write/read/aclose/wait).

* ConPTY backend only (no winpty agent). pywinpty hands output over as str
  (decoded UTF-8); it is re-encoded here, so the page receives UTF-8 bytes.
  ConPTY renders the console screen into VT sequences: the bytes are the
  terminal's view of the child, not the child's raw writes (by design of ConPTY).
* Read on pull: at most one blocking read in a worker thread, started by a
  consumer pull, then non-blocking reads to coalesce. An unconsumed stream stops reading, the
  ConPTY pipe fills and the child blocks: bounded memory.
* Ownership: the child is put in a Job object with KILL_ON_JOB_CLOSE right
  after spawn; children it starts later are in the job too. close() terminates
  the job (the child and everything it started), then drops the PTY.
  Limit: pywinpty cannot start the child suspended, so a process the child
  starts in its first microseconds, before the assignment, could escape.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes

import winpty

k32 = ctypes.WinDLL("kernel32", use_last_error=True)
k32.CreateJobObjectW.restype = wintypes.HANDLE
k32.OpenProcess.restype = wintypes.HANDLE
k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
k32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
k32.SetInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
]
k32.QueryInformationJobObject.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.c_void_p,
]
k32.CloseHandle.argtypes = [wintypes.HANDLE]
k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]


class _LIMIT(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION (x64)
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
        ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def pid_alive(pid: int) -> bool:
    h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    code = wintypes.DWORD()
    k32.GetExitCodeProcess(h, ctypes.byref(code))
    k32.CloseHandle(h)
    return code.value == 259  # STILL_ACTIVE


def job_members(job: int | None) -> list[int]:
    if not job:
        return []
    # JOBOBJECT_BASIC_PROCESS_ID_LIST: two DWORD counts, then ULONG_PTR ids. On x64
    # the two counts fill the first 8-byte slot: low half = assigned, high half = listed.
    raw = (ctypes.c_size_t * 257)()
    ok = k32.QueryInformationJobObject(job, 3, ctypes.byref(raw), ctypes.sizeof(raw), None)
    if not ok:
        return []
    listed = int(raw[0]) >> 32
    return [int(raw[1 + i]) for i in range(listed)]


class WinPtySession:
    def __init__(
        self, argv: list[str], *, cwd: str, env: dict[str, str], cols: int = 80, rows: int = 24
    ) -> None:
        self.argv, self.cwd, self.env = argv, cwd, env
        self.cols, self.rows = cols, rows
        self.pty: winpty.PTY | None = None
        self.job: int | None = None
        self.exit_code: int | None = None
        self.read_bytes = 0
        self.state = "CREATED"
        self._lock = threading.Lock()
        self._pending: asyncio.Future[bytes | None] | None = None

    @property
    def pid(self) -> int | None:
        return self.pty.pid if self.pty else None

    def start(self) -> None:
        self.state = "STARTING"
        pty = winpty.PTY(self.cols, self.rows, backend=winpty.Backend.ConPTY)
        env = "\0".join(f"{k}={v}" for k, v in self.env.items()) + "\0"
        cmdline = subprocess.list2cmdline(self.argv[1:])
        if not pty.spawn(self.argv[0], cmdline=cmdline, cwd=self.cwd, env=env):
            raise OSError(f"ConPTY spawn failed: {self.argv[0]}")
        self.pty = pty
        job = k32.CreateJobObjectW(None, None)
        info = _LIMIT(LimitFlags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        k32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info))
        h = k32.OpenProcess(0x0001 | 0x0100, False, pty.pid)  # TERMINATE | SET_QUOTA
        if not h or not k32.AssignProcessToJobObject(job, h):
            raise OSError(f"cannot put pid {pty.pid} in a job: {ctypes.get_last_error()}")
        k32.CloseHandle(h)
        self.job = job
        self.state = "RUNNING"

    def resize(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        if self.pty is not None:
            self.pty.set_size(cols, rows)

    def write(self, data: bytes) -> None:
        if self.pty is not None:
            self.pty.write(data.decode("utf-8", "replace"))

    def _read_blocking(self, limit: int) -> bytes | None:
        pty = self.pty
        if pty is None:
            return None
        first = pty.read(blocking=True)
        if not first:
            return None if not pty.isalive() else b""  # "" from close's cancel_io()
        buf = bytearray(first.encode("utf-8"))
        while len(buf) < limit:  # coalesce what is already there
            more = pty.read(blocking=False)
            if not more:
                break
            buf += more.encode("utf-8")
        return bytes(buf)

    async def read(self, limit: int, timeout: float) -> bytes | None:
        """Up to about ``limit`` bytes; b"" on timeout; None at EOF."""
        if self.pty is None:
            return None
        # At most one blocking read is outstanding. A timeout leaves it running and the
        # next pull takes its result: cancel_io() would leave the ConPTY pipe returning
        # "" at once on every later read (seen on Windows Server 2022, pywinpty 3.1.2),
        # so it is used only at close.
        task = self._pending
        if task is None:
            task = self._pending = asyncio.ensure_future(
                asyncio.to_thread(self._read_blocking, limit)
            )
        done, _ = await asyncio.wait({task}, timeout=timeout)
        if not done:
            return b""
        self._pending = None
        data = task.result()
        if data:
            self.read_bytes += len(data)
        return data

    async def wait(self) -> int:
        pty = self.pty
        assert pty is not None
        while pty.isalive():  # noqa: ASYNC110 - pywinpty exposes no exit handle to await
            await asyncio.sleep(0.05)
        self.exit_code = pty.get_exitstatus()
        self.state = "EXITED"
        return int(self.exit_code or 0)

    async def aclose(self, grace: float = 2.0) -> dict[str, object]:
        return await asyncio.to_thread(self.close, grace)

    def close(self, grace: float = 2.0) -> dict[str, object]:
        """Idempotent teardown; returns what was terminated (ownership evidence)."""
        with self._lock:
            if self.state == "CLOSED":
                return {"already": True}
            self.state = "CLOSING"
            report: dict[str, object] = {"job_members": job_members(self.job)}
            if self.job:
                k32.TerminateJobObject(self.job, 1)
            pty, self.pty = self.pty, None
            if pty is not None:
                with contextlib.suppress(
                    winpty.WinptyError
                ):  # "Element not found": no read pending
                    pty.cancel_io()
                del pty
            members: list[int] = report["job_members"]  # type: ignore[assignment]
            end = time.monotonic() + grace
            while any(pid_alive(p) for p in members) and time.monotonic() < end:
                time.sleep(0.02)
            report["left"] = [p for p in members if pid_alive(p)]
            if self.job:
                k32.CloseHandle(self.job)
                self.job = None
            self.state = "CLOSED"
            report["pid_os"] = os.getpid()
            return report

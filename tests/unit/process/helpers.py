"""Shared helpers of the process-session tests: event waits with deadlines and
/proc inspection (Linux)."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

from neutralino.process import ProcessSession, TerminalSession

PY = sys.executable
DEADLINE = 15.0  # generous: CI runners are loaded; every wait ends at its event


def wait_until(cond: Callable[[], bool], what: str, timeout: float = DEADLINE) -> None:
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() >= deadline:
            raise AssertionError(f"timed out after {timeout:g}s waiting for {what}")
        time.sleep(0.005)


def read_until(session: TerminalSession, needle: bytes, timeout: float = DEADLINE) -> bytes:
    """Terminal output up to and including ``needle`` (fails at the deadline or EOF)."""
    buf = b""
    deadline = time.monotonic() + timeout
    while needle not in buf:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"no {needle!r} within {timeout:g}s; got {buf[-2000:]!r}")
        data = session.read(timeout=remaining)
        if data is None:
            raise AssertionError(f"end of output before {needle!r}; got {buf[-2000:]!r}")
        buf += data
    return buf


def read_all_terminal(session: TerminalSession, timeout: float = DEADLINE) -> bytes:
    buf = b""
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"output did not end within {timeout:g}s; got {buf[-500:]!r}"
        data = session.read(timeout=remaining)
        if data is None:
            return buf
        buf += data


def read_all_pipes(session: ProcessSession, timeout: float = DEADLINE) -> dict[str, bytes]:
    out = {"stdout": b"", "stderr": b""}
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"output did not end within {timeout:g}s; got {out!r}"
        got = session.read(timeout=remaining)
        if got is None:
            return out
        out[got[0]] += got[1]


def proc_state(pid: int) -> str | None:
    """Linux process state letter, or None when the pid does not exist."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_bytes()
    except OSError:
        return None
    return stat.rsplit(b")", 1)[1].split()[0].decode()


def alive(pid: int) -> bool:
    state = proc_state(pid)
    return state is not None and state != "Z"


def children_of_self() -> set[int]:
    """Direct children of this process (all threads)."""
    out: set[int] = set()
    for task in Path("/proc/self/task").iterdir():
        try:
            text = (task / "children").read_text(encoding="ascii")
        except OSError:
            continue
        out.update(int(p) for p in text.split())
    return out


def open_fds() -> set[int]:
    return {int(n) for n in os.listdir("/proc/self/fd")}


# A program that starts a grandchild (sleeping), prints "PIDS <child> <grandchild>"
# and sleeps: the lifecycle tests check that close() ends both.
TREE = (
    "import os,subprocess,sys,time\n"
    "g=subprocess.Popen([sys.executable,'-c','import time; time.sleep(120)'])\n"
    "print('PIDS',os.getpid(),g.pid,flush=True)\n"
    "time.sleep(120)\n"
)


def parse_pids(output: bytes) -> tuple[int, int]:
    line = output.split(b"PIDS ", 1)[1].split(b"\n", 1)[0]
    child, grandchild = line.split()[:2]
    return int(child), int(grandchild)

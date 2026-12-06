"""F09-04 owned-process and descriptor leak checks for the Designer/MCP execution
surfaces: JobManager cancel and close, and the Designer preview (AppRun) stop.

The per-feature suites check that the process trees end (tests/unit/test_jobs.py,
tests/unit/designer/test_run.py); these add that nothing is left in *this*
process: no open descriptor, no child, no job thread. ProcessSession/TerminalSession
(PTY) and the SSE client have their own leak tests
(tests/integration/test_process_native.py, tests/unit/streaming/test_client.py)."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from neutralino.designer._run import AppRun
from neutralino.development.jobs import JobManager

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="/proc based leak checks")

PY = sys.executable
# leader + a grandchild that ignores SIGINT/SIGTERM, both holding the output pipes
TREE = (
    "import signal, subprocess, sys, time\n"
    "g = subprocess.Popen([sys.executable, '-c', "
    "'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
    "signal.signal(signal.SIGINT, signal.SIG_IGN); time.sleep(120)'])\n"
    "open('grandchild.pid', 'w').write(str(g.pid))\n"
    "print('ready', flush=True)\n"
    "time.sleep(120)\n"
)


def _until(fn: Callable[[], Any], what: str, timeout: float = 20.0) -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def _fds() -> set[int]:
    return {int(n) for n in os.listdir("/proc/self/fd")}


def _children() -> set[int]:
    out: set[int] = set()
    for task in Path("/proc/self/task").iterdir():
        try:
            out.update(int(p) for p in (task / "children").read_text("ascii").split())
        except OSError:
            continue
    return out


def _alive(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text("utf-8").split(")")[1].split()[0]
    except OSError:
        return False
    return state != "Z"


def _job_threads() -> set[threading.Thread]:
    return {t for t in threading.enumerate() if t.name.startswith(("job-", "designer-run"))}


def _grandchild(root: Path) -> int:
    return int(
        _until(
            lambda: (
                (root / "grandchild.pid").is_file() and (root / "grandchild.pid").read_text("utf-8")
            ),
            "grandchild pid",
        )
    )


def _baseline(tmp_path: Path) -> tuple[set[int], set[int]]:
    # warm up lazy imports and caches that open descriptors once
    m = JobManager(interpreter="current")
    m.wait(m.start("run", tmp_path, [PY, "-c", "pass"])["id"], 30)
    m.close()
    _until(lambda: not _job_threads(), "warm-up threads to end")
    return _fds(), _children()


def _clean_after(fds: set[int], children: set[int], pids: list[int]) -> None:
    _until(lambda: not any(_alive(p) for p in pids), "owned processes to end")
    _until(lambda: not _job_threads(), "job threads to end")
    _until(lambda: _children() <= children, "children to be reaped")
    _until(lambda: _fds() == fds, f"descriptors back to {sorted(fds)} (now {sorted(_fds())})")


@pytest.mark.parametrize("how", ["cancel", "close"])
def test_job_cancel_and_close_leave_no_descriptor_child_or_thread(tmp_path: Path, how: str) -> None:
    fds, children = _baseline(tmp_path)
    m = JobManager(interpreter="current", grace=0.5)
    roots = [tmp_path / f"p{i}" for i in range(3)]
    jobs: list[dict[str, Any]] = []
    for root in roots:
        root.mkdir()
        jobs.append(m.start("run", root, [PY, "-c", TREE]))
    pids = [j["pid"] for j in jobs] + [_grandchild(r) for r in roots]
    assert all(_alive(p) for p in pids)
    if how == "cancel":
        for j in jobs:
            assert m.cancel(j["id"])["status"] == "cancelled"
        m.close()
    else:
        m.close()
        assert all(m.get(j["id"])["exit_code"] is not None for j in jobs)
    _clean_after(fds, children, pids)


def test_preview_stop_leaves_no_descriptor_child_or_thread(tmp_path: Path) -> None:
    fds, children = _baseline(tmp_path)
    (tmp_path / "app.py").write_text(TREE, "utf-8")
    run = AppRun(interpreter="current", jobs=JobManager(interpreter="current", grace=0.5))
    try:
        pid = run.start(tmp_path, approved=True)["pid"]
        _until(lambda: "ready" in run.state()["log_tail"], "the app to start")
        pids = [pid, _grandchild(tmp_path)]
        assert run.stop()["exit_code"] is not None
    finally:
        run.close()
    assert run.state()["running"] is False
    _clean_after(fds, children, pids)

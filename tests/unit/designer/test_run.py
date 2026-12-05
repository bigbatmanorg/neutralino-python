"""Designer actual preview: an approved, owned child process and its window."""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

from neutralino.designer._run import AppRun, window_of_group
from neutralino.errors import RpcError

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX process groups")

# A "project" whose app starts a grandchild (as uv -> python -> runtime does),
# prints, and waits.
APP = """
import subprocess, sys, time
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
open("grandchild.pid", "w").write(str(child.pid))
print("app started", flush=True)
print("to stderr", file=sys.stderr, flush=True)
time.sleep(120)
"""


def _until(fn, what: str, timeout: float = 10.0):  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.02)
    raise AssertionError(f"timed out waiting for {what}")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    return not (stat.exists() and stat.read_text().split(")")[1].split()[0] == "Z")


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app.py").write_text(APP)
    return tmp_path


def test_run_needs_literal_approval_and_starts_nothing_without_it(project: Path) -> None:
    run = AppRun(interpreter="current")
    for bad in (None, False, "yes", 1):
        with pytest.raises(RpcError) as e:
            run.start(project, approved=bad)
        assert e.value.code == "NOT_ALLOWED"
    assert run.state() == {"running": False, "pid": None, "exit_code": None, "log_tail": ""}


def test_run_owns_the_whole_group_and_stop_ends_it(project: Path) -> None:
    run = AppRun(interpreter="current")
    pid = run.start(project, approved=True)["pid"]
    try:
        grandchild = int(
            _until(
                lambda: (
                    (project / "grandchild.pid").exists()
                    and (project / "grandchild.pid").read_text()
                ),
                "grandchild",
            )
        )
        _until(lambda: "app started" in run.state()["log_tail"], "log")
        st = run.state()
        assert st["running"] and st["pid"] == pid and "to stderr" in st["log_tail"]
        with pytest.raises(RpcError) as e:
            run.start(project, approved=True)
        assert e.value.code == "CONFLICT"
    finally:
        code = run.stop()["exit_code"]
    assert code is not None and code != 0
    _until(lambda: not _alive(grandchild), "the grandchild to end")
    assert run.state()["running"] is False


def test_exit_code_of_an_app_that_ends(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('bye'); raise SystemExit(3)")
    run = AppRun(interpreter="current")
    run.start(tmp_path, approved=True)
    _until(lambda: not run.state()["running"], "exit")
    st = run.state()
    assert st["exit_code"] == 3 and "bye" in st["log_tail"]
    assert run.stop()["exit_code"] == 3  # stopping an ended app is harmless


def test_log_tail_is_bounded(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('x' * 100_000)")
    run = AppRun(interpreter="current")
    run.start(tmp_path, approved=True)
    _until(lambda: not run.state()["running"], "exit")
    assert 0 < len(run.state()["log_tail"]) <= 8192


def test_uv_is_the_default_command(project: Path) -> None:
    assert AppRun().argv(project)[:2] == ["uv", "run"]
    assert AppRun(interpreter="current").argv(project) == [sys.executable, "app.py"]
    with pytest.raises(ValueError):
        AppRun(interpreter="other")


def test_screenshot_without_a_running_app(project: Path) -> None:
    with pytest.raises(RpcError) as e:
        AppRun(interpreter="current").screenshot()
    assert e.value.code == "NOT_FOUND"


def test_window_of_group_picks_only_the_groups_window(monkeypatch: pytest.MonkeyPatch) -> None:
    import neutralino.designer._run as mod

    windows = {"0x1": 111, "0x2": 222, "0x3": None}
    monkeypatch.setattr(mod, "_client_windows", lambda: list(windows))
    monkeypatch.setattr(mod, "_window_pid", lambda w: windows[w])
    monkeypatch.setattr(mod, "_pgid", lambda pid: {111: 50, 222: 77}[pid])
    assert window_of_group(77) == "0x2"
    assert window_of_group(99) is None

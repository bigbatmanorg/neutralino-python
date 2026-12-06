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


def test_a_run_job_and_the_preview_exclude_each_other(project: Path, tmp_path: Path) -> None:
    from neutralino.designer import DesignerService
    from neutralino.designer._tools import DesignerTools
    from neutralino.development.jobs import JobManager

    jobs = JobManager(interpreter="current", grace=1.0)
    run = AppRun(interpreter="current", jobs=jobs)
    try:
        job = jobs.start("run", project)  # a run job from the Jobs panel
        with pytest.raises(RpcError) as e:
            run.start(project, approved=True)
        assert e.value.code == "CONFLICT" and "run job" in e.value.message
        assert run.state()["running"] is False
        jobs.cancel(job["id"])
        run.start(project, approved=True)  # free again
        svc = DesignerService()
        svc.new(str(tmp_path / "design"), "D")
        tools = DesignerTools(svc, jobs)
        with pytest.raises(RpcError) as e:
            tools.job_start("run", True)  # and the reverse
        assert e.value.code == "CONFLICT"
    finally:
        jobs.close()


def test_exit_code_of_an_app_that_ends(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('bye'); raise SystemExit(3)")
    run = AppRun(interpreter="current")
    run.start(tmp_path, approved=True)
    _until(lambda: not run.state()["running"], "exit")
    st = run.state()
    assert st["exit_code"] == 3 and "bye" in st["log_tail"]
    assert run.stop()["exit_code"] == 3  # stopping an ended app is harmless


def test_stopping_an_ended_app_signals_no_process_group(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Once the child is reaped its pid can be reused by an unrelated group.
    (tmp_path / "app.py").write_text("raise SystemExit(0)")
    run = AppRun(interpreter="current")
    run.start(tmp_path, approved=True)
    _until(lambda: not run.state()["running"], "exit")
    sent: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: sent.append((pid, sig)))
    assert run.stop()["exit_code"] == 0
    run.close()
    assert sent == []


def test_log_tail_is_bounded(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("print('x' * 100_000)")
    run = AppRun(interpreter="current")
    run.start(tmp_path, approved=True)
    _until(lambda: not run.state()["running"], "exit")
    assert 0 < len(run.state()["log_tail"]) <= 8192


def test_a_chatty_app_keeps_no_unbounded_log(tmp_path: Path) -> None:
    # 20 MB of output: nothing is kept on disk and memory stays bounded.
    (tmp_path / "app.py").write_text(
        "import sys\nfor i in range(20_000):\n    sys.stdout.write('y' * 999 + '\\n')\nprint('END')\n"
    )
    run = AppRun(interpreter="current")
    run.start(tmp_path, approved=True)
    _until(lambda: not run.state()["running"], "exit", timeout=30)
    _until(lambda: "END" in run.state()["log_tail"], "the last line")
    assert run.buffered_bytes() <= 64 * 1024
    run.close()


def test_uv_is_the_default_command(project: Path) -> None:
    assert AppRun().argv(project)[:2] == ["uv", "run"]
    assert AppRun(interpreter="current").argv(project) == [sys.executable, "app.py"]
    with pytest.raises(ValueError):
        AppRun(interpreter="other")


def test_screenshot_without_a_running_app(project: Path) -> None:
    with pytest.raises(RpcError) as e:
        AppRun(interpreter="current").screenshot()
    assert e.value.code == "NOT_FOUND"


def test_window_of_the_childs_descendants(monkeypatch: pytest.MonkeyPatch) -> None:
    # The SDK starts the runtime in a new session (its own process group), so
    # the window's process is a descendant of the child, not in its group.
    import neutralino.designer._run as mod

    windows = {"0x1": 111, "0x2": 222, "0x3": None}
    parents = {222: 300, 300: 77, 111: 1, 77: 1}  # 77 -> 300 -> 222 (the runtime)
    monkeypatch.setattr(mod, "_top_windows", lambda: list(windows))
    monkeypatch.setattr(mod, "_window_pid", lambda w: windows[w])
    monkeypatch.setattr(mod, "_ppid", lambda pid: parents.get(pid))
    monkeypatch.setattr(mod, "_geometry", lambda w: None)  # none viewable: the first one
    assert window_of_group(77) == "0x2"
    assert window_of_group(99) is None


def test_a_covered_app_window_is_not_captured(monkeypatch: pytest.MonkeyPatch) -> None:
    # import -window reads screen pixels: another window over the app would
    # end up in the image, so the screenshot is refused instead.
    import neutralino.designer._run as mod

    geo = {"0xa": (0, 0, 900, 400), "0xb": (100, 100, 300, 300), "0xc": (2000, 0, 50, 50)}
    monkeypatch.setattr(mod, "_stacking", lambda: ["0xa", "0xc", "0xb"])  # bottom to top
    monkeypatch.setattr(mod, "_geometry", lambda w: geo[w])
    assert mod.covering_windows("0xa") == ["0xb"]  # pyright: ignore[reportPrivateUsage]
    assert mod.covering_windows("0xb") == []
    monkeypatch.setattr(mod, "_stacking", lambda: ["0xb", "0xc", "0xa"])
    assert mod.covering_windows("0xa") == []


def test_the_apps_main_window_is_its_largest_viewable_one(monkeypatch: pytest.MonkeyPatch) -> None:
    # Without a window manager the root's children come bottom to top: a small
    # helper window of the runtime can come before the app window (seen on CI).
    import neutralino.designer._run as mod

    windows = {"0x1": 222, "0x2": 222, "0x3": 222, "0x4": 999}
    geo = {"0x1": (0, 0, 10, 10), "0x2": (0, 0, 800, 600), "0x3": None, "0x4": (0, 0, 2000, 2000)}
    parents = {222: 77, 77: 1, 999: 1}
    monkeypatch.setattr(mod, "_top_windows", lambda: list(windows))
    monkeypatch.setattr(mod, "_window_pid", lambda w: windows[w])
    monkeypatch.setattr(mod, "_ppid", lambda pid: parents.get(pid))
    monkeypatch.setattr(mod, "_geometry", lambda w: geo[w])
    assert window_of_group(77) == "0x2"  # not the 10x10 helper, not unmapped, not another app


def test_the_apps_own_windows_do_not_cover_it(monkeypatch: pytest.MonkeyPatch) -> None:
    # A popup or helper window of the same app above its window is part of what
    # the app shows; only other programs' windows refuse the capture.
    import neutralino.designer._run as mod

    geo = {"0xa": (0, 0, 900, 400), "0xb": (0, 0, 10, 10), "0xc": (50, 50, 100, 100)}
    monkeypatch.setattr(mod, "_stacking", lambda: ["0xa", "0xb", "0xc"])
    monkeypatch.setattr(mod, "_geometry", lambda w: geo[w])
    assert mod.covering_windows("0xa", ignore={"0xa", "0xb"}) == ["0xc"]
    assert mod.covering_windows("0xa", ignore={"0xa", "0xb", "0xc"}) == []


def test_top_windows_without_a_window_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    import neutralino.designer._run as mod

    out = {
        ("-root", "_NET_CLIENT_LIST"): "_NET_CLIENT_LIST:  no such atom on any window.\n",
    }
    monkeypatch.setattr(mod, "_xprop", lambda *a: out[a])
    monkeypatch.setattr(
        mod,
        "_xwininfo_children",
        lambda: (
            '  2 children:\n     0x400001 "app": ()  900x380+0+0  +0+0\n     0x600002 (has no name): ()\n'
        ),
    )
    assert mod._top_windows() == ["0x400001", "0x600002"]  # pyright: ignore[reportPrivateUsage]
    out[("-root", "_NET_CLIENT_LIST")] = "_NET_CLIENT_LIST(WINDOW): window id # 0xa, 0xb\n"
    assert mod._top_windows() == ["0xa", "0xb"]  # pyright: ignore[reportPrivateUsage]


def test_ppid_reads_proc() -> None:
    import neutralino.designer._run as mod

    assert mod._ppid(os.getpid()) == os.getppid()  # pyright: ignore[reportPrivateUsage]
    assert mod._ppid(2**22 + 12345) is None  # pyright: ignore[reportPrivateUsage]

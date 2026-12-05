"""Windows: ConPTY sessions, pipe sessions and Job ownership (WIN-PROC-001,
TERM-CONPTY-001). Most tests need Windows and are skipped elsewhere; the
dispatch of ``development.processes`` to the Job and the missing-pywinpty
message are checked on every platform."""

from __future__ import annotations

import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from neutralino.development import processes
from neutralino.process import (
    ExitInfo,
    ProcessError,
    ProcessSession,
    ProcessState,
    TerminalSession,
    _windows,
)
from tests.unit.process.helpers import PY, TREE, parse_pids, read_all_pipes, wait_until

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="Windows only: ConPTY, Job objects and CTRL_BREAK"
)


def _read_until(s: TerminalSession, needle: bytes, timeout: float = 30.0) -> bytes:
    buf = b""
    deadline = time.monotonic() + timeout
    while needle not in buf:
        remaining = deadline - time.monotonic()
        assert remaining > 0, f"no {needle!r}; got {buf[-2000:]!r}"
        data = s.read(timeout=remaining)
        assert data is not None, f"end before {needle!r}; got {buf[-2000:]!r}"
        buf += data
    return buf


# --------------------------------------------------------- every platform
def test_missing_pywinpty_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "winpty", None)  # import winpty -> ImportError
    with pytest.raises(ProcessError, match=r'pip install "neutralino-python\[terminal\]"'):
        _windows._winpty()


class _FakeJob:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def terminate(self, code: int = 1) -> None:
        self.calls.append("terminate")

    def close(self) -> None:
        self.calls.append("close")

    def release(self) -> None:
        self.calls.append("release")


@pytest.fixture
def sleeper(tmp_path: Path) -> Iterator[subprocess.Popen[bytes]]:
    proc = subprocess.Popen([PY, "-c", "import time; time.sleep(120)"], cwd=tmp_path)
    yield proc
    proc.kill()
    proc.wait()


def test_terminate_and_kill_go_to_the_job_when_there_is_one(
    sleeper: subprocess.Popen[bytes],
) -> None:
    job = _FakeJob()
    processes._JOBS[sleeper] = job  # type: ignore[assignment]
    processes._terminate(sleeper)
    processes._kill(sleeper)
    assert job.calls == ["terminate", "terminate"]
    assert sleeper.poll() is None  # the (fake) job was used, not TerminateProcess
    processes._close_job(sleeper, kill=False)
    assert job.calls[-1] == "release" and sleeper not in processes._JOBS


def test_stop_group_closes_the_job_and_kills_what_is_left(
    sleeper: subprocess.Popen[bytes],
) -> None:
    job = _FakeJob()
    processes._JOBS[sleeper] = job  # type: ignore[assignment]
    sleeper.kill()
    sleeper.wait()
    processes.stop_group(sleeper, grace=1.0)
    assert job.calls == ["close"] and sleeper not in processes._JOBS


def test_run_app_releases_the_job_after_a_normal_exit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    jobs: list[_FakeJob] = []
    real_spawn = processes._spawn_app

    def spawn(argv: list[str], cwd: Path, env: dict[str, str] | None) -> subprocess.Popen[bytes]:
        proc = real_spawn(argv, cwd, env)
        jobs.append(_FakeJob())
        processes._JOBS[proc] = jobs[-1]  # type: ignore[assignment]
        return proc

    monkeypatch.setattr(processes, "_spawn_app", spawn)
    assert processes.run_app([PY, "-c", "raise SystemExit(3)"], tmp_path) == 3
    assert jobs[0].calls == ["release"]


# ---------------------------------------------------------------- Windows
def _pid_gone(pid: int) -> bool:
    return not _windows.pid_alive(pid)


@windows_only
def test_conpty_echo(tmp_path: Path) -> None:
    with TerminalSession([PY, "-c", "print('HELLO-' + 'CONPTY')"], cwd=tmp_path) as s:
        s.start()
        _read_until(s, b"HELLO-CONPTY")
        assert s.wait(timeout=30) == ExitInfo("exited", 0)


@windows_only
def test_conpty_input_is_echoed_by_an_interactive_program(tmp_path: Path) -> None:
    code = "line = input('READY> '); print('GOT-' + line.upper())"
    with TerminalSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        _read_until(s, b"READY> ")
        s.write("abc\r")
        _read_until(s, b"GOT-ABC")


@windows_only
def test_conpty_resize(tmp_path: Path) -> None:
    code = (
        "import os\n"
        "print('SIZE %d %d' % tuple(os.get_terminal_size()), flush=True)\n"
        "input()\n"
        "print('SIZE %d %d' % tuple(os.get_terminal_size()), flush=True)\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path, cols=100, rows=30) as s:
        s.start()
        _read_until(s, b"SIZE 100 30")
        s.resize(120, 40)
        s.write("\r")
        _read_until(s, b"SIZE 120 40")


@windows_only
def test_conpty_ctrl_c_interrupts_python(tmp_path: Path) -> None:
    code = (
        "import time\n"
        "print('LOOP', flush=True)\n"
        "try:\n"
        "    while True: time.sleep(0.01)\n"
        "except KeyboardInterrupt:\n"
        "    print('INTERRUPTED', flush=True)\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        _read_until(s, b"LOOP")
        s.interrupt()
        _read_until(s, b"INTERRUPTED")
        info = s.wait(timeout=30)
        assert info is not None and info.reason == "exited"


@windows_only
def test_conpty_ctrl_c_works_when_this_process_ignores_ctrl_c(tmp_path: Path) -> None:
    """An app started by `neutralino run` (CREATE_NEW_PROCESS_GROUP) or over SSH
    ignores Ctrl+C, and children inherit that flag: the terminal's program must
    still get Ctrl+C, and the app's own flag must be left as it was."""
    import ctypes

    from neutralino.process import _windows

    k32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    original = _windows.ctrl_c_ignored()
    assert original is not None  # readable on 64-bit Windows
    k32.SetConsoleCtrlHandler(None, True)
    try:
        assert _windows.ctrl_c_ignored() is True
        test_conpty_ctrl_c_interrupts_python(tmp_path)
        assert _windows.ctrl_c_ignored() is True  # restored after the spawn
    finally:
        k32.SetConsoleCtrlHandler(None, bool(original))


@windows_only
def test_conpty_close_kills_child_grandchild_and_host(tmp_path: Path) -> None:
    s = TerminalSession([PY, "-c", TREE], cwd=tmp_path)
    s.start()
    out = _read_until(s, b"PIDS")
    while b"\n" not in out.split(b"PIDS", 1)[1]:
        out += _read_until(s, b"\n")
    # with a venv, s.pid is the python.exe launcher and "child" the interpreter it started
    child, grandchild = parse_pids(out.replace(b"\r", b""))
    backend = s._backend
    assert isinstance(backend, _windows.ConPtyBackend)
    assert backend.job is not None and child in backend.job.pids()
    assert grandchild in backend.job.pids()  # started later: inside the Job
    hosts = list(backend.hosts)
    assert hosts, "the ConPTY host process was not found and put in the Job"
    info = s.close()
    assert info.reason == "cancelled" and s.state is ProcessState.CLOSED
    for pid in (child, grandchild, *hosts):
        wait_until(lambda pid=pid: _pid_gone(pid), f"process {pid} to end")
    assert s.close() is info


@windows_only
def test_missing_pywinpty_fails_the_terminal_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "winpty", None)
    s = TerminalSession([PY, "-c", "pass"], cwd=tmp_path)
    with pytest.raises(ProcessError, match="neutralino-python\\[terminal\\]"):
        s.start()
    assert s.state is ProcessState.FAILED and s.exit is not None and s.exit.reason == "failed"


@windows_only
def test_pipe_session_job_kills_grandchild(tmp_path: Path) -> None:
    s = ProcessSession([PY, "-c", TREE], cwd=tmp_path)
    s.start()
    out = b""
    while b"\n" not in out:
        got = s.read(timeout=30)
        assert got is not None
        out += got[1]
    child, grandchild = parse_pids(out.replace(b"\r", b""))
    backend = s._backend
    assert isinstance(backend, _windows.PipeBackend) and backend.job is not None
    assert {child, grandchild} <= set(backend.job.pids())
    s.close()
    for pid in (child, grandchild):
        wait_until(lambda pid=pid: _pid_gone(pid), f"process {pid} to end")


@windows_only
def test_pipe_session_streams_and_ctrl_break(tmp_path: Path) -> None:
    # Windows: the program runs on its own hidden console and interrupt() raises
    # a real Ctrl+C there, so Python sees KeyboardInterrupt, as with SIGINT.
    code = (
        "import sys,time\n"
        "sys.stderr.write('ERR\\n'); sys.stderr.flush()\n"
        "print('LOOP', flush=True)\n"
        "try:\n"
        "    time.sleep(120)\n"
        "except KeyboardInterrupt:\n"
        "    print('INTERRUPTED', flush=True)\n"
    )
    with ProcessSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        got = s.read(timeout=30)
        assert got is not None
        seen = {got[0]: got[1]}
        while b"LOOP" not in seen.get("stdout", b""):
            got = s.read(timeout=30)
            assert got is not None
            seen[got[0]] = seen.get(got[0], b"") + got[1]
        s.interrupt()
        rest = read_all_pipes(s)
        assert b"INTERRUPTED" in rest["stdout"]
        assert b"ERR" in seen.get("stderr", b"") + rest["stderr"]


@windows_only
def test_development_stop_group_kills_the_app_tree(tmp_path: Path) -> None:
    out = tmp_path / "pids.txt"
    code = TREE.replace(
        "print('PIDS',os.getpid(),g.pid,flush=True)",
        f"open({str(out)!r},'wb').write(b'PIDS %d %d\\n' % (os.getpid(), g.pid))",
    )
    proc = processes.spawn([PY, "-c", code], tmp_path, None)
    assert proc in processes._JOBS
    wait_until(lambda: out.exists() and out.read_text(encoding="utf-8").endswith("\n"), "pids")
    child, grandchild = parse_pids(out.read_bytes())
    processes.stop_group(proc, grace=1.0)
    for pid in (child, grandchild):
        wait_until(lambda pid=pid: _pid_gone(pid), f"process {pid} to end")
    assert proc not in processes._JOBS

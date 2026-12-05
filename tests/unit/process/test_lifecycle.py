"""Session lifecycle shared by TerminalSession and ProcessSession (POSIX):
states, exit reasons, startup failures, close semantics, lazy import."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from neutralino.process import (
    ExitInfo,
    ProcessError,
    ProcessSession,
    ProcessState,
    TerminalSession,
)
from tests.unit.process.helpers import (
    PY,
    TREE,
    alive,
    children_of_self,
    parse_pids,
    read_all_pipes,
    read_all_terminal,
    read_until,
    wait_until,
)

linux_only = pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="uses /proc to observe processes (Linux)"
)

Kind = type[TerminalSession] | type[ProcessSession]
KINDS = [TerminalSession, ProcessSession]


def _read_text(session: TerminalSession | ProcessSession) -> bytes:
    if isinstance(session, TerminalSession):
        return read_all_terminal(session)
    out = read_all_pipes(session)
    return out["stdout"] + out["stderr"]


# ------------------------------------------------------------------ validation
@pytest.mark.parametrize("kind", KINDS)
def test_argv_must_be_a_list_not_a_command_string(kind: Kind, tmp_path: Path) -> None:
    with pytest.raises(ProcessError, match=r"list of strings.*no shell"):
        kind("echo hi", cwd=tmp_path)  # type: ignore[arg-type]
    with pytest.raises(ProcessError, match="non-empty"):
        kind([], cwd=tmp_path)
    with pytest.raises(ProcessError, match="non-empty"):
        kind(["echo", 1], cwd=tmp_path)  # type: ignore[list-item]


def test_bad_parameters_are_refused(tmp_path: Path) -> None:
    with pytest.raises(ProcessError, match="cols"):
        TerminalSession(["true"], cwd=tmp_path, cols=0)
    with pytest.raises(ProcessError, match="rows"):
        TerminalSession(["true"], cwd=tmp_path, rows=1001)
    with pytest.raises(ProcessError, match="start_timeout"):
        ProcessSession(["true"], cwd=tmp_path, start_timeout=0)
    with pytest.raises(ProcessError, match="read_chunk"):
        ProcessSession(["true"], cwd=tmp_path, read_chunk=10)
    with pytest.raises(ProcessError, match="env entry"):
        ProcessSession(["true"], cwd=tmp_path, env={"A=B": "x"})
    with pytest.raises(ProcessError, match="cwd"):
        ProcessSession(["true"], cwd=None)  # type: ignore[arg-type]


@pytest.mark.parametrize("kind", KINDS)
def test_nothing_runs_before_start(kind: Kind, tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    s = kind([PY, "-c", f"open({str(marker)!r}, 'wb').close()"], cwd=tmp_path)
    assert s.state is ProcessState.CREATED and s.pid is None and s.exit is None
    with pytest.raises(ProcessError, match="call start"):
        s.read(timeout=0)
    with pytest.raises(ProcessError, match="call start"):
        s.write(b"x")
    with pytest.raises(ProcessError, match="call start"):
        s.wait(0)
    info = s.close()
    assert info.reason == "cancelled" and s.state is ProcessState.CLOSED
    assert not marker.exists()
    with pytest.raises(ProcessError, match="once"):
        s.start()


# ---------------------------------------------------------- startup failures
@pytest.mark.parametrize("kind", KINDS)
def test_missing_executable_is_a_clear_error(kind: Kind, tmp_path: Path) -> None:
    s = kind(["no-such-program-f02a"], cwd=tmp_path)
    with pytest.raises(ProcessError) as e:
        s.start()
    msg = str(e.value)
    assert "no-such-program-f02a" in msg and "not found" in msg and "full path" in msg
    assert s.state is ProcessState.FAILED
    assert s.exit == ExitInfo("failed", None, msg)
    assert s.read(timeout=0) is None
    assert s.wait(0) == s.exit
    assert s.close() == s.exit and s.state is ProcessState.CLOSED


@pytest.mark.parametrize("kind", KINDS)
def test_missing_or_bad_cwd_is_a_clear_error(kind: Kind, tmp_path: Path) -> None:
    s = kind([PY, "-c", "pass"], cwd=tmp_path / "missing")
    with pytest.raises(ProcessError, match=r"working directory .* does not exist; create it"):
        s.start()
    assert s.exit is not None and s.exit.reason == "failed"
    afile = tmp_path / "file"
    afile.write_text("x", encoding="utf-8")
    s = kind([PY, "-c", "pass"], cwd=afile)
    with pytest.raises(ProcessError, match="is not a directory"):
        s.start()


@linux_only
@pytest.mark.parametrize("kind", KINDS)
def test_not_executable_is_a_clear_error(kind: Kind, tmp_path: Path) -> None:
    prog = tmp_path / "prog"
    prog.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    prog.chmod(0o644)
    s = kind([str(prog)], cwd=tmp_path)
    with pytest.raises(ProcessError, match=r"permission denied.*permissions"):
        s.start()


@linux_only
@pytest.mark.parametrize("kind", KINDS)
def test_argv_is_passed_verbatim_without_a_shell(kind: Kind, tmp_path: Path) -> None:
    args = ["$HOME", "a b", "`id`", "; rm -rf x", "*"]
    code = "import sys; print(repr(sys.argv[1:]))"
    with kind([PY, "-c", code, *args], cwd=tmp_path) as s:
        s.start()
        out = _read_text(s)
    assert repr(args).encode() in out


@linux_only
def test_start_timeout_kills_the_starting_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neutralino.process import _posix  # POSIX only: imports fcntl

    # A helper that never reaches exec: the start must give up at the deadline.
    monkeypatch.setattr(_posix, "_HELPER", "import time\ntime.sleep(60)\n")
    before = children_of_self()
    s = TerminalSession(["true"], cwd=tmp_path, start_timeout=0.3)
    with pytest.raises(ProcessError, match="did not start within the start timeout"):
        s.start()
    assert s.state is ProcessState.FAILED
    assert s.exit is not None and s.exit.reason == "timeout" and s.exit.returncode is None
    assert children_of_self() <= before  # the helper was killed and reaped


@linux_only
def test_frozen_application_fallback_still_gives_a_controlling_terminal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neutralino.process import _posix  # POSIX only: imports fcntl

    monkeypatch.setattr(_posix, "_helper_prefix", lambda: None)
    code = "import os; print('TTY', os.isatty(0), os.tcgetpgrp(0) == os.getpgrp())"
    with TerminalSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        assert b"TTY True True" in read_all_terminal(s)
    with TerminalSession(["no-such-program-f02a"], cwd=tmp_path) as s:
        with pytest.raises(ProcessError, match="not found"):
            s.start()


# -------------------------------------------------------------- exit reasons
@linux_only
@pytest.mark.parametrize("kind", KINDS)
def test_exited_reason_and_last_bytes_before_exit(kind: Kind, tmp_path: Path) -> None:
    code = "import sys; sys.stdout.write('x' * 100000 + 'LAST'); sys.stdout.flush(); sys.exit(7)"
    with kind([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        # The program cannot end before most of its output was taken (bounded queue).
        out = b""
        while True:
            got = s.read(timeout=15)
            if got is None:
                break
            out += got if isinstance(got, bytes) else got[1]
            if s.exit is not None:
                # exit is set: every byte is already in the session, no reader is left
                assert all(not t.is_alive() for t in s._readers)
                break
        out += _read_text(s)
        info = s.wait(timeout=15)
        assert info == ExitInfo("exited", 7)
        assert s.state is ProcessState.EXITED
        assert out.endswith(b"LAST") and out.count(b"x") == 100000
        assert s.read(timeout=0) is None
    assert s.state is ProcessState.CLOSED and s.exit == ExitInfo("exited", 7)


@linux_only
@pytest.mark.parametrize("kind", KINDS)
def test_cancelled_reason_kills_child_and_grandchild(kind: Kind, tmp_path: Path) -> None:
    s = kind([PY, "-c", TREE], cwd=tmp_path)
    s.start()
    if isinstance(s, TerminalSession):
        out = read_until(s, b"PIDS")
        while b"\n" not in out.split(b"PIDS", 1)[1]:
            out += read_until(s, b"\n")
    else:
        out = b""
        while b"\n" not in out:
            got = s.read(timeout=15)
            assert got is not None
            out += got[1]
    child, grandchild = parse_pids(out)
    assert child == s.pid and alive(child) and alive(grandchild)
    info = s.close(grace=2.0)
    assert info.reason == "cancelled"
    assert info.returncode is not None and info.returncode < 0  # ended by a signal
    assert not alive(child) and not alive(grandchild)
    if sys.platform != "win32":
        from neutralino.process import _posix

        assert _posix.session_members(child) == []
    assert s.state is ProcessState.CLOSED
    assert s.close() is info  # idempotent
    assert s.read(timeout=0) is None
    with pytest.raises(ProcessError):
        s.write(b"x")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX backend")
@pytest.mark.parametrize("kind", KINDS)
def test_without_os_waitid_exit_and_close_still_work(
    kind: Kind, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # CI on macOS: Python < 3.13 has no os.waitid there (F02A CI run 47576860735).
    monkeypatch.delattr(os, "waitid", raising=False)  # already absent there
    with kind([PY, "-c", "print('done')"], cwd=tmp_path) as s:
        s.start()
        assert b"done" in _read_text(s)
        assert s.wait(timeout=15) == ExitInfo("exited", 0)
    s = kind([PY, "-c", TREE], cwd=tmp_path)
    s.start()
    child, grandchild = parse_pids(_read_until_pids(s))
    info = s.close(grace=2.0)
    assert info.reason == "cancelled"
    wait_until(lambda: not alive(child) and not alive(grandchild), "the tree to end")


def _read_until_pids(s: TerminalSession | ProcessSession) -> bytes:
    out = b""
    while b"PIDS" not in out or b"\n" not in out.split(b"PIDS", 1)[1]:
        if isinstance(s, TerminalSession):
            got: bytes | None = s.read(timeout=15)
        else:
            pair = s.read(timeout=15)
            got = None if pair is None else pair[1]
        assert got is not None, out
        out += got
    return out.replace(b"\r", b"")


@linux_only
def test_close_escalates_to_sigkill_for_a_program_ignoring_sigterm_and_sighup(
    tmp_path: Path,
) -> None:
    code = (
        "import signal,time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "signal.signal(signal.SIGHUP, signal.SIG_IGN)\n"
        "print('READY', flush=True)\n"
        "time.sleep(120)\n"
    )
    s = TerminalSession([PY, "-c", code], cwd=tmp_path)
    s.start()
    read_until(s, b"READY")
    pid = s.pid
    assert pid is not None
    info = s.close(grace=0.2)
    assert info == ExitInfo("cancelled", -signal.SIGKILL)
    assert not alive(pid)


@linux_only
def test_exit_is_reported_while_a_background_process_holds_the_stream(tmp_path: Path) -> None:
    # sh exits at once; the sleep it left in the background keeps stdout open.
    s = ProcessSession(["sh", "-c", "sleep 120 & echo $!; echo done"], cwd=tmp_path)
    s.start()
    out = b""
    while b"done" not in out:
        got = s.read(timeout=15)
        assert got is not None
        out += got[1]
    background = int(out.split()[0])
    info = s.wait(timeout=15)
    assert info == ExitInfo("exited", 0)
    assert s.read(timeout=5) is None
    assert alive(background)  # still running: the session does not kill on exit...
    s.close()
    assert not alive(background)  # ...but close() ends everything in the session
    assert s.exit == ExitInfo("exited", 0)


@linux_only
@pytest.mark.parametrize("kind", KINDS)
def test_with_block_closes(kind: Kind, tmp_path: Path) -> None:
    with kind(["sleep", "120"], cwd=tmp_path) as s:
        s.start()
        pid = s.pid
        assert pid is not None and alive(pid)
    assert not alive(pid)
    assert s.state is ProcessState.CLOSED
    assert s.exit is not None and s.exit.reason == "cancelled"


@linux_only
def test_concurrent_close_calls_return_one_result(tmp_path: Path) -> None:
    s = TerminalSession(["sleep", "120"], cwd=tmp_path)
    s.start()
    results: list[ExitInfo] = []
    threads = [
        threading.Thread(target=lambda: results.append(s.close()), daemon=True) for _ in range(4)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(15)
    assert len(results) == 4 and all(r is results[0] for r in results)


@linux_only
def test_wait_timeout_and_close_from_another_thread_ends_a_blocked_read(
    tmp_path: Path,
) -> None:
    s = ProcessSession(["sleep", "120"], cwd=tmp_path)
    s.start()
    assert s.wait(timeout=0.05) is None
    assert s.read(timeout=0.01) == ("stdout", b"")
    got: list[object] = []
    reader = threading.Thread(target=lambda: got.append(s.read(timeout=None)), daemon=True)
    reader.start()
    s.close()
    reader.join(15)
    assert got == [None]


@linux_only
def test_live_sessions_are_closed_at_interpreter_exit(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "from neutralino.process import TerminalSession\n"
        f"s = TerminalSession(['sleep', '120'], cwd={str(tmp_path)!r})\n"
        "s.start()\n"
        "print(s.pid, flush=True)\n"
    )
    out = subprocess.run(
        [PY, "-c", code], capture_output=True, encoding="utf-8", timeout=30, check=True
    ).stdout
    pid = int(out.split()[0])
    wait_until(lambda: not alive(pid), "the session's program to end with its owner")


# ------------------------------------------------------------------- import
def test_ui_import_does_not_load_the_process_layer() -> None:
    proc = subprocess.run(
        [PY, "-X", "importtime", "-c", "import neutralino, neutralino.ui"],
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=True,
        env={**os.environ, "PYTHONWARNINGS": "ignore"},
    )
    modules = {
        line.rsplit("|", 1)[1].strip()
        for line in proc.stderr.splitlines()
        if line.startswith("import time:") and "|" in line
    }
    assert "neutralino.ui" in modules  # the measurement saw the import
    loaded = {m for m in modules if m.split(".")[0] in {"pty", "termios", "winpty"}}
    loaded |= {m for m in modules if m.startswith("neutralino.process")}
    assert loaded == set()

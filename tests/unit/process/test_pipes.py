"""ProcessSession on POSIX: separate stdout and stderr pipes, stdin, EOF."""

from __future__ import annotations

import ast
import os
import sys
import threading
from pathlib import Path

import pytest

from neutralino.process import ExitInfo, ProcessError, ProcessSession
from tests.unit.process.helpers import PY, read_all_pipes

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX pipes (Windows: own tests)")


def test_stdout_and_stderr_stay_separate_and_ordered(tmp_path: Path) -> None:
    code = (
        "import sys\n"
        "for i in range(2000):\n"
        "    sys.stdout.write(f'out{i}\\n'); sys.stdout.flush()\n"
        "    sys.stderr.write(f'err{i}\\n'); sys.stderr.flush()\n"
    )
    with ProcessSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        out = read_all_pipes(s)
        # end of output does not imply the exit: a program may close its streams first
        assert s.wait(timeout=15) == ExitInfo("exited", 0)
    assert out["stdout"] == "".join(f"out{i}\n" for i in range(2000)).encode()
    assert out["stderr"] == "".join(f"err{i}\n" for i in range(2000)).encode()


def test_stdin_write_then_eof(tmp_path: Path) -> None:
    lines = [f"line {i} é\n" for i in range(500)]
    with ProcessSession(["cat"], cwd=tmp_path) as s:
        s.start()
        for line in lines:
            s.write(line)  # str: UTF-8
        s.write(b"raw\x00bytes\n")
        s.close_stdin()
        with pytest.raises(ProcessError, match="closed"):
            s.write(b"late")
        out = read_all_pipes(s)
        assert s.wait(timeout=15) == ExitInfo("exited", 0)
    assert out == {"stdout": "".join(lines).encode() + b"raw\x00bytes\n", "stderr": b""}


def test_write_after_close_stdin_names_the_closed_input_also_once_the_program_ended(
    tmp_path: Path,
) -> None:
    # cat ends at end of input: the late write must still say why it is refused
    with ProcessSession(["cat"], cwd=tmp_path) as s:
        s.start()
        s.close_stdin()
        assert s.wait(timeout=15) == ExitInfo("exited", 0)
        with pytest.raises(ProcessError, match="standard input is closed"):
            s.write(b"late")


def test_large_stdin_while_reading_output_does_not_deadlock(tmp_path: Path) -> None:
    payload = os.urandom(3 << 20)
    with ProcessSession(["cat"], cwd=tmp_path) as s:
        s.start()
        writer = threading.Thread(target=lambda: (s.write(payload), s.close_stdin()), daemon=True)
        writer.start()
        out = read_all_pipes(s, timeout=60)
        writer.join(15)
    assert out["stdout"] == payload


def test_without_stdin_the_program_reads_eof(tmp_path: Path) -> None:
    code = "import sys; print('IN', repr(sys.stdin.read()))"
    with ProcessSession([PY, "-c", code], cwd=tmp_path, stdin=False) as s:
        s.start()
        with pytest.raises(ProcessError, match="stdin=False"):
            s.write(b"x")
        with pytest.raises(ProcessError, match="stdin=False"):
            s.close_stdin()
        assert read_all_pipes(s)["stdout"] == b"IN ''\n"


def test_env_mapping_replaces_the_environment(tmp_path: Path) -> None:
    code = "import os; print(sorted(os.environ))"
    env = {"ONLY_THIS": "1", "PATH": os.environ.get("PATH", "")}
    with ProcessSession([PY, "-I", "-c", code], cwd=tmp_path, env=env) as s:
        s.start()
        out = read_all_pipes(s)["stdout"]
    names = ast.literal_eval(out.decode())
    assert "ONLY_THIS" in names and "HOME" not in names


def test_cwd_is_used(tmp_path: Path) -> None:
    with ProcessSession([PY, "-c", "import os; print(os.getcwd())"], cwd=tmp_path) as s:
        s.start()
        assert read_all_pipes(s)["stdout"].strip() == str(tmp_path.resolve()).encode()


def test_interrupt_sends_sigint(tmp_path: Path) -> None:
    code = (
        "import time\n"
        "try:\n"  # LOOP is printed inside the try: a SIGINT right after it is caught
        "    print('LOOP', flush=True)\n"
        "    time.sleep(120)\n"
        "except KeyboardInterrupt:\n"
        "    print('INTERRUPTED', flush=True)\n"
    )
    with ProcessSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        got = s.read(timeout=15)
        assert got == ("stdout", b"LOOP\n")
        s.interrupt()
        assert read_all_pipes(s)["stdout"] == b"INTERRUPTED\n"
        assert s.wait(timeout=15) == ExitInfo("exited", 0)


def test_write_to_a_program_that_closed_its_input(tmp_path: Path) -> None:
    code = "import os,time; os.close(0); print('CLOSED', flush=True); time.sleep(120)"
    with ProcessSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        assert s.read(timeout=15) == ("stdout", b"CLOSED\n")
        with pytest.raises(ProcessError, match="no longer reads"):
            s.write(b"x" * 100)

"""TerminalSession on POSIX: a real pseudo-terminal for the program."""

from __future__ import annotations

import os
import shutil
import signal
import sys
from pathlib import Path

import pytest

from neutralino.process import ExitInfo, ProcessError, TerminalSession
from tests.unit.process.helpers import PY, read_all_terminal, read_until

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX PTY (Windows: ConPTY tests)")


def test_child_sees_a_terminal_on_all_three_streams(tmp_path: Path) -> None:
    code = (
        "import os,sys\n"
        "print('TTY', os.isatty(0), os.isatty(1), os.isatty(2), "
        "os.getsid(0) == os.getpid(), os.tcgetpgrp(0) == os.getpgrp(), os.environ['TERM'])\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        out = read_all_terminal(s)
    assert b"TTY True True True True True xterm-256color" in out


def test_term_from_the_given_environment_is_kept(tmp_path: Path) -> None:
    env = {"PATH": os.environ.get("PATH", ""), "TERM": "vt100", "ONLY": "1"}
    code = "import os; print(sorted(k for k in os.environ if k in ('TERM','ONLY','HOME')), os.environ['TERM'])"
    with TerminalSession([PY, "-c", code], cwd=tmp_path, env=env) as s:
        s.start()
        out = read_all_terminal(s)
    assert b"['ONLY', 'TERM'] vt100" in out


def test_size_at_start_and_after_resize_with_sigwinch(tmp_path: Path) -> None:
    code = (
        "import os,signal,sys\n"
        "def show(*a):\n"
        "    c,r=os.get_terminal_size(0)\n"
        "    print('SIZE',c,r,flush=True)\n"
        "signal.signal(signal.SIGWINCH, show)\n"
        "show()\n"
        "sys.stdin.readline()\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path, cols=100, rows=30) as s:
        s.start()
        read_until(s, b"SIZE 100 30")
        s.resize(132, 43)
        read_until(s, b"SIZE 132 43")
        assert (s.cols, s.rows) == (132, 43)
        with pytest.raises(ProcessError, match="cols"):
            s.resize(0, 10)
        s.write("\n")
        assert s.wait(timeout=15) == ExitInfo("exited", 0)


def test_stty_size_reflects_cols_rows_and_resize(tmp_path: Path) -> None:
    if shutil.which("stty") is None:
        pytest.skip("stty is not installed")
    with TerminalSession(
        ["sh", "-c", "stty size; read x; stty size"], cwd=tmp_path, cols=91, rows=27
    ) as s:
        s.start()
        read_until(s, b"27 91")
        s.resize(120, 40)
        s.write(b"\n")
        assert b"40 120" in read_all_terminal(s)


def test_ctrl_c_interrupts_a_running_sleep(tmp_path: Path) -> None:
    with TerminalSession(["sleep", "120"], cwd=tmp_path) as s:
        s.start()
        s.interrupt()
        assert s.wait(timeout=15) == ExitInfo("exited", -signal.SIGINT)


def test_ctrl_c_byte_interrupts_a_python_loop(tmp_path: Path) -> None:
    code = (
        "import time\n"
        "try:\n"  # LOOP is printed inside the try: a Ctrl-C right after it is caught
        "    print('LOOP', flush=True)\n"
        "    while True: time.sleep(0.01)\n"
        "except KeyboardInterrupt:\n"
        "    print('INTERRUPTED', flush=True)\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        read_until(s, b"LOOP")
        s.write(b"\x03")
        read_until(s, b"INTERRUPTED")
        assert s.wait(timeout=15) == ExitInfo("exited", 0)


def test_interactive_shell_runs_a_command(tmp_path: Path) -> None:
    shell = shutil.which("bash")
    argv = [shell, "--norc", "--noprofile", "-i"] if shell else ["sh", "-i"]
    env = {"PATH": os.environ.get("PATH", ""), "PS1": "PROMPT> ", "HOME": str(tmp_path)}
    with TerminalSession(argv, cwd=tmp_path, env=env) as s:
        s.start()
        read_until(s, b"PROMPT> ")
        s.write("echo $((6*7))-$PWD\n")
        # the echo of the typed line shows "$((6*7))"; only the shell's output has 42
        result = f"42-{tmp_path}".encode()
        out = read_until(s, result)
        if b"PROMPT> " not in out.split(result, 1)[1]:
            read_until(s, b"PROMPT> ")
        s.write("exit 5\n")
        assert s.wait(timeout=15) == ExitInfo("exited", 5)


def test_raw_mode_program_gets_single_keys_and_utf8(tmp_path: Path) -> None:
    code = (
        "import os,sys,tty\n"
        "tty.setraw(0)\n"
        "os.write(1, b'RAW\\r\\n')\n"
        "got = b''\n"
        "while len(got) < 3:\n"
        "    got += os.read(0, 3 - len(got))\n"
        "os.write(1, b'GOT ' + got.hex().encode() + b'\\r\\n')\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path) as s:
        s.start()
        read_until(s, b"RAW")
        s.write("x")  # no newline: raw mode delivers it at once
        s.write("é")  # UTF-8: c3 a9
        out = read_all_terminal(s)
    assert b"GOT 78c3a9" in out
    assert b"x" not in out.split(b"GOT")[0]  # raw mode: no echo


def test_curses_program_draws_and_reads_a_key(tmp_path: Path) -> None:
    pytest.importorskip("curses")
    code = (
        "import curses\n"
        "def main(w):\n"
        "    w.addstr(5, 10, 'HELLO-CURSES')\n"
        "    w.refresh()\n"
        "    return w.getch()\n"
        "print('KEY', curses.wrapper(main), flush=True)\n"
    )
    with TerminalSession([PY, "-c", code], cwd=tmp_path, cols=80, rows=24) as s:
        s.start()
        screen = read_until(s, b"HELLO-CURSES")
        assert b"\x1b[" in screen  # cursor addressing, not plain lines
        s.write(b"q")
        out = read_all_terminal(s)
        assert b"KEY 113" in out
        assert s.wait(timeout=15) == ExitInfo("exited", 0)


def test_read_returns_empty_on_timeout_and_none_at_end(tmp_path: Path) -> None:
    with TerminalSession(
        [PY, "-c", "import sys; sys.stdin.readline(); print('BYE')"], cwd=tmp_path
    ) as s:
        s.start()
        assert s.read(timeout=0.05) == b""  # the program waits for input: nothing to read
        s.write(b"\n")
        assert b"BYE" in read_all_terminal(s)
        assert s.read(timeout=0) is None


def test_write_after_exit_is_refused(tmp_path: Path) -> None:
    with TerminalSession(["true"], cwd=tmp_path) as s:
        s.start()
        read_all_terminal(s)
        assert s.wait(timeout=15) == ExitInfo("exited", 0)
        with pytest.raises(ProcessError, match="exited"):
            s.write(b"x")
        s.interrupt()  # nothing to interrupt: no error

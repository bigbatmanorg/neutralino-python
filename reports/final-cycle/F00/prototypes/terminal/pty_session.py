"""F00-04 prototype: POSIX PTY session (Linux) with explicit ownership.

* No shell string, no preexec_fn, no fork in this (threaded) process: the child
  is started by subprocess as a tiny helper interpreter that calls
  os.login_tty(0) (setsid + TIOCSCTTY + dup2) and execs argv. The child is then
  a session leader whose controlling terminal is our PTY: Ctrl+C (\\x03) reaches
  the foreground process group through the line discipline, SIGWINCH on resize.
* Reads happen only when the consumer asks (read()), so an unconsumed stream
  stops reading and the kernel PTY buffer blocks the child: bounded memory.
* close(): hang up (close master), SIGTERM then SIGKILL to every process whose
  session id is the child's (our session only; nothing else is ever signalled).
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import fcntl
import os
import signal
import struct
import subprocess
import sys
import termios
from pathlib import Path

HELPER = "import os,sys\nos.login_tty(0)\nos.execvp(sys.argv[1],sys.argv[1:])\n"


def session_members(sid: int, proc: Path = Path("/proc")) -> list[int]:
    out = []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if int(fields[3]) == sid:  # field 6 (session) after pid/comm/state/ppid/pgrp
            out.append(int(d.name))
    return out


class PtySession:
    def __init__(
        self, argv: list[str], *, cwd: str, env: dict[str, str], cols: int = 80, rows: int = 24
    ) -> None:
        self.argv, self.cwd, self.env = argv, cwd, env
        self.cols, self.rows = cols, rows
        self.master = -1
        self.proc: subprocess.Popen[bytes] | None = None
        self.exit_code: int | None = None
        self.read_bytes = 0
        self.state = "CREATED"

    def start(self) -> None:
        self.state = "STARTING"
        master, slave = os.openpty()
        try:
            self._winsize(slave)
            self.proc = subprocess.Popen(
                [sys.executable, "-I", "-c", HELPER, *self.argv],
                stdin=slave,
                stdout=slave,
                stderr=slave,
                cwd=self.cwd,
                env=self.env,
                close_fds=True,
            )
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)
        os.set_blocking(master, False)
        self.master = master
        self.state = "RUNNING"

    def _winsize(self, fd: int) -> None:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.rows, self.cols, 0, 0))

    def resize(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        if self.master >= 0:
            self._winsize(self.master)  # the kernel sends SIGWINCH to the foreground group

    def write(self, data: bytes) -> None:
        view = memoryview(data)
        while view:
            try:
                n = os.write(self.master, view)
            except BlockingIOError:
                import select

                select.select([], [self.master], [], 1.0)
                continue
            view = view[n:]

    async def read(self, limit: int, timeout: float) -> bytes | None:
        """Up to ``limit`` bytes; b"" on timeout (no data); None at EOF (child side closed).

        After the first readable event, drains what is already buffered (up to
        ``limit``) so one transport item carries many small PTY reads."""
        if self.master < 0:
            return None
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[None] = loop.create_future()
        self._pending = fut
        fd = self.master
        loop.add_reader(fd, lambda: fut.done() or fut.set_result(None))
        try:
            await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            return b""
        finally:
            loop.remove_reader(fd)
            self._pending = None
        if self.master < 0:
            return None
        buf = bytearray()
        while len(buf) < limit:
            try:
                data = os.read(self.master, limit - len(buf))
            except BlockingIOError:
                break
            except OSError as e:  # Linux reports EIO once every slave fd is closed
                if e.errno == errno.EIO:
                    if buf:
                        break
                    return None
                raise
            if not data:
                if buf:
                    break
                return None
            buf += data
        self.read_bytes += len(buf)
        return bytes(buf)

    async def aclose(self, grace: float = 2.0) -> dict[str, object]:
        """Close from the event loop: wake a pending read and unregister the fd
        on the loop BEFORE the fd is closed (a closed, still-registered fd number
        could be reused by another file)."""
        fut = getattr(self, "_pending", None)
        if fut is not None and not fut.done():
            fut.set_result(None)
            await asyncio.sleep(0)  # let read() run its finally: remove_reader
        if self.master >= 0:
            asyncio.get_running_loop().remove_reader(self.master)
        return await asyncio.to_thread(self.close, grace)

    async def wait(self) -> int:
        assert self.proc is not None
        self.exit_code = await asyncio.to_thread(self.proc.wait)
        self.state = "EXITED"
        return self.exit_code

    def close(self, grace: float = 2.0) -> dict[str, object]:
        """Idempotent teardown; returns what was signalled (ownership evidence)."""
        if self.state == "CLOSED":
            return {"already": True}
        self.state = "CLOSING"
        report: dict[str, object] = {}
        if self.master >= 0:
            with contextlib.suppress(OSError):
                os.close(self.master)  # hangup: SIGHUP to the session's foreground group
            self.master = -1
        if self.proc is not None:
            sid = self.proc.pid
            members = session_members(sid)
            report["session_members"] = members
            for sig in (signal.SIGTERM, signal.SIGKILL):
                for pid in session_members(sid):
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(pid, sig)
                try:
                    self.proc.wait(timeout=grace)
                except subprocess.TimeoutExpired:
                    continue
                if not session_members(sid):
                    break
            report["left"] = session_members(sid)
            report["exit"] = self.proc.returncode
        self.state = "CLOSED"
        return report

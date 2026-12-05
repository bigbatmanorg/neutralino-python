"""POSIX backends: pseudo-terminal (``openpty`` + ``login_tty``) and pipes.

Ownership: every program runs as the leader of a new session. Teardown signals
the processes of that session only (Linux: ``/proc/<pid>/stat`` field 6;
elsewhere the leader's process group). The leader is not reaped before
teardown ends (``waitid(WNOWAIT)`` reports its exit), so its pid, which is the
session id, cannot be reused by an unrelated process in the meantime.
Python before 3.13 on macOS has no ``os.waitid``: there the leader is reaped
when it exits; its id stays reserved only while other processes are in its
group, so a teardown after every member ended could, in a very small window,
signal a new group that reused the id.
A process that leaves the session (``setsid``, daemons) is out of reach.
"""

from __future__ import annotations

import contextlib
import errno
import fcntl
import os
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
from collections.abc import Callable
from pathlib import Path

from ._core import (
    Backend,
    OutputQueue,
    ProcessError,
    ReaderFn,
    StartFailure,
    Stream,
    oserror_message,
)

# Runs in the child, in a fresh single-threaded interpreter (no Python code
# between fork and exec in this, possibly threaded, process): makes the PTY the
# controlling terminal of a new session (setsid + TIOCSCTTY + dup2), then execs
# the program. A failure is reported through the status pipe; a successful exec
# closes it (close-on-exec).
_HELPER = (
    "import os,sys\n"
    "w=int(sys.argv[1])\n"
    "s='tty'\n"
    "try:\n"
    " os.login_tty(0)\n"
    " os.set_inheritable(w,False)\n"
    " s='exec'\n"
    " os.execvp(sys.argv[2],sys.argv[2:])\n"
    "except OSError as e:\n"
    " os.write(w,('%s:%d:%s'%(s,e.errno or 0,e.strerror or e)).encode('utf-8','replace'))\n"
    "os._exit(127)\n"
)
_KILL_WAIT = 5.0  # after SIGKILL: the kernel ends the processes promptly
_POLL_GONE = 0.01


def _helper_prefix() -> list[str] | None:
    """The helper interpreter command, or None where it cannot run (a frozen
    application's ``sys.executable`` is the application itself)."""
    exe = sys.executable
    if getattr(sys, "frozen", False) or not exe or not os.access(exe, os.X_OK):
        return None
    return [exe, "-I", "-S", "-c", _HELPER]


def _acquire_ctty() -> None:  # preexec fallback for frozen applications
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)


_PROC = Path("/proc")


def session_members(sid: int) -> list[int] | None:
    """Live (non-zombie) processes whose session id is ``sid``; None without /proc."""
    if not (_PROC / "self" / "stat").exists():
        return None
    me = os.getpid()
    out: list[int] = []
    try:
        entries = list(_PROC.iterdir())
    except OSError:
        return None
    for d in entries:
        if not d.name.isdigit():
            continue
        try:
            fields = (d / "stat").read_bytes().rsplit(b")", 1)[1].split()
        except (OSError, IndexError):
            continue  # ended while listed
        # after "pid (comm)": state ppid pgrp session ...
        if len(fields) > 3 and int(fields[3]) == sid and fields[0] != b"Z":
            pid = int(d.name)
            if pid != me:
                out.append(pid)
    return out


def _signal_session(sid: int, sig: signal.Signals) -> None:
    members = session_members(sid)
    if members is None:
        with contextlib.suppress(OSError):
            os.killpg(sid, sig)
        return
    for pid in members:
        with contextlib.suppress(OSError):
            os.kill(pid, sig)


def _session_gone(sid: int, proc: subprocess.Popen[bytes], timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        members = session_members(sid)
        if members is None:  # no /proc: the leader's own state is all we know
            members = [] if _leader_exited(proc) else [sid]
        if not members:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(_POLL_GONE)


def _leader_exited(proc: subprocess.Popen[bytes]) -> bool:
    if proc.returncode is not None:
        return True
    if not hasattr(os, "waitid"):  # macOS before Python 3.13: reap (see the module doc)
        return proc.poll() is not None
    try:
        info = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
    except ChildProcessError:
        return True
    return info is not None


def _status_to_returncode(info: os.waitid_result) -> int:
    if info.si_code == os.CLD_EXITED:
        return info.si_status
    return -info.si_status  # killed or dumped: the signal, negative as in subprocess


def read_fd(fd: int, stop_r: int, queue: OutputQueue, stream: Stream, chunk: int) -> None:
    """Reader thread body: read ``fd`` while the queue has room, until EOF
    (EIO on a PTY master once no process holds the terminal) or a stop."""
    poller = select.poll()
    poller.register(fd, select.POLLIN)
    poller.register(stop_r, select.POLLIN)
    while queue.reserve(chunk):
        try:
            ready = dict(poller.poll())
            if stop_r in ready:
                queue.release(chunk)
                return
            data = os.read(fd, chunk)
        except BlockingIOError:
            queue.release(chunk)
            continue
        except OSError as e:
            queue.release(chunk)
            if e.errno == errno.EIO:
                return  # PTY: every slave side is closed
            raise
        except BaseException:
            queue.release(chunk)
            raise
        queue.put(stream, data, chunk)
        if not data:
            return


class _PosixBackend(Backend):
    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str] | None, chunk: int) -> None:
        self.argv = argv
        self.cwd = cwd
        self.env = env
        self.chunk = chunk
        self.proc: subprocess.Popen[bytes] | None = None
        self._stop_r = -1
        self._stop_w = -1
        self._stopped = False
        self._stop_lock = threading.Lock()
        self._write_lock = threading.Lock()  # one write() at a time: input order
        self._io_lock = threading.Lock()  # brief: fd lifetime (never held while blocking)

    def _open_stop_pipe(self) -> None:
        self._stop_r, self._stop_w = os.pipe()

    def _close_stop_pipe(self) -> None:
        for fd in (self._stop_r, self._stop_w):
            if fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(fd)
        self._stop_r = self._stop_w = -1

    def wait_child(self) -> int:
        proc = self.proc
        assert proc is not None
        if not hasattr(os, "waitid"):  # macOS before Python 3.13: reap (see the module doc)
            return proc.wait()
        try:
            while True:
                try:
                    info = os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOWAIT)
                except InterruptedError:
                    continue
                if info is not None:
                    return _status_to_returncode(info)
        except ChildProcessError:  # already reaped (by teardown)
            return proc.wait()

    def abort_readers(self) -> None:
        self._signal_stop()

    def _signal_stop(self) -> None:
        with self._stop_lock:
            if not self._stopped and self._stop_w >= 0:
                self._stopped = True
                with contextlib.suppress(OSError):
                    os.write(self._stop_w, b"x")  # level-triggered: stays readable

    def _write_fd(self, get_fd: Callable[[], int], data: bytes, what: str) -> None:
        """Write everything, waiting while the program does not read; ends with
        ``ProcessError`` when the session stops. Teardown signals the stop pipe
        before it closes ``fd``, and every write checks the stop under the fd
        lock, so a closed (or reused) descriptor number is never written."""
        view = memoryview(data)
        with self._write_lock:
            while view:
                with self._io_lock:
                    fd, stop_r = get_fd(), self._stop_r
                    if fd < 0 or self._stopped:
                        raise ProcessError(
                            f"write(): the {what} is closed; the program no longer reads it"
                        )
                poller = select.poll()
                poller.register(fd, select.POLLOUT)
                poller.register(stop_r, select.POLLIN)
                poller.poll(500)  # bounded: the checks below run at least this often
                with self._io_lock:
                    if self._stopped or get_fd() != fd:
                        raise ProcessError(
                            f"write(): the {what} was closed (the session is closing, "
                            "the program ended or the input was closed)"
                        )
                    try:
                        n = os.write(fd, view)
                    except BlockingIOError:
                        continue
                    except OSError as e:
                        if e.errno in (errno.EPIPE, errno.EIO, errno.EBADF):
                            raise ProcessError(
                                f"write(): the program no longer reads its {what} "
                                "(it ended or closed it)"
                            ) from None
                        raise
                view = view[n:]

    def _kill_session(self, grace: float, *, hangup_done: bool) -> int | None:
        proc = self.proc
        if proc is None:
            return None
        sid = proc.pid
        steps: list[signal.Signals | None] = [signal.SIGTERM, signal.SIGKILL]
        if hangup_done:
            steps.insert(0, None)
        for sig in steps:
            if sig is not None:
                _signal_session(sid, sig)
            if _session_gone(sid, proc, _KILL_WAIT if sig is signal.SIGKILL else grace):
                break
        try:
            return proc.wait(_KILL_WAIT)  # reaps the leader: only now may its pid be reused
        except subprocess.TimeoutExpired:
            return None

    def interrupt(self) -> None:
        raise NotImplementedError

    def resize(self, cols: int, rows: int) -> None:
        raise NotImplementedError

    def close_input(self) -> None:
        raise NotImplementedError


def _winsize(fd: int, cols: int, rows: int) -> None:
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


def _pty_env(env: dict[str, str] | None) -> dict[str, str]:
    out = dict(os.environ if env is None else env)
    out.setdefault("TERM", "xterm-256color")  # what the page's emulator (xterm.js) understands
    return out


class PtyBackend(_PosixBackend):
    """The program's stdin, stdout and stderr are the slave side of a new PTY,
    which is its controlling terminal: Ctrl+C reaches the foreground process
    group through the line discipline, a resize sends SIGWINCH."""

    def __init__(
        self,
        argv: list[str],
        cwd: Path,
        env: dict[str, str] | None,
        chunk: int,
        cols: int,
        rows: int,
    ) -> None:
        super().__init__(argv, cwd, env, chunk)
        self.cols = cols
        self.rows = rows
        self.master = -1

    def spawn(self, deadline: float) -> None:
        master, slave = os.openpty()
        status_r, status_w = os.pipe()
        prefix = _helper_prefix()
        try:
            _winsize(slave, self.cols, self.rows)
            if prefix is not None:
                argv = [*prefix, str(status_w), *self.argv]
                self.proc = subprocess.Popen(
                    argv,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    cwd=self.cwd,
                    env=_pty_env(self.env),
                    close_fds=True,
                    pass_fds=(status_w,),
                )
            else:
                self.proc = subprocess.Popen(
                    self.argv,
                    stdin=slave,
                    stdout=slave,
                    stderr=slave,
                    cwd=self.cwd,
                    env=_pty_env(self.env),
                    close_fds=True,
                    start_new_session=True,
                    preexec_fn=_acquire_ctty,
                )
        except OSError as e:
            os.close(master)
            os.close(status_r)
            raise StartFailure("failed", oserror_message(self.argv[0], e)) from None
        finally:
            os.close(slave)
            os.close(status_w)
        try:
            if prefix is not None:
                self._await_exec(status_r, deadline)
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(status_r)
        os.set_blocking(master, False)
        self.master = master
        self.pid = self.proc.pid
        self._open_stop_pipe()

    def _await_exec(self, status_r: int, deadline: float) -> None:
        proc = self.proc
        assert proc is not None
        report = b""
        poller = select.poll()
        poller.register(status_r, select.POLLIN)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not poller.poll(max(1, int(remaining * 1000))):
                if time.monotonic() < deadline:
                    continue
                self._abandon(proc)
                raise StartFailure(
                    "timeout",
                    f"cannot start {self.argv[0]!r}: the program did not start within the "
                    "start timeout; the system may be overloaded; raise start_timeout or "
                    "check the program",
                )
            data = os.read(status_r, 4096)
            if not data:
                break
            report += data
        if not report:
            return  # exec succeeded: the status pipe was closed by close-on-exec
        self._abandon(proc)
        stage, _, rest = report.decode("utf-8", "replace").partition(":")
        code, _, text = rest.partition(":")
        err = OSError(int(code) if code.isdigit() else 0, text)
        if stage == "exec":
            raise StartFailure("failed", oserror_message(self.argv[0], err))
        raise StartFailure(
            "failed",
            f"cannot start {self.argv[0]!r}: the terminal could not be attached ({text}); "
            "this system's pseudo-terminal support may be restricted",
        )

    @staticmethod
    def _abandon(proc: subprocess.Popen[bytes]) -> None:
        with contextlib.suppress(OSError):
            proc.kill()
        proc.wait()

    def readers(self) -> list[tuple[str, ReaderFn]]:
        master, stop_r, chunk = self.master, self._stop_r, self.chunk

        def run(queue: OutputQueue) -> None:
            read_fd(master, stop_r, queue, "pty", chunk)

        return [("pty", run)]

    def write(self, data: bytes) -> None:
        self._write_fd(lambda: self.master, data, "terminal input")

    def interrupt(self) -> None:
        self.write(b"\x03")  # the line discipline turns it into SIGINT (ISIG)

    def resize(self, cols: int, rows: int) -> None:
        with self._io_lock:  # never held while blocking: a stuck write() does not delay this
            self.cols, self.rows = cols, rows
            if self.master >= 0:
                _winsize(self.master, cols, rows)  # the kernel sends SIGWINCH

    def terminate_tree(self, grace: float) -> int | None:
        self._signal_stop()
        with self._io_lock:
            if self.master >= 0:
                os.close(self.master)  # hangup: SIGHUP to the session
                self.master = -1
        return self._kill_session(grace, hangup_done=True)

    def release(self) -> None:
        with self._io_lock:
            if self.master >= 0:
                os.close(self.master)
                self.master = -1
            self._close_stop_pipe()


class PipeBackend(_PosixBackend):
    """stdout and stderr are separate pipes; stdin is a pipe or /dev/null."""

    def __init__(
        self,
        argv: list[str],
        cwd: Path,
        env: dict[str, str] | None,
        chunk: int,
        stdin: bool,
    ) -> None:
        super().__init__(argv, cwd, env, chunk)
        self.use_stdin = stdin
        self.stdin_fd = -1

    def spawn(self, deadline: float) -> None:
        try:
            proc = subprocess.Popen(
                self.argv,
                stdin=subprocess.PIPE if self.use_stdin else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=self.cwd,
                env=self.env,
                close_fds=True,
                start_new_session=True,
            )
        except OSError as e:
            raise StartFailure("failed", oserror_message(self.argv[0], e)) from None
        self.proc = proc
        self.pid = proc.pid
        if proc.stdin is not None:
            self.stdin_fd = proc.stdin.fileno()
            os.set_blocking(self.stdin_fd, False)
        self._open_stop_pipe()

    def readers(self) -> list[tuple[str, ReaderFn]]:
        proc = self.proc
        assert proc is not None and proc.stdout is not None and proc.stderr is not None
        stop_r, chunk = self._stop_r, self.chunk
        out: list[tuple[str, ReaderFn]] = []
        for name, fd in (("stdout", proc.stdout.fileno()), ("stderr", proc.stderr.fileno())):
            stream: Stream = "stdout" if name == "stdout" else "stderr"

            def run(queue: OutputQueue, fd: int = fd, stream: Stream = stream) -> None:
                read_fd(fd, stop_r, queue, stream, chunk)

            out.append((name, run))
        return out

    def write(self, data: bytes) -> None:
        if not self.use_stdin:
            raise ProcessError("write(): this session was created with stdin=False")
        self._write_fd(lambda: self.stdin_fd, data, "standard input")

    def close_input(self) -> None:
        with self._io_lock:
            self._close_stdin()

    def _close_stdin(self) -> None:
        proc = self.proc
        if proc is not None and proc.stdin is not None and self.stdin_fd >= 0:
            with contextlib.suppress(OSError):
                proc.stdin.close()
            self.stdin_fd = -1

    def interrupt(self) -> None:
        proc = self.proc
        if proc is not None and not _leader_exited(proc):
            with contextlib.suppress(OSError):
                os.killpg(proc.pid, signal.SIGINT)

    def resize(self, cols: int, rows: int) -> None:
        raise ProcessError("resize(): a pipe session has no terminal size")

    def terminate_tree(self, grace: float) -> int | None:
        self._signal_stop()
        with self._io_lock:
            self._close_stdin()
        return self._kill_session(grace, hangup_done=False)

    def release(self) -> None:
        with self._io_lock:
            self._close_stdin()
            proc = self.proc
            if proc is not None:
                for f in (proc.stdout, proc.stderr):
                    if f is not None:
                        with contextlib.suppress(OSError):
                            f.close()
            self._close_stop_pipe()

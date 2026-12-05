"""Shared lifecycle of process sessions: states, exit information, the bounded
output queue and the session base class. Platform code lives in ``_posix`` and
``_windows`` and is imported only when a session starts."""

from __future__ import annotations

import atexit
import collections
import enum
import os
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, NoReturn, Self, cast

from ..errors import NeutralinoError

Stream = Literal["stdout", "stderr", "pty"]

# After the program exited, output that still arrives is collected until the
# streams end. When a process the program started keeps a stream open and
# nothing arrives for this long, the session stops reading and reports the exit.
_DRAIN_SECONDS = 1.0
_QUEUE_ITEMS = 64
_QUEUE_CHUNKS = 4  # queue capacity in bytes = _QUEUE_CHUNKS * read_chunk


class ProcessError(NeutralinoError):
    """A process session could not be started or used; the message says what
    failed, why, and what to do."""


class ProcessState(enum.Enum):
    CREATED = "created"
    STARTING = "starting"
    RUNNING = "running"
    EXITED = "exited"
    FAILED = "failed"
    CLOSED = "closed"


@dataclass(frozen=True)
class ExitInfo:
    """How a session ended.

    ``reason``: ``exited`` (the program ended by itself), ``cancelled`` (closed
    while it ran), ``timeout`` (it did not start in time), ``failed`` (it could
    not be started). ``returncode``: the program's status; on POSIX a negative
    value is the signal that ended it, as in ``subprocess``.
    """

    reason: Literal["exited", "cancelled", "timeout", "failed"]
    returncode: int | None
    message: str = ""


class StartFailure(Exception):
    """Raised by a backend's ``spawn``; becomes ``ProcessError`` and ``ExitInfo``."""

    def __init__(self, reason: Literal["timeout", "failed"], message: str) -> None:
        super().__init__(message)
        self.reason: Literal["timeout", "failed"] = reason
        self.message = message


class Timeout:
    pass


TIMEOUT = Timeout()


class OutputQueue:
    """Bounded in bytes and items, filled by reader threads, emptied by the consumer.

    A reader *reserves* room before it reads from the OS, so a full queue stops
    the reader, the OS buffer fills and the child blocks: nothing is dropped and
    memory stays bounded (``peak_bytes`` <= ``max_bytes``).
    """

    def __init__(self, max_bytes: int, max_items: int) -> None:
        self.max_bytes = max_bytes
        self.max_items = max_items
        self.peak_bytes = 0
        self._cond = threading.Condition()
        self._items: collections.deque[tuple[Stream, bytes]] = collections.deque()
        self._bytes = 0
        self._reserved = 0
        self._reservations = 0
        self._producers = 0
        self._closed = False
        self._waiting_room = 0
        self._last_activity = time.monotonic()

    @property
    def queued_bytes(self) -> int:
        with self._cond:
            return self._bytes

    def add_producers(self, n: int) -> None:
        with self._cond:
            self._producers += n

    def producer_done(self) -> None:
        with self._cond:
            self._producers -= 1
            self._cond.notify_all()

    def reserve(self, n: int) -> bool:
        """Wait for room for ``n`` more bytes; False once the queue is closed."""
        with self._cond:
            self._waiting_room += 1
            try:
                while not self._closed and (
                    self._bytes + self._reserved + n > self.max_bytes
                    or len(self._items) + self._reservations >= self.max_items
                ):
                    self._cond.wait()
            finally:
                self._waiting_room -= 1
                self._cond.notify_all()  # wait_finished_or_idle re-evaluates "waiting for room"
            if self._closed:
                return False
            self._reserved += n
            self._reservations += 1
            self._last_activity = time.monotonic()
            return True

    def release(self, n: int) -> None:
        with self._cond:
            self._reserved -= n
            self._reservations -= 1
            self._cond.notify_all()

    def put(self, stream: Stream, data: bytes, reserved: int) -> None:
        """Queue ``data`` (at most ``reserved`` bytes) in place of its reservation."""
        assert len(data) <= reserved
        with self._cond:
            self._reserved -= reserved
            self._reservations -= 1
            if not self._closed and data:
                self._items.append((stream, data))
                self._bytes += len(data)
                self.peak_bytes = max(self.peak_bytes, self._bytes + self._reserved)
            self._last_activity = time.monotonic()
            self._cond.notify_all()

    def get(self, timeout: float | None, limit: int) -> tuple[Stream, bytes] | Timeout | None:
        """The next item, merged with following items of the same stream up to
        ``limit`` bytes; ``TIMEOUT``; or None once everything was delivered."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while not self._items:
                if self._closed or self._producers <= 0:
                    return None
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return TIMEOUT
                self._cond.wait(remaining)
            stream, data = self._items.popleft()
            parts = [data]
            size = len(data)
            while self._items and self._items[0][0] == stream:
                nxt = self._items[0][1]
                if size + len(nxt) > limit:
                    break
                self._items.popleft()
                parts.append(nxt)
                size += len(nxt)
            self._bytes -= size
            self._cond.notify_all()
            return stream, b"".join(parts)

    def wait_finished_or_idle(self, idle: float) -> bool:
        """True when every producer ended (or the queue was closed); False when no
        producer made progress for ``idle`` seconds while none waited for room
        (a reader blocked by a slow consumer is never idle)."""
        with self._cond:
            while True:
                if self._closed or self._producers <= 0:
                    return True
                if self._waiting_room:
                    self._cond.wait()
                    continue
                remaining = self._last_activity + idle - time.monotonic()
                if remaining <= 0:
                    return False
                self._cond.wait(remaining)

    def close(self) -> None:
        """Discard queued output and wake every waiter (cancellation)."""
        with self._cond:
            self._closed = True
            self._items.clear()
            self._bytes = 0
            self._cond.notify_all()


ReaderFn = Callable[[OutputQueue], None]


class Backend:
    """Platform part of a session (POSIX PTY, POSIX pipes, ConPTY, Windows pipes)."""

    pid: int | None = None

    def spawn(self, deadline: float) -> None:  # raises StartFailure
        raise NotImplementedError

    def readers(self) -> list[tuple[str, ReaderFn]]:
        raise NotImplementedError

    def wait_child(self) -> int:
        """Block until the program exits; its status."""
        raise NotImplementedError

    def abort_readers(self) -> None:
        """Make the reader threads end soon (may be called repeatedly)."""
        raise NotImplementedError

    def write(self, data: bytes) -> None:
        raise NotImplementedError

    def interrupt(self) -> None:
        raise NotImplementedError

    def resize(self, cols: int, rows: int) -> None:
        raise NotImplementedError

    def close_input(self) -> None:
        raise NotImplementedError

    def terminate_tree(self, grace: float) -> int | None:
        """Stop the program and every process of its session or Job; its status."""
        raise NotImplementedError

    def release(self) -> None:
        """Close the remaining file descriptors and handles (threads have ended)."""
        raise NotImplementedError


_LIVE: set[Session] = set()
_LIVE_LOCK = threading.Lock()
_atexit_registered = False


def _register(session: Session) -> None:
    global _atexit_registered
    with _LIVE_LOCK:
        _LIVE.add(session)
        if not _atexit_registered:
            atexit.register(_close_all)
            _atexit_registered = True


def _unregister(session: Session) -> None:
    with _LIVE_LOCK:
        _LIVE.discard(session)


def _close_all() -> None:
    """At interpreter exit: no session outlives its owner."""
    with _LIVE_LOCK:
        live = list(_LIVE)
    for session in live:
        session.close(grace=0.5)


def check_argv(argv: object) -> list[str]:
    if isinstance(argv, (str, bytes)) or not isinstance(argv, Sequence):
        raise ProcessError(
            "argv must be a list of strings, for example ['git', 'status']; "
            "a single command string is not split and no shell is used"
        )
    items: list[object] = list(argv)  # pyright: ignore[reportUnknownArgumentType]
    if not items or not all(isinstance(a, str) for a in items):
        raise ProcessError(
            "argv must be a non-empty list of strings (the program, then its arguments)"
        )
    out = [a for a in items if isinstance(a, str)]
    if any("\0" in a for a in out):
        raise ProcessError("argv items must not contain NUL characters")
    return out


def check_env(env: Mapping[str, str] | None) -> dict[str, str] | None:
    if env is None:
        return None
    out: dict[str, str] = {}
    for k, v in env.items():
        if (
            not isinstance(cast(object, k), str)
            or not isinstance(cast(object, v), str)
            or not k
            or "=" in k[1:]
            or "\0" in k + v
        ):
            raise ProcessError(
                f"env entry {k!r}: names and values must be strings without '=' in the name or NUL"
            )
        out[k] = v
    return out


def check_cwd(cwd: str | os.PathLike[str]) -> Path:
    if not isinstance(cast(object, cwd), (str, os.PathLike)):
        raise ProcessError("cwd must be a path (str or os.PathLike)")
    return Path(cwd)


def cwd_problem(argv0: str, cwd: Path) -> str | None:
    if not cwd.exists():
        return (
            f"cannot start {argv0!r}: the working directory {str(cwd)!r} does not exist; "
            "create it or pass an existing directory as cwd"
        )
    if not cwd.is_dir():
        return (
            f"cannot start {argv0!r}: the working directory {str(cwd)!r} is not a directory; "
            "pass a directory as cwd"
        )
    return None


def oserror_message(argv0: str, err: OSError) -> str:
    """What failed, why and what to do, for an error starting ``argv0``."""
    import errno as _errno

    code = err.errno
    if code == _errno.ENOENT:
        return (
            f"cannot start {argv0!r}: the program was not found (searched PATH when the "
            "name has no directory); check the name or give its full path"
        )
    if code in (_errno.EACCES, _errno.EPERM):
        return (
            f"cannot start {argv0!r}: permission denied (not executable, or a directory "
            "on its path cannot be searched); check the file's permissions"
        )
    if code == _errno.ENOEXEC:
        return (
            f"cannot start {argv0!r}: the file is not a program this system can run "
            "(wrong format or a script without a '#!' line); run it with its interpreter"
        )
    reason = err.strerror or str(err)
    return f"cannot start {argv0!r}: {reason}; check the program, its arguments and cwd"


class Session:
    """Shared lifecycle: ``CREATED -> STARTING -> RUNNING -> EXITED``, or
    ``FAILED``; ``close()`` leads to ``CLOSED`` from any state."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | os.PathLike[str],
        env: Mapping[str, str] | None,
        start_timeout: float,
        read_chunk: int,
    ) -> None:
        self.argv = check_argv(argv)
        self.cwd = check_cwd(cwd)
        self.env = check_env(env)
        if not isinstance(start_timeout, (int, float)) or start_timeout <= 0:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ProcessError("start_timeout must be a positive number of seconds")
        if not isinstance(read_chunk, int) or not 1024 <= read_chunk <= 1 << 20:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ProcessError("read_chunk must be an int between 1024 and 1048576 bytes")
        self.start_timeout = float(start_timeout)
        self.read_chunk = read_chunk
        self._state = ProcessState.CREATED
        self._exit: ExitInfo | None = None
        self._exit_event = threading.Event()
        self._lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._closing = False
        self._backend: Backend | None = None
        self._queue = OutputQueue(_QUEUE_CHUNKS * read_chunk, _QUEUE_ITEMS)
        self._readers: list[threading.Thread] = []
        self._waiter: threading.Thread | None = None
        self._child_done = threading.Event()
        self._returncode: int | None = None

    # ------------------------------------------------------------ properties
    @property
    def state(self) -> ProcessState:
        return self._state

    @property
    def pid(self) -> int | None:
        return self._backend.pid if self._backend is not None else None

    @property
    def exit(self) -> ExitInfo | None:
        """Set once the program ended and its last output is in the session
        (``read()`` returns that output, then end of stream)."""
        return self._exit

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.argv[0]!r} {self._state.name} pid={self.pid}>"

    # ------------------------------------------------------------- lifecycle
    def _make_backend(self) -> Backend:
        raise NotImplementedError

    def start(self) -> None:
        """Start the program. Raises ``ProcessError`` when it cannot be started
        (the session is then ``FAILED`` and ``exit`` says why)."""
        with self._lock:
            if self._state is not ProcessState.CREATED:
                raise ProcessError(
                    f"start() can be called once; this session is {self._state.value}"
                )
            self._state = ProcessState.STARTING
        deadline = time.monotonic() + self.start_timeout
        problem = cwd_problem(self.argv[0], self.cwd)
        if problem is not None:
            self._fail("failed", problem)
        try:
            backend = self._make_backend()
            backend.spawn(deadline)
        except StartFailure as e:
            self._fail(e.reason, e.message)
        except ProcessError as e:  # e.g. the platform support is not installed
            self._fail("failed", str(e))
        except OSError as e:
            self._fail("failed", oserror_message(self.argv[0], e))
        readers = backend.readers()
        with self._lock:
            self._backend = backend
            if self._closing:  # close() ran while the program was being started
                cancelled = True
            else:
                cancelled = False
                self._queue.add_producers(len(readers))
                for name, fn in readers:
                    t = threading.Thread(
                        target=self._run_reader,
                        args=(fn,),
                        name=f"neutralino-process-{name}",
                        daemon=True,
                    )
                    self._readers.append(t)
                self._waiter = threading.Thread(
                    target=self._run_waiter, name="neutralino-process-wait", daemon=True
                )
                self._state = ProcessState.RUNNING
        if cancelled:
            backend.terminate_tree(0.0)
            backend.release()
            raise ProcessError("the session was closed while the program was starting")
        _register(self)
        for t in self._readers:
            t.start()
        assert self._waiter is not None
        self._waiter.start()

    def _fail(self, reason: Literal["timeout", "failed"], message: str) -> NoReturn:
        with self._lock:
            self._exit = ExitInfo(reason, None, message)
            self._state = ProcessState.FAILED
            self._exit_event.set()
        raise ProcessError(message)

    def _run_reader(self, fn: ReaderFn) -> None:
        try:
            fn(self._queue)
        except OSError:
            pass  # the stream failed: treated as its end
        finally:
            self._queue.producer_done()

    def _run_waiter(self) -> None:
        backend = self._backend
        assert backend is not None
        rc = backend.wait_child()
        self._returncode = rc
        self._child_done.set()
        if not self._queue.wait_finished_or_idle(_DRAIN_SECONDS):
            # A process the program started holds the stream: stop reading.
            self._stop_readers()
        with self._lock:
            if self._closing or self._exit is not None:
                return
            self._exit = ExitInfo("exited", rc)
            self._state = ProcessState.EXITED
            self._exit_event.set()

    def _stop_readers(self, timeout: float = 5.0) -> None:
        backend = self._backend
        if backend is None:
            return
        deadline = time.monotonic() + timeout
        for t in self._readers:
            while t.is_alive() and time.monotonic() < deadline:
                backend.abort_readers()
                t.join(0.05)

    def _require_started(self, what: str) -> Backend:
        backend = self._backend
        if backend is None:
            raise ProcessError(f"{what}: the session is {self._state.value}; call start() first")
        return backend

    def _get(self, timeout: float | None) -> tuple[Stream, bytes] | Timeout | None:
        if self._state in (ProcessState.CREATED, ProcessState.STARTING):
            raise ProcessError(f"read(): the session is {self._state.value}; call start() first")
        if self._backend is None:  # FAILED, or closed before it started
            return None
        return self._queue.get(timeout, self.read_chunk)

    def write(self, data: bytes | str) -> None:
        """Send input to the program, in call order (str as UTF-8)."""
        if isinstance(data, str):
            data = data.encode("utf-8")
        elif not isinstance(data, (bytes, bytearray, memoryview)):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ProcessError("write() takes bytes or str")
        backend = self._require_started("write()")
        if self._state is not ProcessState.RUNNING or self._closing:
            raise ProcessError(
                f"write(): the session is {self._state.value}; the program no longer reads input"
            )
        if data:
            backend.write(bytes(data))

    def interrupt(self) -> None:
        """Ctrl+C: PTY sessions send ``\\x03``; pipe sessions send SIGINT to the
        program's process group (POSIX) or Ctrl+C on the program's own console
        (Windows). Does nothing once the program ended."""
        backend = self._require_started("interrupt()")
        if self._state is ProcessState.RUNNING and not self._closing:
            backend.interrupt()

    def wait(self, timeout: float | None = None) -> ExitInfo | None:
        """The exit information, waiting up to ``timeout`` seconds (None: no
        limit); None when it did not end in time."""
        if self._state is ProcessState.CREATED:
            raise ProcessError("wait(): the session is created; call start() first")
        if self._exit_event.wait(timeout):
            return self._exit
        return None

    def close(self, grace: float = 2.0) -> ExitInfo:
        """Stop the program and every process it started (POSIX: its session;
        Windows: its Job object), release all resources and return the exit
        information. Idempotent; safe from any thread."""
        if not isinstance(grace, (int, float)) or grace < 0:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ProcessError("grace must be a number of seconds >= 0")
        with self._close_lock:
            with self._lock:
                self._closing = True
                prev = self._state
                backend = self._backend
            if prev is ProcessState.CLOSED:
                assert self._exit is not None
                return self._exit
            if backend is None or prev is ProcessState.FAILED:
                # never started, failed, or a concurrent start() cleans up after itself
                with self._lock:
                    if self._exit is None:
                        self._exit = ExitInfo(
                            "cancelled", None, "the session was closed before the program started"
                        )
                    self._state = ProcessState.CLOSED
                    self._exit_event.set()
                return self._exit
            exited_by_itself = self._child_done.is_set()
            self._queue.close()
            self._stop_readers()
            rc = backend.terminate_tree(float(grace))
            if self._waiter is not None:
                self._waiter.join(float(grace) + 10.0)
            backend.release()
            with self._lock:
                if self._exit is None:
                    if exited_by_itself:
                        self._exit = ExitInfo("exited", self._returncode)
                    else:
                        self._exit = ExitInfo(
                            "cancelled", rc if rc is not None else self._returncode
                        )
                self._state = ProcessState.CLOSED
                self._exit_event.set()
            _unregister(self)
            return self._exit

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

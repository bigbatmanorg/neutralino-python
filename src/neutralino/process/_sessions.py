"""``TerminalSession`` (PTY) and ``ProcessSession`` (pipes)."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from typing import Literal

from ._core import Backend, ProcessError, Session, Stream, Timeout


def _check_size(cols: object, rows: object) -> tuple[int, int]:
    for name, v in (("cols", cols), ("rows", rows)):
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 1000:
            raise ProcessError(f"{name} must be an int from 1 to 1000, got {v!r}")
    assert isinstance(cols, int) and isinstance(rows, int)
    return cols, rows


class TerminalSession(Session):
    """A program on a pseudo-terminal: the program sees a real terminal
    (``isatty``, size, Ctrl+C, full-screen programs). POSIX: ``openpty`` and a
    new session with the PTY as controlling terminal. Windows: ConPTY through
    pywinpty (``pip install "neutralino-python[terminal]"``).

    ``argv`` is the program and its arguments; no shell is involved. ``env``
    None means this process's environment; a mapping replaces it. On POSIX
    ``TERM`` is set to ``xterm-256color`` when the environment has none.
    Nothing runs until ``start()``.
    """

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | os.PathLike[str],
        env: Mapping[str, str] | None = None,
        cols: int = 80,
        rows: int = 24,
        start_timeout: float = 10.0,
        read_chunk: int = 32 * 1024,
    ) -> None:
        super().__init__(argv, cwd=cwd, env=env, start_timeout=start_timeout, read_chunk=read_chunk)
        self.cols, self.rows = _check_size(cols, rows)

    def _make_backend(self) -> Backend:
        if sys.platform == "win32":
            from ._windows import ConPtyBackend

            return ConPtyBackend(
                self.argv, self.cwd, self.env, self.read_chunk, self.cols, self.rows
            )
        from ._posix import PtyBackend

        return PtyBackend(self.argv, self.cwd, self.env, self.read_chunk, self.cols, self.rows)

    def read(self, timeout: float | None = None) -> bytes | None:
        """Terminal output, at most ``read_chunk`` bytes; ``b""`` when nothing
        arrived within ``timeout`` seconds; None at the end of the output
        (everything was read, or the session was closed). The end of the output
        can come just before the exit: ``wait()`` then gives the exit."""
        got = self._get(timeout)
        if got is None:
            return None
        if isinstance(got, Timeout):
            return b""
        return got[1]

    def resize(self, cols: int, rows: int) -> None:
        """Set the terminal size (1-1000 each); the program gets SIGWINCH (POSIX)
        or a console resize (Windows)."""
        self.cols, self.rows = _check_size(cols, rows)
        backend = self._backend
        if backend is not None and not self._closing:
            backend.resize(self.cols, self.rows)


class ProcessSession(Session):
    """A program with pipes: stdout and stderr are kept apart, each in order.
    ``stdin=False`` connects the program's input to the null device. Ctrl+C
    (``interrupt()``) is SIGINT on POSIX; on Windows the program has its own
    hidden console and gets a real Ctrl+C there (Python: KeyboardInterrupt)."""

    def __init__(
        self,
        argv: Sequence[str],
        *,
        cwd: str | os.PathLike[str],
        env: Mapping[str, str] | None = None,
        stdin: bool = True,
        start_timeout: float = 10.0,
        read_chunk: int = 32 * 1024,
    ) -> None:
        super().__init__(argv, cwd=cwd, env=env, start_timeout=start_timeout, read_chunk=read_chunk)
        self.stdin = bool(stdin)
        self._stdin_closed = False

    def _make_backend(self) -> Backend:
        if sys.platform == "win32":
            from ._windows import PipeBackend as WinPipeBackend

            return WinPipeBackend(self.argv, self.cwd, self.env, self.read_chunk, self.stdin)
        from ._posix import PipeBackend

        return PipeBackend(self.argv, self.cwd, self.env, self.read_chunk, self.stdin)

    def read(
        self, timeout: float | None = None
    ) -> tuple[Literal["stdout", "stderr"], bytes] | None:
        """The next output as ``(stream, data)``, data at most ``read_chunk``
        bytes; ``("stdout", b"")`` when nothing arrived within ``timeout``
        seconds; None at the end of the output (both streams ended and
        everything was read, or the session was closed). A program can close its
        streams before it ends: ``wait()`` gives the exit."""
        got = self._get(timeout)
        if got is None:
            return None
        if isinstance(got, Timeout):
            return ("stdout", b"")
        stream: Stream = got[0]
        return ("stderr" if stream == "stderr" else "stdout", got[1])

    def close_stdin(self) -> None:
        """Close the program's standard input: it reads end of file."""
        backend = self._require_started("close_stdin()")
        if not self.stdin:
            raise ProcessError("close_stdin(): this session was created with stdin=False")
        self._stdin_closed = True
        backend.close_input()

    def write(self, data: bytes | str) -> None:
        """Send input to the program, in call order (str as UTF-8)."""
        if self._stdin_closed:  # also once the program ended after reading end of file
            raise ProcessError(
                "write(): the standard input is closed; the program no longer reads it"
            )
        super().write(data)

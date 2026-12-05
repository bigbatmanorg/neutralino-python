"""``ui.Terminal`` runtime (F02A, wire format v1 in
reports/final-cycle/F02A/DESIGN.md): the ordered byte log, writes with
explicit overflow, attaching a process session, and the page's input and
resize.

Constructing a terminal never starts a process. ``attach_session`` pumps a session
(``neutralino.process``) into the log on a daemon thread; the pump blocks
when the page falls behind (the log's ACK-bounded room), so the child
blocks too and nothing is dropped. Keystrokes are passed to the session
and to ``input`` handlers, never logged.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, cast

from ...errors import ValidationError
from .._component import Component
from .._termlog import TerminalExit, TermLog
from ._generated import Terminal as _Terminal

if TYPE_CHECKING:
    from ...process import ProcessSession, TerminalSession

__all__ = ["Terminal", "TerminalRuntime"]

DEFAULT_REPLAY = 1024 * 1024
_STDERR_ON = b"\x1b[31m"
_STDERR_OFF = b"\x1b[0m"


def _as_bytes(data: str | bytes, where: str) -> bytes:
    value = cast(object, data)
    if isinstance(value, str):
        return value.encode("utf-8")
    if isinstance(value, (bytes, bytearray)):
        return bytes(value)
    if isinstance(value, memoryview):
        return cast("memoryview[int]", value).tobytes()
    raise ValidationError(f"Terminal.{where}: expected str or bytes, got {type(data).__name__}")


class TerminalRuntime(Component):
    """Python side of the terminal; the generated class declares the contract."""

    _log_obj: TermLog | None = None
    _attached: TerminalSession | ProcessSession | None = None
    _pump: threading.Thread | None = None
    _stop_pump: threading.Event | None = None
    _resume: threading.Event | None = None
    _owns_session: bool = False
    _size: tuple[int, int] | None = None  # the page's last cols x rows

    # ------------------------------------------------------------ the log
    @property
    def _log(self) -> TermLog:
        log = self._log_obj
        if log is None:
            size = DEFAULT_REPLAY
            if "replay_bytes" in self.PROPS:
                value = self.get_prop("replay_bytes")
                if isinstance(value, int):
                    size = value
            log = self._log_obj = TermLog(size)
            self._add_cleanup(self._close_log)
        return log

    def _close_log(self) -> None:
        session, owned = self._attached, self._owns_session
        self.detach_session()
        if session is not None and owned:
            session.close()
        if self._log_obj is not None:
            self._log_obj.close()

    def export(self) -> bytes:
        """The output kept since the last :meth:`reset` (at most
        ``replay_bytes``), raw: escape sequences included."""
        return self._log.snapshot()[1]

    @property
    def status(self) -> Literal["detached", "running", "paused", "exited"]:
        """``exited`` once the attached session ended (until :meth:`reset`)."""
        log = self._log_obj
        if log is not None and log.exit is not None:
            return "exited"
        if self._attached is None:
            return "detached"
        resume = self._resume
        return "paused" if resume is not None and not resume.is_set() else "running"

    # ------------------------------------------------------------- output
    def write(self, data: str | bytes) -> bool:
        """Append ``data`` (str as UTF-8) in order. Nonblocking: returns False,
        writing nothing, when the page is too far behind (no silent drop);
        use :meth:`write_async` to wait for room."""
        self._check_alive()
        return self._log.append(_as_bytes(data, "write"), timeout=0)

    async def write_async(self, data: str | bytes) -> None:
        """Append ``data``, waiting while the page catches up."""
        self._check_alive()
        payload = _as_bytes(data, "write_async")
        log = self._log
        if not await asyncio.to_thread(log.append, payload, timeout=None):
            raise ValidationError("Terminal.write_async: the terminal was closed")

    def writeln(self, text: str = "") -> bool:
        """``write(text + "\\r\\n")``: a line in terminal terms."""
        return self.write(text + "\r\n")

    def reset(self) -> None:
        """Forget the content and the terminal state (a new epoch); a
        running attached session keeps running and writes on."""
        epoch = self._log.reset()
        self._command("custom", {"name": "reset", "data": {"epoch": epoch}})

    def clear_scrollback(self) -> None:
        """Clear the scrollback in the page (the visible screen stays).
        (``clear()`` is the container method of every component.)"""
        self._command("custom", {"name": "clear", "data": None})

    def search(self, text: str) -> None:
        """Find the next occurrence of ``text`` in the page's buffer."""
        if not isinstance(cast(object, text), str) or len(text) > 1000:
            raise ValidationError("Terminal.search: expected a string of at most 1000 characters")
        self._command("custom", {"name": "search", "data": {"text": text}})

    def copy_selection(self) -> None:
        """Copy the page's selection to the clipboard (user gesture rules apply)."""
        self._command("custom", {"name": "copy_selection", "data": None})

    # ------------------------------------------------------------ sessions
    @property
    def session(self) -> TerminalSession | ProcessSession | None:
        """The attached process session, if any."""
        return self._attached

    def attach_session(
        self, session: TerminalSession | ProcessSession, *, close_on_dispose: bool = True
    ) -> None:
        """Show ``session``'s output here and send the page's input and size
        to it. The session must be started. :meth:`detach_session` leaves it
        running; when the window closes (the component is disposed) it is
        closed unless ``close_on_dispose=False`` (the app then owns it)."""
        from ...process import ProcessSession, TerminalSession

        self._check_alive()
        if not isinstance(cast(object, session), (TerminalSession, ProcessSession)):
            raise ValidationError(
                "Terminal.attach_session: expected a TerminalSession or ProcessSession"
            )
        if self._attached is not None:
            raise ValidationError(
                "Terminal.attach_session: a session is attached; call detach_session() first"
            )
        size = self._size
        if size is not None and isinstance(session, TerminalSession):
            session.resize(*size)  # the page sends its size only when it changes
        log = self._log
        stop, resume = threading.Event(), threading.Event()
        resume.set()
        self._attached, self._stop_pump, self._resume = session, stop, resume
        self._owns_session = bool(close_on_dispose)
        pump = threading.Thread(
            target=self._run_pump,
            args=(session, log, stop, resume),
            name="neutralino-terminal",
            daemon=True,
        )
        self._pump = pump
        pump.start()

    def detach_session(self) -> None:
        """Stop showing the attached session (it keeps running).
        (``detach()`` is every component's method to leave its parent.)"""
        stop, pump = self._stop_pump, self._pump
        self._attached = self._pump = self._stop_pump = self._resume = None
        self._owns_session = False
        if stop is not None:
            stop.set()
        if pump is not None and pump is not threading.current_thread():
            pump.join(5)

    def pause(self) -> None:
        """Stop reading the attached session's output; the process blocks
        once the OS buffer is full. Nothing is lost."""
        if self._resume is not None:
            self._resume.clear()

    def resume(self) -> None:
        """Read the attached session's output again after :meth:`pause`."""
        if self._resume is not None:
            self._resume.set()

    def _run_pump(
        self,
        session: TerminalSession | ProcessSession,
        log: TermLog,
        stop: threading.Event,
        resume: threading.Event,
    ) -> None:
        while not stop.is_set():
            if not resume.wait(0.25):
                continue
            got = session.read(timeout=0.25)
            if got is None:
                break
            if isinstance(got, tuple):
                stream, data = got
                # pipes carry bare LF; a terminal needs CR LF (a CR LF split across
                # two reads gives CR CR LF, which shows the same)
                data = data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
                if stream == "stderr" and data:
                    data = _STDERR_ON + data + _STDERR_OFF
            else:
                data = got
            while data and not stop.is_set():
                # waits in short steps so detach_session() is honoured promptly
                data = data[log.write_some(data, timeout=0.25) :]
        if stop.is_set():
            return
        info = session.wait(timeout=None)
        reason = info.reason if info is not None else "exited"
        code = info.returncode if info is not None else None
        log.finish(TerminalExit(reason, code))
        self._emit("exit", {"reason": reason, "returncode": code})

    # --------------------------------------------------------- page input
    def _handle_input(self, data: str) -> None:
        if self.get_prop("read_only") if "read_only" in self.PROPS else False:
            raise ValidationError("Terminal is read-only")
        if not isinstance(cast(object, data), str) or len(data) > 64 * 1024:
            raise ValidationError("Terminal input: expected a string of at most 64 KiB")
        session = self._attached
        if session is not None:
            session.write(data)
        self._emit("input", {"data": data})

    def _handle_resize(self, cols: int, rows: int) -> None:
        for name, v in (("cols", cols), ("rows", rows)):
            if isinstance(v, bool) or not isinstance(cast(object, v), int) or not 1 <= v <= 1000:
                raise ValidationError(f"Terminal resize: {name} must be 1..1000")
        self._size = (cols, rows)
        session = self._attached
        if session is not None:
            from ...process import TerminalSession

            if isinstance(session, TerminalSession):
                session.resize(cols, rows)
        self._emit("resize", {"cols": cols, "rows": rows})

    def _emit(self, name: str, payload: Mapping[str, Any]) -> None:
        """Run this component's Python handlers of ``name`` (no page round trip)."""
        from .._events import Event

        window = self._window
        if window is None or name not in self.EVENTS or not self.handlers(name):
            return
        window.dispatch(self, Event(name=name, sender=self, payload=dict(payload)))


class Terminal(TerminalRuntime, _Terminal):
    __doc__ = _Terminal.__doc__

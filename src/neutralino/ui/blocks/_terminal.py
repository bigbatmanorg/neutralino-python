"""Terminal blocks (F02A): Python compositions of :class:`neutralino.ui.Terminal`.

* :class:`TerminalPanel` - a terminal with a toolbar: title, status, search,
  copy, clear scrollback, and reconnect / close buttons when the app handles
  ``reconnect`` / ``close``.
* :class:`ProcessOutput` - a read-only view of a
  :class:`neutralino.process.ProcessSession`: stdout and stderr in order
  (stderr in red), the status and the exit code.

Neither block starts a process: the app creates and starts the session and
attaches it.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, ClassVar, cast

from ...errors import ValidationError
from .._component import EventSpec
from .._events import Event, Handler
from ..components import Badge, Button, Group, Stack, Terminal, Text, TextInput, Title
from ._interactive import (
    _PythonEvents,  # pyright: ignore[reportPrivateUsage]
    _text,  # pyright: ignore[reportPrivateUsage]
)

if TYPE_CHECKING:
    from ...process import ProcessSession, TerminalSession

__all__ = ["ProcessOutput", "TerminalPanel"]

_STATUS_COLOR = {"detached": "gray", "running": "blue", "paused": "yellow", "exited": "gray"}


def _status_badge(term: Terminal, badge: Badge) -> None:
    status = term.status
    color = _STATUS_COLOR[status]
    text = status
    info = term._log_obj.exit if term._log_obj is not None else None  # pyright: ignore[reportPrivateUsage]
    if status == "exited" and info is not None:
        ok = info.reason == "exited" and info.returncode == 0
        color = "green" if ok else "red"
        text = info.reason if info.returncode is None else f"{info.reason} ({info.returncode})"
    badge.update(text=text, color=color)


class TerminalPanel(_PythonEvents, Stack):
    """A :class:`~neutralino.ui.Terminal` under a toolbar. ``terminal`` holds
    the terminal (its methods: ``write``, ``attach_session``, ...). The
    reconnect and close buttons appear only when ``on_reconnect`` /
    ``on_close`` are given; the app decides what they do (for example start
    a new session and :meth:`attach_session` it)."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "reconnect": EventSpec("reconnect"),
        "close": EventSpec("close"),
    }

    def __init__(
        self,
        title: str = "Terminal",
        *,
        height: int = 400,
        read_only: bool = False,
        replay_bytes: int = 1024 * 1024,
        search: bool = True,
        on_reconnect: Handler[Event] | None = None,
        on_close: Handler[Event] | None = None,
    ) -> None:
        _text(title, "TerminalPanel.title", 200)
        super().__init__(gap="xs")
        with self:
            with Group(justify="space-between", wrap="nowrap"):
                with Group(gap="xs"):
                    self.title = Title(title, order=5)
                    self.status_badge = Badge("detached", variant="light", color="gray")
                with Group(gap="xs", wrap="nowrap"):
                    self.search_input = TextInput(
                        placeholder="Find", size="xs", visible=bool(search)
                    )
                    self.find_button = Button(
                        "Find",
                        variant="subtle",
                        size="xs",
                        visible=bool(search),
                        on_click=self._find,
                    )
                    Button("Copy", variant="subtle", size="xs", on_click=self._copy)
                    Button("Clear", variant="subtle", size="xs", on_click=self._clear)
                    self.reconnect_button = Button(
                        "Reconnect",
                        variant="subtle",
                        size="xs",
                        visible=on_reconnect is not None,
                        on_click=lambda: self._dispatch(Event(name="reconnect", sender=self)),
                    )
                    self.close_button = Button(
                        "Close",
                        variant="subtle",
                        size="xs",
                        color="red",
                        visible=on_close is not None,
                        on_click=lambda: self._dispatch(Event(name="close", sender=self)),
                    )
            self.terminal = Terminal(
                height=height,
                read_only=read_only,
                replay_bytes=replay_bytes,
                on_exit=lambda: self.refresh_status(),
            )
        if on_reconnect is not None:
            self.on("reconnect", on_reconnect)
        if on_close is not None:
            self.on("close", on_close)

    def _find(self) -> None:
        text = self.search_input.value
        if isinstance(text, str) and text:
            self.terminal.search(text)

    def _copy(self) -> None:
        self.terminal.copy_selection()

    def _clear(self) -> None:
        self.terminal.clear_scrollback()

    def attach_session(
        self, session: TerminalSession | ProcessSession, *, close_on_dispose: bool = True
    ) -> None:
        """:meth:`neutralino.ui.Terminal.attach_session`, then show the status.
        A finished session is detached first (a new epoch: the old output
        and its exit go)."""
        term = self.terminal
        if term.status == "exited":
            term.detach_session()
            term.reset()
        term.attach_session(session, close_on_dispose=close_on_dispose)
        self.refresh_status()

    def refresh_status(self) -> None:
        """Show the terminal's :attr:`~neutralino.ui.Terminal.status`."""
        _status_badge(self.terminal, self.status_badge)


class ProcessOutput(_PythonEvents, Stack):
    """Read-only output of a :class:`neutralino.process.ProcessSession`:
    stdout and stderr in the order they were read, stderr in red; the status
    and the exit code. ``on_exit`` gets the terminal's ``exit`` event
    (payload ``reason``, ``returncode``)."""

    def __init__(
        self,
        title: str = "Output",
        *,
        session: ProcessSession | None = None,
        height: int = 300,
        replay_bytes: int = 1024 * 1024,
        on_exit: Handler[Event] | None = None,
    ) -> None:
        _text(title, "ProcessOutput.title", 200)
        super().__init__(gap="xs")
        with self:
            with Group(gap="xs"):
                self.title = Title(title, order=5)
                self.status_badge = Badge("detached", variant="light", color="gray")
                self.exit_text = Text("", size="sm", c="dimmed", visible=False)
            self.terminal = Terminal(
                height=height, read_only=True, replay_bytes=replay_bytes, on_exit=self._exited
            )
        if on_exit is not None:
            self.terminal.on("exit", on_exit)
        if session is not None:
            self.attach_session(session)

    def attach_session(self, session: ProcessSession, *, close_on_dispose: bool = True) -> None:
        """Show ``session`` (started, with pipes) here; replaces a finished one."""
        from ...process import ProcessSession

        if not isinstance(cast(object, session), ProcessSession):
            raise ValidationError("ProcessOutput.attach_session: expected a ProcessSession")
        term = self.terminal
        if term.status == "exited":
            term.detach_session()
            term.reset()
        term.attach_session(session, close_on_dispose=close_on_dispose)
        self.exit_text.update(text="", visible=False)
        _status_badge(term, self.status_badge)

    def _exited(self, e: Event) -> None:
        payload: Mapping[str, Any] = e.payload
        code = payload.get("returncode")
        self.exit_text.update(
            text="exit code: " + ("none" if code is None else str(code)), visible=True
        )
        _status_badge(self.terminal, self.status_badge)

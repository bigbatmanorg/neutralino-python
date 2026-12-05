"""ui.blocks.TerminalPanel and ProcessOutput (F02A-05)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui import blocks


def _until(cond: Any, what: str, deadline: float = 20.0) -> None:
    end = time.monotonic() + deadline
    while not cond():
        if time.monotonic() > end:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.01)


def _commands(monkeypatch: pytest.MonkeyPatch, comp: ui.Component) -> list[tuple[str, Any]]:
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(comp, "_command", lambda c, a=None: calls.append((c, a)))
    return calls


def test_blocks_are_exported_serialise_and_spawn_nothing() -> None:
    assert {"TerminalPanel", "ProcessOutput"} <= set(blocks.__all__)
    with ui.detached():
        panel = blocks.TerminalPanel("Shell")
        out = blocks.ProcessOutput()
    for block in (panel, out):
        json.dumps([c.to_node() for c in block.walk()])
        assert block.wire_events() == []
        assert block.terminal.session is None
    assert out.terminal.get_prop("read_only") is True
    assert panel.terminal.get_prop("read_only") is False
    # reconnect / close appear only when the app handles them
    assert panel.reconnect_button.get_prop("visible") is False
    assert panel.close_button.get_prop("visible") is False
    with pytest.raises(ValidationError):
        blocks.TerminalPanel(3)  # type: ignore[arg-type]


def test_toolbar_drives_the_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    with ui.detached():
        panel = blocks.TerminalPanel(on_reconnect=lambda: None, on_close=lambda: None)
    calls = _commands(monkeypatch, panel.terminal)
    assert panel.reconnect_button.get_prop("visible") is True
    panel._find()  # empty search: nothing sent
    panel.search_input.value = "needle"
    panel._find()
    panel._copy()
    panel._clear()
    assert calls == [
        ("custom", {"name": "search", "data": {"text": "needle"}}),
        ("custom", {"name": "copy_selection", "data": None}),
        ("custom", {"name": "clear", "data": None}),
    ]
    assert panel.handlers("reconnect") and panel.handlers("close")


def test_process_output_status_and_exit_code(tmp_path: Path) -> None:
    from neutralino.process import ProcessSession, TerminalSession

    code = "import sys; print('ok'); print('bad', file=sys.stderr); sys.exit(2)"
    with ui.detached():
        out = blocks.ProcessOutput("Build")
    session = ProcessSession([sys.executable, "-c", code], cwd=tmp_path, stdin=False)
    session.start()
    out.attach_session(session)
    assert out.status_badge.get_prop("text") in ("running", "exited (2)")
    _until(lambda: out.terminal.status == "exited", "exit")
    # no window: the exit event has no dispatcher; the block refreshes on attach
    out._exited(ui.Event(name="exit", sender=out.terminal, payload={"returncode": 2}))
    assert out.exit_text.get_prop("text") == "exit code: 2"
    assert out.status_badge.get_prop("text") == "exited (2)"
    assert out.status_badge.get_prop("color") == "red"
    assert b"\x1b[31mbad" in out.terminal.export()
    # a finished session is replaced: new epoch, old output gone
    again = ProcessSession([sys.executable, "-c", "print('two')"], cwd=tmp_path, stdin=False)
    again.start()
    out.attach_session(again)
    assert out.exit_text.get_prop("visible") is False
    _until(lambda: b"two" in out.terminal.export(), "second output")
    assert b"bad" not in out.terminal.export()
    with pytest.raises(ValidationError):
        out.attach_session(TerminalSession([sys.executable], cwd=tmp_path))  # type: ignore[arg-type]
    out.terminal._close_log()
    session.close()
    again.close()

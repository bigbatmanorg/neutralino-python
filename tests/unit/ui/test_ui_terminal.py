"""ui.Terminal (F02A): Python runtime and the terminal RPC methods (wire v1)."""

from __future__ import annotations

import asyncio
import base64
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError, ValidationError
from neutralino.ui._session import WindowSession  # pyright: ignore[reportPrivateUsage]
from neutralino.ui.components._terminal import TerminalRuntime

ENDPOINT = object()
REPLAY = 65536  # the contract's minimum


def _calls(monkeypatch: pytest.MonkeyPatch, comp: ui.Component) -> list[tuple[str, Any]]:
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(comp, "_command", lambda c, a=None: calls.append((c, a)))
    return calls


def test_terminal_is_the_runtime_with_the_generated_contract() -> None:
    with ui.detached():
        term = ui.Terminal(height=300, replay_bytes=REPLAY, read_only=True)
    assert isinstance(term, TerminalRuntime)
    assert term.TYPE == "Terminal" and term.__doc__
    props = term.to_node()["props"]
    assert props["height"] == 300 and props["replayBytes"] == REPLAY
    assert term.session is None  # constructing never spawns anything


def test_importing_the_ui_loads_no_process_code() -> None:
    import subprocess

    code = (
        "import sys, neutralino.ui, neutralino.ui.blocks; "
        "t = neutralino.ui.Terminal; "
        "bad = [m for m in sys.modules if m.startswith('neutralino.process') or m == 'winpty']; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert run.returncode == 0, run.stdout + run.stderr


def test_write_is_ordered_and_overflow_is_explicit() -> None:
    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    log = term._log
    # no page reading: the log is a ring and never refuses (a late page sees a gap)
    assert term.write(b"\0" * REPLAY) is True
    assert term.write(b"\0" * 10) is True
    assert term.write(b"\0" * (REPLAY + 1)) is False  # all or nothing: more than the ring
    log.open_reader(0, log.head)
    start = log.head
    assert term.write("héllo") is True
    assert term.writeln("x") is True
    assert log.head - start == len("héllo".encode()) + 3
    assert term.write(b"\0" * (REPLAY - (log.head - start))) is True
    # the page acked nothing: no room, nothing written, False returned
    assert term.write(b"y") is False
    assert log.head == start + REPLAY
    log.ack(0, start + 1)
    assert term.write(b"y") is True
    with pytest.raises(ValidationError):
        term.write(3)  # type: ignore[arg-type]


async def test_write_async_waits_for_room() -> None:
    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    log = term._log
    assert term.write(b"a" * REPLAY)
    log.open_reader(0, 0)
    waiter = asyncio.ensure_future(term.write_async(b"more"))
    await asyncio.sleep(0.05)
    assert not waiter.done()
    log.ack(0, 10)
    await asyncio.wait_for(waiter, 5)
    assert log.head == REPLAY + 4


def test_export_and_status_without_a_session(monkeypatch: pytest.MonkeyPatch) -> None:
    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    _calls(monkeypatch, term)
    assert term.status == "detached" and term.export() == b""
    term.write("\x1b[1mbold\x1b[0m ")
    term.writeln("é")
    assert term.export() == "\x1b[1mbold\x1b[0m é\r\n".encode()
    term.pause()  # no session: nothing to pause
    assert term.status == "detached"
    term.reset()
    assert term.export() == b""


def test_reset_starts_a_new_epoch_and_tells_the_page(monkeypatch: pytest.MonkeyPatch) -> None:
    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    calls = _calls(monkeypatch, term)
    term.write("old")
    term.reset()
    term.reset()
    assert term._log.generation == 2
    assert calls == [
        ("custom", {"name": "reset", "data": {"epoch": 1}}),
        ("custom", {"name": "reset", "data": {"epoch": 2}}),
    ]


def test_page_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    with ui.detached():
        term = ui.Terminal()
    calls = _calls(monkeypatch, term)
    term.clear_scrollback()
    term.search("needle")
    term.copy_selection()
    term.focus()
    assert calls == [
        ("custom", {"name": "clear", "data": None}),
        ("custom", {"name": "search", "data": {"text": "needle"}}),
        ("custom", {"name": "copy_selection", "data": None}),
        ("focus", None),
    ]
    with pytest.raises(ValidationError):
        term.search("x" * 1001)


def test_input_and_resize_validation_and_read_only() -> None:
    with ui.detached():
        term = ui.Terminal()
        ro = ui.Terminal(read_only=True)
    term._handle_input("ls\r")
    term._handle_resize(80, 24)
    for bad in (0, 1001, True, 2.0):
        with pytest.raises(ValidationError):
            term._handle_resize(bad, 24)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        term._handle_input("x" * (64 * 1024 + 1))
    with pytest.raises(ValidationError):
        ro._handle_input("rm -rf\r")


# ------------------------------------------------------- attached sessions
def _until(cond: Any, what: str, deadline: float = 20.0) -> None:
    end = time.monotonic() + deadline
    while not cond():
        if time.monotonic() > end:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.01)


def test_attached_process_output_marks_stderr_and_ends_with_exit(tmp_path: Path) -> None:
    from neutralino.process import ProcessSession

    code = "import sys; print('out', flush=True); print('err', file=sys.stderr, flush=True); sys.exit(3)"
    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    session = ProcessSession([sys.executable, "-c", code], cwd=tmp_path, stdin=False)
    session.start()
    term.attach_session(session)
    assert term.session is session
    _until(lambda: term.status == "exited", "exit")
    out = term.export()
    assert b"out" in out and b"\x1b[31merr" in out
    log_exit = term._log.exit
    assert log_exit is not None and log_exit.returncode == 3 and log_exit.reason == "exited"
    term.detach_session()
    assert term.status == "exited"  # until reset
    term._log.reset()
    assert term.status == "detached"
    session.close()


def test_pause_blocks_reading_and_dispose_closes_the_session(tmp_path: Path) -> None:
    from neutralino.process import TerminalSession

    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    session = TerminalSession(
        [sys.executable, "-u", "-c", "import time\nwhile True:\n print('tick'); time.sleep(0.02)"],
        cwd=tmp_path,
    )
    session.start()
    term.attach_session(session)
    _until(lambda: b"tick" in term.export(), "first output")
    term.pause()
    assert term.status == "paused"
    # the read in progress may still land; then nothing more is read
    seen: list[int] = []

    def stable() -> bool:
        seen.append(len(term.export()))
        time.sleep(0.1)
        return len(seen) >= 6 and len(set(seen[-6:])) == 1

    _until(stable, "output to stop while paused")
    before = seen[-1]
    term.resume()
    assert term.status == "running"
    _until(lambda: len(term.export()) > before, "output after resume")
    with pytest.raises(ValidationError):
        term.attach_session(session)  # one at a time
    term._handle_resize(100, 30)
    assert (session.cols, session.rows) == (100, 30)
    term._close_log()  # what window disposal runs
    assert session.wait(timeout=10) is not None
    assert term.session is None


def test_a_session_attached_after_the_page_sized_the_terminal_gets_that_size(
    tmp_path: Path,
) -> None:
    from neutralino.process import TerminalSession

    with ui.detached():
        term = ui.Terminal()
    term._handle_resize(105, 19)  # the page reported its size before any session
    session = TerminalSession([sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path)
    session.start()
    try:
        term.attach_session(session)
        assert (session.cols, session.rows) == (105, 19)
    finally:
        term._close_log()


def test_pipe_output_line_feeds_become_terminal_newlines(tmp_path: Path) -> None:
    from neutralino.process import ProcessSession

    # raw bytes: Windows text-mode stdout would itself turn \n into \r\n
    code = "import sys; sys.stdout.buffer.write(b'a\\nb\\r\\nc\\rd\\n'); sys.stdout.flush()"
    with ui.detached():
        term = ui.Terminal(replay_bytes=REPLAY)
    session = ProcessSession([sys.executable, "-c", code], cwd=tmp_path, stdin=False)
    session.start()
    term.attach_session(session)
    _until(lambda: term.status == "exited", "exit")
    # lone LF -> CRLF; an existing CRLF and a lone CR (progress lines) stay as they are
    assert term.export() == b"a\r\nb\r\nc\rd\r\n"
    term._close_log()


def test_detach_leaves_the_session_and_close_on_dispose_false_keeps_it(tmp_path: Path) -> None:
    from neutralino.process import ProcessSession

    with ui.detached():
        term = ui.Terminal()
    session = ProcessSession(
        [sys.executable, "-c", "import time; time.sleep(30)"], cwd=tmp_path, stdin=False
    )
    session.start()
    try:
        term.attach_session(session, close_on_dispose=False)
        term._close_log()
        assert session.wait(timeout=0.2) is None  # still running: the app owns it
    finally:
        session.close(grace=0.5)
    with pytest.raises(ValidationError):
        term.attach_session("bash")  # type: ignore[arg-type]


# ------------------------------------------------------------- RPC (wire v1)
class Mounted:
    def __init__(self, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = ui.AsyncApplication(title="t")
        self.core = self.app._core
        self.session: WindowSession = self.core.main
        self.inputs: list[Any] = []
        self.resizes: list[Any] = []
        with self.app.page("/"):
            self.term = ui.Terminal(
                replay_bytes=REPLAY,
                on_input=lambda e: self.inputs.append(e.payload),
                on_resize=lambda e: self.resizes.append(e.payload),
            )
            self.ro = ui.Terminal(read_only=True)
            self.text = ui.Text("not a terminal")
        monkeypatch.setattr(self.session, "_kick", lambda: None)
        self.session.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
        self.ctx: Any = type("Ctx", (), {"_endpoint": ENDPOINT, "peer": "p1"})()
        self.gen = self.session.generation


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


@pytest.fixture
def m(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> Mounted:
    return Mounted(loop, monkeypatch)


def test_stream_replays_acks_resets_and_exits(m: Mounted, loop: asyncio.AbstractEventLoop) -> None:
    from neutralino.ui._termlog import TerminalExit

    async def run() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        m.term.write(b"one")
        stream = m.core._terminal_stream(m.ctx, m.gen, m.term.id, 0, **{"from": 0})
        items.append(await anext(stream))
        await m.core._terminal_ack(m.ctx, m.gen, m.term.id, 0, 3)
        m.term._log.reset()
        items.append(await anext(stream))
        m.term.write(b"two")
        items.append(await anext(stream))
        m.term._log.finish(TerminalExit("exited", 0))
        items.append(await anext(stream))
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
        return items

    items = loop.run_until_complete(run())
    assert items[0] == {"o": 0, "b": base64.b64encode(b"one").decode()}
    assert items[1] == {"reset": True, "epoch": 1}
    assert items[2]["b"] == base64.b64encode(b"two").decode()
    assert items[3] == {"exit": {"reason": "exited", "returncode": 0}}


def test_stream_heartbeat_when_idle(
    m: Mounted, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    import neutralino.ui._app as app_mod

    monkeypatch.setattr(app_mod, "TERMINAL_HEARTBEAT", 0.05)

    async def run() -> dict[str, Any]:
        stream = m.core._terminal_stream(m.ctx, m.gen, m.term.id, 0, **{"from": 0})
        try:
            return await anext(stream)
        finally:
            await stream.aclose()

    assert loop.run_until_complete(run()) == {"hb": True}


def test_stream_refuses_bad_offsets_ids_and_stale_sessions(
    m: Mounted, loop: asyncio.AbstractEventLoop
) -> None:
    async def first(gen: Any, nid: str, start: Any) -> Any:
        stream = m.core._terminal_stream(m.ctx, gen, nid, 0, **{"from": start})
        return await anext(stream)

    for gen, nid, start, code in (
        (m.gen, m.term.id, -1, "INVALID_PARAMS"),
        (m.gen, m.term.id, True, "INVALID_PARAMS"),
        (m.gen, m.text.id, 0, "INVALID_PARAMS"),
        (m.gen, "nope", 0, "INVALID_PARAMS"),
        (m.gen + 1, m.term.id, 0, "UNSUPPORTED"),
    ):
        with pytest.raises(RpcError) as err:
            loop.run_until_complete(first(gen, nid, start))
        assert err.value.code == code


def test_input_and_resize_rpcs(m: Mounted, loop: asyncio.AbstractEventLoop) -> None:
    run = loop.run_until_complete
    run(m.core._terminal_input(m.ctx, m.gen, m.term.id, "ls\r"))
    run(m.core._terminal_resize(m.ctx, m.gen, m.term.id, 120, 40))
    with pytest.raises(RpcError) as err:
        run(m.core._terminal_input(m.ctx, m.gen, m.ro.id, "x"))
    assert err.value.code == "INVALID_PARAMS"
    with pytest.raises(RpcError):
        run(m.core._terminal_resize(m.ctx, m.gen, m.term.id, 0, 40))

    async def handlers_ran() -> None:  # handlers run asynchronously (call_soon)
        deadline = loop.time() + 10
        while (not m.inputs or not m.resizes) and loop.time() < deadline:
            await asyncio.sleep(0.01)

    run(handlers_ran())
    assert m.inputs == [{"data": "ls\r"}]
    assert m.resizes == [{"cols": 120, "rows": 40}]


def test_custom_transport_loopback_without_a_process(
    m: Mounted, loop: asyncio.AbstractEventLoop
) -> None:
    """Output-only and custom transports: write() out, on_input in; no process."""
    m.term.on("input", lambda e: m.term.write(e.payload["data"].upper()))

    async def run() -> dict[str, Any]:
        await m.core._terminal_input(m.ctx, m.gen, m.term.id, "echo")
        stream = m.core._terminal_stream(m.ctx, m.gen, m.term.id, 0, **{"from": 0})
        try:
            return await anext(stream)
        finally:
            await stream.aclose()

    item = loop.run_until_complete(run())
    assert base64.b64decode(item["b"]) == b"ECHO"
    assert m.term.status == "detached" and m.term.session is None

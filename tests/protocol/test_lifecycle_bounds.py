"""Close, cancel and disconnect paths are bounded and leave nothing behind.

Fake-protocol tests (not native evidence): spec 02 state machine ("close
idempotent and safe after partial startup"), spec 03 ("close drains or fails
all requests, subscriptions and workers"; bounded depth; per-call deadlines).
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection
from websockets.http11 import Request, Response

from neutralino import protocol
from neutralino.client import AsyncClient, read_stdin, read_stdin_blocking
from neutralino.errors import (
    CallTimeoutError,
    ConnectionLostError,
    CredentialsError,
    NotReadyError,
    StartupError,
)
from neutralino.events import Event, EventBus
from neutralino.protocol import NativeEvent
from neutralino.transport import SessionState, Transport
from tests.support.fake_runtime import FakeRuntime, ok


class SlowAdmitRuntime(FakeRuntime):
    """Holds every WebSocket handshake for a moment (the CONNECTING window)."""

    async def _admit(  # type: ignore[override]
        self, conn: ServerConnection, request: Request
    ) -> Response | None:
        await asyncio.sleep(0.3)
        return super()._admit(conn, request)


async def test_close_while_connecting_is_honoured() -> None:
    async with SlowAdmitRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        opening = asyncio.create_task(t.open())
        await asyncio.sleep(0.05)
        assert t.state is SessionState.CONNECTING
        await t.close()
        assert t.state is SessionState.CLOSED
        with pytest.raises(ConnectionLostError, match="while connecting"):
            await opening
        assert t.state is SessionState.CLOSED  # not resurrected to READY
        await asyncio.sleep(0.1)
        assert rt.connections == []


async def test_cancelled_open_can_be_retried() -> None:
    async with SlowAdmitRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        opening = asyncio.create_task(t.open())
        await asyncio.sleep(0.05)
        opening.cancel()
        with pytest.raises(asyncio.CancelledError):
            await opening
        assert t.state is SessionState.FAILED
        await t.open()
        assert t.state is SessionState.READY
        await t.close()


async def test_too_deep_frame_is_dropped_not_fatal() -> None:
    deep = '{"event":"x","data":' + "[" * 100_000 + "]" * 100_000 + "}"

    async def reply_after_deep(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await ws.send(deep)
        return ok("still here")

    async with FakeRuntime() as rt:
        rt.handlers["t.x"] = reply_after_deep
        t = Transport(rt.credentials(), "org.test.ext")
        await t.open()
        assert await t.call("t.x") == "still here"
        assert t.stats.dropped_frames == 1 and t.state is SessionState.READY
        await t.close()


async def test_failed_session_closes_its_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    async with FakeRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        await t.open()

        def boom(text: str) -> Any:
            raise RuntimeError("decoder bug")

        monkeypatch.setattr(protocol, "decode_frame", boom)
        await rt.connections[0].send('{"event":"x"}')
        await asyncio.wait_for(t.wait_closed(), 2)
        assert t.state is SessionState.FAILED
        for _ in range(40):
            if not rt.connections:
                break
            await asyncio.sleep(0.05)
        assert rt.connections == [], "a FAILED session kept its socket open"
        await t.close()


async def test_call_timeout_covers_waiting_for_the_socket() -> None:
    async with FakeRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        await t.open()
        await t._send_lock.acquire()  # a stuck send ahead of us
        try:
            started = time.monotonic()
            with pytest.raises(CallTimeoutError) as ei:
                await t.call("extensions.getStats", timeout=0.2)
            assert time.monotonic() - started < 1.0
            assert ei.value.outcome_unknown
            assert t.state is SessionState.READY
        finally:
            t._send_lock.release()
        await t.close()


async def test_close_propagates_its_own_cancellation() -> None:
    async with FakeRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        await t.open()
        task = asyncio.create_task(t.close())
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert t.state is SessionState.CLOSED


async def test_disconnect_ends_streams_and_waiters() -> None:
    async with FakeRuntime() as rt:
        client = await AsyncClient.connect(rt.credentials(), window_ready=True)
        stream = client.events.stream("x")
        plain = asyncio.create_task(client.events.wait_for("y"))
        filtered = asyncio.create_task(client.events.wait_for("y", lambda e: e.data == 1))
        handled: list[Any] = []
        sub = client.events.on("z", lambda e: handled.append(e.data))
        await asyncio.sleep(0.05)
        await rt.connections[0].close(code=1011)

        async def drain() -> None:
            async for _ in stream:
                pass

        with pytest.raises(ConnectionLostError):
            await asyncio.wait_for(drain(), 2)
        for w in (plain, filtered):
            with pytest.raises(ConnectionLostError):
                await asyncio.wait_for(w, 2)
        assert not sub.active
        with pytest.raises(ConnectionLostError):
            await client.events.wait_for("y", timeout=1)
        with pytest.raises(ConnectionLostError):
            await asyncio.wait_for(client.events.stream("x").__anext__(), 1)
        await client.close()


async def test_wait_for_predicate_runs_in_the_waiting_task() -> None:
    bus = EventBus()
    seen: list[Any] = []

    def pred(ev: Event) -> bool:
        seen.append(asyncio.current_task())
        return ev.data == 2

    waiter = asyncio.create_task(bus.wait_for("x", pred, timeout=2))
    await asyncio.sleep(0)
    for i in range(3):
        bus.feed_native(NativeEvent("x", i))
    assert seen == []  # nothing ran on the feeding (reader) path
    assert (await waiter).data == 2
    assert seen and all(t is waiter for t in seen)
    await bus.aclose()


async def test_aclose_is_bounded_and_reports_stubborn_handlers() -> None:
    bus = EventBus()
    release = asyncio.Event()

    async def stubborn(ev: Event) -> None:
        while not release.is_set():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                continue  # ignores cancellation

    bus.on("x", stubborn)
    bus.feed_native(NativeEvent("x", 1))
    await asyncio.sleep(0.05)
    started = time.monotonic()
    remaining = await bus.aclose(grace=0.2)
    assert time.monotonic() - started < 1.5
    assert remaining == ["x"]
    release.set()
    await asyncio.sleep(0)


async def test_once_handler_does_not_outlive_aclose() -> None:
    bus = EventBus()
    ran: list[int] = []
    gate = asyncio.Event()

    async def blocker(ev: Event) -> None:
        await gate.wait()

    async def once(ev: Event) -> None:
        ran.append(ev.data)

    bus.on("x", blocker)
    bus.once("y", once)
    bus.dispatch("y", 1)  # queued; the once-subscription is detached immediately
    await bus.aclose(grace=0.5)
    await asyncio.sleep(0.05)
    assert ran in ([], [1])  # either handled before close or cancelled; never after
    n = len(ran)
    await asyncio.sleep(0.05)
    assert len(ran) == n


async def test_wildcard_dispatch_delivers_once() -> None:
    bus = EventBus()
    got: list[str] = []
    bus.on("*", lambda e: got.append(e.name))
    bus.dispatch("*")
    await asyncio.sleep(0.1)
    assert got == ["*"]
    await bus.aclose()


class _NeverEOF(io.RawIOBase):
    """A stdin whose writer never closes it."""

    def __init__(self) -> None:
        self.release = __import__("threading").Event()

    def readable(self) -> bool:
        return True

    def read(self, n: int = -1) -> bytes:
        self.release.wait()
        return b""


async def test_stdin_bootstrap_has_a_deadline() -> None:
    stream = _NeverEOF()
    try:
        started = time.monotonic()
        with pytest.raises(StartupError, match="stdin"):
            await read_stdin(stream, 0.2)  # type: ignore[arg-type]
        with pytest.raises(StartupError, match="stdin"):
            read_stdin_blocking(stream, 0.2)  # type: ignore[arg-type]
        assert time.monotonic() - started < 2.0
    finally:
        stream.release.set()  # let the abandoned daemon readers finish
    assert read_stdin_blocking(io.BytesIO(b'{"a":1}'), 1.0) == b'{"a":1}'


async def test_failed_readiness_probe_ends_in_failed() -> None:
    from neutralino.errors import StartupError as SE

    async with FakeRuntime() as rt:
        rt.handlers["extensions.getStats"] = lambda d, r, w: ok({"loaded": [], "connected": []})
        t = Transport(rt.credentials(), "org.test.ext")
        with pytest.raises(SE):
            await t.open()
        assert t.state is SessionState.FAILED


async def test_unrecognised_response_keeps_a_bounded_excerpt() -> None:
    from neutralino.errors import ProtocolError

    async with FakeRuntime() as rt:
        rt.handlers["t.odd"] = lambda d, r, w: {"weird": "x" * 1000}
        t = Transport(rt.credentials(), "org.test.ext")
        await t.open()
        with pytest.raises(ProtocolError) as ei:
            await t.call("t.odd")
        assert ei.value.raw is not None and ei.value.raw.startswith('{"weird"')
        assert len(ei.value.raw) <= 200
        await t.close()


async def test_auto_window_gate_when_get_config_is_not_allowed(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An extension app whose nativeAllowList omits app.getConfig still connects;
    the gate stays closed (the safe default) until a window event arrives."""
    caplog.set_level(logging.INFO, logger="neutralino")
    async with FakeRuntime() as rt:
        rt.handlers["app.getConfig"] = lambda d, r, w: {
            "error": {
                "code": "NE_RT_NATPRME",
                "message": "Missing permission to execute the native method: app.getConfig",
            }
        }
        client = await AsyncClient.connect(rt.credentials())
        try:
            assert client.state is SessionState.READY
            assert not client.window_ready
            notes = [r for r in caplog.records if "app.getConfig" in r.getMessage()]
            assert len(notes) == 1 and notes[0].levelno >= logging.INFO
            await rt.event("windowFocus")
            await asyncio.wait_for(client.wait_window_ready(), 2)
        finally:
            await client.close()


async def test_user_close_ends_streams_cleanly() -> None:
    """Closing the client yourself is not a lost connection: streams end
    (StopAsyncIteration) and waiters raise NotReadyError."""
    async with FakeRuntime() as rt:
        client = await AsyncClient.connect(rt.credentials(), window_ready=True)
        stream = client.events.stream("x")
        got: list[Any] = []

        async def consume() -> None:
            async for ev in stream:
                got.append(ev.data)

        consumer = asyncio.create_task(consume())
        plain = asyncio.create_task(client.events.wait_for("y"))
        filtered = asyncio.create_task(client.events.wait_for("y", lambda e: e.data == 1))
        await rt.event("x", 1)
        await asyncio.sleep(0.05)
        await client.close()
        await asyncio.wait_for(consumer, 2)  # ends without an exception
        assert got == [1]
        for w in (plain, filtered):
            with pytest.raises(NotReadyError):
                await asyncio.wait_for(w, 2)
        with pytest.raises(NotReadyError):
            await client.events.wait_for("y", timeout=1)


async def test_window_gate_ignores_locally_dispatched_events() -> None:
    async with FakeRuntime() as rt:
        client = await AsyncClient.connect(rt.credentials(), window_ready=False)
        try:
            client.events.dispatch("windowFocus")
            client.events.dispatch("appClientConnect")
            assert not client.window_ready  # only the runtime proves the window exists
            await rt.event("windowShow")
            await asyncio.wait_for(client.wait_window_ready(), 2)
        finally:
            await client.close()


def _write_auth(path: Path, rt: FakeRuntime, mode: int = 0o600) -> Path:
    path.write_text(
        json.dumps({"nlPort": rt.port, "nlToken": rt.token, "nlConnectToken": rt.connect_token})
    )
    path.chmod(mode)
    return path


async def test_from_auth_file_refuses_unsafe_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakeRuntime() as rt:
        rt.handlers["app.getConfig"] = lambda d, r, w: ok({"defaultMode": "cloud"})
        shared = tmp_path / "shared"
        shared.mkdir(mode=0o775)
        shared.chmod(0o775)
        real = _write_auth(shared / "real.json", rt)
        link = shared / "auth_info.json"
        link.symlink_to(real)
        with pytest.raises(CredentialsError, match="symlink"):
            await AsyncClient.from_auth_file(link, "org.test.ext")
        with pytest.raises(CredentialsError, match="regular file"):
            await AsyncClient.from_auth_file(shared, "org.test.ext")
        assert rt.connections == []


@pytest.mark.skipif(sys.platform == "win32", reason="FIFOs, mode bits and uids are POSIX")
async def test_from_auth_file_refuses_posix_unsafe_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with FakeRuntime() as rt:
        rt.handlers["app.getConfig"] = lambda d, r, w: ok({"defaultMode": "cloud"})
        shared = tmp_path / "shared"
        shared.mkdir(mode=0o775)
        shared.chmod(0o775)
        real = _write_auth(shared / "real.json", rt)
        fifo = shared / "fifo"
        os.mkfifo(fifo, 0o600)
        with pytest.raises(CredentialsError, match="regular file"):
            await asyncio.wait_for(AsyncClient.from_auth_file(fifo, "org.test.ext"), 2)
        for mode in (0o666, 0o602, 0o620):
            real.chmod(mode)  # writable by others / by the group in a shared directory
            with pytest.raises(CredentialsError, match="writable"):
                await AsyncClient.from_auth_file(real, "org.test.ext")
        real.chmod(0o600)
        monkeypatch.setattr(os, "getuid", lambda: os.stat(real).st_uid + 1)
        with pytest.raises(CredentialsError, match="owned by another user"):
            await AsyncClient.from_auth_file(real, "org.test.ext")
        monkeypatch.undo()
        assert rt.connections == []  # nothing was sent anywhere


async def test_from_auth_file_accepts_private_file_and_keeps_it(tmp_path: Path) -> None:
    async with FakeRuntime() as rt:
        rt.handlers["app.getConfig"] = lambda d, r, w: ok({"defaultMode": "cloud"})
        private = tmp_path / ".tmp"
        private.mkdir(mode=0o700)
        # upstream writes the file with the process umask (0664 under umask 002);
        # inside a private directory nobody else can reach it
        auth = _write_auth(private / "auth_info.json", rt, 0o664)
        client = await AsyncClient.from_auth_file(auth, "org.test.ext")
        try:
            assert client.state is SessionState.READY
        finally:
            await client.close()
        assert auth.exists()  # documented: the caller owns and removes the file


def test_abandoned_stdin_reader_finishing_after_its_loop_closed_is_quiet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    errors: list[BaseException | None] = []
    monkeypatch.setattr(threading, "excepthook", lambda args: errors.append(args.exc_value))
    stream = _NeverEOF()
    with pytest.raises(StartupError):
        asyncio.run(read_stdin(stream, 0.05))  # type: ignore[arg-type]
    readers = [t for t in threading.enumerate() if t.name == "neutralino-stdin"]
    stream.release.set()  # the reader finishes now; its loop is closed
    for t in readers:
        t.join(2)
    assert errors == []

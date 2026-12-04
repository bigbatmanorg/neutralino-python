"""Fake-protocol fault tests for the transport (T03). Not native evidence."""

from __future__ import annotations

import asyncio
import json
import random
import traceback
from typing import Any

import pytest

from neutralino.errors import (
    CallTimeoutError,
    ConnectionLostError,
    NativeError,
    NotReadyError,
    ProtocolError,
    QueueFullError,
    StartupError,
    ValidationError,
)
from neutralino.protocol import NativeEvent
from neutralino.transport import SessionState, Transport
from neutralino.types import Limits
from tests.support.fake_runtime import NO_REPLY, FakeRuntime, MutePeer, ok


async def open_transport(rt: FakeRuntime, **kw: Any) -> Transport:
    t = Transport(rt.credentials(), "org.test.ext", **kw)
    await t.open()
    return t


async def test_ready_state_machine_and_close_idempotent() -> None:
    states: list[SessionState] = []
    async with FakeRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        t.add_state_listener(states.append)
        assert t.state is SessionState.NEW
        await t.open()
        assert t.state is SessionState.READY
        await t.close()
        await t.close()
        assert t.state is SessionState.CLOSED
    assert states == [
        SessionState.CONNECTING,
        SessionState.CONNECTED,
        SessionState.READY,
        SessionState.CLOSING,
        SessionState.CLOSED,
    ]


async def test_rejected_connect_token_and_unknown_id() -> None:
    async with FakeRuntime() as rt:
        bad = rt.credentials()
        bad = type(bad)(bad.port, bad.token, "WRONG", "org.test.ext")
        t = Transport(bad, "org.test.ext")
        with pytest.raises(ConnectionLostError, match="HTTP 400"):
            await t.open()
        assert t.state is SessionState.FAILED
        t2 = Transport(rt.credentials(), "org.unknown")
        with pytest.raises(ConnectionLostError):
            await t2.open()


async def test_extension_registered_after_auth_export_is_retried() -> None:
    """The pinned runtime writes auth_info.json (exportAuthInfo) before
    extensions::init() registers the ids (core/main.cpp __initExtra), so a fast
    first connect can get HTTP 400; under load this window is observable. A
    rejection is retried for a short grace period within the startup deadline."""
    async with FakeRuntime() as rt:
        rt.extension_ids.discard("org.test.ext")
        loop = asyncio.get_running_loop()
        loop.call_later(0.3, rt.extension_ids.add, "org.test.ext")
        t = Transport(rt.credentials(), "org.test.ext")
        await t.open()
        assert t.state is SessionState.READY
        await t.close()


async def test_connect_rejection_fails_after_the_grace_period() -> None:
    async with FakeRuntime() as rt:
        t = Transport(rt.credentials(), "org.never.registered")
        start = asyncio.get_running_loop().time()
        with pytest.raises(ConnectionLostError, match="HTTP 400"):
            await t.open()
        assert asyncio.get_running_loop().time() - start < 5.0  # not the 15 s startup timeout
        assert t.state is SessionState.FAILED


async def test_connection_refused() -> None:
    rt = FakeRuntime()
    await rt.start()
    creds = rt.credentials()
    await rt.stop()
    with pytest.raises(ConnectionLostError, match="cannot connect"):
        await Transport(creds, "org.test.ext").open()


async def test_ready_probe_requires_own_id_connected() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["extensions.getStats"] = lambda d, r, w: ok({"loaded": [], "connected": []})
        t = Transport(rt.credentials(), "org.test.ext")
        with pytest.raises(StartupError, match="connected"):
            await t.open()
        assert t.state in (SessionState.CLOSED, SessionState.FAILED)


async def test_ready_probe_permission_denied_is_actionable() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["extensions.getStats"] = lambda d, r, w: {
            "error": {"code": "NE_RT_NATPRME", "message": "Missing permission"}
        }
        with pytest.raises(StartupError, match="nativeAllowList"):
            await Transport(rt.credentials(), "org.test.ext").open()


async def test_calls_before_ready_fail_clearly() -> None:
    async with FakeRuntime() as rt:
        t = Transport(rt.credentials(), "org.test.ext")
        with pytest.raises(NotReadyError):
            await t.call("computer.getArch")


async def test_value_shapes_void_null_false_zero() -> None:
    async with FakeRuntime() as rt:
        rt.handlers.update(
            {
                "v.false": lambda d, r, w: ok(False),
                "v.zero": lambda d, r, w: ok(0),
                "v.null": lambda d, r, w: ok(None),
                "v.void": lambda d, r, w: ok(has_value=False),
                "v.empty": lambda d, r, w: ok(""),
                "v.echo": lambda d, r, w: ok(d),
            }
        )
        t = await open_transport(rt)
        assert await t.call("v.false") is False
        assert await t.call("v.zero") == 0
        assert await t.call("v.null") is None
        assert await t.call("v.void") is None
        assert await t.call("v.empty") == ""
        assert await t.call("v.echo", {"a": None}) == {"a": None}
        assert await t.call("v.echo") is None  # data omitted -> server sees None
        assert "data" not in rt.received[-1]
        await t.close()


async def test_native_errors_preserved_and_unknown_method() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["fs.fail"] = lambda d, r, w: {
            "error": {"code": "NE_FS_FILRDER", "message": "Unable to open file: /x"}
        }
        t = await open_transport(rt)
        with pytest.raises(NativeError) as ei:
            await t.call("fs.fail", {"path": "/x"})
        assert (ei.value.code, ei.value.message, ei.value.method) == (
            "NE_FS_FILRDER",
            "Unable to open file: /x",
            "fs.fail",
        )
        with pytest.raises(NativeError) as ei2:
            await t.call("no.such")
        assert ei2.value.code == "NE_RT_NATNTIM"
        await t.close()


async def test_150_concurrent_calls_out_of_order_with_interleaved_events() -> None:
    received_events: list[NativeEvent] = []

    async def slow_echo(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await asyncio.sleep(random.random() * 0.05)
        await rt.event("tick", {"n": d["n"]})
        return ok(d["n"])

    async with FakeRuntime() as rt:
        rt.handlers["t.echo"] = slow_echo
        t = await open_transport(rt, event_sink=received_events.append)
        results = await asyncio.gather(*(t.call("t.echo", {"n": i}) for i in range(150)))
        assert results == list(range(150))
        await asyncio.sleep(0.05)
        assert sorted(e.data["n"] for e in received_events if e.event == "tick") == list(range(150))
        assert t.stats.responses_matched >= 150
        await t.close()


async def test_wrong_id_duplicate_and_late_responses_are_ignored() -> None:
    async def tricky(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await rt.reply(ws, "not-a-pending-id", "t.x", ok("wrong"))
        await ws.send(json.dumps({"event": "noise", "data": None}))
        return ok("right")

    async with FakeRuntime() as rt:
        rt.handlers["t.x"] = tricky
        t = await open_transport(rt)
        assert await t.call("t.x") == "right"
        last_id = rt.received[-1]["id"]
        await rt.reply(rt.connections[0], last_id, "t.x", ok("duplicate"))
        await asyncio.sleep(0.05)
        assert t.stats.late_or_unknown_responses == 2
        assert t.state is SessionState.READY
        await t.close()


async def test_timeout_removes_pending_and_reports_unknown_outcome() -> None:
    async with FakeRuntime() as rt:
        late: list[Any] = []

        async def never(d: Any, rt_: FakeRuntime, ws: Any) -> Any:
            await asyncio.sleep(0.2)
            late.append(True)
            return ok("late")

        rt.handlers["t.slow"] = never
        t = await open_transport(rt)
        with pytest.raises(CallTimeoutError) as ei:
            await t.call("t.slow", timeout=0.05)
        assert ei.value.outcome_unknown and ei.value.method == "t.slow"
        assert isinstance(ei.value, TimeoutError)
        await asyncio.sleep(0.3)
        assert late and t.stats.late_or_unknown_responses == 1
        assert len(rt.received) == 2  # getStats + one t.slow: never resent
        await t.close()


async def test_cancellation_removes_pending() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
        t = await open_transport(rt)
        task = asyncio.create_task(t.call("t.hang"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert t._pending == {}
        await t.close()


async def test_disconnect_fails_all_pending() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
        t = await open_transport(rt)
        calls = [asyncio.create_task(t.call("t.hang")) for _ in range(20)]
        await asyncio.sleep(0.05)
        for ws in list(rt.connections):
            await ws.close(code=1011)
        for c in calls:
            with pytest.raises(ConnectionLostError):
                await c
        await t.wait_closed()
        assert t.state is SessionState.FAILED
        with pytest.raises(NotReadyError):
            await t.call("t.hang")


async def test_server_closing_normally_closes_session() -> None:
    async with FakeRuntime() as rt:
        t = await open_transport(rt)
        await rt.connections[0].close()
        await asyncio.wait_for(t.wait_closed(), 2)
        assert t.state is SessionState.CLOSED


async def test_bounded_outstanding_calls() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
        t = await open_transport(rt, limits=Limits(max_outstanding=5))
        calls = [asyncio.create_task(t.call("t.hang")) for _ in range(5)]
        await asyncio.sleep(0.02)
        with pytest.raises(QueueFullError):
            await t.call("t.hang")
        for c in calls:
            c.cancel()
        await asyncio.gather(*calls, return_exceptions=True)
        await t.close()


async def test_oversized_request_rejected_before_send() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["t.echo"] = lambda d, r, w: ok(d)
        t = await open_transport(rt, limits=Limits(max_message_bytes=4096))
        before = len(rt.received)
        with pytest.raises(ValidationError):
            await t.call("t.echo", {"s": "x" * 5000})
        assert len(rt.received) == before
        await t.close()


async def test_oversized_incoming_message_fails_session_explicitly() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["t.big"] = lambda d, r, w: ok("x" * 10_000)
        t = await open_transport(rt, limits=Limits(max_message_bytes=4096))
        with pytest.raises(ConnectionLostError):
            await t.call("t.big")
        await t.wait_closed()
        assert t.state is SessionState.FAILED


async def test_fragmented_utf8_message_reassembled() -> None:
    async def fragmented(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        text = json.dumps(
            {
                "id": rt.received[-1]["id"],
                "method": "t.frag",
                "data": ok("žluťoučký kůň ✓ 😀" * 100),
            },
            ensure_ascii=False,
        )
        raw = text.encode()
        # split inside multi-byte sequences on purpose
        parts = [raw[i : i + 7] for i in range(0, len(raw), 7)]
        await ws.send(parts)  # iterable of bytes -> fragmented message, but binary opcode
        return NO_REPLY

    async def fragmented_text(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        text = json.dumps(
            {
                "id": rt.received[-1]["id"],
                "method": "t.frag",
                "data": ok("žluťoučký kůň ✓ 😀" * 100),
            },
            ensure_ascii=False,
        )
        await ws.send([text[i : i + 5] for i in range(0, len(text), 5)])
        return NO_REPLY

    async with FakeRuntime() as rt:
        rt.handlers["t.frag"] = fragmented_text
        t = await open_transport(rt)
        assert await t.call("t.frag") == "žluťoučký kůň ✓ 😀" * 100
        # a binary frame is a protocol violation: explicit failure, not a hang
        rt.handlers["t.frag"] = fragmented
        with pytest.raises(ConnectionLostError):
            await t.call("t.frag")
        await t.wait_closed()
        assert isinstance(t.close_cause, ProtocolError)


async def test_invalid_json_from_runtime_fails_session() -> None:
    async def garbage(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await ws.send("{not json")
        return NO_REPLY

    async with FakeRuntime() as rt:
        rt.handlers["t.g"] = garbage
        t = await open_transport(rt)
        with pytest.raises(ConnectionLostError):
            await t.call("t.g")
        assert isinstance(t.close_cause, ProtocolError)


async def test_event_sink_errors_do_not_break_reader() -> None:
    def bad_sink(e: NativeEvent) -> None:
        raise RuntimeError("boom")

    async with FakeRuntime() as rt:
        rt.handlers["t.x"] = lambda d, r, w: ok(1)
        t = await open_transport(rt, event_sink=bad_sink)
        await rt.event("e1")
        assert await t.call("t.x") == 1
        assert t.stats.event_sink_errors == 1
        await t.close()


async def test_reconnect_creates_new_generation_and_ignores_stale() -> None:
    """A response arriving on the old generation's socket never resolves a call
    of the new generation, even when it carries that call's id."""
    async with FakeRuntime() as rt:
        rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
        t = await open_transport(rt)
        g1 = t.generation
        # Keep the generation-1 socket and its reader alive behind the transport's
        # back (as a superseded open would), then reopen: two generations coexist.
        stale_conn = rt.connections[0]
        old_reader = t._reader
        t._ws, t._reader = None, None
        await t.close()
        await t.open()
        assert t.generation == g1 + 1 and len(rt.connections) == 2
        assert old_reader is not None and not old_reader.done()
        new_conn = next(c for c in rt.connections if c is not stale_conn)
        call = asyncio.create_task(t.call("t.hang"))
        while not rt.received or rt.received[-1]["method"] != "t.hang":
            await asyncio.sleep(0.005)
        rid = rt.received[-1]["id"]
        await rt.reply(stale_conn, rid, "t.hang", ok("stale"))  # same id, old socket
        await asyncio.sleep(0.05)
        assert not call.done(), "a generation-1 frame resolved a generation-2 call"
        assert t.stats.late_or_unknown_responses == 1
        await rt.reply(new_conn, rid, "t.hang", ok("fresh"))
        assert await asyncio.wait_for(call, 2) == "fresh"
        await stale_conn.close()
        await asyncio.wait_for(old_reader, 2)
        assert t.state is SessionState.READY  # the old reader ending does not touch gen 2
        await t.close()


async def test_reopen_while_first_connect_pending_keeps_sockets_apart() -> None:
    """close() during CONNECTING, then open() again before the first connect
    finishes: the superseded open closes its own socket and never becomes the
    session's socket; the new generation works normally."""
    from tests.protocol.test_lifecycle_bounds import SlowAdmitRuntime

    async with SlowAdmitRuntime() as rt:
        rt.handlers["t.x"] = lambda d, r, w: ok(1)
        t = Transport(rt.credentials(), "org.test.ext", limits=Limits(startup_timeout=5))
        states: list[SessionState] = []
        t.add_state_listener(states.append)
        first = asyncio.create_task(t.open())
        await asyncio.sleep(0.05)
        await t.close()
        second = asyncio.create_task(t.open(verify_ready=False))
        with pytest.raises(ConnectionLostError):
            await asyncio.wait_for(first, 3)
        await asyncio.wait_for(second, 3)
        assert t.state is SessionState.READY and t.generation == 2
        assert await asyncio.wait_for(t.call("t.x"), 2) == 1
        await asyncio.sleep(0.1)
        assert len(rt.connections) == 1  # the superseded socket was closed by its open
        assert SessionState.FAILED not in states
        await t.close()
        assert t.state is SessionState.CLOSED


async def test_fragmented_text_split_inside_utf8_sequences() -> None:
    payload = "žluťoučký kůň ✓ 😀" * 100

    async def split_bytes(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        raw = json.dumps(
            {"id": rt.received[-1]["id"], "method": "t.frag", "data": ok(payload)},
            ensure_ascii=False,
        ).encode()
        parts = [raw[i : i + 5] for i in range(0, len(raw), 5)]
        split = 0
        for p in parts:
            try:
                p.decode()
            except UnicodeDecodeError:
                split += 1
        assert split > 100  # many code points really straddle fragment boundaries
        await ws.send(parts, text=True)  # one text message, byte-level fragments
        return NO_REPLY

    async with FakeRuntime() as rt:
        rt.handlers["t.frag"] = split_bytes
        t = await open_transport(rt)
        assert await t.call("t.frag") == payload
        assert t.state is SessionState.READY
        await t.close()


async def test_fragmented_message_above_limit_fails_session() -> None:
    async def big(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        raw = json.dumps({"id": rt.received[-1]["id"], "method": "t.big", "data": ok("x" * 20_000)})
        await ws.send([raw[i : i + 1000] for i in range(0, len(raw), 1000)])  # 1 kB fragments
        return NO_REPLY

    async with FakeRuntime() as rt:
        rt.handlers["t.big"] = big
        t = await open_transport(rt, limits=Limits(max_message_bytes=8192))
        with pytest.raises(ConnectionLostError):
            await t.call("t.big")
        await asyncio.wait_for(t.wait_closed(), 2)
        assert t.state is SessionState.FAILED
        assert isinstance(t.close_cause, ConnectionLostError)
        assert "max_message_bytes" in str(t.close_cause)


async def test_cancelled_close_still_tears_the_socket_down() -> None:
    """The peer never answers the closing handshake; the caller cancels close()."""
    async with MutePeer() as peer:
        t = Transport(peer.credentials(), "org.test.ext", limits=Limits(shutdown_grace=0.5))
        await t.open(verify_ready=False)
        reader = t._reader
        ws = t._ws
        assert reader is not None and ws is not None
        closing = asyncio.create_task(t.close())
        await asyncio.sleep(0.1)
        closing.cancel()
        with pytest.raises(asyncio.CancelledError):
            await closing
        assert t.state is SessionState.CLOSED
        await asyncio.wait_for(asyncio.wait({reader}), 1.0)
        assert reader.done()
        await asyncio.wait_for(peer.eof.wait(), 1.0)  # the peer saw the socket close
        assert ws.transport.is_closing()


async def test_close_during_readiness_probe_ends_closed() -> None:
    async with FakeRuntime() as rt:
        orig = rt.handlers["extensions.getStats"]

        async def slow(d: Any, r: FakeRuntime, w: Any) -> Any:
            await asyncio.sleep(0.3)
            return orig(d, r, w)

        rt.handlers["extensions.getStats"] = slow
        t = Transport(rt.credentials(), "org.test.ext")
        states: list[SessionState] = []
        t.add_state_listener(states.append)
        opening = asyncio.create_task(t.open())
        await asyncio.sleep(0.1)
        assert t.state is SessionState.CONNECTED
        await t.close()
        with pytest.raises(ConnectionLostError):
            await opening
        assert t.state is SessionState.CLOSED
        assert SessionState.FAILED not in states


async def test_disconnect_while_waiting_for_send_lock_leaves_no_unretrieved_futures() -> None:
    import gc

    loop = asyncio.get_running_loop()
    reported: list[dict[str, Any]] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda lp, ctx: reported.append(ctx))
    try:
        async with FakeRuntime() as rt:
            rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
            t = await open_transport(rt)
            await t._send_lock.acquire()  # a send in progress
            calls = [asyncio.create_task(t.call("t.hang", timeout=5)) for _ in range(3)]
            await asyncio.sleep(0.05)
            await rt.connections[0].close(code=1011)
            await asyncio.wait_for(t.wait_closed(), 2)
            t._send_lock.release()
            results = await asyncio.gather(*calls, return_exceptions=True)
            assert all(isinstance(r, ConnectionLostError) for r in results)
            del calls, results
            for _ in range(3):
                gc.collect()
                await asyncio.sleep(0.01)
    finally:
        loop.set_exception_handler(previous)
    assert [c.get("message") for c in reported] == []


async def test_send_no_reply_completes_on_close() -> None:
    async def exit_(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await asyncio.sleep(0.02)
        await ws.close()
        return NO_REPLY

    async with FakeRuntime() as rt:
        rt.handlers["app.exit"] = exit_
        t = await open_transport(rt)
        await t.send_no_reply("app.exit", {"code": 0}, timeout=2)
        assert t.state is SessionState.CLOSED


async def test_send_no_reply_times_out_if_runtime_stays() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["app.exit"] = lambda d, r, w: NO_REPLY
        t = await open_transport(rt)
        with pytest.raises(CallTimeoutError):
            await t.send_no_reply("app.exit", timeout=0.05)
        await t.close()


async def test_token_not_in_repr_or_logs(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    async with FakeRuntime() as rt:
        t = await open_transport(rt)
        await rt.reply(rt.connections[0], "zzz", "x.y", ok(1))
        await asyncio.sleep(0.02)
        await t.close()
        client_side = [r for r in caplog.records if not r.name.startswith("websockets.server")]
        text = "\n".join(r.getMessage() for r in client_side) + repr(t)
        assert any(r.name.startswith("neutralino") for r in client_side)
        assert rt.token not in text and rt.connect_token not in text


def _locals_text(exc: BaseException) -> str:
    """What a locals-capturing crash reporter would record for ``exc``."""
    te = traceback.TracebackException.from_exception(exc, capture_locals=True)
    return "".join(te.format())


async def test_tokens_absent_from_traceback_locals(tmp_path: Any) -> None:
    from neutralino.client import AsyncClient
    from tests.protocol.test_lifecycle_bounds import SlowAdmitRuntime

    captured: list[BaseException] = []

    async def capture(aw: Any) -> None:
        try:
            await aw
        except Exception as e:
            captured.append(e)
        else:
            raise AssertionError("expected a failure")

    async with FakeRuntime() as rt:
        secrets = (rt.token, rt.connect_token)
        rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
        # connect failures: HTTP 400 (unknown id), refused, timed out
        await capture(Transport(rt.credentials(), "org.unknown").open())
        closed = FakeRuntime(token=rt.token)
        await closed.start()
        refused = closed.credentials()
        await closed.stop()
        await capture(Transport(refused, "org.test.ext").open())
        await capture(AsyncClient.connect(refused))
        auth = tmp_path / "auth_info.json"
        auth.write_text(
            json.dumps(
                {"nlPort": refused.port, "nlToken": rt.token, "nlConnectToken": rt.connect_token}
            )
        )
        auth.chmod(0o600)
        await capture(AsyncClient.from_auth_file(auth, "org.test.ext"))
        # call timeout, send_no_reply timeout, oversized request
        t = await open_transport(rt, limits=Limits(max_message_bytes=4096))
        await capture(t.call("t.hang", timeout=0.05))
        await capture(t.send_no_reply("t.hang", timeout=0.05))
        await capture(t.call("t.hang", {"s": "x" * 5000}))
        # connection lost while waiting for the response and while sending
        waiting = asyncio.create_task(t.call("t.hang", timeout=5))
        await t._send_lock.acquire()
        sending = asyncio.create_task(t.call("t.hang", timeout=5))
        await asyncio.sleep(0.05)
        await rt.connections[0].close(code=1011)
        await asyncio.wait_for(t.wait_closed(), 2)
        t._send_lock.release()
        await capture(waiting)
        await capture(sending)
    async with SlowAdmitRuntime() as slow:
        slow.token = rt.token
        await capture(
            Transport(slow.credentials(), "org.test.ext", limits=Limits(startup_timeout=0.1)).open()
        )
    kinds = [type(e).__name__ for e in captured]
    assert kinds.count("ConnectionLostError") >= 5 and "CallTimeoutError" in kinds
    assert "ValidationError" in kinds
    assert any("while sending" in str(e) for e in captured)
    for e in captured:
        text = _locals_text(e)
        for secret in secrets:
            assert secret not in text, f"secret in traceback locals of {e!r}:\n{text}"

"""Incoming native frame validation (audit A16). Fake-protocol tests, not native evidence.

Policy (see ``protocol.decode_frame``): the pinned runtime serialises every frame
with nlohmann::json (``helpers::jsonToString``), which cannot emit NaN/Infinity,
duplicate keys or integers outside int64/uint64. A frame that does is a protocol
violation and fails the session. Over-deep data is the one class the runtime can
legitimately relay (page-originated event data), so it is dropped and counted;
an over-deep *response* fails only its own call.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from neutralino import protocol
from neutralino.errors import ConnectionLostError, NativeError, ProtocolError, ValidationError
from neutralino.protocol import FrameTooDeepError, NativeEvent, NativeResponse
from neutralino.transport import SessionState, Transport
from neutralino.types import Limits
from tests.support.fake_runtime import NO_REPLY, FakeRuntime, ok

FIXTURES = Path(__file__).resolve().parents[2] / "contracts" / "fixtures" / "native"


def nested(depth: int) -> str:
    """JSON text whose innermost leaf sits ``depth`` levels below the top-level value."""
    return "[" * depth + "0" + "]" * depth


# ----------------------------------------------------------------- codec level
@pytest.mark.parametrize("const", ["NaN", "Infinity", "-Infinity"])
def test_nonfinite_constants_are_rejected(const: str) -> None:
    with pytest.raises(ProtocolError, match="non-finite"):
        protocol.decode_frame('{"event":"sample","data":' + const + "}")
    with pytest.raises(ProtocolError, match="non-finite"):
        protocol.decode_frame('{"id":"a","method":"m.x","data":{"returnValue":[' + const + "]}}")


def test_float_overflowing_to_infinity_is_rejected() -> None:
    with pytest.raises(ProtocolError, match="non-finite"):
        protocol.decode_frame('{"event":"sample","data":1e400}')


@pytest.mark.parametrize("value", [2**64, -(2**63) - 1])
def test_integers_outside_native_range_are_rejected(value: int) -> None:
    with pytest.raises(ProtocolError, match="64-bit"):
        protocol.decode_frame(json.dumps({"event": "sample", "data": value}))


def test_native_integer_range_preserved_exactly() -> None:
    data = [-(2**63), 2**64 - 1, 2**53 + 1, 0, -1, 1.5, 1e308]
    frame = protocol.decode_frame(json.dumps({"event": "e", "data": data}))
    assert isinstance(frame, NativeEvent) and frame.data == data
    assert [type(v) for v in frame.data] == [int, int, int, int, int, float, float]


def test_huge_integer_literal_is_a_protocol_error_not_valueerror() -> None:
    text = '{"event":"e","data":' + "9" * 5000 + "}"
    with pytest.raises(ProtocolError):
        protocol.decode_frame(text)


@pytest.mark.parametrize(
    "raw",
    [
        '{"id":"a","id":"b","method":"m.x","data":null}',
        '{"event":"e","data":{"k":1,"k":2}}',
        '{"id":"a","method":"m.x","data":{"success":true,"returnValue":[{"x":1,"x":1}]}}',
    ],
)
def test_duplicate_keys_are_rejected(raw: str) -> None:
    with pytest.raises(ProtocolError, match="duplicate"):
        protocol.decode_frame(raw)


def test_configured_depth_applies_to_data_like_outgoing() -> None:
    # Same semantics as check_json(data, max_depth=n) on the way out.
    protocol.check_json(json.loads(nested(4)), max_depth=4)
    with pytest.raises(ValidationError):
        protocol.check_json(json.loads(nested(5)), max_depth=4)
    ok_ev = protocol.decode_frame('{"event":"e","data":' + nested(4) + "}", max_depth=4)
    assert isinstance(ok_ev, NativeEvent)
    with pytest.raises(FrameTooDeepError) as ei:
        protocol.decode_frame('{"event":"e","data":' + nested(5) + "}", max_depth=4)
    assert ei.value.request_id is None
    with pytest.raises(FrameTooDeepError) as ei:
        protocol.decode_frame('{"id":"r1","method":"m.x","data":' + nested(5) + "}", max_depth=4)
    assert (ei.value.request_id, ei.value.method) == ("r1", "m.x")
    # Default is Limits().max_json_depth, well below the parser recursion limit.
    with pytest.raises(FrameTooDeepError):
        protocol.decode_frame('{"event":"e","data":' + nested(Limits().max_json_depth + 1) + "}")


def test_depth_diagnostic_never_contains_payload() -> None:
    secret = '{"s3cr3t":' * 10 + "1" + "}" * 10
    with pytest.raises(FrameTooDeepError) as ei:
        protocol.decode_frame('{"event":"e","data":' + secret + "}", max_depth=3)
    assert "s3cr3t" not in str(ei.value)


@pytest.mark.parametrize(
    "raw",
    [
        '{"id":"a","method":5,"data":null}',
        '{"id":null,"data":null}',
        '{"event":null}',
        '{"neither":1}',
    ],
)
def test_invalid_envelopes_are_protocol_errors(raw: str) -> None:
    with pytest.raises(ProtocolError):
        protocol.decode_frame(raw)


def test_every_captured_fixture_round_trips_unchanged() -> None:
    caps = json.loads((FIXTURES / "captures.json").read_text())
    for name, cap in caps.items():
        msg = cap.get("message")
        if not isinstance(msg, dict) or "id" not in msg:
            continue
        frame = protocol.decode_frame(json.dumps(msg))
        assert isinstance(frame, NativeResponse), name
        assert frame.method == msg["method"] and frame.data == msg["data"], name


def test_error_details_are_preserved() -> None:
    raw = {
        "id": "r",
        "method": "fs.x",
        "data": {"error": {"code": "NE_FS_X", "message": "m", "path": "/p", "n": 2**63 - 1}},
    }
    frame = protocol.decode_frame(json.dumps(raw))
    assert isinstance(frame, NativeResponse)
    with pytest.raises(NativeError) as ei:
        protocol.decode_result(frame)
    assert ei.value.code == "NE_FS_X" and ei.value.details == {"path": "/p", "n": 2**63 - 1}


# ------------------------------------------------------------- transport level
async def _open(rt: FakeRuntime, **kw: Any) -> Transport:
    t = Transport(rt.credentials(), "org.test.ext", **kw)
    await t.open()
    return t


async def test_response_with_wrong_method_is_ignored_like_unknown_id() -> None:
    async def wrong_then_right(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        rid = rt.received[-1]["id"]
        await rt.reply(ws, rid, "t.other", ok("wrong method"))
        await ws.send(json.dumps({"id": rid, "data": ok("no method")}))
        return ok("right")

    async with FakeRuntime() as rt:
        rt.handlers["t.x"] = wrong_then_right
        t = await _open(rt)
        assert await t.call("t.x") == "right"
        assert t.stats.late_or_unknown_responses == 2
        assert t.state is SessionState.READY
        await t.close()


@pytest.mark.parametrize(
    ("payload", "needle"),
    [
        ('{"event":"e","data":NaN}', "non-finite"),
        ('{"event":"e","data":' + "9" * 5000 + "}", "number"),
        ('{"event":"e","data":{"a":1,"a":2}}', "duplicate"),
    ],
)
async def test_invalid_incoming_frame_fails_session_with_protocol_error(
    payload: str, needle: str
) -> None:
    async def bad(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await ws.send(payload)
        return NO_REPLY

    async with FakeRuntime() as rt:
        rt.handlers["t.bad"] = bad
        t = await _open(rt)
        with pytest.raises(ConnectionLostError):
            await asyncio.wait_for(t.call("t.bad"), 5)
        await t.wait_closed()
        assert t.state is SessionState.FAILED
        assert isinstance(t.close_cause, ProtocolError)
        assert needle in str(t.close_cause)


async def test_event_deeper_than_configured_depth_is_dropped_not_delivered() -> None:
    got: list[NativeEvent] = []

    async def deep_then_reply(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await ws.send('{"event":"deep","data":' + nested(9) + "}")
        await ws.send('{"event":"fine","data":' + nested(8) + "}")
        return ok("still here")

    async with FakeRuntime() as rt:
        rt.handlers["t.x"] = deep_then_reply
        t = await _open(rt, limits=Limits(max_json_depth=8), event_sink=got.append)
        assert await t.call("t.x") == "still here"
        assert [e.event for e in got] == ["fine"]
        assert t.stats.dropped_frames == 1 and t.state is SessionState.READY
        await t.close()


async def test_response_deeper_than_configured_depth_fails_only_its_call() -> None:
    async with FakeRuntime() as rt:
        rt.handlers["t.deep"] = lambda d, r, w: ok(json.loads(nested(20)))
        rt.handlers["t.x"] = lambda d, r, w: ok(1)
        t = await _open(rt, limits=Limits(max_json_depth=8, request_timeout=5))
        with pytest.raises(ProtocolError, match="deeper"):
            await asyncio.wait_for(t.call("t.deep"), 2)
        assert await t.call("t.x") == 1
        assert t.stats.dropped_frames == 1 and t.state is SessionState.READY
        await t.close()


async def test_late_response_after_cancel_is_ignored() -> None:
    gate = asyncio.Event()

    async def slow(d: Any, rt: FakeRuntime, ws: Any) -> Any:
        await gate.wait()
        return ok("late")

    async with FakeRuntime() as rt:
        rt.handlers["t.slow"] = slow
        rt.handlers["t.x"] = lambda d, r, w: ok(2)
        t = await _open(rt)
        task = asyncio.create_task(t.call("t.slow"))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        gate.set()
        await asyncio.sleep(0.05)
        assert await t.call("t.x") == 2
        assert t.stats.late_or_unknown_responses == 1 and t.state is SessionState.READY
        await t.close()


async def test_late_response_after_reconnect_is_ignored() -> None:
    """A generation-1 call's id answered on the generation-2 socket resolves
    nothing (the stale-socket case is covered by
    test_transport.py::test_reconnect_creates_new_generation_and_ignores_stale)."""
    async with FakeRuntime() as rt:
        rt.handlers["t.hang"] = lambda d, r, w: NO_REPLY
        rt.handlers["t.x"] = lambda d, r, w: ok(3)
        t = await _open(rt)
        old = asyncio.create_task(t.call("t.hang"))
        while not rt.received or rt.received[-1]["method"] != "t.hang":
            await asyncio.sleep(0.005)
        old_rid = rt.received[-1]["id"]
        await t.close()
        with pytest.raises(ConnectionLostError):
            await old
        await t.open()
        await rt.reply(rt.connections[-1], old_rid, "t.hang", ok("stale"))
        assert await t.call("t.x") == 3
        assert t.stats.late_or_unknown_responses == 1 and t.state is SessionState.READY
        await t.close()

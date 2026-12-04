"""RPC v1 unit tests against an in-memory host (not native evidence)."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.errors import RpcError, ValidationError
from neutralino.events import EventBus
from neutralino.protocol import NativeEvent
from neutralino.rpc import RPC_EVENT, Registry, RpcContext, RpcEndpoint, RpcLimits, validate_message
from neutralino.types import Limits

FIX = json.loads(
    (Path(__file__).resolve().parents[2] / "contracts" / "rpc" / "fixtures.json").read_text()
)


# ----------------------------------------------------------- validation
@pytest.mark.parametrize("name", sorted(FIX["valid"]))
def test_valid_fixtures(name: str) -> None:
    validate_message(FIX["valid"][name])


@pytest.mark.parametrize("name", sorted(FIX["invalid"]))
def test_invalid_fixtures(name: str) -> None:
    with pytest.raises(ValidationError):
        validate_message(FIX["invalid"][name])


def test_generated_invalid_cases() -> None:
    deep: Any = 1
    for _ in range(70):
        deep = [deep]
    with pytest.raises(ValidationError):
        validate_message({**FIX["valid"]["result"], "value": deep})
    with pytest.raises(ValidationError):
        validate_message({**FIX["valid"]["result"], "value": float("nan")})
    with pytest.raises(ValidationError):
        validate_message({**FIX["valid"]["result"], "value": "x" * (5 * 1024 * 1024)})


# -------------------------------------------------------------- registry
def test_registry_rules() -> None:
    r = Registry()

    def ok(a: int, b: str = "x") -> None: ...

    unreg = r.register("ok", ok)
    with pytest.raises(ValidationError):
        r.register("ok", ok)
    with pytest.raises(ValidationError):
        r.register("bad name", ok)
    with pytest.raises(ValidationError):
        r.register("gen", ok, stream=True)

    def gen() -> Any:
        yield 1

    with pytest.raises(ValidationError):
        r.register("gen", gen)

    def positional(a: int, /) -> None: ...

    with pytest.raises(ValidationError):
        r.register("pos", positional)
    with pytest.raises(ValidationError):
        r.register("s", ok, schema={"type": "object", "pattern": "x"})
    m = r.get("ok")
    assert m is not None
    assert r.bind(m, {"a": 1}) == {"a": 1}
    for bad in ({}, {"a": "1"}, {"a": True}, {"a": 1, "zz": 2}, {"a": 1, "ctx": 1}):
        with pytest.raises(RpcError) as ei:
            r.bind(m, bad)
        assert ei.value.code == "INVALID_PARAMS"
    assert [i.name for i in r.discover()] == ["ok"]
    info = r.discover()[0].to_json()
    assert info == {
        "name": "ok",
        "stream": False,
        "params": ["a", "b"],
        "required": ["a"],
        "schema": None,
        "description": None,
    }
    unreg()
    assert r.get("ok") is None


def test_case_sensitive_names() -> None:
    r = Registry()
    r.register("Get", lambda: 1)
    r.register("get", lambda: 2)
    assert r.names() == ["Get", "get"]


# ------------------------------------------------------- in-memory host
class _App:
    def __init__(self, host: FakeHost) -> None:
        self.host = host

    async def broadcast(self, event: str, data: Any = None, *, timeout: Any = None) -> None:
        assert event == RPC_EVENT
        self.host.sent.append(json.loads(json.dumps(data)))
        await asyncio.sleep(0)
        for listener in list(self.host.listeners):
            listener(data)


class FakeHost:
    extension_id = "org.example.backend"
    closed = False

    def __init__(self) -> None:
        self.events = EventBus(None)
        self.limits = Limits()
        self.app = _App(self)
        self.sent: list[dict[str, Any]] = []
        self.listeners: list[Any] = []


class FakePage:
    """A protocol-correct peer in Python, standing in for the JS companion."""

    def __init__(self, host: FakeHost, peer_id: str = "ui-1") -> None:
        self.host = host
        self.id = peer_id
        self.session: str | None = None
        self.generation: str | None = None
        self.inbox: list[dict[str, Any]] = []
        self.got = asyncio.Event()
        host.listeners.append(self._on)

    def _on(self, msg: dict[str, Any]) -> None:
        if msg["to"] != self.id:
            return
        if msg["kind"] == "welcome":
            self.session, self.generation = msg["session"], msg["generation"]
        self.inbox.append(msg)
        self.got.set()

    def send(self, kind: str, rid: str, **fields: Any) -> None:
        session = None if kind == "hello" else self.session
        msg = {
            "v": 1,
            "kind": kind,
            "session": session,
            "from": self.id,
            "to": self.host.extension_id,
            "id": rid,
            **fields,
        }
        if kind != "hello":
            msg["generation"] = self.generation
        self.host.events.feed_native(NativeEvent(RPC_EVENT, msg))

    async def hello(self) -> None:
        self.send("hello", "h-" + self.id, capabilities=["rpc"])
        await self.wait(lambda m: m["kind"] == "welcome")

    async def wait(self, pred: Any, timeout: float = 3.0) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            for m in self.inbox:
                if pred(m):
                    self.inbox.remove(m)
                    return m
            self.got.clear()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"no matching message; inbox={self.inbox}")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.got.wait(), remaining)

    async def call(self, method: str, params: Any = None, rid: str = "c1") -> dict[str, Any]:
        self.send("request", rid, method=method, params=params, stream=False)
        return await self.wait(lambda m: m["id"] == rid and m["kind"] in ("result", "error"))


async def endpoint(reg: Registry, **lim: Any) -> tuple[FakeHost, RpcEndpoint]:
    host = FakeHost()
    ep = RpcEndpoint(host, reg, limits=RpcLimits(**lim))  # type: ignore[arg-type]
    ep.start()
    return host, ep


async def test_handshake_request_result_and_errors() -> None:
    reg = Registry()

    def get_users(department: str) -> list[dict[str, str]]:
        return [{"department": department, "name": "Alice"}]

    async def fail() -> None:
        raise RpcError("APP_DENIED", "not allowed", {"why": "test"})

    def crash() -> None:
        raise ValueError("secret detail /etc/x")

    reg.register("get_users", get_users)
    reg.register("fail", fail)
    reg.register("crash", crash)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    assert page.session == ep.session and ep.ready_peers() == ["ui-1"]
    r = await page.call("get_users", {"department": "IT"})
    assert r["kind"] == "result" and r["value"] == [{"department": "IT", "name": "Alice"}]
    assert (await page.call("nope", rid="c2"))["error"]["code"] == "METHOD_NOT_FOUND"
    assert (await page.call("get_users", {"x": 1}, rid="c3"))["error"]["code"] == "INVALID_PARAMS"
    e = (await page.call("fail", rid="c4"))["error"]
    assert e == {"code": "APP_DENIED", "message": "not allowed", "details": {"why": "test"}}
    e2 = (await page.call("crash", rid="c5"))["error"]
    assert e2 == {"code": "INTERNAL_ERROR", "message": "internal error"}  # no leak
    await ep.close()


async def test_wrong_session_recipient_and_duplicates_ignored() -> None:
    reg = Registry()
    calls: list[int] = []
    reg.register("inc", lambda: calls.append(1) or len(calls))
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    good_session = page.session
    page.session = "s-wrong"
    page.send("request", "x1", method="inc", params=None, stream=False)
    page.session = good_session
    msg = {
        "v": 1,
        "kind": "request",
        "session": page.session,
        "generation": page.generation,
        "from": "ui-1",
        "to": "other.ext",
        "id": "x2",
        "method": "inc",
        "params": None,
        "stream": False,
    }
    host.events.feed_native(NativeEvent(RPC_EVENT, msg))
    await asyncio.sleep(0.05)
    assert calls == []
    assert (await page.call("inc", rid="d1"))["value"] == 1
    page.send("request", "d1", method="inc", params=None, stream=False)  # replay
    await asyncio.sleep(0.05)
    assert calls == [1]
    host.events.feed_native(NativeEvent(RPC_EVENT, {"not": "rpc"}))
    host.events.feed_native(NativeEvent(RPC_EVENT, "garbage"))
    await asyncio.sleep(0.02)
    assert ep.stats["rejected"] >= 4
    await ep.close()


async def test_hello_retry_is_idempotent_and_reload_resets() -> None:
    reg = Registry()
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    gen = page.generation
    page.send("hello", "h-ui-1", capabilities=["rpc"])
    w = await page.wait(lambda m: m["kind"] == "welcome")
    assert w["generation"] == gen
    page.send("hello", "h-ui-1-reload", capabilities=["rpc"])
    w2 = await page.wait(lambda m: m["kind"] == "welcome")
    assert w2["generation"] != gen
    await ep.close()


async def test_stale_session_gets_bye_once() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    page.session, page.generation = "s-old", "g-old"
    page.send("request", "r1", method="x", params=None, stream=False)
    page.send("request", "r2", method="x", params=None, stream=False)
    bye = await page.wait(lambda m: m["kind"] == "bye")
    assert bye["reason"] == "unknown session"
    await asyncio.sleep(0.05)
    assert not any(m["kind"] == "bye" for m in page.inbox)
    await ep.close()


async def test_streaming_credit_order_and_terminal() -> None:
    reg = Registry()

    async def count(n: int):  # type: ignore[no-untyped-def]
        for i in range(n):
            yield i

    reg.register("count", count, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "s1", method="count", params={"n": 50}, stream=True, credit=4)
    await asyncio.sleep(0.1)
    chunks = [m for m in page.inbox if m["kind"] == "chunk"]
    assert [c["seq"] for c in chunks] == [0, 1, 2, 3]  # credit cap respected
    got: list[int] = []
    while True:
        m = await page.wait(lambda m: m["id"] == "s1")
        if m["kind"] == "chunk":
            got.append(m["value"])
            page.send("credit", "s1", count=1)
        else:
            assert m["kind"] == "result" and m["value"] is None
            break
    assert got == list(range(50))
    await ep.close()


async def test_sync_generator_stream_and_return_value() -> None:
    reg = Registry()

    def lines(n: int):  # type: ignore[no-untyped-def]
        for i in range(n):
            yield f"line {i}"
        return {"total": n}

    reg.register("lines", lines, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "s2", method="lines", params={"n": 3}, stream=True, credit=16)
    res = await page.wait(lambda m: m["kind"] == "result")
    assert res["value"] == {"total": 3}
    assert [m["value"] for m in page.inbox if m["kind"] == "chunk"] == [
        "line 0",
        "line 1",
        "line 2",
    ]
    await ep.close()


async def test_cancel_async_and_sync_handlers() -> None:
    reg = Registry()
    sync_saw_cancel: list[bool] = []

    async def slow_async() -> None:
        await asyncio.sleep(10)

    def slow_sync(ctx: RpcContext) -> None:
        for _ in range(200):
            if ctx.cancelled:
                sync_saw_cancel.append(True)
                return
            time.sleep(0.01)

    reg.register("slow_async", slow_async)
    reg.register("slow_sync", slow_sync)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "k1", method="slow_async", params=None, stream=False)
    page.send("request", "k2", method="slow_sync", params=None, stream=False)
    await asyncio.sleep(0.05)
    page.send("cancel", "k1")
    page.send("cancel", "k2")
    e1 = await page.wait(lambda m: m["id"] == "k1")
    e2 = await page.wait(lambda m: m["id"] == "k2")
    assert e1["error"]["code"] == "CANCELLED" and e2["error"]["code"] == "CANCELLED"
    await asyncio.sleep(0.1)
    assert sync_saw_cancel == [True]
    await ep.close()


async def test_timeout_and_busy() -> None:
    reg = Registry()

    async def hang() -> None:
        await asyncio.sleep(10)

    reg.register("hang", hang, timeout=0.05)
    host, ep = await endpoint(reg, max_active_per_peer=2)
    page = FakePage(host)
    await page.hello()
    assert (await page.call("hang", rid="t1"))["error"]["code"] == "TIMEOUT"
    reg2 = Registry()
    reg2.register("hang", hang)
    host2, ep2 = await endpoint(reg2, max_active_per_peer=2)
    p2 = FakePage(host2)
    await p2.hello()
    for i in range(3):
        p2.send("request", f"b{i}", method="hang", params=None, stream=False)
    busy = await p2.wait(lambda m: m["id"] == "b2")
    assert busy["error"]["code"] == "BUSY"
    await ep.close()
    await ep2.close()


async def test_progress_is_rate_limited_and_coalesced() -> None:
    reg = Registry()

    async def work(ctx: RpcContext) -> str:
        for i in range(100):
            ctx.progress(current=i, total=100)
            await asyncio.sleep(0.002)
        return "done"

    reg.register("work", work)
    host, ep = await endpoint(reg, progress_per_second=10)
    page = FakePage(host)
    await page.hello()
    started = time.monotonic()
    res = await page.call("work", rid="w1")
    elapsed = time.monotonic() - started  # ~0.2-0.3 s; ~1.6 s with Windows' 15.6 ms timer
    assert res["value"] == "done"
    progress = [m for m in host.sent if m["kind"] == "progress" and m["id"] == "w1"]
    # 10/s, never one per call (100). The limiter measures 100 ms gaps with the
    # monotonic clock, which ticks in 15.6 ms steps on Windows: a gap can read
    # up to one tick longer than it was.
    res = time.get_clock_info("monotonic").resolution
    assert 1 <= len(progress) <= elapsed / (0.1 - res) + 2
    assert [p["seq"] for p in progress] == list(range(len(progress)))
    await ep.close()


async def test_notify_and_discover() -> None:
    reg = Registry()
    got: list[Any] = []
    reg.register("log", lambda msg: got.append(msg), description="log a message")
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("notify", "n1", method="log", params={"msg": "hi"})
    page.send("notify", "n2", method="missing", params=None)
    page.send("discover", "d1")
    d = await page.wait(lambda m: m["id"] == "d1")
    assert d["value"][0]["name"] == "log" and d["value"][0]["description"] == "log a message"
    await asyncio.sleep(0.05)
    assert got == ["hi"]
    assert not [m for m in host.sent if m["id"] in ("n1", "n2")]
    await ep.close()


async def test_reverse_invoke_stream_and_peer_selection() -> None:
    host, ep = await endpoint(Registry())
    with pytest.raises(RpcError) as ei:
        await ep.invoke("x")
    assert ei.value.code == "DISCONNECTED"
    page = FakePage(host)
    await page.hello()

    async def page_answers() -> None:
        req = await page.wait(lambda m: m["kind"] == "request")
        page.send("progress", req["id"], seq=0, value={"message": "half"})
        page.send("result", req["id"], value={"echo": req["params"]})

    progress: list[Any] = []
    task = asyncio.create_task(page_answers())
    assert await ep.invoke("page.echo", {"a": 1}, on_progress=progress.append) == {"echo": {"a": 1}}
    await task
    assert progress == [{"message": "half"}]

    async def page_streams() -> None:
        req = await page.wait(lambda m: m["kind"] == "request")
        assert req["stream"] and req["credit"] == 16
        for i in range(3):
            page.send("chunk", req["id"], seq=i, value=i)
        page.send("result", req["id"], value={"total": 3})

    task = asyncio.create_task(page_streams())
    st = ep.stream("page.count")
    assert [x async for x in st] == [0, 1, 2]
    assert st.result == {"total": 3}
    await task
    page2 = FakePage(host, "ui-2")
    await page2.hello()
    with pytest.raises(Exception, match="peer="):
        await ep.invoke("x")

    async def late() -> None:
        req = await page2.wait(lambda m: m["kind"] == "request")
        page2.send("error", req["id"], error={"code": "NOPE", "message": "no"})
        page2.send("result", req["id"], value=1)  # late duplicate terminal: ignored

    task = asyncio.create_task(late())
    with pytest.raises(RpcError) as ei2:
        await ep.invoke("y", peer="ui-2")
    assert ei2.value.code == "NOPE"
    await task
    await ep.close()


async def test_reverse_stream_sequence_violation_is_protocol_error() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()

    async def bad() -> None:
        req = await page.wait(lambda m: m["kind"] == "request")
        page.send("chunk", req["id"], seq=1, value="gap")

    task = asyncio.create_task(bad())
    with pytest.raises(RpcError) as ei:
        async for _ in ep.stream("page.bad"):
            pass
    assert ei.value.code == "PROTOCOL_ERROR"
    await task
    await ep.close()


async def test_bye_and_disconnect_fail_outstanding() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()
    call = asyncio.create_task(ep.invoke("page.never"))
    await asyncio.sleep(0.02)
    page.send("bye", "b1")
    with pytest.raises(RpcError) as ei:
        await call
    assert ei.value.code == "DISCONNECTED"
    assert ep.ready_peers() == []
    await ep.close()


async def test_result_must_be_json() -> None:
    reg = Registry()
    reg.register("obj", lambda: object())
    reg.register("big", lambda: 2**60)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    assert (await page.call("obj", rid="o1"))["error"]["code"] == "INTERNAL_ERROR"
    assert (await page.call("big", rid="o2"))["error"]["code"] == "INTERNAL_ERROR"
    await ep.close()


async def test_long_sync_call_does_not_block_second_call() -> None:
    reg = Registry()

    def long_job(seconds: float) -> str:
        time.sleep(seconds)  # blocking: runs on a worker thread
        return "long done"

    async def quick() -> str:
        return "quick"

    reg.register("long_job", long_job)
    reg.register("quick", quick)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "L1", method="long_job", params={"seconds": 1.0}, stream=False)
    await asyncio.sleep(0.05)
    t0 = time.monotonic()
    assert (await page.call("quick", rid="Q1"))["value"] == "quick"
    assert time.monotonic() - t0 < 0.3
    assert (await page.wait(lambda m: m["id"] == "L1", timeout=3))["value"] == "long done"
    await ep.close()


async def test_stream_backlog_bounded_by_credit() -> None:
    reg = Registry()
    produced: list[int] = []

    async def gen():  # type: ignore[no-untyped-def]
        for i in range(10_000):
            produced.append(i)
            yield i

    reg.register("gen", gen, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "G1", method="gen", params=None, stream=True, credit=16)
    await asyncio.sleep(0.2)
    # Without credit the producer is paused: at most credit (+1 pulled) items.
    assert len(produced) <= 17
    assert len([m for m in host.sent if m["kind"] == "chunk"]) == 16
    page.send("cancel", "G1")
    err = await page.wait(lambda m: m["id"] == "G1" and m["kind"] == "error")
    assert err["error"]["code"] == "CANCELLED"
    await ep.close()


async def test_shutdown_reports_uncooperative_sync_handler() -> None:
    from neutralino.execution import ExecutionEngine

    engine = ExecutionEngine(workers=2)
    stop = __import__("threading").Event()

    def stubborn() -> None:
        stop.wait(2)

    task = asyncio.create_task(engine.call("peer:1:stubborn", stubborn, {}))
    await asyncio.sleep(0.05)
    task.cancel()
    remaining = await engine.shutdown(grace=0.1)
    assert remaining == ["peer:1:stubborn"]
    stop.set()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_validation_is_utf16_and_fullmatch_like_js() -> None:
    from neutralino.rpc import truncate_u16, u16len

    base = FIX["valid"]["request"]
    with pytest.raises(ValidationError):
        validate_message({**base, "id": "abc\n"})
    with pytest.raises(ValidationError):
        validate_message({**base, "method": "get_users\n"})
    emoji = "\U0001f600" * 2049  # 2049 code points = 4098 UTF-16 units
    with pytest.raises(ValidationError):
        validate_message({**FIX["valid"]["error"], "error": {"code": "X", "message": emoji}})
    t = truncate_u16(emoji, 4096)
    assert u16len(t) == 4096 and t == "\U0001f600" * 2048


async def test_inbox_overflow_recovers() -> None:
    reg = Registry()
    reg.register("ping", lambda: "pong")
    host, ep = await endpoint(reg, inbox=16)
    for i in range(100):  # a synchronous flood overflows the inbox
        host.events.feed_native(NativeEvent(RPC_EVENT, {"junk": i}))
    await asyncio.sleep(0.05)
    page = FakePage(host)
    await page.hello()
    assert (await page.call("ping"))["value"] == "pong"
    await ep.close()


async def test_oversized_result_becomes_error() -> None:
    reg = Registry()
    reg.register("big", lambda: "x" * 300_000)
    host, ep = await endpoint(reg, max_message_bytes=100_000)
    page = FakePage(host)
    await page.hello()
    r = await page.call("big")
    assert r["kind"] == "error" and r["error"]["code"] == "INTERNAL_ERROR"
    await ep.close()


async def test_forged_session_flood_is_bounded() -> None:
    host, ep = await endpoint(Registry())
    for i in range(3000):
        msg = {
            "v": 1,
            "kind": "request",
            "session": "s-x",
            "generation": "g-x",
            "from": f"forged-{i}",
            "to": host.extension_id,
            "id": f"r{i}",
            "method": "m",
            "params": None,
            "stream": False,
        }
        host.events.feed_native(NativeEvent(RPC_EVENT, msg))
    await asyncio.sleep(0.3)
    assert len(ep._unknown_session_notice) <= 256
    assert sum(1 for m in host.sent if m["kind"] == "bye") <= 40
    await ep.close()


async def test_peer_cap_evicts_idle_peer() -> None:
    host, ep = await endpoint(Registry(), max_peers=2)
    pages = [FakePage(host, f"ui-{i}") for i in range(3)]
    for pg in pages:
        await pg.hello()
    assert sorted(ep.ready_peers()) == ["ui-1", "ui-2"]
    await ep.close()


# ------------------------------------------------- bounds (audit batch 1)
async def test_stream_handler_that_produces_nothing_times_out() -> None:
    reg = Registry()

    async def silent(n: int) -> Any:
        await asyncio.sleep(30)
        yield n

    reg.register("silent", silent, stream=True)
    host, ep = await endpoint(reg, stream_idle_timeout=0.3)
    page = FakePage(host)
    await page.hello()
    page.send("request", "s1", method="silent", params={"n": 1}, stream=True, credit=4)
    started = time.monotonic()
    err = await page.wait(lambda m: m["id"] == "s1" and m["kind"] == "error", timeout=3)
    assert err["error"]["code"] == "TIMEOUT" and time.monotonic() - started < 2
    await ep.close()


async def test_close_is_bounded_with_a_handler_ignoring_cancellation() -> None:
    reg = Registry()
    release = asyncio.Event()

    async def stubborn() -> None:
        while not release.is_set():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                continue

    reg.register("stubborn", stubborn)
    host, ep = await endpoint(reg)
    host.limits = Limits(shutdown_grace=0.2)
    page = FakePage(host)
    await page.hello()
    page.send("request", "x1", method="stubborn", params=None, stream=False)
    await asyncio.sleep(0.05)
    started = time.monotonic()
    stuck = await ep.close()
    assert time.monotonic() - started < 3
    assert any("stubborn" in s for s in stuck)
    release.set()
    await asyncio.sleep(0)


async def test_failed_progress_send_does_not_add_a_terminal() -> None:
    reg = Registry()

    async def work(ctx: RpcContext) -> str:
        ctx.progress(current=1)
        await asyncio.sleep(0.05)
        return "done"

    reg.register("work", work)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    real = host.app.broadcast

    async def flaky(event: str, data: Any = None, *, timeout: Any = None) -> None:
        if data["kind"] == "progress":
            raise ConnectionError("transient")
        await real(event, data, timeout=timeout)

    host.app.broadcast = flaky  # type: ignore[method-assign]
    res = await page.call("work", rid="w1")
    assert res["kind"] == "result" and res["value"] == "done"
    await asyncio.sleep(0.05)
    terminals = [m for m in host.sent if m["id"] == "w1" and m["kind"] in ("result", "error")]
    assert len(terminals) == 1
    await ep.close()


async def test_latest_coalesced_progress_is_delivered_before_result() -> None:
    reg = Registry()

    async def work(ctx: RpcContext) -> str:
        for i in range(5):
            ctx.progress(current=i)
        return "done"

    reg.register("work", work)
    host, ep = await endpoint(reg, progress_per_second=10)
    page = FakePage(host)
    await page.hello()
    await page.call("work", rid="w1")
    msgs = [m for m in host.sent if m["id"] == "w1"]
    progress = [m["value"]["current"] for m in msgs if m["kind"] == "progress"]
    assert progress[-1] == 4
    assert msgs[-1]["kind"] == "result"
    await ep.close()


async def test_worker_slot_is_held_until_the_thread_returns() -> None:
    import threading

    from neutralino.execution import ExecutionEngine

    engine = ExecutionEngine(workers=1)
    release = threading.Event()
    started: list[str] = []

    def stubborn() -> None:
        started.append("stubborn")
        release.wait(5)

    def quick() -> str:
        started.append("quick")
        return "ok"

    first = asyncio.create_task(engine.call("p:1:stubborn", stubborn, {}))
    await asyncio.sleep(0.05)
    first.cancel()  # the awaiter gives up; the thread keeps running
    with pytest.raises(asyncio.CancelledError):
        await first
    second = asyncio.create_task(engine.call("p:2:quick", quick, {}))
    await asyncio.sleep(0.1)
    assert started == ["stubborn"]  # no second thread while the first is busy
    release.set()
    assert await asyncio.wait_for(second, 2) == "ok"
    await engine.shutdown(0.1)


def test_stuck_sync_handler_does_not_keep_the_process_alive(tmp_path: Path) -> None:
    import subprocess
    import sys

    script = tmp_path / "stuck.py"
    script.write_text(
        "import asyncio, time\n"
        "from neutralino.execution import ExecutionEngine\n"
        "def stuck():\n"
        "    time.sleep(60)\n"
        "async def main():\n"
        "    e = ExecutionEngine(1)\n"
        "    t = asyncio.create_task(e.call('p:1:stuck', stuck, {}))\n"
        "    await asyncio.sleep(0.1)\n"
        "    t.cancel()\n"
        "    print(await e.shutdown(0.1), flush=True)\n"
        "asyncio.run(main())\n"
    )
    started = time.monotonic()
    out = subprocess.run([sys.executable, str(script)], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    assert "p:1:stuck" in out.stdout
    assert time.monotonic() - started < 10


# -------------------------------------------- correctness (audit batch 2)
async def test_reverse_progress_gap_does_not_stop_later_progress() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()
    seen: list[Any] = []
    task = asyncio.create_task(ep.invoke("page.work", on_progress=seen.append))
    out = await page.wait(lambda m: m["kind"] == "request")
    for seq in (0, 2, 2, 1, 3):  # gap at 1, duplicate 2, stale 1
        page.send("progress", out["id"], seq=seq, value=seq)
    page.send("result", out["id"], value="ok")
    assert await task == "ok"
    assert seen == [0, 2, 3]
    await ep.close()


async def test_abandoned_reverse_stream_is_cancelled_by_aclose() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()

    async def consume() -> list[int]:
        got: list[int] = []
        async with ep.stream("page.items") as s:
            async for v in s:
                got.append(v)
                if v == 1:
                    break
        return got

    task = asyncio.create_task(consume())
    req = await page.wait(lambda m: m["kind"] == "request")
    for i in range(3):
        page.send("chunk", req["id"], seq=i, value=i)
    assert await task == [0, 1]
    cancel = await page.wait(lambda m: m["kind"] == "cancel" and m["id"] == req["id"])
    assert cancel["reason"]
    peer = next(iter(ep.peers.values()))
    assert req["id"] not in peer.outgoing
    await ep.close()


async def test_async_generator_stream_can_set_terminal_metadata() -> None:
    reg = Registry()

    async def items(ctx: RpcContext) -> Any:
        yield 1
        ctx.set_result({"count": 1})

    reg.register("items", items, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "s1", method="items", params=None, stream=True, credit=4)
    res = await page.wait(lambda m: m["id"] == "s1" and m["kind"] == "result")
    assert res["value"] == {"count": 1}
    await ep.close()


async def test_handler_timeout_vs_handler_raising_timeouterror() -> None:
    reg = Registry()

    async def slow() -> None:
        await asyncio.sleep(5)

    async def raises() -> None:
        raise TimeoutError("my own")

    async def gen() -> Any:
        yield 1

    reg.register("slow", slow, timeout=0.1)
    reg.register("raises", raises)
    reg.register("gen", gen, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    assert (await page.call("slow", rid="a"))["error"]["code"] == "TIMEOUT"
    assert (await page.call("raises", rid="b"))["error"]["code"] == "INTERNAL_ERROR"
    page.send("notify", "n1", method="gen", params=None)  # stream method notified: no crash
    await asyncio.sleep(0.05)
    await ep.close()


def test_large_integral_floats_rejected_like_javascript() -> None:
    from neutralino.protocol import check_json

    check_json(1e15, max_depth=4, safe_integers=True)
    check_json(1.5e300, max_depth=4, safe_integers=False)
    with pytest.raises(ValidationError):
        check_json({"size": 1e20}, max_depth=4, safe_integers=True)


def test_schema_enum_keeps_booleans_and_numbers_apart() -> None:
    r = Registry()
    r.register(
        "m", lambda mode: mode, schema={"type": "object", "properties": {"mode": {"enum": [1, 2]}}}
    )
    m = r.get("m")
    assert m is not None
    assert r.bind(m, {"mode": 1}) == {"mode": 1}
    with pytest.raises(RpcError):
        r.bind(m, {"mode": True})


def test_lone_surrogate_in_incoming_message_is_a_validation_error() -> None:
    with pytest.raises(ValidationError):
        validate_message({**FIX["valid"]["result"], "value": "\ud83d"})


def test_discovery_does_not_publish_docstrings() -> None:
    from neutralino.application import Exposer

    class E(Exposer):
        def __init__(self) -> None:
            self.registry = Registry()

    e = E()

    @e.expose()
    def secret_op(x: int) -> int:
        """Internal: talks to /srv/db as admin."""
        return x

    @e.expose(description="Public summary")
    def public_op() -> None: ...

    info = {m.name: m.to_json()["description"] for m in e.methods()}
    assert info == {"secret_op": None, "public_op": "Public summary"}


# ------------------------------------------------- audit (rpc) regressions
def _engine_endpoint(reg: Registry, workers: int, **lim: Any) -> tuple[FakeHost, RpcEndpoint, Any]:
    from neutralino.execution import ExecutionEngine

    host = FakeHost()
    host.limits = Limits(shutdown_grace=0.2)
    engine = ExecutionEngine(workers=workers)
    ep = RpcEndpoint(host, reg, limits=RpcLimits(**lim), engine=engine)
    ep.start()
    return host, ep, engine


async def _until(pred: Any, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < deadline, "condition not reached"
        await asyncio.sleep(0.01)


async def test_sync_generator_item_timeout_is_sent_without_a_free_worker() -> None:
    """RPC-3: the TIMEOUT terminal goes out at the deadline even when the only
    worker is still inside next(); the generator is closed afterwards."""
    import threading

    reg = Registry()
    gate = threading.Event()
    closed: list[bool] = []

    def lines() -> Any:
        try:
            yield "first"
            gate.wait(3.0)  # a blocking read that does not yield in time
            yield "late"
        finally:
            closed.append(True)

    reg.register("lines", lines, stream=True)
    host, ep, engine = _engine_endpoint(reg, workers=1, stream_idle_timeout=0.3)
    page = FakePage(host)
    await page.hello()
    started = time.monotonic()
    page.send("request", "s1", method="lines", params=None, stream=True, credit=4)
    err = await page.wait(lambda m: m["id"] == "s1" and m["kind"] == "error", timeout=5)
    assert err["error"]["code"] == "TIMEOUT"
    assert time.monotonic() - started < 1.5, "TIMEOUT waited for the blocked worker"
    gate.set()
    await _until(lambda: closed == [True])
    await ep.close()
    await engine.shutdown(0.5)


@pytest.mark.parametrize("how", ["timeout", "cancel"])
async def test_sync_generator_is_closed_on_its_worker_after_the_inflight_step(how: str) -> None:
    """RPC-3: cancel or timeout while next() runs on a worker: once next()
    returns, the generator is closed on that same thread, so its finally and
    with blocks run."""
    import threading

    reg = Registry()
    gate = threading.Event()
    threads: dict[str, str] = {}

    def lines() -> Any:
        try:
            yield "first"
            threads["step"] = threading.current_thread().name
            gate.wait(3.0)
            yield "late"
        finally:
            threads["finally"] = threading.current_thread().name

    reg.register("lines", lines, stream=True)
    host, ep, engine = _engine_endpoint(
        reg, workers=4, stream_idle_timeout=0.3 if how == "timeout" else 30.0
    )
    page = FakePage(host)
    await page.hello()
    page.send("request", "s1", method="lines", params=None, stream=True, credit=4)
    await page.wait(lambda m: m["id"] == "s1" and m["kind"] == "chunk")
    await _until(lambda: "step" in threads)
    started = time.monotonic()
    if how == "cancel":
        page.send("cancel", "s1", reason="stop")
    err = await page.wait(lambda m: m["id"] == "s1" and m["kind"] == "error", timeout=5)
    assert err["error"]["code"] == ("TIMEOUT" if how == "timeout" else "CANCELLED")
    assert time.monotonic() - started < 1.5
    assert "finally" not in threads  # next() is still running: nothing closed it under it
    gate.set()
    await _until(lambda: "finally" in threads)
    assert threads["finally"] == threads["step"]
    await asyncio.sleep(0.05)
    assert engine.running() == []
    await ep.close()
    await engine.shutdown(0.5)


async def test_non_string_kind_is_rejected_not_a_crash(caplog: pytest.LogCaptureFixture) -> None:
    """RPC-6: kind=[...] or {...} is a validation error (was TypeError)."""
    base = FIX["valid"]["request"]
    for bad in (["request"], {"k": 1}, 1, None):
        with pytest.raises(ValidationError):
            validate_message({**base, "kind": bad})
    host, ep = await endpoint(Registry())
    with caplog.at_level("ERROR"):
        for bad in (["request"], {"k": 1}):
            host.events.feed_native(NativeEvent(RPC_EVENT, {**base, "kind": bad}))
        await asyncio.sleep(0.05)
    assert ep.stats["rejected"] == 2
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    await ep.close()


def test_integral_floats_are_integers_like_javascript() -> None:
    """RPC-6: JSON has no int/float distinction in JavaScript, so 1.0 is the
    integer 1 for both validators; Python normalises it to int."""
    req = validate_message({**FIX["valid"]["request_stream"], "v": 1.0, "credit": 16.0})
    assert type(req["v"]) is int and type(req["credit"]) is int and req["credit"] == 16
    chunk = validate_message({**FIX["valid"]["chunk"], "seq": -0.0})
    assert type(chunk["seq"]) is int and chunk["seq"] == 0
    credit = validate_message({**FIX["valid"]["credit"], "count": 2.0})
    assert type(credit["count"]) is int
    for bad in (1.5, float("inf")):
        with pytest.raises(ValidationError):
            validate_message({**FIX["valid"]["chunk"], "seq": bad})


async def test_hello_during_close_creates_no_peer() -> None:
    """RPC-7: once close() started, a late hello (500 ms page retry) is ignored."""
    reg = Registry()
    release = asyncio.Event()

    async def stubborn() -> None:
        while not release.is_set():
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                continue

    reg.register("stubborn", stubborn)
    host, ep = await endpoint(reg)
    host.limits = Limits(shutdown_grace=0.5)
    a = FakePage(host, "ui-a")
    await a.hello()
    a.send("request", "x1", method="stubborn", params=None, stream=False)
    await asyncio.sleep(0.05)
    closing = asyncio.create_task(ep.close())
    await asyncio.sleep(0.05)
    waiter = asyncio.create_task(ep.wait_for_peer(timeout=0.5))
    try:
        await asyncio.sleep(0.01)
        b = FakePage(host, "ui-b")
        b.send("hello", "h-b", capabilities=["rpc"])
        await asyncio.sleep(0.05)
        assert ep.peers == {}
        assert not any(m["kind"] == "welcome" for m in b.inbox)
    finally:
        release.set()
        await closing
    with pytest.raises(TimeoutError):
        await waiter
    assert ep.peers == {}


# RPC-4: each test below fails if the named protocol rule is removed.
async def test_request_from_an_older_generation_is_rejected() -> None:
    reg = Registry()
    calls: list[int] = []
    reg.register("inc", lambda: calls.append(1) or len(calls))
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    current = page.generation
    page.generation = "g-old"
    page.send("request", "x1", method="inc", params=None, stream=False)
    page.generation = current
    await asyncio.sleep(0.05)
    assert calls == []
    assert not any(m["id"] == "x1" for m in host.sent)
    assert ep.stats["rejected"] >= 1
    await ep.close()


async def test_credit_is_capped_at_max_outstanding() -> None:
    reg = Registry()
    gate = asyncio.Event()

    async def gen() -> Any:
        yield 0
        await gate.wait()
        for i in range(1, 500):
            yield i

    reg.register("gen", gen, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "C1", method="gen", params=None, stream=True, credit=1)
    await page.wait(lambda m: m["id"] == "C1" and m["kind"] == "chunk")
    page.send("credit", "C1", count=64)
    page.send("credit", "C1", count=64)  # 128 granted, but at most 64 outstanding
    await asyncio.sleep(0.05)
    gate.set()
    await asyncio.sleep(0.2)
    assert len([m for m in host.sent if m["kind"] == "chunk"]) == 1 + 64
    page.send("cancel", "C1")
    await page.wait(lambda m: m["id"] == "C1" and m["kind"] == "error")
    await ep.close()


async def test_stream_item_over_max_chunk_bytes_is_stream_overflow() -> None:
    reg = Registry()

    async def big() -> Any:
        yield "x" * 2000

    reg.register("big", big, stream=True)
    host, ep = await endpoint(reg, max_chunk_bytes=1024)
    page = FakePage(host)
    await page.hello()
    page.send("request", "B1", method="big", params=None, stream=True, credit=4)
    err = await page.wait(lambda m: m["id"] == "B1" and m["kind"] == "error")
    assert err["error"]["code"] == "STREAM_OVERFLOW"
    assert not any(m["kind"] == "chunk" for m in host.sent)
    await ep.close()


@pytest.mark.parametrize("how", ["bye", "disconnect"])
async def test_bye_and_disconnect_cancel_incoming_work(how: str) -> None:
    reg = Registry()
    seen: list[str] = []

    async def work(ctx: RpcContext) -> None:
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            seen.append(f"cancelled:{ctx.cancelled}")
            raise

    reg.register("work", work)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    page.send("request", "w1", method="work", params=None, stream=False)
    await asyncio.sleep(0.05)
    if how == "bye":
        page.send("bye", "b1", reason="page closed")
    else:
        host.events.feed_native(NativeEvent("appClientDisconnect", 0))
    await asyncio.sleep(0.05)
    assert seen == ["cancelled:True"]
    assert ep.peers == {}
    await ep.close()


async def test_page_that_ignores_credit_gets_stream_overflow() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()

    async def flood() -> None:
        req = await page.wait(lambda m: m["kind"] == "request")
        for i in range(80):
            page.send("chunk", req["id"], seq=i, value=i)

    task = asyncio.create_task(flood())
    it = aiter(ep.stream("page.flood", timeout=1.0))
    assert await anext(it) == 0
    await task
    await asyncio.sleep(0.1)  # the page floods while the consumer is not reading
    with pytest.raises(RpcError) as ei:
        while True:
            await anext(it)
    assert ei.value.code == "STREAM_OVERFLOW"
    assert any(m["kind"] == "cancel" and m.get("reason") == "overflow" for m in host.sent)
    await ep.close()


async def _started_page_stream(
    host: FakeHost, ep: RpcEndpoint, page: FakePage
) -> tuple[Any, AsyncIterator[Any], str]:
    async def first_chunk() -> str:
        req = await page.wait(lambda m: m["kind"] == "request")
        page.send("chunk", req["id"], seq=0, value=0)
        return str(req["id"])

    task = asyncio.create_task(first_chunk())
    st = ep.stream("page.s")
    it = aiter(st)
    assert await anext(it) == 0
    return st, it, await task


async def test_late_chunk_after_terminal_is_ignored() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()
    st, it, rid = await _started_page_stream(host, ep, page)
    page.send("result", rid, value="end")
    page.send("chunk", rid, seq=7, value="late")  # after the terminal: no protocol error
    await asyncio.sleep(0.05)
    with pytest.raises(StopAsyncIteration):
        await anext(it)
    assert st.result == "end"
    assert not any(m["kind"] == "cancel" and m["id"] == rid for m in host.sent)
    await ep.close()


async def test_first_terminal_wins_on_the_receiver() -> None:
    host, ep = await endpoint(Registry())
    page = FakePage(host)
    await page.hello()
    _, it, rid = await _started_page_stream(host, ep, page)
    page.send("error", rid, error={"code": "APP_FAIL", "message": "first"})
    page.send("result", rid, value="second")
    await asyncio.sleep(0.05)
    out = ep.peers[page.id].outgoing[rid]
    assert out.queue is not None and out.queue.qsize() == 1  # the duplicate is not queued
    with pytest.raises(RpcError) as ei:
        await anext(it)
    assert ei.value.code == "APP_FAIL"
    await ep.close()


async def test_busy_sync_handler_reporting_progress_keeps_the_loop_responsive() -> None:
    """RPC-8: a CPU-bound plain handler calling ctx.progress() in a tight loop
    (the long_task example) must not flood the event loop: other calls are
    answered and progress goes out while it runs, not after it."""
    reg = Registry()

    def busy(seconds: float, ctx: RpcContext) -> int:
        start = time.monotonic()
        digest, rounds = b"", 0
        while time.monotonic() - start < seconds:
            for _ in range(200):
                digest = hashlib.sha256(digest).digest()
            rounds += 1
            ctx.progress(current=round(time.monotonic() - start, 3), total=seconds)
        return rounds

    async def quick() -> str:
        return "quick"

    reg.register("busy", busy)
    reg.register("quick", quick)
    host, ep = await endpoint(reg, progress_per_second=10)
    page = FakePage(host)
    seen: list[tuple[float, dict[str, Any]]] = []
    host.listeners.append(lambda m: seen.append((time.monotonic(), m)))
    await page.hello()
    page.send("request", "B1", method="busy", params={"seconds": 1.5}, stream=False)
    await asyncio.sleep(0.2)
    t0 = time.monotonic()
    assert (await page.call("quick", rid="Q1"))["value"] == "quick"
    assert time.monotonic() - t0 < 0.5, "event loop starved by progress callbacks"
    done = await page.wait(lambda m: m["id"] == "B1" and m["kind"] != "progress", timeout=10)
    t_done = time.monotonic()
    assert done["kind"] == "result" and done["value"] > 0
    progress_times = [t for t, m in seen if m["kind"] == "progress" and m["id"] == "B1"]
    early = [t for t in progress_times if t < t_done - 0.3]
    assert len(early) >= 3, ("progress was held back until the end", progress_times, t_done)
    await ep.close()


async def test_stream_bounded_memory_under_credit() -> None:
    """T07 bounded memory: a producer that could emit 10,000 items of 64 KiB
    (625 MiB) to a consumer that stops granting credit holds at most the
    credit window in memory: the traced peak stays within a few windows."""
    import tracemalloc

    reg = Registry()
    produced = 0
    item = 64 * 1024

    async def big():  # type: ignore[no-untyped-def]
        nonlocal produced
        for _ in range(10_000):
            produced += 1
            yield "x" * item

    reg.register("big", big, stream=True)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    tracemalloc.start()
    try:
        base, _ = tracemalloc.get_traced_memory()
        page.send("request", "M1", method="big", params=None, stream=True, credit=16)
        for _ in range(20):  # 1 s without any credit
            await asyncio.sleep(0.05)
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert produced <= 17, produced
    # 16 chunks of 64 KiB (also kept by the fake host) plus frames: under 8 MiB.
    assert peak - base < 8 * 1024 * 1024, peak - base
    page.send("cancel", "M1")
    await page.wait(lambda m: m["id"] == "M1" and m["kind"] == "error")
    await ep.close()


async def test_observer_reports_finished_calls_both_ways() -> None:
    """The opt-in call observer (used by the Explorer's RPC log) sees each finished
    call once: direction, kind, method, raw params, duration and error code; a
    failing observer does not break the call; without one nothing is recorded."""
    reg = Registry()
    reg.register("add", lambda a, b: a + b)
    host, ep = await endpoint(reg)
    page = FakePage(host)
    await page.hello()
    assert (await page.call("add", {"a": 1, "b": 2}, rid="c0"))["value"] == 3  # no observer
    seen: list[dict[str, Any]] = []
    ep.observer = seen.append
    assert (await page.call("add", {"a": 1, "b": 2}))["value"] == 3
    assert (await page.call("nope", {"token": "t"}, rid="c2"))["error"][
        "code"
    ] == "METHOD_NOT_FOUND"
    page.send("notify", "n1", method="add", params={"a": 1, "b": 1})

    async def page_answers() -> None:
        req = await page.wait(lambda m: m["kind"] == "request")
        page.send("error", req["id"], error={"code": "APP_DENIED", "message": "no"})

    task = asyncio.create_task(page_answers())
    with pytest.raises(RpcError):
        await ep.invoke("page.op", {"x": 1})
    await task
    await ep.notify("page.note", {"y": 2})
    for _ in range(100):
        if len(seen) == 5:
            break
        await asyncio.sleep(0.01)
    rows = [(r["direction"], r["kind"], r["method"], r["params"], r["error"]) for r in seen]
    assert sorted(rows, key=str) == sorted(
        [
            ("in", "request", "add", {"a": 1, "b": 2}, None),
            ("in", "request", "nope", {"token": "t"}, "METHOD_NOT_FOUND"),
            ("in", "notify", "add", {"a": 1, "b": 1}, None),
            ("out", "request", "page.op", {"x": 1}, "APP_DENIED"),
            ("out", "notify", "page.note", {"y": 2}, None),
        ],
        key=str,
    )
    assert all(r["duration"] >= 0 for r in seen)

    def broken(_: dict[str, Any]) -> None:
        raise RuntimeError("observer bug")

    ep.observer = broken
    assert (await page.call("add", {"a": 2, "b": 2}, rid="c3"))["value"] == 4
    await ep.close()

"""End-to-end RPC: real runtime, real WebKitGTK page, official client, JS
companion, Python RpcEndpoint (T06, T07, T12 parts). Under private Xvfb."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import pytest

from neutralino.client import AsyncClient
from neutralino.errors import RpcError
from neutralino.events import Event
from neutralino.rpc import Registry, RpcContext, RpcEndpoint
from neutralino.streaming import SSEClient, relay_events
from tests.support import native
from tests.support.rpc_page import COMPANION, PAGE
from tests.support.stream_server import StreamServer
from tests.unit.streaming.corpus import make_sse_corpus

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def registry(log: list[Any]) -> Registry:
    reg = Registry()

    def get_users(department: str) -> list[dict[str, str]]:
        return [{"department": department, "name": "Alice"}]

    async def count(n: int):  # type: ignore[no-untyped-def]
        for i in range(n):
            yield i

    async def forever(ctx: RpcContext):  # type: ignore[no-untyped-def]
        i = 0
        try:
            while True:
                yield i
                i += 1
        finally:
            log.append(("forever-closed", ctx.cancelled))

    async def sleepy(seconds: float, ctx: RpcContext) -> str:
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            log.append("sleepy-cancelled")
            raise
        return "woke"

    def work(steps: int, ctx: RpcContext) -> str:
        for i in range(steps):
            ctx.progress(current=i + 1, total=steps, message="step")
            time.sleep(0.02)
        return "worked"

    reg.register("get_users", get_users)
    reg.register("count", count, stream=True)
    reg.register("forever", forever, stream=True)
    reg.register("sleepy", sleepy)
    reg.register("work", work)
    reg.register("ping", lambda: "pong")
    reg.register("returns_none", lambda: None)
    reg.register("log_click", lambda x: log.append(("click", x)))

    async def relay(url: str):  # type: ignore[no-untyped-def]
        async with SSEClient() as c, c.connect(method="GET", url=url) as events:
            async for chunk in relay_events(events):
                yield chunk

    reg.register("relay", relay, stream=True)
    return reg


@contextlib.asynccontextmanager
async def rpc_app(
    sb: native.Sandbox, log: list[Any]
) -> AsyncIterator[tuple[native.RuntimeInstance, AsyncClient, RpcEndpoint]]:
    cfg = native.default_config("window", globalVariables={"PYTHON_EXTENSION_ID": native.EXT_ID})
    async with native.runtime(
        sb,
        config=cfg,
        index_html=PAGE,
        extra_files={"resources/python-bridge.mjs": COMPANION.read_text()},
    ) as rt:
        client = await AsyncClient.connect(rt.credentials(), window_ready=False)
        errors: list[Event] = []
        client.events.on("pageError", errors.append)
        ep = RpcEndpoint(client, registry(log))
        ep.start()
        try:
            await client.events.wait_for("pageReady", timeout=20)
            yield rt, client, ep
        finally:
            await ep.close()
            await client.close()
            assert [e.data for e in errors] == []


async def test_page_calls_python_and_python_calls_page(sandbox: native.Sandbox) -> None:
    log: list[Any] = []
    async with rpc_app(sandbox, log) as (_, _c, ep):
        res = await ep.invoke("page.run", {"scenario": "basics"})
        assert res["users"] == [{"department": "IT", "name": "Alice"}]
        assert res["unknown"] == "METHOD_NOT_FOUND"
        assert res["invalid"] == "INVALID_PARAMS"
        assert "get_users" in res["methods"] and "count" in res["methods"]
        assert res["nullResult"] is None
        await asyncio.sleep(0.2)
        assert ("click", 3) in log
        # backend -> page
        assert await ep.invoke("page.add", {"a": 2, "b": 40}) == 42
        progress: list[Any] = []
        assert await ep.invoke("page.echo", {"z": [1, None]}, on_progress=progress.append) == {
            "z": [1, None]
        }
        assert progress == [{"message": "echoing"}]
        items = [x async for x in ep.stream("page.items", {"n": 100})]
        assert items == [{"i": i} for i in range(100)]
        with pytest.raises(RpcError) as ei:
            await ep.invoke("page.missing")
        assert ei.value.code == "METHOD_NOT_FOUND"
        assert sorted(m["name"] for m in await ep.discover()) == sorted(
            ["page.add", "page.echo", "page.items", "page.slow", "page.reload", "page.run"]
        )


async def test_stream_10000_in_order_and_other_call_responsive(sandbox: native.Sandbox) -> None:
    log: list[Any] = []
    async with rpc_app(sandbox, log) as (_, _c, ep):
        res = await ep.invoke("page.run", {"scenario": "stream10k"}, timeout=120)
        assert res["count"] == 10000 and res["inOrder"] and res["last"] == 9999
        assert res["result"] is None
        # A second call while 10,000 chunks flow must stay responsive.
        assert res["maxPingMs"] < 2000, res
        print(f"10k stream took {res['ms']:.0f} ms, max ping {res['maxPingMs']:.0f} ms")


async def test_sse_relay_reaches_the_page_whole_and_cancel_closes_it(
    sandbox: native.Sandbox,
) -> None:
    # A-F02B-03: an SSE stream relayed by relay_events through the real runtime.
    _, expected = make_sse_corpus(3000, 20261205)
    text = json.dumps([list(e) for e in expected], ensure_ascii=False, separators=(",", ":"))
    log: list[Any] = []
    with StreamServer() as server:
        async with rpc_app(sandbox, log) as (_, _c, ep):
            res = await ep.invoke(
                "page.run",
                {
                    "scenario": "relay",
                    "url": server.url("/corpus?n=3000&frag=97"),
                    "idleUrl": server.url("/idle?label=e2e-relay"),
                },
                timeout=60,
            )
            assert res["count"] == 3000 and res["chunks"] >= 3000 // 64, res
            assert res["digest"] == hashlib.sha256(text.encode()).hexdigest()
            assert res["first"] == [{"event": "message", "data": "ready", "id": ""}]
            # the page left the second stream: Python closed that HTTP connection
            assert await asyncio.to_thread(server.wait_closed, "e2e-relay") is not None


async def test_cancel_timeout_progress(sandbox: native.Sandbox) -> None:
    log: list[Any] = []
    async with rpc_app(sandbox, log) as (_, _c, ep):
        res = await ep.invoke("page.run", {"scenario": "cancelMidstream"}, timeout=30)
        assert res == {"got": 50, "aborted": "CANCELLED", "timedOut": "TIMEOUT"}
        await asyncio.sleep(0.3)
        assert ("forever-closed", True) in log or any(
            isinstance(x, tuple) and x[0] == "forever-closed" for x in log
        )
        assert log.count("sleepy-cancelled") == 2
        pr = await ep.invoke("page.run", {"scenario": "progress"}, timeout=30)
        assert pr["value"] == "worked"
        assert 1 <= pr["progressCount"] <= 12  # 0.6 s of work at <= 10/s
        assert pr["last"]["total"] == 30
        # Python cancels a page call: the page handler sees its AbortSignal.
        saw_abort = asyncio.ensure_future(_c.events.wait_for("pageSawAbort", timeout=10))
        with pytest.raises(RpcError) as ei:
            await ep.invoke("page.slow", timeout=0.3)
        assert ei.value.code == "TIMEOUT"
        assert (await saw_abort).data is True


async def test_page_reload_creates_new_peer_and_invalidates_old(sandbox: native.Sandbox) -> None:
    log: list[Any] = []
    async with rpc_app(sandbox, log) as (_, client, ep):
        first = await ep.invoke("page.run", {"scenario": "peer"})
        old_peer = first["peerId"]
        assert ep.ready_peers() == [old_peer]
        ready = asyncio.ensure_future(client.events.wait_for("pageReady", timeout=20))
        assert await ep.invoke("page.reload") is True
        new = (await ready).data["peer"]
        assert new != old_peer
        for _ in range(50):
            if ep.ready_peers() == [new]:
                break
            await asyncio.sleep(0.05)
        assert ep.ready_peers() == [new], "old peer must be dropped after bye/reload"
        with pytest.raises(RpcError) as ei:
            await ep.invoke("page.add", {"a": 1, "b": 1}, peer=old_peer)
        assert ei.value.code == "DISCONNECTED"
        assert await ep.invoke("page.add", {"a": 1, "b": 1}) == 2

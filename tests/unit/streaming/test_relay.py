"""relay_events: batching rules, and the relay through the RPC stream endpoint
(credits, cancel) with the in-memory page peer of tests/unit/test_rpc.py (A-F02B-03)."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncIterator, Iterator
from typing import Any

import pytest

from neutralino.errors import ValidationError
from neutralino.rpc import Registry
from neutralino.streaming import SSEClient, SSEEvent, StreamFrameTooLarge, relay_events
from tests.support.stream_server import StreamServer
from tests.unit.streaming.corpus import make_sse_corpus
from tests.unit.test_rpc import FakePage, endpoint


@pytest.fixture
def server() -> Iterator[StreamServer]:
    with StreamServer() as s:
        yield s


async def source(items: list[Any], delay: float = 0.0) -> AsyncIterator[Any]:
    for item in items:
        if delay:
            await asyncio.sleep(delay)
        yield item


async def batches(it: AsyncIterator[Any], **kw: Any) -> list[list[Any]]:
    return [b async for b in relay_events(it, **kw)]


# ------------------------------------------------------------------ batching
async def test_a_fast_source_is_sent_in_full_batches() -> None:
    got = await batches(source(list(range(200))), batch=64, max_wait=1.0)
    assert [len(b) for b in got] == [64, 64, 64, 8]
    assert [x for b in got for x in b] == list(range(200))


async def test_a_slow_source_is_not_held_back() -> None:
    loop = asyncio.get_running_loop()
    t0 = loop.time()
    seen: list[float] = []
    async for b in relay_events(source(["a", "b", "c"], delay=0.3), batch=64, max_wait=0.05):
        seen.append(loop.time() - t0)
        assert len(b) == 1
    # each item arrives about 0.3 s after the previous one, plus at most max_wait
    assert len(seen) == 3 and all(s < 0.3 * (i + 1) + 0.25 for i, s in enumerate(seen)), seen


async def test_batches_stay_under_the_byte_limit() -> None:
    items = ["x" * 100] * 20  # 102 bytes of JSON each
    got = await batches(source(items), batch=64, max_wait=1.0, max_batch_bytes=500)
    assert [x for b in got for x in b] == items
    assert all(len(b) <= 4 for b in got)  # 4 * 103 + 2 < 500 < 5 * 103 + 2


async def test_an_item_over_the_limit_is_refused_not_split() -> None:
    with pytest.raises(StreamFrameTooLarge, match="RPC chunk limit"):
        await batches(source(["x" * 1000]), max_batch_bytes=500)


async def test_events_become_dicts_and_errors_follow_what_came_before() -> None:
    async def failing() -> AsyncIterator[SSEEvent]:
        yield SSEEvent("message", "one", "1")
        raise RuntimeError("upstream broke")

    got: list[list[Any]] = []
    with pytest.raises(RuntimeError, match="upstream broke"):
        async for b in relay_events(failing(), max_wait=1.0):
            got.append(b)
    assert got == [[{"event": "message", "data": "one", "id": "1"}]]


async def test_bad_arguments() -> None:
    with pytest.raises(ValidationError):
        await batches(source([]), batch=0)
    with pytest.raises(ValidationError):
        await batches(source([]), max_wait=-1)


# ---------------------------------------------------------- through the RPC
def _registry(pulled: list[int]) -> Registry:
    reg = Registry()

    def count(ev: SSEEvent) -> dict[str, str]:
        pulled[0] += 1
        return {"event": ev.event, "data": ev.data, "id": ev.id}

    async def relay(url: str) -> AsyncIterator[list[Any]]:
        async with SSEClient() as c, c.connect(method="GET", url=url) as events:
            async for chunk in relay_events(events, convert=count):
                yield chunk

    reg.register("relay", relay, stream=True)  # what @app.expose(stream=True) registers
    return reg


async def test_corpus_through_the_rpc_stream_is_complete(server: StreamServer) -> None:
    _, expected = make_sse_corpus(3000, 20261205)
    pulled = [0]
    host, ep = await endpoint(_registry(pulled))
    page = FakePage(host)
    await page.hello()
    url = server.url("/corpus?n=3000&frag=97")
    page.send("request", "r1", method="relay", params={"url": url}, stream=True, credit=16)
    got: list[tuple[str, str, str]] = []
    while True:
        m = await page.wait(lambda m: m["id"] == "r1", timeout=30)
        if m["kind"] != "chunk":
            assert m["kind"] == "result", m
            break
        got += [(e["event"], e["data"], e["id"]) for e in m["value"]]
        page.send("credit", "r1", count=1)
    digest = hashlib.sha256(repr(got).encode()).hexdigest()
    assert digest == hashlib.sha256(repr(expected).encode()).hexdigest()
    assert pulled[0] == 3000
    await ep.close()


async def test_without_credit_the_http_stream_is_not_read_ahead(server: StreamServer) -> None:
    pulled = [0]
    host, ep = await endpoint(_registry(pulled))
    page = FakePage(host)
    await page.hello()
    url = server.url("/corpus?n=10000&frag=4096")
    page.send("request", "r2", method="relay", params={"url": url}, stream=True, credit=2)
    for _ in range(2):
        await page.wait(lambda m: m["id"] == "r2" and m["kind"] == "chunk", timeout=10)
    await asyncio.sleep(0.5)  # no credit given back: the relay must stop pulling
    # 2 chunks sent (at most 64 events each), one batch built and waiting (64), and at
    # most 64 + 1 in the read-ahead queue and the pump
    assert pulled[0] <= 2 * 64 + 64 + 65, pulled[0]
    page.send("cancel", "r2")
    await page.wait(lambda m: m["id"] == "r2" and m["kind"] in ("error", "result"), timeout=10)
    await ep.close()


async def test_closing_the_endpoint_closes_every_relayed_http_stream(
    server: StreamServer,
) -> None:
    # The app (or its window) closing ends all streams it owns.
    host, ep = await endpoint(_registry([0]))
    page = FakePage(host)
    await page.hello()
    for k in range(3):
        url = server.url(f"/idle?label=owned-{k}")
        page.send("request", f"o{k}", method="relay", params={"url": url}, stream=True, credit=4)
        await page.wait(lambda m, k=k: m["id"] == f"o{k}" and m["kind"] == "chunk", timeout=10)
    await ep.close()
    for k in range(3):
        assert await asyncio.to_thread(server.wait_closed, f"owned-{k}") is not None
    assert await asyncio.to_thread(server.wait_all_closed) == 0


async def test_cancel_from_the_page_closes_the_http_connection(server: StreamServer) -> None:
    host, ep = await endpoint(_registry([0]))
    page = FakePage(host)
    await page.hello()
    url = server.url("/idle?label=relay-cancel")
    page.send("request", "r3", method="relay", params={"url": url}, stream=True, credit=16)
    first = await page.wait(lambda m: m["id"] == "r3" and m["kind"] == "chunk", timeout=10)
    assert first["value"] == [{"event": "message", "data": "ready", "id": ""}]
    page.send("cancel", "r3")
    assert await asyncio.to_thread(server.wait_closed, "relay-cancel") is not None
    await ep.close()

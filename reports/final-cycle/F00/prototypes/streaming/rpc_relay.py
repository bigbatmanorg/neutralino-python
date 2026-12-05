# ruff: noqa: E501 - long result lines are the report output
"""SSE -> existing RPC stream relay (F00-05, part 4). Linux, needs the repo package.

Run from the repository root:
  uv run --with httpx==0.29.0 python reports/final-cycle/F00/prototypes/streaming/rpc_relay.py

The handler is registered exactly as Application.expose(stream=True) does it
(Registry.register(..., stream=True)) and is driven by the in-memory RPC peer
of tests/unit/test_rpc.py (FakeHost/FakePage, protocol-correct, JSON round trip
per message). That is NOT the native WebSocket transport: throughput below is
the Python side of the relay (HTTP + decoder + RPC endpoint + credit loop).
"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
sys.path.insert(0, str(HERE))

from corpus import make_sse_corpus  # noqa: E402
from fixture_server import FixtureServer  # noqa: E402
from sse_client import SSEClient  # noqa: E402

from neutralino.rpc import Registry, RpcContext  # noqa: E402

_spec = importlib.util.spec_from_file_location("rpc_test_helpers", REPO / "tests/unit/test_rpc.py")
assert _spec is not None and _spec.loader is not None
helpers = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(helpers)

PULLED: dict[str, int] = {}


def make_registry() -> Registry:
    reg = Registry()

    async def relay(
        url: str, batch: int = 1, tag: str = "", ctx: RpcContext | None = None
    ) -> AsyncIterator[Any]:
        """One RPC chunk per `batch` events (structured, not token-by-token)."""
        PULLED[tag] = 0
        buf: list[dict[str, str]] = []
        async with SSEClient() as c, c.connect("GET", url) as events:
            async for e in events:
                PULLED[tag] += 1
                item = {"event": e.event, "data": e.data, "id": e.id}
                if batch == 1:
                    yield item
                    continue
                buf.append(item)
                if len(buf) >= batch:
                    yield buf
                    buf = []
        if buf:
            yield buf

    reg.register("relay", relay, stream=True)  # what @app.expose(stream=True) registers
    return reg


async def consume(
    page: Any, rid: str, stop_after: int | None = None
) -> tuple[list[Any], dict[str, Any] | None]:
    """Consume like python-bridge.mjs: initial credit 16, credit back in batches of 8."""
    got: list[Any] = []
    pending = 0
    while True:
        m = await page.wait(lambda m, rid=rid: m["id"] == rid, timeout=30)
        if m["kind"] != "chunk":
            return got, m
        got.append(m["value"])
        if stop_after is not None and len(got) >= stop_after:
            return got, None
        pending += 1
        if pending >= 8:
            page.send("credit", rid, count=pending)
            pending = 0


def digest(rows: list[Any]) -> str:
    return hashlib.sha256(json.dumps(rows, ensure_ascii=False).encode()).hexdigest()


async def throughput(s: FixtureServer, page: Any, batch: int, frag: int) -> str:
    _, expected = make_sse_corpus(10_000, 20261205)
    want = digest([list(x) for x in expected])
    rid = f"T{batch}-{frag}"
    t0 = time.perf_counter()
    page.send(
        "request",
        rid,
        method="relay",
        params={"url": s.url(f"/corpus?n=10000&frag={frag}"), "batch": batch, "tag": rid},
        stream=True,
        credit=16,
    )
    got, term = await consume(page, rid)
    dt = time.perf_counter() - t0
    assert term is not None and term["kind"] == "result", term
    flat = got if batch == 1 else [x for chunk in got for x in chunk]
    h = digest([[x["event"], x["data"], x["id"]] for x in flat])
    assert h == want, "relay changed the events"
    return (
        f"batch={batch} http-fragments=1..{frag} B: 10000 events in {len(got)} RPC chunks, {dt * 1000:.0f} ms "
        f"({10000 / dt:.0f} events/s), sha256 {h[:16]} == decoder corpus"
    )


async def main_async() -> int:
    ok = True
    with FixtureServer() as s:
        host, ep = await helpers.endpoint(make_registry())
        page = helpers.FakePage(host)
        await page.hello()

        for b, frag in ((1, 97), (64, 97), (1, 4096), (64, 4096)):
            print("PASS", await throughput(s, page, b, frag), flush=True)

        # backpressure: no credit -> the relay stops pulling from HTTP
        page.send(
            "request",
            "BP",
            method="relay",
            params={"url": s.url("/corpus?n=10000&frag=97"), "tag": "BP"},
            stream=True,
            credit=16,
        )
        await asyncio.sleep(0.5)
        chunks = [m for m in page.inbox if m["id"] == "BP" and m["kind"] == "chunk"]
        pulled = PULLED["BP"]
        page.send("cancel", "BP", reason="test")
        term = await page.wait(lambda m: m["id"] == "BP" and m["kind"] == "error")
        bp_ok = len(chunks) == 16 and pulled <= 17 and term["error"]["code"] == "CANCELLED"
        ok &= bp_ok
        print(
            f"{'PASS' if bp_ok else 'FAIL'} no credit for 500 ms: {len(chunks)} chunks sent, {pulled} events pulled "
            f"from HTTP (credit 16 + 1 in hand); cancel -> {term['error']['code']}",
            flush=True,
        )

        # consumer cancel while the HTTP stream is idle -> HTTP response closed
        lat = []
        for i in range(10):
            label = f"rpc{i}"
            rid = f"I{i}"
            page.send(
                "request",
                rid,
                method="relay",
                params={"url": s.url(f"/idle?label={label}"), "tag": rid},
                stream=True,
                credit=16,
            )
            first = await page.wait(lambda m, rid=rid: m["id"] == rid and m["kind"] == "chunk")
            assert first["value"]["data"] == "ready"
            await asyncio.sleep(0.02)
            t0 = time.monotonic()
            page.send("cancel", rid, reason="user")
            term = await page.wait(lambda m, rid=rid: m["id"] == rid and m["kind"] == "error")
            seen = await asyncio.to_thread(s.wait_closed, label, 5)
            assert seen is not None and term["error"]["code"] == "CANCELLED"
            lat.append(seen - t0)
        lat.sort()
        print(
            f"PASS RPC cancel of an idle relay closes the HTTP response: server saw close median "
            f"{lat[len(lat) // 2] * 1000:.2f} ms, max {lat[-1] * 1000:.2f} ms (n=10)",
            flush=True,
        )

        await ep.close()
    print(f"SUMMARY {'all passed' if ok else 'FAILED'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main_async()))

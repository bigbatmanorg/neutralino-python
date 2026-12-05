# ruff: noqa: E501 - long result lines are the report output
"""HTTP fixture + client tests with measurements (F00-05).

Run: uv run --no-project --with httpx==0.29.0 python run_client_tests.py
     python -I run_client_tests.py   (Windows, httpx installed)
Exit status 1 on any failure.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import statistics
import sys
import threading
import time
from collections.abc import Awaitable, Callable
from importlib.metadata import version
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import contextlib
import itertools

import httpx
from corpus import make_sse_corpus
from decoders import FrameTooLarge
from fixture_server import TOKEN, FixtureServer
from sse_client import (
    ContentTypeError,
    HTTPStatusError,
    ReconnectExhausted,
    ReconnectPolicy,
    SSEClient,
    StreamError,
    SyncSSEClient,
    TransportError,
    media_type,
)

RESULTS: list[tuple[str, bool, str]] = []
S: FixtureServer


async def check(name: str, fn: Callable[[], Awaitable[str]]) -> None:
    t0 = time.perf_counter()
    try:
        info, ok = await asyncio.wait_for(fn(), 60), True
    except Exception as e:
        info, ok = f"{type(e).__name__}: {e}", False
    RESULTS.append((name, ok, info))
    print(
        f"{'PASS' if ok else 'FAIL'} {name} ({(time.perf_counter() - t0) * 1000:.0f} ms) {info}",
        flush=True,
    )


def ms(xs: list[float]) -> str:
    return (
        f"median {statistics.median(xs) * 1000:.2f} ms, max {max(xs) * 1000:.2f} ms (n={len(xs)})"
    )


# ----------------------------------------------------------- cancellation
async def idle_cancel_task() -> str:
    client_ms, server_ms = [], []
    async with SSEClient() as c:
        for i in range(20):
            label = f"task{i}"
            first = asyncio.Event()

            async def consume(label: str = label, first: asyncio.Event = first) -> None:
                async with c.connect("GET", S.url(f"/idle?label={label}")) as events:
                    async for _ in events:
                        first.set()

            t = asyncio.create_task(consume())
            await asyncio.wait_for(first.wait(), 5)
            await asyncio.sleep(0.02)  # stream is idle now
            t0 = time.monotonic()
            t.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await t
            t1 = time.monotonic()
            seen = await asyncio.to_thread(S.wait_closed, label, 5)
            assert seen is not None, "server never saw the close"
            client_ms.append(t1 - t0)
            server_ms.append(seen - t0)
    return f"task.cancel() -> task done: {ms(client_ms)}; server saw socket close: {ms(server_ms)}"


async def idle_break() -> str:
    server_ms = []
    async with SSEClient() as c:
        for i in range(10):
            label = f"brk{i}"
            async with c.connect("GET", S.url(f"/idle?label={label}")) as events:
                async for _ in events:
                    break
                t0 = time.monotonic()
            seen = await asyncio.to_thread(S.wait_closed, label, 5)
            assert seen is not None
            server_ms.append(seen - t0)
    return f"break + context exit -> server saw close: {ms(server_ms)}"


async def sync_facade_cancel() -> str:
    def run() -> tuple[list[float], list[float]]:
        close_ms, server_ms = [], []
        with SyncSSEClient() as sc:
            for i in range(10):
                label = f"sync{i}"
                stream = sc.connect("GET", S.url(f"/idle?label={label}"))
                got: list[object] = []
                errors: list[BaseException] = []
                first = threading.Event()

                def reader(
                    stream: object = stream,
                    got: list[object] = got,
                    errors: list[BaseException] = errors,
                    first: threading.Event = first,
                ) -> None:
                    try:
                        for ev in stream:  # type: ignore[attr-defined]
                            got.append(ev)
                            first.set()
                    except StreamError as e:
                        errors.append(e)

                th = threading.Thread(target=reader)
                th.start()
                assert first.wait(5)
                time.sleep(0.02)  # reader thread now blocked in next()
                t0 = time.monotonic()
                stream.close()
                t1 = time.monotonic()
                th.join(5)
                assert not th.is_alive(), "reader thread still blocked"
                assert errors and str(errors[0]) == "cancelled", errors
                seen = S.wait_closed(label, 5)
                assert seen is not None
                close_ms.append(t1 - t0)
                server_ms.append(seen - t0)
        return close_ms, server_ms

    close_ms, server_ms = await asyncio.to_thread(run)
    return f"close() from another thread returns: {ms(close_ms)}; server saw close: {ms(server_ms)}; blocked next() raised 'cancelled'"


# ----------------------------------------------------------------- POST
async def post_never_retried() -> str:
    before = S.count("POST /abrupt")
    async with SSEClient() as c:
        got = []
        try:
            async with c.connect("POST", S.url("/abrupt?n=2"), json={"prompt": "x"}) as events:
                async for ev in events:
                    got.append(ev.data)
            raise AssertionError("abrupt close not reported")
        except TransportError as e:
            err = type(e.__cause__).__name__
        try:
            async with c.connect("POST", S.url("/abrupt"), reconnect=ReconnectPolicy()):
                pass
            raise AssertionError("reconnect accepted for POST")
        except ValueError:
            pass
    await asyncio.sleep(0.5)
    n = S.count("POST /abrupt") - before
    assert n == 1, n
    assert got == ["0", "1"], got
    return f"abrupt POST: 2 events then TransportError({err}); server saw {n} POST; reconnect policy for POST refused (ValueError)"


async def post_body_ok() -> str:
    async with SSEClient() as c, c.connect("POST", S.url("/sse?n=3"), json={"a": 1}) as events:
        got = [(e.data, e.id) async for e in events]
    assert got == [("x:POST:0", "0"), ("x:POST:1", "1"), ("x:POST:2", "2")], got
    return "POST SSE: 3 events with ids"


# ------------------------------------------------------------ reconnect
async def reconnect_resume() -> str:
    before = len(S.last_event_ids)
    pol = ReconnectPolicy(max_attempts=3, initial_delay=1.0, max_delay=0.5, jitter=0.0)
    async with SSEClient() as c:
        async with c.connect(
            "GET", S.url("/reconnect?per=3&total=9&retry=50"), reconnect=pol
        ) as events:
            got = [e.data async for e in events]
        times = [t for t, _ in c.attempt_log]
    sent = [h for _, h in S.last_event_ids[before:]]
    assert got == [f"r{k}" for k in range(9)], got
    assert sent == [None, "2", "5", "8"], sent
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert all(g >= 0.05 for g in gaps), gaps
    return f"9 events exactly once over 4 connections; Last-Event-ID sent {sent}; 204 ended it; gaps {[round(g * 1000) for g in gaps]} ms (retry: 50)"


async def reconnect_retry_capped() -> str:
    pol = ReconnectPolicy(max_attempts=3, max_delay=0.1, jitter=0.0)
    async with SSEClient() as c:
        async with c.connect(
            "GET", S.url("/reconnect?per=3&total=6&retry=600000"), reconnect=pol
        ) as events:
            got = [e.data async for e in events]
        times = [t for t, _ in c.attempt_log]
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert len(got) == 6 and all(0.1 <= g < 0.5 for g in gaps), gaps
    return f"server retry: 600000 ms capped to max_delay 100 ms: gaps {[round(g * 1000) for g in gaps]} ms"


async def reconnect_invalid_retry_ignored() -> str:
    pol = ReconnectPolicy(max_attempts=3, initial_delay=0.2, max_delay=5, jitter=0.0)
    async with SSEClient() as c:
        async with c.connect(
            "GET", S.url("/reconnect?per=3&total=3&retry=abc"), reconnect=pol
        ) as events:
            got = [e.data async for e in events]
        times = [t for t, _ in c.attempt_log]
    gap = times[1] - times[0]
    assert got == ["r0", "r1", "r2"] and 0.2 <= gap < 0.6, (got, gap)
    return f"retry: abc ignored, own backoff used: gap {gap * 1000:.0f} ms (initial_delay 200 ms)"


async def reconnect_attempts_capped() -> str:
    before = S.count("GET /reconnect")
    pol = ReconnectPolicy(max_attempts=3, max_delay=0.05, jitter=0.0)
    async with SSEClient() as c:
        try:
            async with c.connect(
                "GET", S.url("/reconnect?per=0&total=100&retry=10"), reconnect=pol
            ) as events:
                async for _ in events:
                    pass
            raise AssertionError("no ReconnectExhausted")
        except ReconnectExhausted as e:
            msg = str(e)
    await asyncio.sleep(0.3)
    n = S.count("GET /reconnect") - before
    assert n == 4, n
    return f"{msg}; server saw {n} connections (1 + 3 retries), none after"


async def reconnect_cancel_during_backoff() -> str:
    before = S.count("GET /reconnect")
    pol = ReconnectPolicy(max_attempts=5, max_delay=30, jitter=0.0)
    async with SSEClient() as c:

        async def consume() -> None:
            async with c.connect(
                "GET", S.url("/reconnect?per=1&total=100&retry=20000"), reconnect=pol
            ) as ev:
                async for _ in ev:
                    pass

        t = asyncio.create_task(consume())
        await asyncio.sleep(0.3)  # first connection done, client sleeping 20 s
        t0 = time.monotonic()
        t.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await t
        dt = time.monotonic() - t0
    await asyncio.sleep(0.3)
    n = S.count("GET /reconnect") - before
    assert n == 1 and dt < 0.5, (n, dt)
    return f"cancel during 20 s backoff returned in {dt * 1000:.2f} ms; no further connection (server saw {n})"


# --------------------------------------------------------- concurrency
async def three_streams_isolated() -> str:
    async with SSEClient() as c:

        async def run(tag: str, stop_at: int | None) -> list[str]:
            out = []
            async with c.connect("GET", S.url(f"/sse?n=200&delay_ms=1&tag={tag}")) as events:
                async for e in events:
                    out.append(e.data)
                    if stop_at is not None and len(out) == stop_at:
                        break
            return out

        a, b, cc = await asyncio.gather(run("A", None), run("B", 50), run("C", None))
    assert a == [f"A:GET:{k}" for k in range(200)], a[:3]
    assert cc == [f"C:GET:{k}" for k in range(200)]
    assert b == [f"B:GET:{k}" for k in range(50)]
    return "A and C: 200 ordered events each; B stopped at 50 without affecting A/C; no cross-talk"


# ----------------------------------------------------- status and type
async def status_and_type() -> str:
    async with SSEClient(max_error_body=65536) as c:
        try:
            async with c.connect("GET", S.url("/status?code=500&size=1048576")) as ev:
                async for _ in ev:
                    pass
            raise AssertionError("500 accepted")
        except HTTPStatusError as e:
            big = (e.status, len(e.body), e.truncated)
        try:
            async with c.connect("GET", S.url("/status?code=404&size=100")) as ev:
                async for _ in ev:
                    pass
            raise AssertionError("404 accepted")
        except HTTPStatusError as e:
            small = (e.status, len(e.body), e.truncated)
        parsed = []
        try:
            async with c.connect("GET", S.url("/wrongtype")) as ev:
                async for x in ev:
                    parsed.append(x)
            raise AssertionError("text/html accepted")
        except ContentTypeError as e:
            ct = str(e)
        try:
            async with c.connect("GET", S.url("/auth")) as ev:
                async for _ in ev:
                    pass
            raise AssertionError("401 accepted")
        except HTTPStatusError as e:
            auth = (e.status, e.body)
        async with c.connect("GET", S.url("/auth"), headers={"Authorization": TOKEN}) as ev:
            ok = [x.data async for x in ev]
    assert big == (500, 65536, True), big
    assert small == (404, 100, False), small
    assert parsed == [] and "text/html" in ct
    assert auth == (401, b'{"error":"unauthorized"}') and ok == ["authorized"]
    assert media_type("Text/Event-Stream; charset=utf-8") == "text/event-stream"
    return (
        f"500 with 1 MiB body -> body {big[1]} bytes truncated={big[2]}; 404 -> {small[1]} bytes; "
        f"text/html refused before parsing ({ct}); 401 without auth, event with auth"
    )


async def oversized_line_http() -> str:
    async with SSEClient(max_line_bytes=1 << 20) as c:
        try:
            async with c.connect("GET", S.url("/huge?mib=64&label=huge1")) as ev:
                async for _ in ev:
                    pass
            raise AssertionError("64 MiB line accepted")
        except FrameTooLarge as e:
            err = str(e)
    seen = await asyncio.to_thread(S.wait_closed, "huge1", 10)
    assert seen is not None, "server kept sending"
    sent = S.count("huge-sent huge1")
    assert sent < 16 << 20, sent
    return (
        f"{err}; server stopped after {sent / 1048576:.1f} MiB of 64 MiB (socket buffers included)"
    )


async def ndjson_route() -> str:
    async with SSEClient() as c:
        got = [x async for x in c.ndjson("GET", S.url("/ndjson?n=5"))]
    assert got == [{"k": k} for k in range(5)]
    return "5 NDJSON records"


async def corpus_10k_http() -> str:
    _, expected = make_sse_corpus(10_000, 20261205)
    want = hashlib.sha256(json.dumps(expected, ensure_ascii=False).encode()).hexdigest()
    async with SSEClient() as c:
        t0 = time.perf_counter()
        async with c.connect("GET", S.url("/corpus?n=10000&frag=97")) as ev:
            got = [(e.event, e.data, e.id) async for e in ev]
        dt = time.perf_counter() - t0
    h = hashlib.sha256(json.dumps(got, ensure_ascii=False).encode()).hexdigest()
    assert h == want, (len(got), h)
    return f"10000 events fragmented 1..97 bytes over HTTP: sha256 {h[:16]} == expected; {dt * 1000:.0f} ms ({10000 / dt:.0f} events/s)"


async def sync_facade_full() -> str:
    def run() -> list[str]:
        with SyncSSEClient() as sc, sc.connect("GET", S.url("/sse?n=5")) as stream:
            return [e.data for e in stream]

    got = await asyncio.to_thread(run)
    assert got == [f"x:GET:{k}" for k in range(5)]
    return "sync iterator: 5 events, loop thread stopped on exit"


async def main_async() -> None:
    await check("idle cancel (task.cancel)", idle_cancel_task)
    await check("idle cancel (break)", idle_break)
    await check("idle cancel (sync facade)", sync_facade_cancel)
    await check("POST never retried", post_never_retried)
    await check("POST body + SSE", post_body_ok)
    await check("reconnect resumes with Last-Event-ID", reconnect_resume)
    await check("reconnect retry capped", reconnect_retry_capped)
    await check("reconnect invalid retry ignored", reconnect_invalid_retry_ignored)
    await check("reconnect attempts capped", reconnect_attempts_capped)
    await check("reconnect cancel during backoff", reconnect_cancel_during_backoff)
    await check("3 concurrent streams", three_streams_isolated)
    await check("status/content-type/auth/error body", status_and_type)
    await check("oversized line over HTTP", oversized_line_http)
    await check("NDJSON over HTTP", ndjson_route)
    await check("10k fragmented events over HTTP", corpus_10k_http)
    await check("sync facade", sync_facade_full)


def main() -> int:
    global S
    print(f"httpx {version('httpx')}, python {sys.version.split()[0]} on {sys.platform}")
    before = threading.active_count()
    with FixtureServer() as S:
        asyncio.run(main_async())
    leaked = threading.active_count() - before
    print(f"threads after run: {leaked:+d} relative to start")
    failed = [n for n, ok, _ in RESULTS if not ok]
    print(f"SUMMARY {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed or leaked else 0


if __name__ == "__main__":
    _ = httpx  # imported first so a missing dependency fails loudly
    raise SystemExit(main())

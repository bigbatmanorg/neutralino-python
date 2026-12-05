"""SSEClient against the deterministic local server (A-F02B-02)."""

from __future__ import annotations

import asyncio
import json
import ssl
import threading
import tracemalloc
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest

from neutralino.errors import ValidationError
from neutralino.streaming import (
    SSEClient,
    StreamContentTypeError,
    StreamFrameTooLarge,
    StreamLimits,
    StreamStatusError,
    StreamTimeoutError,
    StreamTransportError,
)
from tests.support.stream_server import TOKEN, StreamServer

CERTS = Path(__file__).resolve().parents[2] / "support" / "certs"


@pytest.fixture
def server() -> Iterator[StreamServer]:
    with StreamServer() as s:
        yield s


@pytest.fixture
def tls_server() -> Iterator[StreamServer]:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(CERTS / "localhost.pem", CERTS / "localhost-key.pem")
    with StreamServer(ssl=ctx) as s:
        yield s


async def collect(client: SSEClient, **request: object) -> list[str]:
    async with client.connect(**request) as events:  # type: ignore[arg-type]
        return [e.data async for e in events]


# ------------------------------------------------------------------ requests
async def test_get_events_with_ids(server: StreamServer) -> None:
    async with SSEClient() as c, c.connect(method="GET", url=server.url("/sse?n=3")) as events:
        got = [(e.event, e.id, e.data) async for e in events]
    assert got == [("message", str(k), f"x:GET:{k}") for k in range(3)]


async def test_post_json_body_and_identity_encoding(server: StreamServer) -> None:
    async with SSEClient() as c:
        assert await collect(c, method="POST", url=server.url("/post-echo"), json={"a": 1}) == [
            '{"a":1}'
        ]
        (seen,) = await collect(c, method="GET", url=server.url("/echo"), headers={"X-Test": "1"})
    assert json.loads(seen) == {"accept-encoding": "identity", "x-test": "1"}


async def test_auth_header_and_401(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamStatusError) as info:
            await collect(c, method="GET", url=server.url("/auth"))
        assert info.value.status == 401 and b"unauthorized" in info.value.body
        assert TOKEN not in str(info.value)
        ok = await collect(
            c, method="GET", url=server.url("/auth"), headers={"Authorization": TOKEN}
        )
    assert ok == ["authorized"]


async def test_error_status_body_is_bounded(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamStatusError) as info:
            await collect(c, method="GET", url=server.url("/status?code=500&size=1048576"))
    assert info.value.status == 500
    assert len(info.value.body) == 64 << 10 and info.value.truncated


async def test_wrong_media_type_is_refused_before_parsing(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamContentTypeError, match="text/html"):
            await collect(c, method="GET", url=server.url("/wrongtype"))


async def test_204_is_an_empty_stream(server: StreamServer) -> None:
    async with SSEClient() as c:
        assert await collect(c, method="GET", url=server.url("/reconnect?total=0")) == []


# ------------------------------------------------------------- close/cancel
async def test_break_closes_the_connection(server: StreamServer) -> None:
    async with SSEClient() as c:
        async with c.connect(method="GET", url=server.url("/idle?label=brk")) as events:
            async for e in events:
                assert e.data == "ready"
                break
    assert await asyncio.to_thread(server.wait_closed, "brk") is not None


async def test_task_cancel_closes_the_connection(server: StreamServer) -> None:
    started = asyncio.Event()

    async def reader(c: SSEClient) -> None:
        async with c.connect(method="GET", url=server.url("/idle?label=cancel")) as events:
            async for _ in events:
                started.set()

    async with SSEClient() as c:
        task = asyncio.create_task(reader(c))
        await asyncio.wait_for(started.wait(), 10)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    assert await asyncio.to_thread(server.wait_closed, "cancel") is not None


async def test_concurrent_streams_are_isolated(server: StreamServer) -> None:
    async with SSEClient() as c:
        results = await asyncio.gather(
            *(
                collect(c, method="GET", url=server.url(f"/sse?n=50&delay_ms=1&tag={t}"))
                for t in "abc"
            )
        )
    for t, got in zip("abc", results, strict=True):
        assert got == [f"{t}:GET:{k}" for k in range(50)]


async def test_every_way_a_stream_ends_leaves_no_connection_or_thread(
    server: StreamServer,
) -> None:
    threads = {t.ident for t in threading.enumerate()}
    async with SSEClient(timeout=httpx2.Timeout(10, read=0.3)) as c:
        for _ in range(3):
            await collect(c, method="GET", url=server.url("/sse?n=5"))  # to the end
            async with c.connect(method="GET", url=server.url("/sse?n=50")) as events:
                async for _e in events:
                    break  # break
            with pytest.raises(StreamStatusError):
                await collect(c, method="GET", url=server.url("/status?code=500&size=10"))
            with pytest.raises(StreamContentTypeError):
                await collect(c, method="GET", url=server.url("/wrongtype"))
            with pytest.raises(StreamTimeoutError):
                await collect(c, method="GET", url=server.url("/stall?delay_ms=3000"))
            with pytest.raises(StreamTransportError):
                await collect(c, method="GET", url=server.url("/abrupt?n=2"))
            task = asyncio.create_task(collect(c, method="GET", url=server.url("/idle")))
            await asyncio.sleep(0.05)
            task.cancel()  # task cancel
            with pytest.raises(asyncio.CancelledError):
                await task
    extra = [t.name for t in threading.enumerate() if t.ident not in threads]
    assert extra == [], extra  # checked before to_thread starts the loop's executor
    assert await asyncio.to_thread(server.wait_all_closed) == 0


async def test_oversized_line_stops_before_buffering(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamFrameTooLarge, match="line"):
            await collect(c, method="GET", url=server.url("/huge?mib=64&label=huge"))
    assert await asyncio.to_thread(server.wait_closed, "huge") is not None
    assert server.count("huge-sent huge") < 64 << 20


# -------------------------------------------------------------- timeouts
async def test_read_idle_timeout(server: StreamServer) -> None:
    got: list[str] = []
    async with SSEClient(timeout=httpx2.Timeout(10, read=0.3)) as c:
        with pytest.raises(StreamTimeoutError, match="ReadTimeout"):
            async with c.connect(method="GET", url=server.url("/stall?delay_ms=3000")) as events:
                async for e in events:
                    got.append(e.data)
    assert got == ["first"]


async def test_heartbeats_keep_a_stream_alive(server: StreamServer) -> None:
    async with SSEClient(timeout=httpx2.Timeout(10, read=0.5)) as c:
        url = server.url("/heartbeat?n=6&delay_ms=200")  # 1.2 s in total, 0.2 s gaps
        assert await collect(c, method="GET", url=url) == ["done"]


async def test_overall_deadline(server: StreamServer) -> None:
    loop = asyncio.get_running_loop()
    async with SSEClient(deadline=0.5) as c:
        t0 = loop.time()
        with pytest.raises(StreamTimeoutError, match="deadline"):
            await collect(c, method="GET", url=server.url("/stall?delay_ms=5000"))
    assert loop.time() - t0 < 4


# -------------------------------------------------------------------- TLS
async def test_tls_unknown_certificate_is_refused_by_default(tls_server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamTransportError, match=r"(?i)certificate"):
            await collect(c, method="GET", url=tls_server.url("/sse?n=1"))


async def test_tls_with_a_trusted_ca(tls_server: StreamServer) -> None:
    ctx = ssl.create_default_context(cafile=str(CERTS / "localhost.pem"))
    async with SSEClient(verify=ctx) as c:
        assert await collect(c, method="GET", url=tls_server.url("/sse?n=1")) == ["x:GET:0"]


# ------------------------------------------------------------------ proxy
async def test_requests_go_through_the_proxy(server: StreamServer) -> None:
    # example.test does not resolve: only the proxy can answer.
    async with SSEClient(proxy=server.origin) as c:
        assert await collect(c, method="GET", url="http://example.test/sse?n=2") == [
            "x:GET:0",
            "x:GET:1",
        ]
    assert server.proxied == ["example.test"]


# -------------------------------------------------------------- redirects
async def test_redirects_are_off_by_default(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamStatusError) as info:
            await collect(c, method="GET", url=server.url("/redirect?to=/sse"))
    assert info.value.status == 302


async def test_same_origin_redirect_keeps_credentials(server: StreamServer) -> None:
    async with SSEClient(follow_redirects=True) as c:
        (seen,) = await collect(
            c,
            method="GET",
            url=server.url("/redirect?to=/echo"),
            headers={"Authorization": TOKEN, "Cookie": "a=1"},
        )
    assert json.loads(seen)["authorization"] == TOKEN


async def test_cross_origin_redirect_drops_credentials(server: StreamServer) -> None:
    with StreamServer() as other:
        to = other.url("/echo")
        async with SSEClient(follow_redirects=True) as c:
            (seen,) = await collect(
                c,
                method="GET",
                url=server.url(f"/redirect?to={to}&code=307"),
                headers={"Authorization": TOKEN, "Cookie": "a=1", "X-Test": "kept"},
            )
    assert json.loads(seen) == {"accept-encoding": "identity", "x-test": "kept"}


async def test_post_is_not_redirected(server: StreamServer) -> None:
    async with SSEClient(follow_redirects=True) as c:
        with pytest.raises(StreamStatusError) as info:
            await collect(c, method="POST", url=server.url("/redirect?to=/sse&code=307"), json={})
    assert info.value.status == 307


async def test_redirect_loop_stops_after_five_hops(server: StreamServer) -> None:
    async with SSEClient(follow_redirects=True) as c:
        with pytest.raises(StreamStatusError) as info:
            await collect(c, method="GET", url=server.url("/loop"))
    assert info.value.status == 302
    assert server.count("GET /loop") == 6  # the request and 5 followed hops


# ------------------------------------------------------------ compression
async def test_compressed_body_is_bounded_after_decompression(server: StreamServer) -> None:
    tracemalloc.start()
    try:
        async with SSEClient() as c:
            with pytest.raises(StreamFrameTooLarge, match="line"):
                await collect(
                    c,
                    method="GET",
                    url=server.url("/gzip?mib=32"),
                    headers={"Accept-Encoding": "gzip"},
                )
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    # 32 MiB inflated, 1 MiB line limit; gzip.compress on the server side is in this
    # process too (about 35 KiB compressed + the 32 MiB source while it builds it).
    assert peak < 80 << 20


# ---------------------------------------------------- other formats, options
async def test_ndjson_text_and_raw(server: StreamServer) -> None:
    async with SSEClient(limits=StreamLimits(max_chunk_bytes=4)) as c:
        async with c.ndjson(method="GET", url=server.url("/ndjson?n=3")) as items:
            assert [x async for x in items] == [{"k": 0}, {"k": 1}, {"k": 2}]
        async with c.text(method="GET", url=server.url("/text")) as chunks:
            assert "".join([s async for s in chunks]) == "größe €\n"
        async with c.raw(method="GET", url=server.url("/text")) as raw:
            parts = [b async for b in raw]
        assert b"".join(parts) == "größe €\n".encode() and max(map(len, parts)) <= 4
        with pytest.raises(StreamContentTypeError):
            async with c.ndjson(method="GET", url=server.url("/sse?n=1")) as items:
                [x async for x in items]


async def test_an_injected_client_is_used_and_not_closed(server: StreamServer) -> None:
    async with httpx2.AsyncClient() as http:
        async with SSEClient(http) as c:
            assert await collect(c, method="GET", url=server.url("/sse?n=1")) == ["x:GET:0"]
        assert not http.is_closed
    with pytest.raises(ValidationError, match="httpx2 client"):
        SSEClient(httpx2.AsyncClient(), timeout=1.0)


async def test_bad_requests_are_refused(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(ValidationError, match="only for GET"):
            async with c.connect(method="POST", url=server.url("/sse"), reconnect=True):
                pass
        with pytest.raises(ValidationError, match="json or content"):
            async with c.connect(method="POST", url=server.url("/sse"), json={}, content=b"x"):
                pass
        with pytest.raises(ValidationError, match="http"):
            async with c.connect(method="GET", url="file:///etc/passwd"):
                pass
    with pytest.raises(ValidationError):
        StreamLimits(max_line_bytes=0)
    with pytest.raises(ValidationError):
        SSEClient(deadline=0)

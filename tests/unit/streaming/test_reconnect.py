"""Opt-in reconnect for GET event streams (A-F02B-03)."""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Iterator

import pytest

from neutralino.errors import ValidationError
from neutralino.streaming import (
    ReconnectExhausted,
    ReconnectPolicy,
    SSEClient,
    StreamStatusError,
    StreamTimeoutError,
    StreamTransportError,
)
from tests.support.stream_server import StreamServer

FAST = ReconnectPolicy(initial_delay=0.01, max_delay=0.2, jitter=0.0)


@pytest.fixture
def server() -> Iterator[StreamServer]:
    with StreamServer() as s:
        yield s


async def test_resume_sends_last_event_id_and_204_ends(server: StreamServer) -> None:
    url = server.url("/reconnect?per=3&total=9&retry=20")
    async with SSEClient() as c, c.connect(method="GET", url=url, reconnect=FAST) as events:
        got = [e.data async for e in events]
    assert got == [f"r{k}" for k in range(9)]
    assert [lid for _, lid in server.last_event_ids] == [None, "2", "5", "8"]


async def test_resume_uses_the_id_of_the_last_dispatched_event(server: StreamServer) -> None:
    # WHATWG: the "last event ID string" is set on dispatch; an id: line of a block
    # cut off by the break must not be sent, or that event would be skipped.
    url = server.url("/reconnect?per=3&total=9&retry=20&torn=1")
    async with SSEClient() as c, c.connect(method="GET", url=url, reconnect=FAST) as events:
        got = [e.data async for e in events]
    assert got == [f"r{k}" for k in range(9)]
    assert [lid for _, lid in server.last_event_ids] == [None, "2", "5", "8"]


async def test_without_reconnect_a_broken_stream_is_an_error(server: StreamServer) -> None:
    got: list[str] = []
    async with SSEClient() as c:
        with pytest.raises(StreamTransportError):
            async with c.connect(method="GET", url=server.url("/reconnect?per=3")) as events:
                async for e in events:
                    got.append(e.data)
    assert got == ["r0", "r1", "r2"] and server.count("GET /reconnect") == 1


async def test_initial_last_event_id(server: StreamServer) -> None:
    url = server.url("/reconnect?per=9&total=9")
    async with SSEClient() as c:
        async with c.connect(method="GET", url=url, last_event_id="6", reconnect=FAST) as ev:
            assert [e.data async for e in ev] == ["r7", "r8"]
    assert server.last_event_ids[0][1] == "6"


async def test_server_retry_is_honoured_within_the_caps(server: StreamServer) -> None:
    policy = ReconnectPolicy(initial_delay=0.01, max_delay=0.3, jitter=0.0)
    url = server.url("/reconnect?per=2&total=4&retry=200")
    async with SSEClient() as c, c.connect(method="GET", url=url, reconnect=policy) as events:
        _ = [e async for e in events]
    times = [t for t, _ in server.last_event_ids]
    gaps = [b - a for a, b in itertools.pairwise(times)]
    assert len(gaps) == 2 and all(0.18 < g < 2.0 for g in gaps), gaps
    big = ReconnectPolicy(initial_delay=0.01, max_delay=0.05, jitter=0.0)
    assert big.delay(1, 60_000) == 0.05  # retry: 60 s is clamped to max_delay
    assert big.delay(1, 0) == 0.01  # and 0 to initial_delay
    assert ReconnectPolicy(honor_retry=False, jitter=0).delay(3, 10) == 4.0  # 1 * 2**2


async def test_retryable_statuses_then_success(server: StreamServer) -> None:
    url = server.url("/statuses?seq=503,429&total=2")
    async with SSEClient() as c, c.connect(method="GET", url=url, reconnect=FAST) as events:
        assert [e.data async for e in events] == ["s0", "s1"]
    # 503, 429, the events (EOF: reconnect with Last-Event-ID 1), then 204
    assert server.count("GET /statuses") == 4
    assert [lid for _, lid in server.last_event_ids] == [None, None, None, "1"]


async def test_401_is_never_retried(server: StreamServer) -> None:
    async with SSEClient() as c:
        with pytest.raises(StreamStatusError) as info:
            async with c.connect(method="GET", url=server.url("/auth"), reconnect=FAST) as events:
                [e async for e in events]
    assert info.value.status == 401 and server.count("GET /auth") == 1


async def test_attempt_cap(server: StreamServer) -> None:
    policy = ReconnectPolicy(max_attempts=2, initial_delay=0.01, max_delay=0.02, jitter=0)
    url = server.url("/statuses?seq=500,500,500,500&total=1")
    async with SSEClient() as c:
        with pytest.raises(ReconnectExhausted) as info:
            async with c.connect(method="GET", url=url, reconnect=policy) as events:
                [e async for e in events]
    assert info.value.attempts == 2 and isinstance(info.value.last_error, StreamStatusError)
    assert server.count("GET /statuses") == 3  # the first request and 2 reconnects


async def test_duration_cap(server: StreamServer) -> None:
    policy = ReconnectPolicy(
        max_attempts=100, initial_delay=0.2, max_delay=0.2, jitter=0, max_duration=0.5
    )
    url = server.url("/statuses?seq=" + ",".join(["500"] * 50) + "&total=1")
    async with SSEClient() as c:
        with pytest.raises(ReconnectExhausted):
            async with c.connect(method="GET", url=url, reconnect=policy) as events:
                [e async for e in events]
    assert 2 <= server.count("GET /statuses") <= 4


async def test_deadline_ends_reconnecting(server: StreamServer) -> None:
    policy = ReconnectPolicy(max_attempts=100, initial_delay=0.2, max_delay=0.2, jitter=0)
    url = server.url("/statuses?seq=" + ",".join(["500"] * 50) + "&total=1")
    async with SSEClient(deadline=0.5) as c:
        with pytest.raises(StreamTimeoutError, match="deadline"):
            async with c.connect(method="GET", url=url, reconnect=policy) as events:
                [e async for e in events]


async def test_cancel_during_backoff_is_prompt(server: StreamServer) -> None:
    policy = ReconnectPolicy(initial_delay=30, max_delay=30, jitter=0, honor_retry=False)
    url = server.url("/reconnect?per=1&total=5")
    first = asyncio.Event()

    async def reader(c: SSEClient) -> None:
        async with c.connect(method="GET", url=url, reconnect=policy) as events:
            async for _ in events:
                first.set()

    async with SSEClient() as c:
        task = asyncio.create_task(reader(c))
        await asyncio.wait_for(first.wait(), 10)
        await asyncio.sleep(0.2)  # now in the 30 s backoff
        loop = asyncio.get_running_loop()
        t0 = loop.time()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert loop.time() - t0 < 1
    assert server.count("GET /reconnect") == 1


def test_policy_validation() -> None:
    for bad in (
        {"max_attempts": 0},
        {"initial_delay": -1},
        {"max_delay": 0.5, "initial_delay": 1.0},
        {"jitter": 1.0},
    ):
        with pytest.raises(ValidationError):
            ReconnectPolicy(**bad)  # type: ignore[arg-type]

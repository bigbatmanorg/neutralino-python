"""EventBus unit tests (T05, local part)."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Callable

import pytest

from neutralino.errors import NotReadyError, QueueFullError, ValidationError
from neutralino.events import Event, EventBus, Subscription
from neutralino.protocol import NativeEvent


def feed(bus: EventBus, name: str, data: object = None) -> None:
    bus.feed_native(NativeEvent(name, data))


async def until(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    """Wait (bounded) for an effect of handlers that run asynchronously; a
    fixed sleep is too short on a loaded host."""
    deadline = time.monotonic() + timeout
    while not cond():
        assert time.monotonic() < deadline, "condition not reached in time"
        await asyncio.sleep(0.005)


@pytest.mark.covers("events.on", "events.off")
async def test_on_off_and_ordering() -> None:
    bus = EventBus()
    got: list[int] = []

    async def h(ev: Event) -> None:
        await asyncio.sleep(0.001 * (5 - ev.data % 5))  # varying latency, order must hold
        got.append(ev.data)

    sub = bus.on("x", h)
    for i in range(50):
        feed(bus, "x", i)
    await sub.drain()
    assert got == list(range(50))
    assert bus.off("x", h) == 1
    feed(bus, "x", 99)
    await asyncio.sleep(0.01)
    assert 99 not in got
    await bus.aclose()


async def test_once_and_decorator_and_wildcard() -> None:
    bus = EventBus()
    once: list[Event] = []
    every: list[str] = []
    bus.once("a", once.append)

    @bus.on("*")
    def all_events(ev: Event) -> None:
        every.append(ev.name)

    assert isinstance(all_events.subscription, Subscription)  # type: ignore[attr-defined]
    feed(bus, "a", 1)
    feed(bus, "a", 2)
    feed(bus, "b", 3)
    await until(lambda: len(every) == 3 and len(once) >= 1)
    assert [e.data for e in once] == [1]
    assert every == ["a", "a", "b"]
    await bus.aclose()


async def test_sync_handlers_run_off_loop_thread() -> None:
    bus = EventBus()
    threads: list[str] = []
    loop_thread = threading.current_thread().name

    started = threading.Event()
    release = threading.Event()

    def blocking(ev: Event) -> None:
        started.set()
        # Blocks until the loop releases it: run inline, it would stall the loop
        # (and this wait would time out, failing the test).
        if release.wait(5):
            threads.append(threading.current_thread().name)

    sub = bus.on("x", blocking)
    feed(bus, "x")

    async def until_started() -> None:
        while not started.is_set():  # the loop keeps running while the handler blocks
            await asyncio.sleep(0.001)

    await asyncio.wait_for(until_started(), 5)
    release.set()
    await sub.drain()
    assert threads and threads[0] != loop_thread
    await bus.aclose()


async def test_handler_exception_isolated_and_reported() -> None:
    errors: list[BaseException] = []
    bus = EventBus(on_error=lambda sub, err: errors.append(err))
    ok: list[int] = []

    async def bad(ev: Event) -> None:
        if ev.data == 1:
            raise RuntimeError("boom")
        ok.append(ev.data)

    other: list[int] = []
    s1 = bus.on("x", bad)
    s2 = bus.on("x", lambda ev: other.append(ev.data))
    for i in range(3):
        feed(bus, "x", i)
    await s1.drain()
    await s2.drain()
    assert ok == [0, 2] and other == [0, 1, 2]
    assert len(errors) == 1 and s1.handler_errors == 1 and s1.active
    await bus.aclose()


async def test_overflow_is_explicit_for_handlers() -> None:
    errors: list[BaseException] = []
    bus = EventBus(queue_size=4, on_error=lambda s, e: errors.append(e))
    gate = asyncio.Event()

    async def slow(ev: Event) -> None:
        await gate.wait()

    sub = bus.on("x", slow)
    for i in range(10):
        feed(bus, "x", i)
    assert isinstance(sub.failure, QueueFullError)
    assert not sub.active
    assert errors == []  # reported on the loop, never inline on the reader path
    await asyncio.sleep(0)
    assert any(isinstance(e, QueueFullError) for e in errors)
    gate.set()
    await until(lambda: sub.delivered >= 4)
    assert sub.delivered == 4  # what was accepted before the overflow is still handled
    await bus.aclose()


async def test_stream_iterator_and_overflow() -> None:
    bus = EventBus()
    async with bus.stream("s", queue_size=3) as stream:
        feed(bus, "s", 1)
        feed(bus, "s", 2)
        first = await stream.__anext__()
        assert first.data == 1
    bus2 = EventBus()
    st = bus2.stream("s", queue_size=2)
    for i in range(5):
        feed(bus2, "s", i)
    seen = []
    with pytest.raises(QueueFullError):
        async for ev in st:
            seen.append(ev.data)
    assert seen == [0, 1]
    await bus.aclose()
    await bus2.aclose()


@pytest.mark.covers("events.dispatch")
async def test_local_dispatch_does_not_use_wire() -> None:
    bus = EventBus()  # no client: broadcast would fail, dispatch must not
    got: list[Event] = []
    bus.on("local", got.append)
    bus.dispatch("local", {"x": 1})
    await until(lambda: len(got) == 1)
    assert got[0].source == "local" and got[0].data == {"x": 1}
    with pytest.raises(ValidationError):
        await bus.broadcast("x")
    await bus.aclose()


async def test_opened_file_binary_payload_decoded_like_client() -> None:
    bus = EventBus()
    got: list[Event] = []
    bus.on("openedFile", got.append)
    feed(bus, "openedFile", {"id": 1, "action": "dataBinary", "data": "AAH/"})
    feed(bus, "openedFile", {"id": 1, "action": "data", "data": "AAH/"})
    await until(lambda: len(got) == 2)
    assert got[0].data["data"] == b"\x00\x01\xff"
    assert got[1].data["data"] == "AAH/"
    await bus.aclose()


async def test_wait_for_and_invalid_names() -> None:
    bus = EventBus()
    waiter = asyncio.create_task(bus.wait_for("w", lambda e: e.data == 2, timeout=1))
    await asyncio.sleep(0)
    feed(bus, "w", 1)
    feed(bus, "w", 2)
    assert (await waiter).data == 2
    with pytest.raises(ValidationError):
        bus.on("", lambda e: None)
    with pytest.raises(ValidationError):
        bus.on("x", "not callable")  # type: ignore[arg-type]
    await bus.aclose()


async def test_close_stops_everything_and_rejects_new() -> None:
    bus = EventBus()
    sub = bus.on("x", lambda e: None)
    st = bus.stream("x")
    await bus.aclose()
    assert not sub.active and bus.subscription_count == 0
    with pytest.raises(StopAsyncIteration):
        await st.__anext__()
    with pytest.raises(ValidationError):
        bus.on("x", lambda e: None)


async def _finished(sub: Subscription) -> None:
    """Wait until the subscription's worker has ended (nothing can follow)."""
    await asyncio.wait({sub._task}, timeout=2)
    assert sub._task.done()


@pytest.mark.covers("events.off")
async def test_off_from_plain_handler_stops_queued_events() -> None:
    errors: list[BaseException] = []
    bus = EventBus(on_error=lambda s, e: errors.append(e))
    got: list[int] = []
    removed: list[int] = []

    def h(ev: Event) -> None:  # runs on a worker thread
        got.append(ev.data)
        removed.append(bus.off("x", h))

    sub = bus.on("x", h)
    for i in range(3):
        feed(bus, "x", i)
    await _finished(sub)
    assert not sub.active and bus.subscription_count == 0
    # Cancelling the worker does not wait for the plain handler still running
    # on its thread (it may not have returned from off() yet); aclose() waits
    # for it, so the thread's own effects are only checked after that.
    assert await bus.aclose() == []
    assert got == [0] and removed == [1] and errors == []


async def test_async_handler_self_unsubscribe_stops_queued_events() -> None:
    bus = EventBus()
    got: list[int] = []
    holder: dict[str, Subscription] = {}

    async def h(ev: Event) -> None:
        got.append(ev.data)
        holder["s"].unsubscribe()

    holder["s"] = bus.on("x", h)
    for i in range(3):
        feed(bus, "x", i)
    await _finished(holder["s"])
    assert got == [0]
    await bus.aclose()


@pytest.mark.parametrize("kind", ["sync", "async"])
async def test_unsubscribe_from_another_thread_drops_queued_events(kind: str) -> None:
    bus = EventBus()
    started: list[int] = []
    in_handler = threading.Event()
    release = threading.Event()
    aio_release = asyncio.Event()

    def sync_h(ev: Event) -> None:
        started.append(ev.data)
        in_handler.set()
        release.wait(5)

    async def async_h(ev: Event) -> None:
        started.append(ev.data)
        in_handler.set()
        await aio_release.wait()

    sub = bus.on("x", sync_h if kind == "sync" else async_h)
    for i in range(3):
        feed(bus, "x", i)
    assert await asyncio.to_thread(in_handler.wait, 5)
    await asyncio.to_thread(sub.unsubscribe)  # returns on the foreign thread
    release.set()
    aio_release.set()
    await _finished(sub)
    assert started == [0]  # events 1 and 2 were queued, never delivered
    await bus.aclose()


async def test_aclose_reports_running_plain_handlers() -> None:
    bus = EventBus()
    release = threading.Event()
    in_handler = threading.Event()

    def stuck(ev: Event) -> None:
        in_handler.set()
        release.wait(10)

    bus.on("x", stuck)
    feed(bus, "x")
    assert await asyncio.to_thread(in_handler.wait, 5)
    try:
        started = time.monotonic()
        remaining = await bus.aclose(grace=0.2)
        assert time.monotonic() - started < 2.0
        assert remaining == ["x"]
    finally:
        release.set()


async def test_aclose_waits_for_plain_handlers_within_grace() -> None:
    bus = EventBus()
    release = threading.Event()
    in_handler = threading.Event()
    finished: list[bool] = []

    def slowish(ev: Event) -> None:
        in_handler.set()
        release.wait(10)
        finished.append(True)

    bus.on("x", slowish)
    feed(bus, "x")
    assert await asyncio.to_thread(in_handler.wait, 5)
    asyncio.get_running_loop().call_soon(release.set)
    assert await bus.aclose(grace=5) == []
    assert finished == [True]  # aclose returned only after the handler finished


def test_stuck_plain_handler_does_not_block_interpreter_exit() -> None:
    script = textwrap.dedent(
        """
        import asyncio, threading
        from neutralino.events import EventBus
        from neutralino.protocol import NativeEvent

        entered = threading.Event()

        def stuck(ev):
            entered.set()
            threading.Event().wait()  # never returns

        async def main():
            bus = EventBus()
            bus.on("x", stuck)
            bus.feed_native(NativeEvent("x", 1))
            await asyncio.to_thread(entered.wait, 5)
            print("remaining", await bus.aclose(grace=0.1), flush=True)

        asyncio.run(main())
        """
    )
    proc = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=30
    )
    assert proc.returncode == 0, proc.stderr
    assert "remaining ['x']" in proc.stdout


@pytest.mark.parametrize("with_predicate", [False, True])
async def test_wait_for_wildcard_matches_any_event(with_predicate: bool) -> None:
    bus = EventBus()
    pred = (lambda e: True) if with_predicate else None
    waiter = asyncio.create_task(bus.wait_for("*", pred, timeout=2))
    await asyncio.sleep(0)
    feed(bus, "anything", 1)
    ev = await waiter
    assert (ev.name, ev.data) == ("anything", 1)
    await bus.aclose()


async def test_owner_close_ends_streams_and_fails_waiters_not_ready() -> None:
    bus = EventBus()
    st = bus.stream("x")
    waiter = asyncio.create_task(bus.wait_for("y"))
    await asyncio.sleep(0)
    await bus.aclose()
    with pytest.raises(StopAsyncIteration):
        await st.__anext__()
    with pytest.raises(NotReadyError):
        await waiter
    with pytest.raises(NotReadyError):
        await bus.wait_for("y")

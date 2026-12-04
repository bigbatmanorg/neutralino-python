"""LoopThread (blocking facade) unit tests: guards and shutdown races (spec 12).

The races are forced deterministically: the submit step is delayed to simulate
a thread preempted right after the "closed?" check.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import threading
import time
from collections.abc import Coroutine
from typing import Any

import pytest

import neutralino.sync_client as sc
from neutralino.errors import CallTimeoutError, ConnectionLostError
from neutralino.sync_client import LoopThread


class _SlowSubmit:
    """Stands in for the ``asyncio`` module inside sync_client: only
    ``run_coroutine_threadsafe`` is delayed (the preemption window)."""

    def __init__(self, delay: float) -> None:
        self.delay = delay
        self.entered = threading.Event()

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    def run_coroutine_threadsafe(
        self, coro: Coroutine[Any, Any, Any], loop: asyncio.AbstractEventLoop
    ) -> concurrent.futures.Future[Any]:
        self.entered.set()
        time.sleep(self.delay)
        return asyncio.run_coroutine_threadsafe(coro, loop)


def _call_in_thread(
    lt: LoopThread, coro: Coroutine[Any, Any, Any]
) -> tuple[threading.Thread, dict[str, Any]]:
    box: dict[str, Any] = {}

    def caller() -> None:
        try:
            box["result"] = lt.run(coro)  # timeout=None, the facade default
        except BaseException as e:
            box["error"] = e

    th = threading.Thread(target=caller, daemon=True)
    th.start()
    return th, box


async def _slow_to_cancel() -> None:
    try:
        await asyncio.sleep(100)
    except asyncio.CancelledError:
        await asyncio.sleep(0.3)  # e.g. a close handshake still finishing
        raise


async def _work() -> str:
    await asyncio.sleep(0.5)
    return "done"


def test_submit_racing_stop_during_teardown_does_not_hang(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lt = LoopThread()
    asyncio.run_coroutine_threadsafe(_slow_to_cancel(), lt.loop)  # keeps teardown busy
    shim = _SlowSubmit(0.1)
    monkeypatch.setattr(sc, "asyncio", shim)
    th, box = _call_in_thread(lt, _work())
    assert shim.entered.wait(5)  # the caller passed the closed check
    lt.stop()
    th.join(5)
    assert not th.is_alive(), "blocking call hung after the loop thread stopped"
    assert isinstance(box.get("error"), ConnectionLostError)
    assert lt.loop.is_closed()


def test_submit_racing_stop_after_loop_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    async def quick() -> int:
        await asyncio.sleep(0.01)
        return 1

    lt = LoopThread()
    shim = _SlowSubmit(0.05)
    monkeypatch.setattr(sc, "asyncio", shim)
    th, box = _call_in_thread(lt, quick())
    assert shim.entered.wait(5)
    lt.stop()
    th.join(5)
    assert not th.is_alive()
    # Either the call was accepted before stop() (then cancelled by the
    # teardown) or refused; never a raw "Event loop is closed" or a hang.
    error = box.get("error")
    assert isinstance(error, ConnectionLostError), repr(box)


def test_caller_released_when_teardown_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    """A coroutine ignoring cancellation keeps the loop thread alive past
    stop()'s join: callers still waiting are released with ConnectionLostError."""
    release = threading.Event()

    async def stubborn() -> None:
        while not release.is_set():
            try:
                await asyncio.sleep(0.05)
            except asyncio.CancelledError:
                continue

    lt = LoopThread()
    monkeypatch.setattr(sc, "_STOP_JOIN_TIMEOUT", 0.3)
    th, box = _call_in_thread(lt, stubborn())
    time.sleep(0.05)
    try:
        lt.stop()
        th.join(5)
        assert not th.is_alive()
        assert isinstance(box.get("error"), ConnectionLostError)
    finally:
        release.set()


def test_run_after_stop_is_refused() -> None:
    lt = LoopThread()
    lt.stop()

    async def nothing() -> None:
        return None

    with pytest.raises(RuntimeError, match="closed"):
        lt.run(nothing())


def test_run_on_own_loop_thread_raises() -> None:
    lt = LoopThread()
    try:

        async def nested() -> str:
            async def inner() -> None:
                return None

            try:
                lt.run(inner())
            except RuntimeError as e:
                return str(e)
            return "no error"

        assert "deadlock" in lt.run(nested())
    finally:
        lt.stop()


async def test_run_from_thread_with_running_loop_raises() -> None:
    lt = LoopThread()
    try:

        async def inner() -> None:
            return None

        with pytest.raises(RuntimeError, match="freeze"):
            lt.run(inner())
    finally:
        await asyncio.to_thread(lt.stop)


def test_coroutine_timeout_error_is_not_masked() -> None:
    async def fails() -> None:
        raise CallTimeoutError("native call x.y timed out", method="x.y", request_id="r1")

    lt = LoopThread()
    try:
        with pytest.raises(CallTimeoutError) as ei:
            lt.run(fails())
        assert ei.value.method == "x.y" and ei.value.request_id == "r1"
        with pytest.raises(CallTimeoutError, match="blocking call timed out"):
            lt.run(asyncio.sleep(5), timeout=0.05)
    finally:
        lt.stop()

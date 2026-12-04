"""Execution engine for RPC handlers (independent of the transport).

* coroutine functions and async generators run as tasks on the loop;
* plain functions run on a bounded pool of daemon threads, never on the loop;
  a worker slot stays taken until the thread really returns, so uncooperative
  code can never make the pool grow, and a stuck handler never delays
  interpreter exit (extension processes exit when the runtime goes away);
* sync generators are advanced one item at a time on the pool; a generator
  abandoned while ``next()`` runs (cancel, timeout) is closed on that same
  worker once ``next()`` returns, so its ``finally``/``with`` blocks run, and
  the abandoning caller never waits for a worker;
* cancellation is cooperative: async work is cancelled, sync work sees
  ``ctx.cancelled`` set and its late result is ignored - threads are never
  killed;
* shutdown waits a bounded time and reports what is still running.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import queue
import threading
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, TypeVar

if TYPE_CHECKING:
    from .rpc import RpcContext

__all__ = ["ExecutionEngine", "HandlerKind", "classify_handler"]

log = logging.getLogger("neutralino.execution")
T = TypeVar("T")

_DONE = object()


def _close_generator(g: Iterator[Any]) -> None:
    close = getattr(g, "close", None)
    if close is not None:
        with contextlib.suppress(Exception):
            close()


class HandlerKind:
    ASYNC = "async"
    SYNC = "sync"
    ASYNC_GEN = "async-generator"
    SYNC_GEN = "sync-generator"


def classify_handler(fn: Callable[..., Any]) -> str:
    target = inspect.unwrap(fn)
    if inspect.isasyncgenfunction(target):
        return HandlerKind.ASYNC_GEN
    if inspect.isgeneratorfunction(target):
        return HandlerKind.SYNC_GEN
    if inspect.iscoroutinefunction(target):
        return HandlerKind.ASYNC
    return HandlerKind.SYNC


class _DaemonPool:
    """Fixed-size pool of daemon threads (``concurrent.futures`` workers are
    joined at interpreter exit, which would let one stuck handler keep the
    process alive forever)."""

    def __init__(self, size: int, prefix: str) -> None:
        self._size = size
        self._prefix = prefix
        self._queue: queue.SimpleQueue[tuple[Future[Any], Callable[[], Any]] | None] = (
            queue.SimpleQueue()
        )
        self._threads: list[threading.Thread] = []
        self._lock = threading.Lock()

    def submit(self, fn: Callable[[], T]) -> Future[T]:
        fut: Future[T] = Future()
        with self._lock:
            if len(self._threads) < self._size:
                t = threading.Thread(
                    target=self._work, name=f"{self._prefix}-{len(self._threads)}", daemon=True
                )
                self._threads.append(t)
                t.start()
        self._queue.put((fut, fn))
        return fut

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            if item is None:
                return
            fut, fn = item
            if not fut.set_running_or_notify_cancel():
                continue
            try:
                fut.set_result(fn())
            except BaseException as e:
                fut.set_exception(e)

    def shutdown(self) -> None:
        """Let idle workers exit; busy ones exit after their current call."""
        with self._lock:
            for _ in self._threads:
                self._queue.put(None)
            self._threads = []


class ExecutionEngine:
    """Runs handlers with bounded thread usage. One engine can serve several
    sessions (windows) of one application."""

    def __init__(self, workers: int = 4) -> None:
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self.workers = workers
        self._pool: _DaemonPool | None = None
        self._slots: asyncio.Semaphore | None = None
        self._running: set[str] = set()
        self._lock = threading.Lock()
        self._closed = False
        self._closers: set[asyncio.Task[None]] = set()

    def _get_pool(self) -> _DaemonPool:
        if self._pool is None:
            self._pool = _DaemonPool(self.workers, "neutralino-rpc")
        return self._pool

    def _get_slots(self) -> asyncio.Semaphore:
        if self._slots is None:
            self._slots = asyncio.Semaphore(self.workers)
        return self._slots

    async def run_in_thread(self, label: str, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run blocking ``fn`` on the pool, holding one worker slot."""
        if self._closed:
            raise RuntimeError("execution engine is shut down")
        loop = asyncio.get_running_loop()

        def tracked() -> T:
            # Tracked inside the worker thread: a cancelled awaiter does not stop
            # the thread, so the label stays until the code really returns.
            with self._lock:
                self._running.add(label)
            try:
                return fn(*args, **kwargs)
            finally:
                with self._lock:
                    self._running.discard(label)

        slots = self._get_slots()
        await slots.acquire()
        try:
            cfut = self._get_pool().submit(tracked)
        except BaseException:
            slots.release()
            raise

        def release(_: Future[T]) -> None:
            # The slot is freed when the thread is done, not when the awaiter
            # gives up (timeout/cancel): never more than ``workers`` threads busy.
            with contextlib.suppress(RuntimeError):  # loop already closed
                loop.call_soon_threadsafe(slots.release)

        cfut.add_done_callback(release)
        return await asyncio.wrap_future(cfut)

    async def call(self, label: str, fn: Callable[..., Any], kwargs: dict[str, Any]) -> Any:
        """Call a non-generator handler and return its result."""
        kind = classify_handler(fn)
        if kind == HandlerKind.ASYNC:
            coro: Coroutine[Any, Any, Any] = fn(**kwargs)
            return await coro
        if kind == HandlerKind.SYNC:
            result = await self.run_in_thread(label, fn, **kwargs)
            if inspect.isawaitable(result):  # sync wrapper returning an awaitable
                return await result
            return result
        raise TypeError("generator handler used as a plain call")

    def iterate(
        self, label: str, fn: Callable[..., Any], kwargs: dict[str, Any], ctx: RpcContext
    ) -> AsyncIterator[Any]:
        """Iterate a generator handler (async or sync) as an async iterator."""
        kind = classify_handler(fn)
        if kind == HandlerKind.ASYNC_GEN:
            agen: AsyncIterator[Any] = fn(**kwargs)
            return agen
        if kind == HandlerKind.SYNC_GEN:
            return self._pump(label, fn, kwargs, ctx)
        raise TypeError("stream=True requires a generator or async generator handler")

    async def _pump(
        self, label: str, fn: Callable[..., Any], kwargs: dict[str, Any], ctx: RpcContext
    ) -> AsyncIterator[Any]:
        gen: Iterator[Any] | None = None
        # Closing a generator while next() runs on a worker fails ("generator
        # already executing") and would skip its cleanup. Whoever is last to
        # touch the generator closes it: the step thread if a step is in
        # flight when the consumer gives up, otherwise a background close.
        lock = threading.Lock()
        stepping = False
        close_requested = False

        def start() -> Iterator[Any]:
            return fn(**kwargs)

        def step(g: Iterator[Any]) -> Any:
            nonlocal stepping
            with lock:
                if close_requested:
                    return _DONE
                stepping = True
            try:
                if ctx.cancelled:
                    raise GeneratorExit
                try:
                    return next(g)
                except StopIteration as stop:
                    ctx._return_value = stop.value  # pyright: ignore[reportPrivateUsage]
                    return _DONE
            finally:
                with lock:
                    stepping = False
                    close_here = close_requested
                if close_here:
                    _close_generator(g)

        def request_close() -> bool:
            """Mark the generator abandoned; True if the caller must close it."""
            nonlocal close_requested
            with lock:
                close_requested = True
                return not stepping

        try:
            gen = await self.run_in_thread(label, start)
            while True:
                item = await self.run_in_thread(label, step, gen)
                if item is _DONE:
                    gen = None  # exhausted: nothing to close
                    return
                yield item
        except GeneratorExit:
            return
        finally:
            # Never awaits: a cancelled or timed-out stream reports at once.
            if gen is not None and request_close():
                self._close_later(label, gen)

    def _close_later(self, label: str, gen: Iterator[Any]) -> None:
        """Close a suspended sync generator on a worker, in the background."""

        async def close() -> None:
            with contextlib.suppress(Exception):
                await self.run_in_thread(label + ":close", _close_generator, gen)

        try:
            task = asyncio.get_running_loop().create_task(close())
        except RuntimeError:  # no running loop (interpreter shutdown)
            return
        self._closers.add(task)
        task.add_done_callback(self._closers.discard)

    def running(self) -> list[str]:
        with self._lock:
            return sorted(self._running)

    async def shutdown(self, grace: float = 5.0) -> list[str]:
        """Stop accepting work; wait up to ``grace`` s for running thread work.

        Returns labels of operations still running (uncooperative sync code).
        Threads are never forcibly stopped.
        """
        self._closed = True
        deadline = asyncio.get_running_loop().time() + grace
        while (  # noqa: ASYNC110
            self.running() or any(not t.done() for t in self._closers)
        ) and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.02)
        for t in list(self._closers):
            t.cancel()  # still waiting for a worker held by uncooperative code
        remaining = self.running()
        if remaining:
            log.warning("shutdown: %d handler(s) still running: %s", len(remaining), remaining)
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None
        return remaining

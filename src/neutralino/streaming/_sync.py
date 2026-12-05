"""Blocking facade over ``SSEClient``: one private event-loop thread per client.

Each ``next()`` pulls one item through that loop, so nothing is read ahead and
no queue can grow. ``close()`` (from any thread) cancels a waiting ``next()``,
closes the response and its socket, and waits for that to finish. A Python
thread cannot be killed: the loop thread ends when the client is closed, and
clients still open at interpreter exit are closed by an ``atexit`` hook.
"""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import contextlib
import threading
import weakref
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Any, Generic, TypeVar

from ._client import SSEClient
from ._decoders import SSEEvent
from ._errors import StreamCancelledError, StreamError

T = TypeVar("T")

_LIVE: weakref.WeakSet[SyncSSEClient] = weakref.WeakSet()


@atexit.register
def _close_all() -> None:  # pragma: no cover - runs at interpreter exit
    for client in list(_LIVE):
        with contextlib.suppress(Exception):
            client.close()


class SyncSSEClient:
    """``with SyncSSEClient(**options) as client:`` — the options of
    ``SSEClient``. ``connect``, ``ndjson``, ``text`` and ``raw`` take the same
    arguments as there and return a ``SyncStream`` (an iterator and a context
    manager)."""

    def __init__(self, **options: Any) -> None:
        self._loop = asyncio.new_event_loop()
        # A daemon thread: at shutdown Python joins non-daemon threads *before*
        # atexit hooks run, so a client nobody closed would hang the exit.
        self._thread = threading.Thread(
            target=self._loop.run_forever, name="neutralino-stream", daemon=True
        )
        self._thread.start()
        self._closed = False
        self._lock = threading.Lock()
        self._streams: weakref.WeakSet[SyncStream[Any]] = weakref.WeakSet()
        try:
            self._client: SSEClient = self._run(self._make(options))
        except BaseException:
            self._stop_loop()
            raise
        _LIVE.add(self)

    @staticmethod
    async def _make(options: dict[str, Any]) -> SSEClient:
        return SSEClient(**options)

    def _run(self, coro: Any, timeout: float | None = None) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def _open(self, factory: Callable[[], Any]) -> SyncStream[Any]:
        with self._lock:
            if self._closed:
                raise StreamError("the client is closed")
            cm = factory()
        stream: SyncStream[Any] = SyncStream(self._loop, cm)
        with self._lock:
            self._streams.add(stream)
        return stream

    def connect(self, **request: Any) -> SyncStream[SSEEvent]:
        return self._open(lambda: self._client.connect(**request))

    def ndjson(self, **request: Any) -> SyncStream[Any]:
        return self._open(lambda: self._client.ndjson(**request))

    def text(self, **request: Any) -> SyncStream[str]:
        return self._open(lambda: self._client.text(**request))

    def raw(self, **request: Any) -> SyncStream[bytes]:
        return self._open(lambda: self._client.raw(**request))

    def close(self, timeout: float = 10.0) -> None:
        """Close every open stream, the HTTP client (if owned) and the loop thread."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            streams = list(self._streams)
        try:
            for stream in streams:
                stream.close(timeout)
            self._run(self._client.aclose(), timeout)
        finally:
            self._stop_loop(timeout)
            _LIVE.discard(self)

    def _stop_loop(self, timeout: float = 10.0) -> None:
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout)
        if not self._thread.is_alive():
            self._loop.close()

    def __enter__(self) -> SyncSSEClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class SyncStream(Generic[T]):
    """Iterator over one stream. ``close()`` may be called from any thread; a
    ``next()`` waiting at that moment raises ``StreamCancelledError``, later
    ones stop the iteration."""

    def __init__(self, loop: asyncio.AbstractEventLoop, cm: Any) -> None:
        self._loop = loop
        self._cm = cm
        self._fut: concurrent.futures.Future[T] | None = None
        self._task: asyncio.Task[T] | None = None
        self._lock = threading.Lock()
        self._closed = False
        self._agen: AsyncIterator[T] = self._run(cm.__aenter__())

    def _run(self, coro: Any, timeout: float | None = None) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)

    def __iter__(self) -> Iterator[T]:
        return self

    def __next__(self) -> T:
        with self._lock:
            if self._closed:
                raise StopIteration
            fut = asyncio.run_coroutine_threadsafe(self._next(), self._loop)
            self._fut = fut
        try:
            return fut.result()
        except StopAsyncIteration:
            raise StopIteration from None
        except concurrent.futures.CancelledError:
            raise StreamCancelledError("the stream was closed while waiting") from None

    async def _next(self) -> T:
        self._task = asyncio.current_task()  # type: ignore[assignment]
        return await anext(self._agen)

    def close(self, timeout: float = 10.0) -> None:
        """Close the response and its socket; wait up to ``timeout`` seconds."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            fut = self._fut
        if fut is not None:
            fut.cancel()  # a step that has not started yet never runs
        self._run(self._finish(), timeout)

    async def _finish(self) -> None:
        # Runs after any scheduled _next() (the loop is FIFO): either that step
        # was cancelled before it started, or self._task is it.
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.wait([task])
        await self._cm.__aexit__(None, None, None)

    def __enter__(self) -> SyncStream[T]:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

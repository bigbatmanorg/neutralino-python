"""Blocking facade over :class:`AsyncClient`.

A dedicated daemon thread runs one asyncio loop per facade; every blocking
method submits the coroutine to that loop and waits. Rules:

* calling a blocking method *on the facade's own loop thread* raises
  RuntimeError (it would deadlock) - use the async API there;
* calling it from a thread that is running another asyncio loop raises
  RuntimeError (it would freeze that loop) - use :class:`AsyncClient`;
* plain-function event handlers run on worker threads, so they may call
  blocking methods safely.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
from collections.abc import Callable, Coroutine, Sequence
from types import TracebackType
from typing import IO, Any, TypeVar, overload

from .api.app import SyncAppApi
from .api.clipboard import SyncClipboardApi
from .api.computer import SyncComputerApi
from .api.custom import SyncCustomApi
from .api.debug import SyncDebugApi
from .api.extensions import SyncExtensionsApi
from .api.filesystem import SyncFilesystemApi
from .api.net import SyncNetApi
from .api.os import SyncOsApi
from .api.resources import SyncResourcesApi
from .api.server import SyncServerApi
from .api.storage import SyncStorageApi
from .api.updater import SyncUpdaterApi
from .api.window import SyncWindowApi
from .client import AsyncClient
from .errors import CallTimeoutError, ConnectionLostError
from .events import Event, EventBus, Subscription
from .transport import SessionState
from .types import UNSET, Credentials, JSONValue, Limits, Unset

__all__ = ["Client", "LoopThread", "SyncEvents"]

T = TypeVar("T")
log = logging.getLogger("neutralino.client")


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


_STOP_JOIN_TIMEOUT = 10.0


class LoopThread:
    """An asyncio loop on a private daemon thread with safe blocking submission.

    Submitting and stopping are atomic with respect to each other: a call
    accepted before :meth:`stop` is cancelled by the loop's teardown and raises
    :class:`ConnectionLostError`; a call after it raises RuntimeError. A caller
    never waits forever on a loop that has stopped.
    """

    def __init__(self, name: str = "neutralino-loop") -> None:
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._closed = False
        self._waiting: set[concurrent.futures.Future[Any]] = set()
        self._thread = threading.Thread(target=self._main, name=name, daemon=True)
        self._thread.start()
        self._ready.wait()

    def _main(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.call_soon(self._ready.set)
        self._loop.run_forever()
        for _ in range(3):  # tasks created while tearing down are cancelled too
            pending = asyncio.all_tasks(self._loop)
            if not pending:
                break
            for t in pending:
                t.cancel()
            self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
        self._loop.run_until_complete(self._loop.shutdown_asyncgens())
        self._release_waiters()
        self._loop.close()

    def _release_waiters(self) -> None:
        """Cancel the futures callers still wait on (their loop is gone)."""
        with self._lock:
            waiting = list(self._waiting)
        for fut in waiting:
            fut.cancel()

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._loop

    def in_loop_thread(self) -> bool:
        return threading.current_thread() is self._thread

    def run(self, coro: Coroutine[Any, Any, T], timeout: float | None = None) -> T:
        if self.in_loop_thread():
            coro.close()
            raise RuntimeError(
                "blocking neutralino call on the client's own event-loop thread would deadlock; "
                "use the async API (AsyncClient) inside coroutines and async handlers"
            )
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            coro.close()
            raise RuntimeError(
                "blocking neutralino call from a thread that runs an asyncio event loop would "
                "freeze it; use AsyncClient/AsyncApplication there"
            )
        with self._lock:  # atomic with stop(): accepted calls are queued before loop.stop
            if self._closed:
                coro.close()
                raise RuntimeError("client loop thread is closed")
            fut = asyncio.run_coroutine_threadsafe(coro, self._loop)
            self._waiting.add(fut)
        try:
            return fut.result(timeout)
        except concurrent.futures.TimeoutError:
            if fut.done():
                raise  # the coroutine's own TimeoutError (e.g. CallTimeoutError)
            fut.cancel()
            raise CallTimeoutError("blocking call timed out") from None
        except concurrent.futures.CancelledError:
            # The loop was stopped (client closed) while this call waited.
            raise ConnectionLostError("the client was closed while this call was waiting") from None
        finally:
            with self._lock:
                self._waiting.discard(fut)

    @property
    def closed(self) -> bool:
        return self._closed

    def call_soon(self, fn: Callable[[], Any]) -> None:
        self._loop.call_soon_threadsafe(fn)

    def stop(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._loop.call_soon_threadsafe(self._loop.stop)
        if not self.in_loop_thread():
            self._thread.join(_STOP_JOIN_TIMEOUT)
            if self._thread.is_alive():
                log.warning(
                    "loop thread %s did not stop within %g s (a coroutine is ignoring "
                    "cancellation); it is a daemon thread and will not block exit",
                    self._thread.name,
                    _STOP_JOIN_TIMEOUT,
                )
                self._release_waiters()


class SyncEvents:
    """Blocking view of :class:`EventBus`. Handlers are plain functions run on
    worker threads (or coroutine functions run on the loop)."""

    def __init__(self, bus: EventBus, runner: LoopThread) -> None:
        self._bus = bus
        self._runner = runner

    @overload
    def on(self, name: str, handler: Callable[[Event], Any]) -> Subscription: ...
    @overload
    def on(
        self, name: str, handler: None = None
    ) -> Callable[[Callable[[Event], Any]], Callable[[Event], Any]]: ...

    def on(
        self, name: str, handler: Callable[[Event], Any] | None = None
    ) -> Subscription | Callable[[Callable[[Event], Any]], Callable[[Event], Any]]:
        """Subscribe; usable as decorator when ``handler`` is omitted."""
        if handler is None:

            def deco(fn: Callable[[Event], Any]) -> Callable[[Event], Any]:
                self.on(name, fn)
                return fn

            return deco

        async def sub() -> Subscription:
            return self._bus.on(name, handler)

        return self._runner.run(sub())

    def once(self, name: str, handler: Callable[[Event], Any]) -> Subscription:
        async def sub() -> Subscription:
            return self._bus.once(name, handler)

        return self._runner.run(sub())

    def off(self, name: str, handler: Callable[[Event], Any] | None = None) -> int:
        async def go() -> int:
            return self._bus.off(name, handler)

        return self._runner.run(go())

    def unsubscribe(self, subscription: Subscription) -> None:
        async def go() -> None:
            subscription.unsubscribe()

        self._runner.run(go())

    def dispatch(self, name: str, data: JSONValue = None) -> None:
        async def go() -> None:
            self._bus.dispatch(name, data)

        self._runner.run(go())

    def broadcast(
        self, event: str, data: JSONValue | Unset = UNSET, *, timeout: float | None = None
    ) -> None:
        self._runner.run(self._bus.broadcast(event, data, timeout=timeout))

    def wait_for(
        self,
        name: str,
        predicate: Callable[[Event], bool] | None = None,
        *,
        timeout: float | None = None,
    ) -> Event:
        """Block until the next event ``name`` matching ``predicate`` (which runs
        on the loop thread: keep it a quick, pure check)."""
        return self._runner.run(self._bus.wait_for(name, predicate, timeout=timeout))


class Client:
    """Blocking native client. Same namespaces as :class:`AsyncClient`."""

    app: SyncAppApi
    window: SyncWindowApi
    computer: SyncComputerApi
    debug: SyncDebugApi
    filesystem: SyncFilesystemApi
    os: SyncOsApi
    storage: SyncStorageApi
    extensions: SyncExtensionsApi
    clipboard: SyncClipboardApi
    resources: SyncResourcesApi
    server: SyncServerApi
    net: SyncNetApi
    custom: SyncCustomApi
    updater: SyncUpdaterApi

    def __init__(self, async_client: AsyncClient, runner: LoopThread, *, owns_runner: bool) -> None:
        self._async = async_client
        self._runner = runner
        self._owns_runner = owns_runner
        a = async_client
        self.app = SyncAppApi(a.app, runner)
        self.window = SyncWindowApi(a.window, runner)
        self.computer = SyncComputerApi(a.computer, runner)
        self.debug = SyncDebugApi(a.debug, runner)
        self.filesystem = SyncFilesystemApi(a.filesystem, runner)
        self.os = SyncOsApi(a.os, runner)
        self.storage = SyncStorageApi(a.storage, runner)
        self.extensions = SyncExtensionsApi(a.extensions, runner)
        self.clipboard = SyncClipboardApi(a.clipboard, runner)
        self.resources = SyncResourcesApi(a.resources, runner)
        self.server = SyncServerApi(a.server, runner)
        self.net = SyncNetApi(a.net, runner)
        self.custom = SyncCustomApi(a.custom, runner)
        self.updater = SyncUpdaterApi(a.updater, runner)
        self.events = SyncEvents(a.events, runner)

    @classmethod
    def connect(
        cls,
        credentials: Credentials,
        *,
        extension_id: str | None = None,
        limits: Limits | None = None,
    ) -> Client:
        """Connect on a new private loop thread; blocks until READY."""
        runner = LoopThread()
        try:
            ac = runner.run(
                AsyncClient.connect(credentials, extension_id=extension_id, limits=limits)
            )
        except BaseException:
            runner.stop()
            raise
        return cls(ac, runner, owns_runner=True)

    @classmethod
    def from_stdin(cls, stream: IO[bytes] | None = None, *, limits: Limits | None = None) -> Client:
        runner = LoopThread()
        try:
            ac = runner.run(AsyncClient.from_stdin(stream, limits=limits))
        except BaseException:
            runner.stop()
            raise
        return cls(ac, runner, owns_runner=True)

    @classmethod
    def from_auth_file(
        cls, path: str | os.PathLike[str], extension_id: str, *, limits: Limits | None = None
    ) -> Client:
        runner = LoopThread()
        try:
            ac = runner.run(AsyncClient.from_auth_file(path, extension_id, limits=limits))
        except BaseException:
            runner.stop()
            raise
        return cls(ac, runner, owns_runner=True)

    @property
    def async_client(self) -> AsyncClient:
        """The underlying async client (use it only on :attr:`loop`)."""
        return self._async

    @property
    def loop(self) -> asyncio.AbstractEventLoop:
        return self._runner.loop

    @property
    def state(self) -> SessionState:
        return self._async.state

    @property
    def runtime_argv(self) -> Sequence[str] | None:
        return self._async.runtime_argv

    def invoke_native(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> Any:
        """Blocking raw native call (see :meth:`AsyncClient.invoke_native`)."""
        return self._runner.run(self._async.invoke_native(method, data, timeout=timeout))

    def wait_closed(self, timeout: float | None = None) -> None:
        self._runner.run(self._async.wait_closed(), timeout)

    def close(self) -> None:
        """Close the session and stop the loop thread (if owned). Idempotent."""
        if self._runner.in_loop_thread():
            raise RuntimeError("Client.close() cannot run on the client's loop thread")
        if _running_loop() is not None:
            raise RuntimeError(
                "Client.close() from a thread that runs an asyncio event loop would freeze it; "
                "use `await client.async_client.close()` there"
            )
        if not self._runner.closed:
            self._runner.run(self._async.close())
        if self._owns_runner:
            self._runner.stop()

    def __enter__(self) -> Client:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    def __repr__(self) -> str:
        return f"Client({self._async.transport!r})"

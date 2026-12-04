"""Event subscriptions for one runtime session.

* ``on`` / ``once`` / ``off`` / decorator form / bounded async iterator;
* every subscription has its own bounded queue and dispatches in order, one
  event at a time; a slow handler never blocks the transport reader or other
  subscriptions;
* coroutine handlers run on the event loop, plain functions on a bounded
  pool of daemon threads (never on the loop; a stuck one cannot keep the
  process alive);
* ``off``/``unsubscribe`` work from any thread (also from a plain-function
  handler); once they return, no event still queued for that subscription is
  delivered;
* a handler exception is logged and reported to ``on_error``; the
  subscription keeps running;
* queue overflow is never silent: the subscription fails with
  :class:`QueueFullError` (iterators raise it, handler subscriptions report it
  through ``on_error`` and stop).

``dispatch`` delivers to local Python subscribers only. ``broadcast`` sends a
native ``events.broadcast`` (every app and extension connection receives it).

When the runtime connection ends on its own, streams and pending ``wait_for``
raise :class:`ConnectionLostError`. When the owner closes the session, streams
simply end and pending or new ``wait_for`` raise :class:`NotReadyError`.
"""

# pyright: reportPrivateUsage=false
# Subscription, EventStream and EventBus are friend classes in this module.
from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import inspect
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import Executor, Future
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, overload

from .errors import NotReadyError, QueueFullError, ValidationError
from .execution import _DaemonPool
from .protocol import NativeEvent, check_json
from .types import UNSET, JSONValue, Unset

if TYPE_CHECKING:
    from .client import AsyncClient

__all__ = ["Event", "EventBus", "EventHandler", "EventStream", "Subscription"]

log = logging.getLogger("neutralino.events")

ANY_EVENT = "*"

EventHandler = Callable[["Event"], Awaitable[None] | None]
ErrorHook = Callable[["Subscription", BaseException], None]


@dataclass(frozen=True, slots=True)
class Event:
    """One event. ``source`` is ``"native"`` (from the runtime) or ``"local"``."""

    name: str
    data: Any
    source: str = "native"


def _decode_native(ev: NativeEvent) -> Event:
    data = ev.data
    # Same transform as the official client: openedFile dataBinary -> bytes.
    if ev.event == "openedFile" and isinstance(data, dict):
        d: dict[str, Any] = dict(data)  # type: ignore[arg-type]
        if d.get("action") == "dataBinary" and isinstance(d.get("data"), str):
            try:
                d["data"] = base64.b64decode(d["data"], validate=True)
            except (binascii.Error, ValueError):
                log.warning("openedFile dataBinary payload is not valid base64; left as text")
            data = d
    return Event(ev.event, data, "native")


class Subscription:
    """A handler subscription. Call :meth:`unsubscribe` (idempotent) to stop."""

    def __init__(
        self,
        bus: EventBus,
        name: str,
        handler: EventHandler,
        *,
        once: bool,
        queue_size: int,
    ) -> None:
        self.name = name
        self.handler = handler
        self.once = once
        self._bus = bus
        self._loop = asyncio.get_running_loop()
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue(queue_size)
        self._active = True
        self._cancelled = False  # unsubscribed: queued events are dropped
        self.failure: BaseException | None = None
        self.delivered = 0
        self.handler_errors = 0
        self._task = self._loop.create_task(self._worker(), name=f"neutralino-event-{name}")

    @property
    def active(self) -> bool:
        return self._active

    def _offer(self, event: Event) -> None:
        if not self._active:
            return
        try:
            self._queue.put_nowait(event)
        except asyncio.QueueFull:
            err = QueueFullError(
                f"event queue for {self.name!r} overflowed ({self._queue.maxsize} pending); "
                "the subscription was stopped (raise Limits.event_queue or handle faster)"
            )
            self.failure = err
            log.error("%s", err)
            # Stop accepting, but keep handling what was already accepted; the
            # error hook runs later on the loop, never on the transport reader.
            self._active = False
            self._bus._detach(self)
            asyncio.get_running_loop().call_soon(self._bus._report, self, err)
        else:
            if self.once:
                # A once-subscription takes exactly one event.
                self._bus._detach(self)

    async def _worker(self) -> None:
        while True:
            if not self._active and self._queue.empty():
                return  # stopped by overflow: everything accepted was handled
            event = await self._queue.get()
            if event is None or self._cancelled:
                # retired: everything accepted before was handled;
                # unsubscribed: queued events are not delivered
                self._queue.task_done()
                return
            try:
                await self._bus._invoke(self, event)
                self.delivered += 1
            except asyncio.CancelledError:
                raise
            except Exception as e:
                self.handler_errors += 1
                log.exception("event handler for %r raised", self.name)
                self._bus._report(self, e)
            finally:
                self._queue.task_done()
            if self.once:
                self._active = False
                return

    def _retire(self) -> None:
        """Stop accepting events but let the handler finish the queued ones
        (used when the session ends on its own)."""
        if not self._active:
            return
        self._active = False
        self._bus._detach(self)
        with contextlib.suppress(asyncio.QueueFull):  # full: the worker drains, then exits
            self._queue.put_nowait(None)

    def unsubscribe(self) -> None:
        """Stop this subscription. Idempotent and callable from any thread
        (also from a plain-function handler): once it returns, no event still
        queued is delivered (a handler already running finishes)."""
        if self._cancelled and self._task.done():
            return
        self._cancelled = True
        self._active = False
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is self._loop:
            self._stop()
        else:
            with contextlib.suppress(RuntimeError):  # loop closed: nothing left to stop
                self._loop.call_soon_threadsafe(self._stop)

    def _stop(self) -> None:
        self._bus._detach(self)
        if not self._task.done() and asyncio.current_task() is not self._task:
            self._task.cancel()

    async def drain(self) -> None:
        """Wait until every queued event has been handled (testing/shutdown aid)."""
        if self._active:
            await self._queue.join()


class EventStream:
    """Bounded async iterator over events (``async for ev in bus.stream(name)``)."""

    def __init__(self, bus: EventBus, name: str, queue_size: int) -> None:
        self.name = name
        self._bus = bus
        self._queue: asyncio.Queue[Event | None] = asyncio.Queue(queue_size + 1)
        self._limit = queue_size
        self._failure: BaseException | None = None
        self._closed = False

    def _offer(self, event: Event) -> None:
        if self._closed:
            return
        if self._queue.qsize() >= self._limit:
            self._failure = QueueFullError(
                f"event stream for {self.name!r} overflowed ({self._limit} pending)"
            )
            self._bus._detach_stream(self)
            self._closed = True
            self._queue.put_nowait(None)
            return
        self._queue.put_nowait(event)

    def close(self, cause: BaseException | None = None) -> None:
        """End the iteration; with ``cause`` the consumer gets that error once
        the events already queued are consumed."""
        if not self._closed:
            self._closed = True
            if cause is not None and self._failure is None:
                self._failure = cause
            self._bus._detach_stream(self)
            with contextlib.suppress(asyncio.QueueFull):
                self._queue.put_nowait(None)

    def __aiter__(self) -> AsyncIterator[Event]:
        return self

    async def __anext__(self) -> Event:
        if self._closed and self._queue.empty():
            if self._failure is not None:
                raise self._failure
            raise StopAsyncIteration
        item = await self._queue.get()
        if item is None:
            if self._failure is not None:
                raise self._failure
            raise StopAsyncIteration
        return item

    async def __aenter__(self) -> EventStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.close()


class EventBus:
    """Per-session event subscriptions. Obtain it as ``client.events``."""

    def __init__(
        self,
        client: AsyncClient | None = None,
        *,
        queue_size: int = 512,
        executor: Executor | None = None,
        on_error: ErrorHook | None = None,
    ) -> None:
        self._client = client
        self._queue_size = queue_size
        self._subs: dict[str, list[Subscription]] = {}
        self._streams: dict[str, list[EventStream]] = {}
        self._executor = executor
        self._pool: _DaemonPool | None = None
        self._running_sync: dict[Future[Any], str] = {}  # plain handlers in flight
        self.on_error = on_error
        self._internal: list[Callable[[Event], None]] = []
        self._closed = False
        self._close_cause: BaseException | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._waiters: set[asyncio.Future[Event]] = set()

    # ------------------------------------------------------------ feeding
    def feed_native(self, ev: NativeEvent) -> None:
        """Called by the transport reader. Never blocks, never runs user code."""
        self._deliver(_decode_native(ev))

    def _deliver(self, event: Event) -> None:
        for hook in list(self._internal):
            try:
                hook(event)
            except Exception:
                log.exception("internal event hook failed")
        for key in (event.name,) if event.name == ANY_EVENT else (event.name, ANY_EVENT):
            for sub in list(self._subs.get(key, ())):
                sub._offer(event)
            for stream in list(self._streams.get(key, ())):
                stream._offer(event)

    def add_internal_hook(self, hook: Callable[[Event], None]) -> Callable[[], None]:
        """SDK-internal synchronous hook (must be fast and non-blocking)."""
        self._internal.append(hook)

        def remove() -> None:
            with contextlib.suppress(ValueError):
                self._internal.remove(hook)

        return remove

    # ----------------------------------------------------------- handlers
    @overload
    def on(
        self, name: str, handler: EventHandler, *, queue_size: int | None = None
    ) -> Subscription: ...
    @overload
    def on(
        self, name: str, handler: None = None, *, queue_size: int | None = None
    ) -> Callable[[EventHandler], EventHandler]: ...

    def on(
        self, name: str, handler: EventHandler | None = None, *, queue_size: int | None = None
    ) -> Subscription | Callable[[EventHandler], EventHandler]:
        """Subscribe ``handler`` to ``name`` (``"*"`` = every event).

        Without ``handler`` it works as a decorator and returns the function;
        the subscription is then available as ``fn.subscription``.
        """
        if handler is None:

            def deco(fn: EventHandler) -> EventHandler:
                sub = self._subscribe(name, fn, once=False, queue_size=queue_size)
                with contextlib.suppress(AttributeError, TypeError):
                    fn.subscription = sub  # type: ignore[attr-defined]
                return fn

            return deco
        return self._subscribe(name, handler, once=False, queue_size=queue_size)

    def once(self, name: str, handler: EventHandler) -> Subscription:
        """Subscribe for exactly one event."""
        return self._subscribe(name, handler, once=True, queue_size=None)

    def off(self, name: str, handler: EventHandler | None = None) -> int:
        """Remove subscriptions of ``handler`` (or all) for ``name``; returns the count."""
        subs = [s for s in self._subs.get(name, ()) if handler is None or s.handler == handler]
        for s in subs:
            s.unsubscribe()
        return len(subs)

    def stream(self, name: str, *, queue_size: int | None = None) -> EventStream:
        """Bounded async iterator of events named ``name`` (``"*"`` = all)."""
        self._check_name(name)
        st = EventStream(self, name, queue_size or self._queue_size)
        if self._closed:
            st.close(self._closed_error())
            return st
        self._streams.setdefault(name, []).append(st)
        return st

    async def wait_for(
        self,
        name: str,
        predicate: Callable[[Event], bool] | None = None,
        *,
        timeout: float | None = None,
    ) -> Event:
        """Wait for the next event ``name`` matching ``predicate``.

        ``"*"`` matches every event, with or without ``predicate``.
        ``predicate`` runs in the waiting task, never on the transport reader;
        its exceptions are raised from ``wait_for``. Raises
        :class:`ConnectionLostError` if the runtime connection ends first and
        :class:`NotReadyError` if the session was closed by its owner.
        """
        self._check_name(name)
        if self._closed:
            raise self._closed_error()
        if predicate is None:
            return await self._wait_first(name, timeout)
        stream = self.stream(name)
        try:
            async with asyncio.timeout(timeout):
                async for ev in stream:
                    if predicate(ev):
                        return ev
        finally:
            stream.close()
        raise self._closed_error()

    async def _wait_first(self, name: str, timeout: float | None) -> Event:
        fut: asyncio.Future[Event] = asyncio.get_running_loop().create_future()

        def hook(ev: Event) -> None:
            if (name == ANY_EVENT or ev.name == name) and not fut.done():
                fut.set_result(ev)

        remove = self.add_internal_hook(hook)
        self._waiters.add(fut)
        try:
            return await asyncio.wait_for(fut, timeout)
        finally:
            remove()
            self._waiters.discard(fut)

    def _closed_error(self) -> BaseException:
        cause = self._close_cause
        if cause is not None:
            return cause
        return NotReadyError("the session was closed; its event bus is closed")

    def _subscribe(
        self, name: str, handler: EventHandler, *, once: bool, queue_size: int | None
    ) -> Subscription:
        self._check_name(name)
        if not callable(handler):
            raise ValidationError("event handler must be callable")
        if self._closed:
            raise ValidationError("event bus is closed")
        sub = Subscription(
            self, name, handler, once=once, queue_size=queue_size or self._queue_size
        )
        self._tasks.add(sub._task)
        sub._task.add_done_callback(self._tasks.discard)
        self._subs.setdefault(name, []).append(sub)
        return sub

    @staticmethod
    def _check_name(name: str) -> None:
        if not name or len(name) > 256:
            raise ValidationError("event name must be a non-empty string (max 256 chars)")

    def _detach(self, sub: Subscription) -> None:
        lst = self._subs.get(sub.name)
        if lst and sub in lst:
            lst.remove(sub)
            if not lst:
                del self._subs[sub.name]

    def _detach_stream(self, st: EventStream) -> None:
        lst = self._streams.get(st.name)
        if lst and st in lst:
            lst.remove(st)
            if not lst:
                del self._streams[st.name]

    def _report(self, sub: Subscription, err: BaseException) -> None:
        hook = self.on_error
        if hook is not None:
            try:
                hook(sub, err)
            except Exception:
                log.exception("event on_error hook failed")

    def _submit(self, fn: Callable[[], Any]) -> Future[Any]:
        if self._executor is not None:
            return self._executor.submit(fn)
        if self._pool is None:
            # Daemon threads: a stuck handler never blocks interpreter exit.
            self._pool = _DaemonPool(4, "neutralino-ev")
        return self._pool.submit(fn)

    async def _invoke(self, sub: Subscription, event: Event) -> None:
        handler = sub.handler
        if inspect.iscoroutinefunction(handler):
            await handler(event)  # type: ignore[misc]
            return

        def call() -> Any:
            if sub._cancelled:  # unsubscribed while this call waited for a thread
                return None
            return handler(event)

        fut = self._submit(call)
        self._running_sync[fut] = sub.name
        fut.add_done_callback(self._sync_done)
        result = await asyncio.wrap_future(fut)
        if inspect.isawaitable(result):
            await result

    def _sync_done(self, fut: Future[Any]) -> None:
        # Runs on the worker thread (or here when already done); dict ops are atomic.
        self._running_sync.pop(fut, None)

    # ---------------------------------------------------------- emitting
    def dispatch(self, name: str, data: JSONValue = None) -> None:
        """Deliver an event to local Python subscribers only (no wire traffic)."""
        self._check_name(name)
        self._deliver(Event(name, data, "local"))

    async def broadcast(
        self, event: str, data: JSONValue | Unset = UNSET, *, timeout: float | None = None
    ) -> None:
        """Native ``events.broadcast``: every app and extension connection receives it,
        including this one."""
        if self._client is None:
            raise ValidationError("event bus is not attached to a client")
        if not isinstance(event, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("event name must be a string")
        self._check_name(event)
        payload: dict[str, Any] = {"event": event}
        if data is not UNSET:
            check_json(data, max_depth=self._client.limits.max_json_depth, path="data")
            payload["data"] = data
        await self._client.invoke_native("events.broadcast", payload, timeout=timeout)

    # ----------------------------------------------------------- closing
    def end(self) -> None:
        """The session was closed by its owner: streams end, pending and new
        ``wait_for`` raise :class:`NotReadyError`, handler subscriptions stop
        after the events they already accepted. Called by the client."""
        self._end(self._close_cause)

    def fail(self, cause: BaseException) -> None:
        """The session ended: end every stream and pending ``wait_for`` with
        ``cause``, refuse new ones, and stop handler subscriptions after the
        events they already accepted (:meth:`aclose` also cancels running
        handlers). Called by the client when the transport closes."""
        if self._close_cause is None:
            self._close_cause = cause
        self._end(cause)

    def _end(self, cause: BaseException | None) -> None:
        self._closed = True
        for streams in list(self._streams.values()):
            for st in list(streams):
                st.close(cause)
        self._streams.clear()
        for fut in list(self._waiters):
            if not fut.done():
                fut.set_exception(cause or self._closed_error())
        for subs in list(self._subs.values()):
            for sub in list(subs):
                sub._retire()
        self._subs.clear()

    async def aclose(self, grace: float = 5.0) -> list[str]:
        """Stop every subscription and stream; idempotent.

        Handler tasks are cancelled; they and plain-function handlers still
        running on their threads are awaited for at most ``grace`` seconds in
        total. Returns the names of subscriptions whose handlers did not stop
        (they are logged, never forcibly killed; their daemon threads never
        block interpreter exit). Cancelling ``aclose`` propagates.
        """
        # Closed by its owner: streams simply end (or raise the earlier
        # disconnect cause); waiters cannot return an event, so they raise.
        self._end(self._close_cause)
        for subs in list(self._subs.values()):
            for s in list(subs):
                s.unsubscribe()
        self._subs.clear()
        tasks = [t for t in self._tasks if not t.done()]
        for t in tasks:
            t.cancel()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + grace
        names: set[str] = set()
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=grace)
            names.update(t.get_name().removeprefix("neutralino-event-") for t in pending)
        # Cancelling a task does not stop a plain handler already running on its
        # thread: wait for those too (same overall grace), then report them.
        running = dict(self._running_sync)
        if running:
            wrapped = {asyncio.wrap_future(f): n for f, n in running.items() if not f.done()}
            if wrapped:
                timeout = max(0.0, deadline - loop.time())
                _, still = await asyncio.wait(wrapped, timeout=timeout)
                names.update(wrapped[w] for w in still)
                for w in still:
                    w.cancel()  # detach the wrapper; the thread itself runs on
        remaining = sorted(names)
        if remaining:
            log.warning("event handlers still running after close: %s", remaining)
        if self._pool is not None:
            self._pool.shutdown()
            self._pool = None
        return remaining

    @property
    def subscription_count(self) -> int:
        return sum(len(v) for v in self._subs.values())

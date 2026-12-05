"""F00-05 prototype: SSE/NDJSON client on HTTPX with the bounded decoders.

Not the product API; it proves the behaviour spec 08 asks for:
- status and media type are checked before any byte is parsed; an error body is
  read only up to max_error_body bytes;
- cancellation (task cancel, break, aclose) closes the HTTP response;
- POST (any non-GET) is never repeated: a reconnect policy is refused for it;
- opt-in GET reconnect sends Last-Event-ID, honours a valid server `retry:`
  within [min_delay, max_delay], stops after max_attempts and on cancel, and
  treats HTTP 204 as the end;
- the sync facade runs the async client on one private loop thread and pulls
  one item per next() call (no queue at all, so nothing unbounded).
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import random
import sys
import threading
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

import httpx
from decoders import NDJSONDecoder, SSEDecoder, SSEEvent, StreamDecodeError


class StreamError(Exception):
    pass


class HTTPStatusError(StreamError):
    def __init__(self, status: int, body: bytes, truncated: bool) -> None:
        super().__init__(
            f"HTTP {status} ({len(body)} body bytes{', truncated' if truncated else ''})"
        )
        self.status, self.body, self.truncated = status, body, truncated


class ContentTypeError(StreamError):
    pass


class TransportError(StreamError):
    pass


class StreamTimeout(TransportError):
    pass


class ReconnectExhausted(StreamError):
    pass


@dataclass(frozen=True)
class ReconnectPolicy:
    max_attempts: int = 5  # consecutive failed attempts; a delivered event resets the count
    initial_delay: float = 1.0
    max_delay: float = 30.0
    min_delay: float = 0.0
    jitter: float = 0.1  # +- fraction
    honor_retry: bool = True


def media_type(value: str) -> str:
    return value.split(";", 1)[0].strip().lower()


class SSEClient:
    def __init__(
        self,
        client: httpx.AsyncClient | None = None,
        *,
        timeout: httpx.Timeout | None = None,
        max_line_bytes: int = 1 << 20,
        max_event_bytes: int = 4 << 20,
        max_error_body: int = 64 << 10,
    ) -> None:
        self._own = client is None
        self.http = client or httpx.AsyncClient(
            timeout=timeout or httpx.Timeout(connect=10, read=60, write=10, pool=10),
            follow_redirects=False,
        )
        self.max_line_bytes = max_line_bytes
        self.max_event_bytes = max_event_bytes
        self.max_error_body = max_error_body
        self.attempt_log: list[tuple[float, str | None]] = []  # (loop time, Last-Event-ID sent)

    async def __aenter__(self) -> SSEClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._own:
            await self.http.aclose()

    async def _check(self, resp: httpx.Response, want: tuple[str, ...]) -> None:
        if resp.status_code != 200:
            body = bytearray()
            truncated = False
            async for chunk in resp.aiter_bytes():
                room = self.max_error_body - len(body)
                body += chunk[:room]
                if len(chunk) > room:
                    truncated = True
                    break
            raise HTTPStatusError(resp.status_code, bytes(body), truncated)
        mt = media_type(resp.headers.get("content-type", ""))
        if mt not in want:
            raise ContentTypeError(f"expected {' or '.join(want)}, got {mt or 'no content type'!r}")

    @contextlib.asynccontextmanager
    async def connect(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        params: dict[str, Any] | None = None,
        json: Any = None,
        content: bytes | None = None,
        reconnect: ReconnectPolicy | None = None,
        last_event_id: str | None = None,
    ) -> AsyncIterator[AsyncIterator[SSEEvent]]:
        if reconnect is not None and method.upper() != "GET":
            raise ValueError("reconnect is only for GET; a POST is never repeated automatically")
        gen = self._events(method, url, headers, params, json, content, reconnect, last_event_id)
        try:
            yield gen
        finally:
            await gen.aclose()

    async def _events(
        self,
        method: str,
        url: str,
        headers: dict[str, str] | None,
        params: dict[str, Any] | None,
        json: Any,
        content: bytes | None,
        reconnect: ReconnectPolicy | None,
        last_id: str | None,
    ) -> AsyncIterator[SSEEvent]:
        loop = asyncio.get_running_loop()
        failures = 0
        retry_ms: int | None = None
        while True:
            h = {**(headers or {}), "Accept": "text/event-stream", "Cache-Control": "no-store"}
            if reconnect is not None and last_id:
                h["Last-Event-ID"] = last_id
            self.attempt_log.append((loop.time(), h.get("Last-Event-ID")))
            dec = SSEDecoder(
                max_line_bytes=self.max_line_bytes, max_event_bytes=self.max_event_bytes
            )
            dec.last_event_id = last_id or ""
            try:
                async with self.http.stream(
                    method, url, headers=h, params=params, json=json, content=content
                ) as resp:
                    if resp.status_code == 204 and reconnect is not None:
                        return  # EventSource: 204 means "do not reconnect"
                    await self._check(resp, ("text/event-stream",))
                    async for chunk in resp.aiter_bytes():
                        for ev in dec.feed(chunk):
                            failures = 0
                            yield ev
                    dec.close()
                if reconnect is None:
                    return
                outcome = "eof"
            except httpx.TimeoutException as e:
                if reconnect is None:
                    raise StreamTimeout(f"{type(e).__name__}: {e}") from e
                outcome = "timeout"
            except httpx.TransportError as e:
                if reconnect is None:
                    raise TransportError(f"{type(e).__name__}: {e}") from e
                outcome = "network"
            except StreamDecodeError:
                raise
            last_id = dec.last_event_id
            retry_ms = dec.retry if dec.retry is not None else retry_ms
            failures += 1
            assert reconnect is not None
            if failures > reconnect.max_attempts:
                raise ReconnectExhausted(
                    f"gave up after {reconnect.max_attempts} attempts ({outcome})"
                )
            if reconnect.honor_retry and retry_ms is not None:
                delay = retry_ms / 1000
            else:
                delay = reconnect.initial_delay * 2 ** (failures - 1)
            delay = min(max(delay, reconnect.min_delay), reconnect.max_delay)
            delay *= 1 + random.uniform(-reconnect.jitter, reconnect.jitter)  # noqa: S311
            await asyncio.sleep(max(0.0, delay))

    async def ndjson(
        self, method: str, url: str, *, max_line_bytes: int = 1 << 20, **kw: Any
    ) -> AsyncIterator[Any]:
        async with self.http.stream(method, url, **kw) as resp:
            await self._check(
                resp, ("application/x-ndjson", "application/jsonl", "application/json-seq")
            )
            dec = NDJSONDecoder(max_line_bytes=max_line_bytes)
            async for chunk in resp.aiter_bytes():
                for item in dec.feed(chunk):
                    yield item
            for item in dec.close():
                yield item


# ------------------------------------------------------------ sync facade
class SyncSSEClient:
    """Owns one private event loop thread; close() stops it."""

    def __init__(self, **kw: Any) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="sse-sync", daemon=True)
        self.thread.start()
        self.client = self._run(self._make(kw))

    async def _make(self, kw: dict[str, Any]) -> SSEClient:
        return SSEClient(**kw)

    def _run(self, coro: Any, timeout: float | None = 30) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    def connect(self, method: str, url: str, **kw: Any) -> SyncEventStream:
        return SyncEventStream(self, method, url, kw)

    def close(self) -> None:
        if self.thread.is_alive():
            self._run(self.client.aclose())
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(10)
            self.loop.close()

    def __enter__(self) -> SyncSSEClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class SyncEventStream:
    """Iterator of SSEEvent; close() may be called from any thread and cancels a
    blocked next() (which then raises StreamError('cancelled'))."""

    def __init__(self, owner: SyncSSEClient, method: str, url: str, kw: dict[str, Any]) -> None:
        self._owner = owner
        self._cm = owner.client.connect(method, url, **kw)
        self._agen: AsyncIterator[SSEEvent] = owner._run(self._cm.__aenter__())
        self._fut: concurrent.futures.Future[SSEEvent] | None = None
        self._lock = threading.Lock()
        self._closed = False

    def __iter__(self) -> Iterator[SSEEvent]:
        return self

    def __next__(self) -> SSEEvent:
        with self._lock:
            if self._closed:
                raise StopIteration
            fut = asyncio.run_coroutine_threadsafe(self._next(), self._owner.loop)
            self._fut = fut
        try:
            return fut.result()
        except StopAsyncIteration:
            raise StopIteration from None
        except concurrent.futures.CancelledError:
            raise StreamError("cancelled") from None

    async def _next(self) -> SSEEvent:
        return await anext(self._agen)

    def close(self, timeout: float = 10) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            fut = self._fut
        if fut is not None and not fut.done():
            fut.cancel()  # cancels the loop task, which closes the response
        asyncio.run_coroutine_threadsafe(self._finish(), self._owner.loop).result(timeout)

    async def _finish(self) -> None:
        # The cancelled next() step unwinds on this loop; closing the generator while
        # it still runs would fail. No event signals "generator idle", so poll, bounded.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        while getattr(self._agen, "ag_running", False):
            if loop.time() > deadline:
                raise StreamError("stream did not stop within 5 s")
            await asyncio.sleep(0.001)
        await self._cm.__aexit__(None, None, None)

    def __enter__(self) -> SyncEventStream:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

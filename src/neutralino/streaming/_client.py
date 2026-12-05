"""Async HTTP streaming client over httpx2: SSE, NDJSON, text and raw bytes.

``httpx2`` is imported when a client is created (the ``[streaming]`` extra);
the decoders in ``_decoders`` need nothing. Limits are checked before data is
buffered, status and media type before anything is parsed, and every stream
is closed when its ``async with`` block ends, on break, error or cancellation.
"""

from __future__ import annotations

import asyncio
import contextlib
import random
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, TypeVar

from ..errors import UnsupportedError, ValidationError
from ._decoders import BytesChunker, NDJSONDecoder, SSEDecoder, SSEEvent, TextDecoder
from ._errors import (
    ReconnectExhausted,
    StreamContentTypeError,
    StreamError,
    StreamProtocolError,
    StreamStatusError,
    StreamTimeoutError,
    StreamTransportError,
)

if TYPE_CHECKING:
    import httpx2

T = TypeVar("T")

SSE_TYPES = ("text/event-stream",)
NDJSON_TYPES = ("application/x-ndjson", "application/jsonl", "application/json-seq")
_REDIRECTS = (301, 302, 303, 307, 308)
_MAX_HOPS = 5
_DROP_ON_NEW_ORIGIN = ("authorization", "proxy-authorization", "cookie")


def _httpx() -> Any:
    try:
        import httpx2
    except ImportError as exc:  # pragma: no cover - the dev environment has it
        raise UnsupportedError(
            'neutralino.streaming clients need httpx2: pip install "neutralino-python[streaming]"'
        ) from exc
    return httpx2


@dataclass(frozen=True)
class StreamLimits:
    """Byte limits (``max_event_lines`` is a count). Going over raises
    ``StreamFrameTooLarge`` before more data is buffered."""

    max_line_bytes: int = 1 << 20
    max_event_bytes: int = 4 << 20
    max_event_lines: int = 100_000
    max_error_body: int = 64 << 10
    max_chunk_bytes: int = 64 << 10
    max_total_bytes: int | None = None

    def __post_init__(self) -> None:
        for name in (
            "max_line_bytes",
            "max_event_bytes",
            "max_event_lines",
            "max_error_body",
            "max_chunk_bytes",
        ):
            _positive_int(name, getattr(self, name))
        if self.max_total_bytes is not None:
            _positive_int("max_total_bytes", self.max_total_bytes)


@dataclass(frozen=True)
class ReconnectPolicy:
    """Opt-in reconnect for a resumable GET event stream.

    ``max_attempts`` consecutive failures (a delivered event resets the count);
    ``max_duration`` seconds of reconnecting in one such streak. The delay is the
    server's valid ``retry:`` (with ``honor_retry``) or ``initial_delay * 2**n``,
    clamped to ``[initial_delay, max_delay]``, with +-``jitter`` (a fraction)."""

    max_attempts: int = 5
    initial_delay: float = 1.0
    max_delay: float = 30.0
    jitter: float = 0.1
    max_duration: float = 300.0
    honor_retry: bool = True

    def __post_init__(self) -> None:
        _positive_int("max_attempts", self.max_attempts)
        for name in ("initial_delay", "max_delay", "max_duration"):
            v = getattr(self, name)
            if isinstance(v, bool) or not isinstance(v, int | float) or not v >= 0:
                raise ValidationError(f"ReconnectPolicy.{name} must be a number >= 0, got {v!r}")
        if self.max_delay < self.initial_delay:
            raise ValidationError("ReconnectPolicy.max_delay must be >= initial_delay")
        if not 0 <= self.jitter < 1:
            raise ValidationError(f"ReconnectPolicy.jitter must be in [0, 1), got {self.jitter!r}")

    def delay(self, failures: int, retry_ms: int | None) -> float:
        if self.honor_retry and retry_ms is not None:
            base = retry_ms / 1000
        else:
            base = self.initial_delay * 2 ** min(failures - 1, 30)
        base = min(max(base, self.initial_delay), self.max_delay)
        return max(0.0, base * (1 + random.uniform(-self.jitter, self.jitter)))  # noqa: S311


def _positive_int(name: str, v: object) -> None:
    if isinstance(v, bool) or not isinstance(v, int) or v < 1:
        raise ValidationError(f"{name} must be a positive int, got {v!r}")


def media_type(value: str) -> str:
    """``"Text/Event-Stream; charset=utf-8"`` -> ``"text/event-stream"``."""
    return value.split(";", 1)[0].strip().lower()


def _origin(url: Any) -> tuple[str, str, int | None]:
    return (url.scheme, url.host, url.port)


def _retryable(status: int) -> bool:
    return status >= 500 or status in (408, 429)


class SSEClient:
    """Async streaming client. ``async with SSEClient() as client:`` ...

    ``http``: an ``httpx2.AsyncClient`` of yours, used with its own settings and
    never closed here (passing ``timeout``, ``proxy`` or ``verify`` as well is an
    error). Without it the client makes and owns one: ``timeout`` (seconds or an
    ``httpx2.Timeout``; default connect 10, read-idle 60, write 10, pool 10),
    ``proxy`` (URL), ``verify`` (True: the system's trust store; False; or an
    ``ssl.SSLContext``). ``deadline`` (seconds) bounds a whole stream, reconnects
    included. ``follow_redirects``: GET only, at most 5 hops, and
    ``Authorization``, ``Proxy-Authorization`` and ``Cookie`` are dropped when
    the origin changes.
    """

    def __init__(
        self,
        http: httpx2.AsyncClient | None = None,
        *,
        timeout: float | httpx2.Timeout | None = None,
        limits: StreamLimits | None = None,
        proxy: str | None = None,
        verify: Any = True,
        follow_redirects: bool = False,
        deadline: float | None = None,
    ) -> None:
        hx = _httpx()
        if http is not None and (timeout is not None or proxy is not None or verify is not True):
            raise ValidationError(
                "SSEClient: timeout, proxy and verify belong to the httpx2 client you passed"
            )
        if deadline is not None and (isinstance(deadline, bool) or not deadline > 0):
            raise ValidationError(f"SSEClient: deadline must be > 0 seconds, got {deadline!r}")
        self.limits = limits or StreamLimits()
        self.follow_redirects = bool(follow_redirects)
        self.deadline = deadline
        self._own = http is None
        if timeout is None:
            timeout = hx.Timeout(connect=10, read=60, write=10, pool=10)
        client: httpx2.AsyncClient = (
            http
            if http is not None
            else hx.AsyncClient(timeout=timeout, proxy=proxy, verify=verify, follow_redirects=False)
        )
        self.http = client
        self._hx = hx

    async def __aenter__(self) -> SSEClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the HTTP client if this object made it."""
        if self._own:
            await self.http.aclose()

    # ---------------------------------------------------------------- public
    @contextlib.asynccontextmanager
    async def connect(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        content: bytes | None = None,
        reconnect: bool | ReconnectPolicy | None = False,
        last_event_id: str | None = None,
    ) -> AsyncGenerator[AsyncIterator[SSEEvent]]:
        """Server-sent events. Yields an async iterator of ``SSEEvent``; the
        response is closed when the block ends. ``reconnect`` (GET only):
        ``True`` for ``ReconnectPolicy()``, or a policy. ``last_event_id`` is sent
        as ``Last-Event-ID`` on the first request (resume)."""
        policy = ReconnectPolicy() if reconnect is True else (reconnect or None)
        if policy is not None and not isinstance(policy, ReconnectPolicy):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("reconnect must be a bool or a ReconnectPolicy")
        req = self._request(method, url, headers, params, json, content)
        if policy is not None and req["method"] != "GET":
            raise ValidationError(
                "reconnect is only for GET: a POST (or other method) is never repeated"
            )
        gen = self._sse(req, policy, last_event_id)
        try:
            yield gen
        finally:
            await gen.aclose()

    @contextlib.asynccontextmanager
    async def ndjson(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        content: bytes | None = None,
        on_malformed: Literal["raise", "skip"] = "raise",
        final_line: Literal["parse", "error"] = "parse",
    ) -> AsyncGenerator[AsyncIterator[Any]]:
        """Newline-delimited JSON values (``application/x-ndjson``, ``jsonl``)."""
        lim = self.limits
        dec = NDJSONDecoder(
            max_line_bytes=lim.max_line_bytes,
            max_total_bytes=lim.max_total_bytes,
            on_malformed=on_malformed,
            final_line=final_line,
        )
        req = self._request(method, url, headers, params, json, content)
        gen = self._items(req, NDJSON_TYPES, dec.feed, dec.close)
        try:
            yield gen
        finally:
            await gen.aclose()

    @contextlib.asynccontextmanager
    async def text(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        content: bytes | None = None,
        errors: Literal["replace", "strict"] = "replace",
    ) -> AsyncGenerator[AsyncIterator[str]]:
        """Text chunks of a ``text/*`` response, UTF-8 decoded incrementally."""
        dec = TextDecoder(errors=errors, max_total_bytes=self.limits.max_total_bytes)

        def feed(chunk: bytes) -> list[str]:
            s = dec.feed(chunk)
            return [s] if s else []

        def close() -> list[str]:
            s = dec.close()
            return [s] if s else []

        req = self._request(method, url, headers, params, json, content)
        gen = self._items(req, ("text/*",), feed, close)
        try:
            yield gen
        finally:
            await gen.aclose()

    @contextlib.asynccontextmanager
    async def raw(
        self,
        *,
        method: str,
        url: str,
        headers: Mapping[str, str] | None = None,
        params: Mapping[str, Any] | None = None,
        json: Any = None,
        content: bytes | None = None,
    ) -> AsyncGenerator[AsyncIterator[bytes]]:
        """The body as bytes chunks of at most ``limits.max_chunk_bytes``; any
        media type."""
        dec = BytesChunker(
            max_chunk_bytes=self.limits.max_chunk_bytes,
            max_total_bytes=self.limits.max_total_bytes,
        )
        req = self._request(method, url, headers, params, json, content)
        gen = self._items(req, None, dec.feed, list)
        try:
            yield gen
        finally:
            await gen.aclose()

    # ---------------------------------------------------------------- internals
    def _request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str] | None,
        params: Mapping[str, Any] | None,
        json: Any,
        content: bytes | None,
    ) -> dict[str, Any]:
        if not isinstance(method, str) or not method.isalpha():  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"method must be an HTTP method name, got {method!r}")
        if not isinstance(url, str) or not url.lower().startswith(("http://", "https://")):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("url must be an http:// or https:// URL")
        if json is not None and content is not None:
            raise ValidationError("pass json or content, not both")
        h = {str(k): str(v) for k, v in (headers or {}).items()}
        if not any(k.lower() == "accept-encoding" for k in h):
            h["Accept-Encoding"] = "identity"
        return {
            "method": method.upper(),
            "url": url,
            "headers": h,
            "params": dict(params) if params else None,
            "json": json,
            "content": content,
        }

    def _end(self) -> float | None:
        return None if self.deadline is None else asyncio.get_running_loop().time() + self.deadline

    @contextlib.asynccontextmanager
    async def _timed(self, end: float | None) -> AsyncGenerator[None]:
        """Map httpx2 errors to stream errors; bound one await by the deadline."""
        hx = self._hx
        try:
            if end is None:
                yield
            else:
                async with asyncio.timeout_at(end):
                    yield
        except TimeoutError as exc:
            if isinstance(exc, StreamError):
                raise
            raise StreamTimeoutError("the stream deadline passed") from None
        except hx.TimeoutException as exc:
            raise StreamTimeoutError(f"{type(exc).__name__}: {exc}") from None
        except hx.DecodingError as exc:
            raise StreamProtocolError(f"response body could not be decoded: {exc}") from None
        except hx.TransportError as exc:
            raise StreamTransportError(f"{type(exc).__name__}: {exc}") from None

    @contextlib.asynccontextmanager
    async def _open(
        self, req: dict[str, Any], accept: Iterable[str] | None, end: float | None
    ) -> AsyncGenerator[httpx2.Response | None]:
        """Send the request (following redirects ourselves), check the status
        and the media type. Yields None for 204 (no content: the stream ends)."""
        method, url, headers = req["method"], req["url"], dict(req["headers"])
        body = {k: req[k] for k in ("params", "json", "content")}
        for hop in range(_MAX_HOPS + 1):
            request = self.http.build_request(method, url, headers=headers, **body)
            async with self._timed(end):
                resp = await self.http.send(request, stream=True, follow_redirects=False)
            try:
                if (
                    resp.status_code in _REDIRECTS
                    and self.follow_redirects
                    and method == "GET"
                    and hop < _MAX_HOPS
                    and "location" in resp.headers
                ):
                    target = resp.url.join(resp.headers["location"])
                    if _origin(target) != _origin(resp.url):
                        headers = {
                            k: v for k, v in headers.items() if k.lower() not in _DROP_ON_NEW_ORIGIN
                        }
                    url, body["params"] = str(target), None
                    continue
                if resp.status_code == 204:
                    yield None
                    return
                await self._check(resp, accept, end)
                yield resp
                return
            finally:
                await resp.aclose()
        raise AssertionError("unreachable")  # pragma: no cover

    async def _check(
        self, resp: httpx2.Response, accept: Iterable[str] | None, end: float | None
    ) -> None:
        if resp.status_code != 200:
            limit = self.limits.max_error_body
            body = bytearray()
            truncated = False
            async with self._timed(end):
                async for chunk in resp.aiter_raw():
                    room = limit - len(body)
                    body += chunk[:room]
                    if len(chunk) > room:
                        truncated = True
                        break
            raise StreamStatusError(resp.status_code, bytes(body), truncated)
        if accept is None:
            return
        mt = media_type(resp.headers.get("content-type", ""))
        for want in accept:
            if mt == want or (want.endswith("/*") and mt.startswith(want[:-1])):
                return
        raise StreamContentTypeError(
            f"expected {' or '.join(accept)}, got {mt or 'no content type'!r}"
        )

    async def _chunks(self, resp: httpx2.Response, end: float | None) -> AsyncGenerator[bytes]:
        it = resp.aiter_bytes().__aiter__()
        while True:
            async with self._timed(end):
                try:
                    chunk = await it.__anext__()
                except StopAsyncIteration:
                    return
            yield chunk

    async def _items(
        self,
        req: dict[str, Any],
        accept: Iterable[str] | None,
        feed: Callable[[bytes], list[T]],
        close: Callable[[], list[T]],
    ) -> AsyncGenerator[T]:
        end = self._end()
        async with self._open(req, accept, end) as resp:
            if resp is None:
                return
            async for chunk in self._chunks(resp, end):
                for item in feed(chunk):
                    yield item
            for item in close():
                yield item

    async def _sse(
        self, req: dict[str, Any], policy: ReconnectPolicy | None, last_id: str | None
    ) -> AsyncGenerator[SSEEvent]:
        loop = asyncio.get_running_loop()
        lim = self.limits
        end = self._end()
        base = dict(req["headers"])
        base.setdefault("Accept", "text/event-stream")
        base.setdefault("Cache-Control", "no-store")
        failures = 0
        streak_start = 0.0
        retry_ms: int | None = None
        while True:
            headers = dict(base)
            if last_id:
                headers["Last-Event-ID"] = last_id
            dec = SSEDecoder(
                max_line_bytes=lim.max_line_bytes,
                max_event_bytes=lim.max_event_bytes,
                max_event_lines=lim.max_event_lines,
                max_total_bytes=lim.max_total_bytes,
            )
            dec.last_event_id = dec.dispatched_id = last_id or ""
            error: BaseException | None = None
            try:
                async with self._open({**req, "headers": headers}, SSE_TYPES, end) as resp:
                    if resp is None:
                        return  # 204: the server says there is nothing more
                    async for chunk in self._chunks(resp, end):
                        for ev in dec.feed(chunk):
                            failures = 0
                            yield ev
                    dec.close()  # an unfinished event at the end is discarded
                if policy is None:
                    return
            except StreamStatusError as exc:
                if policy is None or not _retryable(exc.status):
                    raise
                error = exc
            except (StreamTimeoutError, StreamTransportError) as exc:
                deadline_hit = end is not None and loop.time() >= end
                if policy is None or deadline_hit:
                    raise
                error = exc
            assert policy is not None
            last_id = dec.dispatched_id or None  # not an id of a block cut off by the break
            retry_ms = dec.retry if dec.retry is not None else retry_ms
            now = loop.time()
            if failures == 0:
                streak_start = now
            failures += 1
            delay = policy.delay(failures, retry_ms)
            if failures > policy.max_attempts or now + delay - streak_start > policy.max_duration:
                raise ReconnectExhausted(failures - 1, error)
            if end is not None and now + delay >= end:
                raise StreamTimeoutError("the stream deadline passes before the next reconnect")
            await asyncio.sleep(delay)

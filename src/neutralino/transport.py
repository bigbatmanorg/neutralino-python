"""Authenticated extension WebSocket transport.

One :class:`Transport` owns one runtime connection at a time:

* exactly one reader task per socket; user code is never called from it;
* serialised sends; a pending call is registered before its frame is sent;
* bounded pending registry, resolved by id exactly once;
* a connection *generation* so completions from an old socket never resolve
  calls of a newer one;
* every call has a monotonic deadline; on timeout/cancel the pending entry is
  removed and the outcome is reported as unknown; nothing is resent.

State machine: NEW -> CONNECTING -> CONNECTED -> READY -> CLOSING -> CLOSED, and
CONNECTING/CONNECTED/READY -> FAILED on errors.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

import websockets
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus
from websockets.protocol import State

from . import protocol
from .errors import (
    CallTimeoutError,
    ConnectionLostError,
    NativeError,
    NotReadyError,
    ProtocolError,
    QueueFullError,
    StartupError,
)
from .protocol import NativeEvent, NativeResponse
from .types import UNSET, Credentials, Limits, Unset

__all__ = ["SessionState", "Transport", "TransportStats"]

log = logging.getLogger("neutralino.transport")

# How long an HTTP rejection of the first connect is retried (see
# Transport._connect_with_grace): covers the runtime's auth-export/extension
# registration gap, short enough that a wrong token still fails promptly.
_REJECT_GRACE = 2.0


class _DropFrameDebug(logging.Filter):
    """websockets logs frame contents (and the request line) at DEBUG; those
    contain the access token and connect token, so they never leave here."""

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno > logging.DEBUG


_ws_log = logging.getLogger("neutralino.transport.websocket")
_ws_log.addFilter(_DropFrameDebug())


class SessionState(enum.Enum):
    NEW = "NEW"
    CONNECTING = "CONNECTING"
    CONNECTED = "CONNECTED"
    READY = "READY"
    CLOSING = "CLOSING"
    CLOSED = "CLOSED"
    FAILED = "FAILED"


@dataclass
class TransportStats:
    """Counters for diagnostics; contain no payload data."""

    requests_sent: int = 0
    responses_matched: int = 0
    late_or_unknown_responses: int = 0
    events_received: int = 0
    event_sink_errors: int = 0
    timeouts: int = 0
    dropped_frames: int = 0


@dataclass
class _Pending:
    method: str
    generation: int
    future: asyncio.Future[NativeResponse] = field(repr=False)


class _Frame:
    """An encoded request frame. It contains the access token, so its ``repr``
    is redacted (locals-capturing crash reporters print locals with ``repr``)
    and :meth:`take` empties it once the frame is handed to the socket."""

    __slots__ = ("_text",)

    def __init__(self, text: str) -> None:
        self._text = text

    def take(self) -> str:
        text, self._text = self._text, ""
        return text

    def __repr__(self) -> str:
        return "<native request frame (redacted)>"


class _OpenAttempt:
    """Per-open() token: close() during CONNECTING aborts only this attempt."""

    __slots__ = ("aborted",)

    def __init__(self) -> None:
        self.aborted = False


EventSink = Callable[[NativeEvent], None]


class Transport:
    """A single runtime connection with strict correlation and lifecycle."""

    def __init__(
        self,
        credentials: Credentials,
        extension_id: str,
        *,
        limits: Limits | None = None,
        event_sink: EventSink | None = None,
        host: str = "127.0.0.1",
    ) -> None:
        self._credentials = credentials
        self._extension_id = extension_id
        self.limits = limits or Limits()
        self._event_sink = event_sink
        self._host = host
        self._state = SessionState.NEW
        self._generation = 0
        self._ws: ClientConnection | None = None
        self._ws_generation = 0  # generation of the socket in self._ws
        self._reader: asyncio.Task[None] | None = None
        self._pending: dict[str, _Pending] = {}
        self._send_lock = asyncio.Lock()
        self._closed_event = asyncio.Event()
        self._close_cause: BaseException | None = None
        self._state_listeners: list[Callable[[SessionState], None]] = []
        self._opening: _OpenAttempt | None = None
        self._close_requested = False
        self.stats = TransportStats()

    # ------------------------------------------------------------ properties
    @property
    def state(self) -> SessionState:
        return self._state

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def extension_id(self) -> str:
        return self._extension_id

    @property
    def port(self) -> int:
        return self._credentials.port

    @property
    def close_cause(self) -> BaseException | None:
        return self._close_cause

    @property
    def close_requested(self) -> bool:
        """True once :meth:`close` was called for the current generation (the
        owner ended the session; it did not end on its own)."""
        return self._close_requested

    @property
    def is_ready(self) -> bool:
        return self._state is SessionState.READY

    def add_state_listener(self, listener: Callable[[SessionState], None]) -> None:
        """Register a non-blocking callback for state changes (SDK internal)."""
        self._state_listeners.append(listener)

    def set_event_sink(self, sink: EventSink | None) -> None:
        self._event_sink = sink

    def _set_state(self, state: SessionState) -> None:
        if self._state is state:
            return
        self._state = state
        log.debug(
            "session %s -> %s (generation %d)", self._extension_id, state.value, self._generation
        )
        for listener in list(self._state_listeners):
            try:
                listener(state)
            except Exception:
                log.exception("state listener failed")

    # -------------------------------------------------------------- lifecycle
    async def _connect_with_grace(self, deadline: float) -> Any:
        """Connect; retry an HTTP rejection for ``_REJECT_GRACE`` seconds.

        The runtime exports auth_info.json before extensions::init() registers
        the extension ids (core/main.cpp ``__initExtra``), so a connect that
        lands in between is refused with HTTP 400 although the id is
        configured. A real misconfiguration still fails after the grace period.
        """
        loop = asyncio.get_running_loop()
        give_up = min(deadline, loop.time() + _REJECT_GRACE)
        delay = 0.02
        while True:
            # The URL carries the connect token: it is built inside _connector,
            # whose frame has returned before anything here can raise.
            remaining = max(0.0, deadline - loop.time())
            try:
                return await asyncio.wait_for(self._connector(), timeout=remaining)
            except InvalidStatus:
                if loop.time() + delay >= give_up:
                    raise
            await asyncio.sleep(delay)
            delay = min(delay * 2, 0.25)

    async def open(self, *, verify_ready: bool = True) -> None:
        """Connect and (by default) verify readiness with ``extensions.getStats``.

        Each call owns its generation and its socket: an open superseded by
        close() or by a newer open() closes its own socket and raises
        :class:`ConnectionLostError`; it never touches the newer session.
        """
        if self._state not in (SessionState.NEW, SessionState.CLOSED, SessionState.FAILED):
            raise NotReadyError(f"cannot open a session in state {self._state.value}")
        self._generation += 1
        generation = self._generation
        attempt = self._opening = _OpenAttempt()
        self._closed_event = asyncio.Event()
        self._close_cause = None
        self._close_requested = False
        self._set_state(SessionState.CONNECTING)
        deadline = asyncio.get_running_loop().time() + self.limits.startup_timeout
        try:
            ws = await self._connect_with_grace(deadline)
        except InvalidStatus as e:
            self._fail_open(generation, attempt)
            raise ConnectionLostError(
                f"runtime rejected the connection (HTTP {e.response.status_code}): wrong "
                "connect token, extension id not configured, or non-local host"
            ) from None
        except TimeoutError:
            self._fail_open(generation, attempt)
            raise ConnectionLostError("timed out connecting to the runtime") from None
        except (OSError, websockets.InvalidHandshake, websockets.InvalidURI) as e:
            self._fail_open(generation, attempt)
            raise ConnectionLostError(
                f"cannot connect to the runtime on port {self._credentials.port}: "
                f"{type(e).__name__}"
            ) from None
        except BaseException:  # cancelled while connecting: leave a reopenable state
            self._fail_open(generation, attempt)
            raise
        if attempt.aborted or generation != self._generation:
            # close() (or a newer open()) came while connecting: honour it, do not
            # resurrect, and never touch the newer generation's socket or state.
            with contextlib.suppress(Exception):
                await ws.close()
            self._abort_socket(ws)
            if generation == self._generation:
                self._closed_event.set()
            raise ConnectionLostError("session closed while connecting")
        self._opening = None
        self._ws = ws
        self._ws_generation = generation
        self._set_state(SessionState.CONNECTED)
        self._reader = asyncio.create_task(
            self._read_loop(ws, generation), name=f"neutralino-reader-{generation}"
        )
        if not verify_ready:
            self._set_state(SessionState.READY)
            return
        remaining = max(0.1, deadline - asyncio.get_running_loop().time())
        try:
            stats = protocol.decode_result(
                await self._call_raw(
                    "extensions.getStats", UNSET, timeout=remaining, allow_connected=True
                )
            )
        except NativeError as e:
            await self._fail_startup(generation)
            raise StartupError(
                f"readiness probe extensions.getStats failed with {e.code}; the runtime's "
                "nativeAllowList/nativeBlockList must allow extensions.getStats"
            ) from e
        except BaseException:
            await self._fail_startup(generation)
            raise
        connected: Any = (
            cast("dict[str, Any]", stats).get("connected") if isinstance(stats, dict) else None
        )
        if not isinstance(connected, list) or self._extension_id not in connected:
            await self._fail_startup(generation)
            raise StartupError(
                "runtime did not list this extension id as connected; another process may be "
                "using the same id"
            )
        if generation != self._generation or self.state is not SessionState.CONNECTED:
            raise ConnectionLostError("session closed during its readiness probe")
        self._set_state(SessionState.READY)

    def _connector(self) -> Any:
        """The websockets connect awaitable (the URL never becomes a local of
        a frame that is still running when a connect error is raised)."""
        return connect(
            protocol.build_connect_url(self._credentials, self._extension_id, self._host),
            max_size=self.limits.max_message_bytes,
            open_timeout=None,
            ping_interval=None,
            compression=None,
            proxy=None,
            close_timeout=self.limits.shutdown_grace,
            logger=_ws_log,
        )

    async def _fail_startup(self, generation: int) -> None:
        """Readiness was not reached: clean up and end in FAILED (spec 02).

        A close() requested meanwhile wins (the session ends CLOSED), and a
        newer generation is never touched.
        """
        if generation != self._generation:
            return
        await self._close()
        if self._state is SessionState.CLOSED and not self._close_requested:
            self._set_state(SessionState.FAILED)

    def _fail_open(self, generation: int, attempt: _OpenAttempt) -> None:
        if generation != self._generation or attempt.aborted:
            return  # close() already ended this attempt, or a newer open() owns the state
        self._opening = None
        self._close_cause = None
        self._set_state(SessionState.FAILED)
        self._closed_event.set()

    @staticmethod
    def _abort_socket(ws: ClientConnection | None) -> None:
        """Drop the TCP connection now unless the closing handshake finished."""
        if ws is not None and ws.state is not State.CLOSED:
            with contextlib.suppress(Exception):
                ws.transport.abort()

    async def close(self) -> None:
        """Close the connection; fail pending calls. Idempotent.

        Safe in every state: during CONNECTING the pending open() is told to
        give up; a FAILED session still has its socket closed. Cancelling
        close() still tears the socket and its reader down (without waiting
        for the closing handshake) and then propagates the cancellation.
        """
        self._close_requested = True
        await self._close()

    async def _close(self) -> None:
        if self._state is SessionState.CONNECTING:
            if self._opening is not None:
                self._opening.aborted = True
            self._set_state(SessionState.CLOSED)
            self._closed_event.set()
            return
        ws = self._ws
        if self._state in (SessionState.NEW, SessionState.CLOSED, SessionState.FAILED):
            try:
                if ws is not None:
                    with contextlib.suppress(Exception):
                        await ws.close()
            finally:
                self._abort_socket(ws)
                self._closed_event.set()
            return
        self._set_state(SessionState.CLOSING)
        reader = self._reader
        try:
            if ws is not None:
                with contextlib.suppress(Exception):
                    await ws.close()
            if reader is not None and reader is not asyncio.current_task():
                try:
                    await asyncio.wait_for(asyncio.shield(reader), self.limits.shutdown_grace)
                except TimeoutError:
                    reader.cancel()
                    await asyncio.wait({reader}, timeout=1.0)
        finally:
            # Also reached when close() is cancelled mid-handshake: nothing may
            # outlive it (a peer that never answers the close frame keeps the
            # socket in CLOSING forever otherwise).
            if reader is not None and not reader.done() and reader is not asyncio.current_task():
                reader.cancel()
            self._abort_socket(ws)
            self._fail_pending(ConnectionLostError("session closed"))
            if self._state is SessionState.CLOSING:
                self._set_state(SessionState.CLOSED)
            self._closed_event.set()

    async def wait_closed(self) -> None:
        await self._closed_event.wait()

    # ------------------------------------------------------------------ calls
    async def call(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> Any:
        """Invoke a native method and return its decoded result."""
        return protocol.decode_result(await self._call_raw(method, data, timeout=timeout))

    async def call_raw(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> NativeResponse:
        """Invoke a native method and return the raw response frame."""
        return await self._call_raw(method, data, timeout=timeout)

    async def _call_raw(
        self,
        method: str,
        data: Any | Unset,
        *,
        timeout: float | None,
        allow_connected: bool = False,
    ) -> NativeResponse:
        allowed = (
            (SessionState.READY, SessionState.CONNECTED)
            if allow_connected
            else (SessionState.READY,)
        )
        if self._state not in allowed:
            raise NotReadyError(f"native call {method} while session is {self._state.value}")
        if len(self._pending) >= self.limits.max_outstanding:
            raise QueueFullError(
                f"{self.limits.max_outstanding} native calls outstanding (Limits.max_outstanding)"
            )
        request_id = str(uuid.uuid4())
        frame = self._encode(request_id, method, data)
        ws, generation = self._ws, self._ws_generation
        loop = asyncio.get_running_loop()
        future: asyncio.Future[NativeResponse] = loop.create_future()
        effective = self.limits.request_timeout if timeout is None else timeout
        deadline = loop.time() + effective  # covers queueing for the socket and the send
        # Tagged with the generation of the socket the frame goes out on.
        self._pending[request_id] = _Pending(method, generation, future)
        try:
            await self._send(ws, frame, method, deadline, request_id)
            self.stats.requests_sent += 1
            try:
                async with asyncio.timeout_at(deadline):
                    return await future
            except TimeoutError:
                self.stats.timeouts += 1
                raise CallTimeoutError(
                    f"native call {method} timed out after {effective:g}s; the runtime may "
                    "already have executed it",
                    method=method,
                    request_id=request_id,
                ) from None
        finally:
            self._pending.pop(request_id, None)
            frame.take()
            if future.done():
                if not future.cancelled():
                    future.exception()  # failed while we were still sending: retrieved
            else:
                future.cancel()

    def _encode(self, request_id: str, method: str, data: Any | Unset) -> _Frame:
        return _Frame(
            protocol.encode_request(
                request_id,
                method,
                self._credentials.token,
                data,
                max_depth=self.limits.max_json_depth,
                max_bytes=self.limits.max_message_bytes,
            )
        )

    async def send_no_reply(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> None:
        """Send a call the runtime never answers (``app.exit``, ``app.killProcess``).

        Completes when the connection closes, which is how the runtime signals
        that the process ended; raises :class:`CallTimeoutError` otherwise.
        """
        if self._state is not SessionState.READY:
            raise NotReadyError(f"native call {method} while session is {self._state.value}")
        frame = self._encode(str(uuid.uuid4()), method, data)
        effective = self.limits.request_timeout if timeout is None else timeout
        deadline = asyncio.get_running_loop().time() + effective
        try:
            await self._send(self._ws, frame, method, deadline)
        finally:
            frame.take()
        self.stats.requests_sent += 1
        try:
            async with asyncio.timeout_at(deadline):
                await self._closed_event.wait()
        except TimeoutError:
            raise CallTimeoutError(
                f"{method} was sent but the runtime did not close the connection within "
                f"{effective:g}s",
                method=method,
            ) from None

    async def _send(
        self,
        ws: ClientConnection | None,
        frame: _Frame,
        method: str,
        deadline: float,
        request_id: str | None = None,
    ) -> None:
        """Send one frame on ``ws`` before ``deadline`` (waiting for the socket counts).

        A timeout here is the caller's call timeout: the frame may already be
        buffered and executed, so the outcome is unknown, not a lost connection.
        """
        if ws is None:
            raise NotReadyError(f"native call {method} without a connection")
        try:
            async with asyncio.timeout_at(deadline), self._send_lock:
                await ws.send(frame.take())
        except TimeoutError:
            self.stats.timeouts += 1
            raise CallTimeoutError(
                f"native call {method} could not be sent before its deadline (runtime not "
                "reading); it may still be delivered",
                method=method,
                request_id=request_id,
            ) from None
        except websockets.ConnectionClosed:
            raise ConnectionLostError(f"connection closed while sending {method}") from None

    # ----------------------------------------------------------------- reader
    async def _read_loop(self, ws: ClientConnection, generation: int) -> None:
        cause: BaseException | None = None
        try:
            async for raw in ws:
                if isinstance(raw, bytes):
                    raise ProtocolError("runtime sent a binary frame; only text frames are used")
                try:
                    frame = protocol.decode_frame(raw, max_depth=self.limits.max_json_depth)
                except protocol.FrameTooDeepError as e:
                    # Page-originated data is relayed verbatim: drop, do not fail.
                    self.stats.dropped_frames += 1
                    log.warning("dropped a runtime frame: %s", e)
                    if e.request_id is not None:
                        self._fail_call(e.request_id, e.method, generation, e)
                    continue
                if isinstance(frame, NativeResponse):
                    self._complete(frame, generation)
                else:
                    self.stats.events_received += 1
                    sink = self._event_sink
                    if sink is not None:
                        try:
                            sink(frame)
                        except Exception:
                            self.stats.event_sink_errors += 1
                            log.exception("event sink failed for event %s", frame.event)
        except websockets.ConnectionClosedOK:
            pass
        except websockets.ConnectionClosedError as e:
            if e.sent is not None and e.sent.code == 1009:
                cause = ConnectionLostError(
                    f"runtime sent a message above Limits.max_message_bytes "
                    f"({self.limits.max_message_bytes} bytes); the session was closed"
                )
            else:
                code = e.rcvd.code if e.rcvd else (e.sent.code if e.sent else "none")
                cause = ConnectionLostError(f"runtime connection lost (close code {code})")
        except ProtocolError as e:
            cause = e
            log.error("protocol violation from runtime: %s", e)
            with contextlib.suppress(Exception):
                await ws.close(code=1002, reason="protocol error")
        except asyncio.CancelledError:
            raise
        except Exception as e:  # unexpected: fail the session, never hang callers
            cause = ConnectionLostError(f"reader failed: {type(e).__name__}")
            log.exception("transport reader failed")
            with contextlib.suppress(Exception):
                await ws.close(code=1011, reason="internal error")
        finally:
            if generation == self._generation:
                self._close_cause = cause
                self._fail_pending(
                    cause
                    if isinstance(cause, ConnectionLostError)
                    else ConnectionLostError(
                        "runtime connection closed"
                        if cause is None
                        else f"runtime connection failed: {cause}"
                    )
                )
                if self._state is SessionState.CLOSING:
                    pass  # close() finishes the transition
                elif cause is None:
                    self._set_state(SessionState.CLOSED)
                else:
                    self._set_state(SessionState.FAILED)
                self._closed_event.set()

    def _match(self, request_id: str, method: str | None, generation: int) -> _Pending | None:
        """The pending call a response belongs to, or None (late/unknown).

        The runtime echoes the request's ``method`` in every response
        (``router.cpp`` executeNativeMethod), so a response must match the
        pending call's id, method and socket generation; anything else is
        ignored like an unknown id."""
        pending = self._pending.get(request_id)
        if (
            pending is None
            or pending.generation != generation
            or pending.method != method
            or pending.future.done()
        ):
            self.stats.late_or_unknown_responses += 1
            log.debug("ignoring late, unknown or mismatched response id=%s", request_id)
            return None
        return pending

    def _complete(self, frame: NativeResponse, generation: int) -> None:
        pending = self._match(frame.id, frame.method, generation)
        if pending is None:
            return
        self.stats.responses_matched += 1
        pending.future.set_result(frame)

    def _fail_call(
        self, request_id: str, method: str | None, generation: int, error: ProtocolError
    ) -> None:
        pending = self._match(request_id, method, generation)
        if pending is not None:
            pending.future.set_exception(ProtocolError(f"response to {pending.method}: {error}"))

    def _fail_pending(self, error: BaseException) -> None:
        for pending in list(self._pending.values()):
            if not pending.future.done():
                pending.future.set_exception(error)
        self._pending.clear()

    def __repr__(self) -> str:
        return (
            f"Transport(extension_id={self._extension_id!r}, port={self._credentials.port}, "
            f"state={self._state.value}, generation={self._generation})"
        )

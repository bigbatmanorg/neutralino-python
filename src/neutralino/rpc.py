"""SDK RPC protocol v1 between web frontends and the Python backend.

Carried inside ordinary Neutralino events named ``neutralino.sdk.rpc.v1``:

* frontend -> backend: ``Neutralino.extensions.dispatch(backendId, EVENT, msg)``
  (delivered to this extension connection only);
* backend -> frontend: native ``app.broadcast(EVENT, msg)`` (delivered to app
  connections only - verified in P00 - and filtered by ``to`` on the page).

Broadcasts are not confidential and peer ids are routing labels, not
credentials: every page of the runtime is in the same trust domain
(specs/05, ADR-006). Only explicitly registered functions are callable.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
import math
import re
import secrets
import threading
import time
import types
import typing
from collections import OrderedDict
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Coroutine, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, TypeGuard, TypeVar, cast

from .errors import QueueFullError, RpcError, UnsupportedError, ValidationError
from .events import Event
from .execution import ExecutionEngine, HandlerKind, classify_handler
from .protocol import check_json, dumps, redact_reason

if TYPE_CHECKING:
    from .client import AsyncClient

__all__ = [
    "RPC_EVENT",
    "MethodInfo",
    "Registry",
    "RpcContext",
    "RpcEndpoint",
    "RpcLimits",
    "validate_message",
]

log = logging.getLogger("neutralino.rpc")
T = TypeVar("T")

RPC_EVENT: Final = "neutralino.sdk.rpc.v1"
KINDS: Final = frozenset(
    {
        "hello",
        "welcome",
        "request",
        "notify",
        "result",
        "error",
        "chunk",
        "progress",
        "credit",
        "cancel",
        "bye",
        "discover",
    }
)
ERROR_CODES: Final = frozenset(
    {
        "METHOD_NOT_FOUND",
        "INVALID_PARAMS",
        "BUSY",
        "TIMEOUT",
        "CANCELLED",
        "PROTOCOL_ERROR",
        "INTERNAL_ERROR",
        "DISCONNECTED",
        "UNSUPPORTED",
        "STREAM_OVERFLOW",
    }
)
NAME_RE: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,127}$")
ID_RE: Final = re.compile(r"^[A-Za-z0-9_.:\-]{1,128}$")
CODE_RE: Final = re.compile(r"^[A-Z][A-Z0-9_]{0,63}$")
CAPABILITIES: Final = ("rpc", "stream", "progress", "cancel", "discover", "reverse")

_ENVELOPE = {"v", "kind", "session", "generation", "from", "to", "id"}
_PAYLOAD: dict[str, set[str]] = {
    "hello": {"capabilities"},
    "welcome": {"capabilities"},
    "request": {"method", "params", "stream", "credit"},
    "notify": {"method", "params"},
    "result": {"value"},
    "error": {"error"},
    "chunk": {"seq", "value"},
    "progress": {"seq", "value"},
    "credit": {"count"},
    "cancel": {"reason"},
    "bye": {"reason"},
    "discover": set(),
}


# ------------------------------------------------------------------ limits
@dataclass(frozen=True)
class RpcLimits:
    """RPC bounds (specs/05 defaults). Durations in seconds."""

    initial_credit: int = 16
    max_credit: int = 64
    max_chunk_bytes: int = 256 * 1024
    max_message_bytes: int = 4 * 1024 * 1024
    max_active_per_peer: int = 32
    max_pending_calls: int = 64
    max_peers: int = 64
    call_timeout: float = 30.0
    stream_idle_timeout: float = 30.0
    handshake_timeout: float = 15.0
    progress_per_second: float = 10.0
    replay_size: int = 1024
    replay_ttl: float = 60.0
    inbox: int = 4096
    max_send_queue: int = 8192
    max_json_depth: int = 64

    def __post_init__(self) -> None:
        if not 1 <= self.initial_credit <= self.max_credit <= 64:
            raise ValueError("need 1 <= initial_credit <= max_credit <= 64")


# -------------------------------------------------------------- validation
def u16len(s: str) -> int:
    """String length in UTF-16 code units, the unit JavaScript's .length uses
    (a lone surrogate counts as one unit; validation rejects it separately)."""
    return len(s.encode("utf-16-le", "surrogatepass")) // 2


def truncate_u16(s: str, limit: int) -> str:
    """Cut ``s`` to at most ``limit`` UTF-16 code units without splitting a pair."""
    if u16len(s) <= limit:
        return s
    out = s[:limit]
    while u16len(out) > limit:
        out = out[:-1]
    return out


def _is_int(v: Any) -> TypeGuard[int]:
    return isinstance(v, int) and not isinstance(v, bool)


def _json_int(v: Any) -> int | None:
    """An integer as JavaScript sees JSON: an int or an integral float (``1.0``,
    ``-0.0``), which JSON.parse cannot tell apart from ``1``/``0``. Booleans,
    fractions and non-finite numbers are not integers."""
    if _is_int(v):
        return v
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return None


_INT_FIELDS = ("v", "seq", "count", "credit")


def validate_message(m: Any, limits: RpcLimits | None = None) -> dict[str, Any]:
    """Strictly validate one RPC v1 message; raise ValidationError otherwise."""
    lim = limits or RpcLimits()
    if not isinstance(m, dict):
        raise ValidationError("rpc message must be an object")
    msg = cast(dict[str, Any], m)
    # Same verdict as the JS validator: integral floats are integers. Normalise
    # them to int (on a copy) so the rest of the endpoint only sees ints.
    floats = [k for k in _INT_FIELDS if isinstance(msg.get(k), float)]
    if floats:
        msg = dict(msg)
        for k in floats:
            as_int = _json_int(msg[k])
            if as_int is not None:
                msg[k] = as_int
    v = msg.get("v")
    if not _is_int(v) or v != 1:
        raise ValidationError("unsupported rpc protocol version")
    kind = msg.get("kind")
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValidationError("unknown rpc kind")
    extra = set(msg) - _ENVELOPE - _PAYLOAD[kind]
    if extra:
        raise ValidationError(f"unexpected fields in {kind}: {sorted(extra)}")
    for key in ("from", "to", "id"):
        val = msg.get(key)
        if not isinstance(val, str) or not ID_RE.fullmatch(val):
            raise ValidationError(f"invalid {key}")
    if kind == "hello":
        if msg.get("session") is not None or (
            "generation" in msg and msg["generation"] is not None
        ):
            raise ValidationError("hello must not carry a session")
    else:
        for key in ("session", "generation"):
            val = msg.get(key)
            if not isinstance(val, str) or not ID_RE.fullmatch(val):
                raise ValidationError(f"invalid {key}")
    if kind in ("hello", "welcome"):
        caps = msg.get("capabilities")
        if (
            not isinstance(caps, list)
            or len(cast(list[Any], caps)) > 32
            or not all(isinstance(c, str) and u16len(c) <= 64 for c in cast(list[Any], caps))
        ):
            raise ValidationError("invalid capabilities")
    if kind in ("request", "notify"):
        method = msg.get("method")
        if not isinstance(method, str) or not NAME_RE.fullmatch(method):
            raise ValidationError("invalid method name")
        params = msg.get("params")
        if params is not None and not isinstance(params, dict):
            raise ValidationError("params must be an object or null")
    if kind == "request":
        stream = msg.get("stream")
        if not isinstance(stream, bool):
            raise ValidationError("request.stream must be a boolean")
        if stream:
            credit = msg.get("credit")
            if not _is_int(credit) or not 1 <= credit <= lim.max_credit:
                raise ValidationError("invalid initial credit")
        elif "credit" in msg:
            raise ValidationError("credit only allowed for streams")
    if kind in ("chunk", "progress"):
        seq = msg.get("seq")
        if not _is_int(seq) or seq < 0 or "value" not in msg:
            raise ValidationError(f"invalid {kind}")
    if kind == "result" and "value" not in msg:
        raise ValidationError("result needs a value (null for none)")
    if kind == "error":
        err = msg.get("error")
        if not isinstance(err, dict):
            raise ValidationError("invalid error object")
        e = cast(dict[str, Any], err)
        if set(e) - {"code", "message", "details"}:
            raise ValidationError("unexpected error fields")
        if not isinstance(e.get("code"), str) or not CODE_RE.fullmatch(e["code"]):
            raise ValidationError("invalid error code")
        if not isinstance(e.get("message"), str) or u16len(e["message"]) > 4096:
            raise ValidationError("invalid error message")
    if kind == "credit":
        count = msg.get("count")
        if not _is_int(count) or not 1 <= count <= lim.max_credit:
            raise ValidationError("invalid credit count")
    if kind in ("cancel", "bye"):
        reason = msg.get("reason")
        if reason is not None and (not isinstance(reason, str) or u16len(reason) > 256):
            raise ValidationError("invalid reason")
    check_json(msg, max_depth=lim.max_json_depth, safe_integers=True)
    try:
        size = len(dumps(msg).encode())
    except UnicodeEncodeError:
        raise ValidationError("rpc message contains a lone UTF-16 surrogate") from None
    if size > lim.max_message_bytes:
        raise ValidationError("rpc message too large")
    return msg


def _json_equal(a: Any, b: Any) -> bool:
    """Equality as JSON sees it: true/false are not the numbers 1/0."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a is b
    return bool(a == b)


# ---------------------------------------------------- tiny schema validator
_SCHEMA_KEYS = {
    "type",
    "properties",
    "required",
    "additionalProperties",
    "items",
    "enum",
    "description",
    "minimum",
    "maximum",
    "minLength",
    "maxLength",
    "default",
}
_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
    "null": (type(None),),
}


def check_schema(schema: Any, path: str = "schema") -> None:
    """Accept a small JSON Schema subset; reject anything else loudly."""
    if not isinstance(schema, dict):
        raise ValidationError(f"{path} must be an object")
    s = cast(dict[str, Any], schema)
    unknown = set(s) - _SCHEMA_KEYS
    if unknown:
        raise ValidationError(f"{path}: unsupported keywords {sorted(unknown)}")
    t = s.get("type")
    types_: list[Any] = cast(list[Any], t) if isinstance(t, list) else [t] if t is not None else []
    for tt in types_:
        if tt not in _TYPES:
            raise ValidationError(f"{path}: unsupported type {tt!r}")
    for k, sub in cast(dict[str, Any], s.get("properties", {})).items():
        check_schema(sub, f"{path}.properties.{k}")
    if "items" in s:
        check_schema(s["items"], f"{path}.items")
    check_json(s, max_depth=32)


def _type_ok(value: Any, t: str) -> bool:
    if t in ("integer", "number") and isinstance(value, bool):
        return False
    if t == "number" and isinstance(value, float) and not math.isfinite(value):
        return False
    return isinstance(value, _TYPES[t])


def validate_value(schema: Mapping[str, Any], value: Any, path: str = "params") -> None:
    t = schema.get("type")
    if t is not None:
        options = cast(list[str], t) if isinstance(t, list) else [cast(str, t)]
        if not any(_type_ok(value, o) for o in options):
            raise RpcError("INVALID_PARAMS", f"{path}: expected {'|'.join(options)}")
    if "enum" in schema and not any(_json_equal(value, e) for e in schema["enum"]):
        raise RpcError("INVALID_PARAMS", f"{path}: not an allowed value")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            raise RpcError("INVALID_PARAMS", f"{path}: below minimum")
        if "maximum" in schema and value > schema["maximum"]:
            raise RpcError("INVALID_PARAMS", f"{path}: above maximum")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise RpcError("INVALID_PARAMS", f"{path}: too short")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise RpcError("INVALID_PARAMS", f"{path}: too long")
    if isinstance(value, dict):
        obj = cast(dict[str, Any], value)
        props = cast(dict[str, Any], schema.get("properties", {}))
        for req in cast(list[str], schema.get("required", [])):
            if req not in obj:
                raise RpcError("INVALID_PARAMS", f"{path}: missing {req!r}")
        if schema.get("additionalProperties") is False:
            extra = set(obj) - set(props)
            if extra:
                raise RpcError("INVALID_PARAMS", f"{path}: unexpected {sorted(extra)}")
        for k, sub in props.items():
            if k in obj:
                validate_value(sub, obj[k], f"{path}.{k}")
    if isinstance(value, list) and "items" in schema:
        for i, item in enumerate(cast(list[Any], value)):
            validate_value(schema["items"], item, f"{path}[{i}]")


_ANNOTATION_TYPES: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
    type(None): "null",
}


def _annotation_schema(annotation: Any) -> dict[str, Any] | None:
    """Best-effort schema from a type annotation; None = no type check."""
    if annotation in _ANNOTATION_TYPES:
        return {"type": _ANNOTATION_TYPES[annotation]}
    origin = typing.get_origin(annotation)
    if origin in (list, Sequence):
        return {"type": "array"}
    if origin in (dict, Mapping):
        return {"type": "object"}
    if origin in (typing.Union, types.UnionType):
        parts = [_annotation_schema(a) for a in typing.get_args(annotation)]
        if all(p is not None and isinstance(p.get("type"), str) for p in parts):
            return {"type": [cast(dict[str, Any], p)["type"] for p in parts]}
    return None


# ---------------------------------------------------------------- registry
@dataclass(frozen=True)
class MethodInfo:
    """Discovery metadata. Never contains code, paths or environment."""

    name: str
    stream: bool
    params: list[str]
    required: list[str]
    schema: dict[str, Any] | None
    description: str | None

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "stream": self.stream,
            "params": self.params,
            "required": self.required,
            "schema": self.schema,
            "description": self.description,
        }


@dataclass
class _Method:
    name: str
    fn: Callable[..., Any]
    kind: str
    stream: bool
    schema: dict[str, Any] | None
    derived: dict[str, dict[str, Any]]
    params: list[str]
    required: list[str]
    accepts_ctx: bool
    varkw: bool
    description: str | None
    timeout: float | None

    def info(self) -> MethodInfo:
        return MethodInfo(
            self.name,
            self.stream,
            list(self.params),
            list(self.required),
            self.schema,
            self.description,
        )


class Registry:
    """Explicitly registered callable functions (thread-safe)."""

    def __init__(self) -> None:
        self._methods: dict[str, _Method] = {}
        self._lock = threading.Lock()

    def register(
        self,
        name: str,
        fn: Callable[..., Any],
        *,
        stream: bool = False,
        schema: Mapping[str, Any] | None = None,
        description: str | None = None,
        timeout: float | None = None,
    ) -> Callable[[], None]:
        """Register ``fn`` as ``name``; returns an unregister function."""
        if not isinstance(cast(object, name), str) or not NAME_RE.fullmatch(name):
            raise ValidationError(f"invalid RPC method name {name!r}")
        if not callable(fn):
            raise ValidationError("handler must be callable")
        kind = classify_handler(fn)
        is_gen = kind in (HandlerKind.ASYNC_GEN, HandlerKind.SYNC_GEN)
        if stream and not is_gen:
            raise ValidationError(f"{name}: stream=True needs a generator or async generator")
        if is_gen and not stream:
            raise ValidationError(f"{name}: generator handlers must be registered with stream=True")
        sig = inspect.signature(fn)
        try:
            hints = typing.get_type_hints(fn)
        except Exception:  # unresolved forward references: no type checks
            hints = {}
        params: list[str] = []
        required: list[str] = []
        derived: dict[str, dict[str, Any]] = {}
        accepts_ctx = False
        varkw = False
        for p in sig.parameters.values():
            if p.name == "ctx":
                accepts_ctx = True
                continue
            if p.kind is inspect.Parameter.VAR_KEYWORD:
                varkw = True
                continue
            if p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.POSITIONAL_ONLY):
                raise ValidationError(f"{name}: RPC handlers take named parameters only")
            params.append(p.name)
            if p.default is inspect.Parameter.empty:
                required.append(p.name)
            sch = _annotation_schema(hints.get(p.name, p.annotation))
            if sch is not None:
                derived[p.name] = sch
        schema_d: dict[str, Any] | None = None
        if schema is not None:
            schema_d = dict(schema)
            check_schema(schema_d)
            if schema_d.get("type", "object") != "object":
                raise ValidationError(f"{name}: params schema must describe an object")
        with self._lock:
            if name in self._methods:
                raise ValidationError(f"RPC method {name!r} is already registered")
            self._methods[name] = _Method(
                name,
                fn,
                kind,
                stream,
                schema_d,
                derived,
                params,
                required,
                accepts_ctx,
                varkw,
                description,
                timeout,
            )

        def unregister() -> None:
            with self._lock:
                if self._methods.get(name) is not None and self._methods[name].fn is fn:
                    del self._methods[name]

        return unregister

    def get(self, name: str) -> _Method | None:
        with self._lock:
            return self._methods.get(name)

    def names(self) -> list[str]:
        with self._lock:
            return sorted(self._methods)

    def discover(self) -> list[MethodInfo]:
        with self._lock:
            return [m.info() for _, m in sorted(self._methods.items())]

    def bind(self, method: _Method, params: dict[str, Any] | None) -> dict[str, Any]:
        """Validate ``params`` for ``method``; raise RpcError(INVALID_PARAMS)."""
        args = dict(params or {})
        if "ctx" in args:
            raise RpcError("INVALID_PARAMS", "'ctx' is reserved")
        if method.schema is not None:
            validate_value(method.schema, args)
        unknown = set(args) - set(method.params)
        if unknown and not method.varkw:
            raise RpcError("INVALID_PARAMS", f"unknown parameters {sorted(unknown)}")
        missing = [r for r in method.required if r not in args]
        if missing:
            raise RpcError("INVALID_PARAMS", f"missing parameters {missing}")
        for k, sch in method.derived.items():
            if k in args:
                validate_value(sch, args[k], k)
        return args


# ----------------------------------------------------------------- context
class RpcContext:
    """Per-call context. Declare a parameter named ``ctx`` to receive it."""

    def __init__(
        self,
        endpoint: RpcEndpoint,
        peer: str,
        request_id: str,
        method: str,
        loop: asyncio.AbstractEventLoop,
    ) -> None:
        self._endpoint = endpoint
        self.peer = peer
        self.request_id = request_id
        self.method = method
        self._loop = loop
        self._cancel_async = asyncio.Event()
        self._cancel_flag = threading.Event()
        self._progress_cb: Callable[[Any], None] | None = None
        # Progress from worker threads is coalesced before it reaches the loop:
        # at most one flush is scheduled, carrying the latest value (RPC-8).
        self._progress_lock = threading.Lock()
        self._progress_latest: Any = None
        self._progress_scheduled = False
        self._return_value: Any = None

    @property
    def client(self) -> AsyncClient:
        """Native client of the session this call arrived on (use from async code)."""
        return self._endpoint.client

    @property
    def window(self) -> str:
        """Extension id of the session (identifies the window)."""
        return self._endpoint.client.extension_id

    @property
    def cancelled(self) -> bool:
        return self._cancel_flag.is_set()

    async def wait_cancelled(self) -> None:
        await self._cancel_async.wait()

    def _cancel(self) -> None:
        self._cancel_flag.set()
        self._cancel_async.set()

    def progress(
        self,
        value: Mapping[str, Any] | Any = None,
        *,
        message: str | None = None,
        current: float | None = None,
        total: float | None = None,
        unit: str | None = None,
    ) -> None:
        """Report progress (thread-safe; rate-limited and coalesced)."""
        if value is None:
            value = {
                k: v
                for k, v in (
                    ("message", message),
                    ("current", current),
                    ("total", total),
                    ("unit", unit),
                )
                if v is not None
            }
        cb = self._progress_cb
        if cb is None:
            return
        if self._on_loop():
            cb(value)
            return
        # From a worker thread: a tight loop may call this thousands of times a
        # second. One callback per call would flood the event loop (starving
        # every other call); keep only the latest value and one pending flush.
        with self._progress_lock:
            self._progress_latest = value
            if self._progress_scheduled:
                return
            self._progress_scheduled = True
        try:
            self._loop.call_soon_threadsafe(self._flush_progress)
        except RuntimeError:  # loop closed: the call is over
            with self._progress_lock:
                self._progress_scheduled = False

    def _flush_progress(self) -> None:
        with self._progress_lock:
            value = self._progress_latest
            self._progress_scheduled = False
        cb = self._progress_cb
        if cb is not None:
            cb(value)

    def set_result(self, value: Any) -> None:
        """Set the terminal metadata of a *stream* call (the ``value`` of its
        final ``result``; default ``null``). A sync generator's ``return``
        value does the same; async generators cannot return a value, so they
        call this before finishing."""
        self._return_value = value

    def _on_loop(self) -> bool:
        try:
            return asyncio.get_running_loop() is self._loop
        except RuntimeError:
            return False

    def run(self, coro: Coroutine[Any, Any, T], timeout: float | None = None) -> T:
        """From a *sync* handler thread: run ``coro`` on the session loop and wait."""
        if self._on_loop():
            coro.close()
            raise RuntimeError("ctx.run() is for sync handlers; await the coroutine instead")
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout)


# ------------------------------------------------------------ peer & ops
class _ReplayCache:
    def __init__(self, size: int, ttl: float) -> None:
        self.size = size
        self.ttl = ttl
        self._ids: OrderedDict[str, float] = OrderedDict()

    def seen(self, rid: str) -> bool:
        now = time.monotonic()
        while self._ids:
            _, t = next(iter(self._ids.items()))
            if now - t > self.ttl or len(self._ids) > self.size:
                self._ids.popitem(last=False)
            else:
                break
        return rid in self._ids

    def add(self, rid: str) -> None:
        self._ids[rid] = time.monotonic()
        while len(self._ids) > self.size:
            self._ids.popitem(last=False)


@dataclass
class _Incoming:
    """A call this endpoint executes for a peer."""

    id: str
    method: str
    ctx: RpcContext
    task: asyncio.Task[None] | None = None
    stream: bool = False
    credit: int = 0
    credit_event: asyncio.Event = field(default_factory=asyncio.Event)
    terminal: bool = False
    progress_seq: int = 0
    progress_pending: Any = None
    progress_has_pending: bool = False
    progress_last: float = 0.0
    progress_timer: asyncio.TimerHandle | None = None


@dataclass
class _Outgoing:
    """A call this endpoint made to a peer."""

    id: str
    method: str
    future: asyncio.Future[Any]
    stream: bool = False
    queue: asyncio.Queue[tuple[str, Any]] | None = None
    seq: int = 0
    progress_seq: int = 0
    on_progress: Callable[[Any], Any] | None = None
    terminal: bool = False


@dataclass
class Peer:
    """A frontend page that completed the handshake."""

    id: str
    generation: str
    capabilities: list[str]
    hello_id: str
    connected_at: float = field(default_factory=time.monotonic)
    incoming: dict[str, _Incoming] = field(default_factory=dict[str, _Incoming])
    outgoing: dict[str, _Outgoing] = field(default_factory=dict[str, _Outgoing])
    replay: _ReplayCache = field(default_factory=lambda: _ReplayCache(1024, 60.0))
    alive: bool = True


def _error_payload(err: BaseException) -> dict[str, Any]:
    if isinstance(err, RpcError):
        out: dict[str, Any] = {
            "code": err.code if CODE_RE.fullmatch(err.code) else "INTERNAL_ERROR",
            "message": truncate_u16(err.message, 4096),
        }
        if err.details is not None:
            try:
                check_json(err.details, max_depth=16, safe_integers=True)
                out["details"] = err.details
            except ValidationError:
                pass
        return out
    if isinstance(err, asyncio.CancelledError):
        return {"code": "CANCELLED", "message": "cancelled"}
    # SDK deadlines arrive here as RpcError("TIMEOUT"); a TimeoutError the
    # handler raised itself is an internal failure like any other exception.
    return {"code": "INTERNAL_ERROR", "message": "internal error"}


class RpcStream:
    """Async iterator over a page stream; ``result`` is set when it completes.

    Leaving the loop early does not by itself stop the page (the handle keeps
    the iterator alive): use ``async with`` or call :meth:`aclose`, which
    cancels the stream and frees its slot.
    """

    def __init__(self) -> None:
        self.result: Any = None
        self._gen: AsyncGenerator[Any] | None = None

    def __aiter__(self) -> AsyncIterator[Any]:
        assert self._gen is not None
        return self._gen

    async def aclose(self) -> None:
        """Stop consuming: sends ``cancel`` if the stream is still running."""
        if self._gen is not None:
            await self._gen.aclose()

    async def __aenter__(self) -> RpcStream:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()


# ---------------------------------------------------------------- endpoint
class RpcEndpoint:
    """RPC v1 endpoint for one runtime session (one AsyncClient)."""

    def __init__(
        self,
        client: AsyncClient,
        registry: Registry,
        *,
        limits: RpcLimits | None = None,
        engine: ExecutionEngine | None = None,
    ) -> None:
        self.client = client
        self.registry = registry
        self.limits = limits or RpcLimits()
        self.engine = engine or ExecutionEngine()
        self._own_engine = engine is None
        self.session = "s-" + secrets.token_urlsafe(12)
        self.backend_id = client.extension_id
        self.peers: dict[str, Peer] = {}
        self._ready_waiters: list[asyncio.Future[Peer]] = []
        self._send_queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue(
            self.limits.max_send_queue
        )
        self._sender: asyncio.Task[None] | None = None
        self._inflight = asyncio.Semaphore(16)
        self._tasks: set[asyncio.Task[Any]] = set()
        self._started = False
        self._closed = False
        self._unknown_session_notice: OrderedDict[str, float] = OrderedDict()
        self._notice_times: list[float] = []
        self._prev_on_error: Any = None
        self.stats = {"received": 0, "rejected": 0, "sent": 0, "send_errors": 0}
        self.on_peer: Callable[[Peer, str], None] | None = None
        # Opt-in call observer (debugging tools such as the Explorer's RPC log):
        # called on the loop once per finished call, see _observe. None: no cost.
        self.observer: Callable[[dict[str, Any]], None] | None = None

    def _observe(
        self,
        direction: str,
        kind: str,
        method: str,
        params: Any,
        started: float,
        failure: BaseException | None,
    ) -> None:
        """Report one finished call to ``observer``: ``direction`` "in" (the page
        called Python) or "out" (Python called the page), ``kind`` "request" or
        "notify", the method, the raw ``params`` (may hold secrets: an observer
        must redact before keeping them), ``duration`` in seconds and ``error``
        (None, an RPC error code or the exception type name)."""
        observer = self.observer
        if observer is None:
            return
        error = None
        if failure is not None:
            error = failure.code if isinstance(failure, RpcError) else type(failure).__name__
        record = {
            "direction": direction,
            "kind": kind,
            "method": method,
            "params": params,
            "duration": time.monotonic() - started if started else 0.0,
            "error": error,
        }
        try:
            observer(record)
        except Exception:
            log.exception("RPC observer failed")

    # --------------------------------------------------------- lifecycle
    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._sub = self.client.events.on(RPC_EVENT, self._on_event, queue_size=self.limits.inbox)
        self._sub_disc = self.client.events.on("appClientDisconnect", self._on_app_disconnect)
        self._sender = asyncio.get_running_loop().create_task(self._send_loop())
        self._prev_on_error = self.client.events.on_error
        self.client.events.on_error = self._on_event_error

    def _on_event_error(self, sub: Any, err: BaseException) -> None:
        if (
            sub is getattr(self, "_sub", None)
            and isinstance(err, QueueFullError)
            and not self._closed
        ):
            # The inbox overflowed (a flood). Shed load: drop every peer (their
            # calls fail DISCONNECTED, pages re-handshake) and listen again.
            log.error(
                "RPC inbox overflowed (%s); peers dropped, inbox re-opened", type(err).__name__
            )
            for peer in list(self.peers.values()):
                self._drop_peer(peer, "DISCONNECTED")
            self._sub = self.client.events.on(
                RPC_EVENT, self._on_event, queue_size=self.limits.inbox
            )
        prev = self._prev_on_error
        if prev is not None:
            prev(sub, err)

    async def close(self, reason: str = "backend closing") -> list[str]:
        """Send bye to every peer, cancel work, fail calls. Returns still-running
        sync handler labels (uncooperative)."""
        if self._closed:
            return []
        self._closed = True
        for peer in list(self.peers.values()):
            if not self.client.closed:
                self._enqueue(peer, "bye", secrets.token_hex(8), {"reason": reason})
            self._drop_peer(peer, "DISCONNECTED")
        if self._sender is not None:
            try:
                self._send_queue.put_nowait(None)
            except asyncio.QueueFull:
                self._sender.cancel()
            await asyncio.wait({self._sender}, timeout=2.0)
            if not self._sender.done():
                self._sender.cancel()
        grace = self.client.limits.shutdown_grace
        tasks = [t for t in self._tasks if not t.done()]
        for t in tasks:
            t.cancel()
        stuck: list[str] = []
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=grace)
            stuck = sorted(t.get_name() for t in pending)
            if stuck:
                log.warning("RPC handlers ignored cancellation at close: %s", stuck)
        if self._started:
            self._sub.unsubscribe()
            self._sub_disc.unsubscribe()
        if self._own_engine:
            stuck += await self.engine.shutdown(grace)
        return stuck

    def _spawn(self, coro: Coroutine[Any, Any, Any], name: str | None = None) -> asyncio.Task[Any]:
        task = asyncio.get_running_loop().create_task(coro, name=name)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    # ------------------------------------------------------------ sending
    def _envelope(
        self, peer: Peer | None, kind: str, rid: str, to: str, generation: str | None
    ) -> dict[str, Any]:
        return {
            "v": 1,
            "kind": kind,
            "session": self.session,
            "generation": generation
            if generation is not None
            else (peer.generation if peer else None),
            "from": self.backend_id,
            "to": to,
            "id": rid,
        }

    def _enqueue(
        self,
        peer: Peer | None,
        kind: str,
        rid: str,
        fields: dict[str, Any],
        *,
        to: str | None = None,
        generation: str | None = None,
    ) -> None:
        target = to if to is not None else (peer.id if peer else "")
        msg = {**self._envelope(peer, kind, rid, target, generation), **fields}
        try:
            self._send_queue.put_nowait(msg)
        except asyncio.QueueFull:
            log.error(
                "RPC send queue full (%d); dropping peer %s", self.limits.max_send_queue, target
            )
            if peer is not None:
                self._drop_peer(peer, "DISCONNECTED")

    async def _send_loop(self) -> None:
        while True:
            msg = await self._send_queue.get()
            if msg is None:
                return
            await self._inflight.acquire()
            self._spawn(self._send_one(msg))

    async def _send_one(self, msg: dict[str, Any]) -> None:
        try:
            await self.client.app.broadcast(RPC_EVENT, msg)
            self.stats["sent"] += 1
        except Exception as e:
            self.stats["send_errors"] += 1
            log.error("RPC send of %s failed: %s", msg.get("kind"), type(e).__name__)
            kind = msg.get("kind")
            if kind == "chunk":
                # The stream has a gap now: end it here (once) and stop the producer.
                peer = self.peers.get(msg.get("to", ""))
                inc = peer.incoming.get(msg.get("id", "")) if peer else None
                if inc is not None and not inc.terminal:
                    inc.terminal = True
                    inc.ctx._cancel()  # pyright: ignore[reportPrivateUsage]
                    if inc.task is not None:
                        inc.task.cancel()
            if kind in ("result", "chunk"):
                # Tell the caller instead of letting it wait for its deadline. A
                # failed progress message is not worth failing the call over.
                fail = {
                    **{k: msg[k] for k in ("v", "session", "generation", "from", "to", "id")},
                    "kind": "error",
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": f"could not deliver {kind}: {type(e).__name__}",
                    },
                }
                with contextlib.suppress(Exception):
                    await self.client.app.broadcast(RPC_EVENT, fail)
        finally:
            self._inflight.release()

    # ---------------------------------------------------------- receiving
    async def _on_app_disconnect(self, ev: Event) -> None:
        if ev.data == 0:
            for peer in list(self.peers.values()):
                self._drop_peer(peer, "DISCONNECTED")

    async def _on_event(self, ev: Event) -> None:
        self.stats["received"] += 1
        if self._closed:
            # close() has started: no new peers (a late hello retry) and no work.
            self.stats["rejected"] += 1
            return
        try:
            msg = validate_message(ev.data, self.limits)
        except ValidationError as e:
            self.stats["rejected"] += 1
            log.debug("rejected rpc message: %s", redact_reason(e))
            return
        if msg["to"] != self.backend_id:
            self.stats["rejected"] += 1
            return
        kind = msg["kind"]
        if kind == "hello":
            self._on_hello(msg)
            return
        peer = self.peers.get(msg["from"])
        if peer is None or msg["session"] != self.session or msg["generation"] != peer.generation:
            self.stats["rejected"] += 1
            self._notice_unknown_session(msg)
            return
        handler = {
            "request": self._on_request,
            "notify": self._on_notify,
            "discover": self._on_discover,
            "cancel": self._on_cancel,
            "credit": self._on_credit,
            "result": self._on_terminal,
            "error": self._on_terminal,
            "chunk": self._on_chunk,
            "progress": self._on_progress,
            "bye": self._on_bye,
            "welcome": self._on_stray,
        }[kind]
        handler(peer, msg)

    def _notice_unknown_session(self, msg: dict[str, Any]) -> None:
        # A page from before a backend restart: tell it once (per 5 s) to re-handshake.
        now = time.monotonic()
        if now - self._unknown_session_notice.get(msg["from"], 0.0) < 5.0:
            return
        self._notice_times = [t for t in self._notice_times if now - t < 1.0]
        if len(self._notice_times) >= 20:
            return  # global cap: a flood of forged ids cannot amplify into broadcasts
        self._notice_times.append(now)
        self._unknown_session_notice[msg["from"]] = now
        self._unknown_session_notice.move_to_end(msg["from"])
        while len(self._unknown_session_notice) > 256:
            self._unknown_session_notice.popitem(last=False)
        self._enqueue(
            None,
            "bye",
            secrets.token_hex(8),
            {"reason": "unknown session"},
            to=msg["from"],
            generation=msg.get("generation") or "none",
        )

    def _on_stray(self, peer: Peer, msg: dict[str, Any]) -> None:
        self.stats["rejected"] += 1

    def _on_hello(self, msg: dict[str, Any]) -> None:
        pid = msg["from"]
        existing = self.peers.get(pid)
        if existing is not None and existing.hello_id == msg["id"]:
            # Retried hello: answer idempotently, replay nothing.
            self._enqueue(existing, "welcome", msg["id"], {"capabilities": list(CAPABILITIES)})
            return
        if existing is not None:
            self._drop_peer(existing, "DISCONNECTED")
        if len(self.peers) >= self.limits.max_peers:
            idle = [p for p in self.peers.values() if not p.incoming and not p.outgoing]
            if idle:
                oldest = min(idle, key=lambda p: p.connected_at)
                log.warning("peer limit reached; evicting idle peer %s", oldest.id)
                self._enqueue(oldest, "bye", secrets.token_hex(8), {"reason": "evicted"})
                self._drop_peer(oldest, "DISCONNECTED")
            else:
                log.warning("rejecting hello: %d busy peers connected", len(self.peers))
                self._enqueue(
                    None,
                    "bye",
                    secrets.token_hex(8),
                    {"reason": "too many peers"},
                    to=pid,
                    generation="none",
                )
                return
        peer = Peer(pid, "g-" + secrets.token_urlsafe(9), list(msg["capabilities"]), msg["id"])
        peer.replay = _ReplayCache(self.limits.replay_size, self.limits.replay_ttl)
        self.peers[pid] = peer
        self._enqueue(peer, "welcome", msg["id"], {"capabilities": list(CAPABILITIES)})
        for w in self._ready_waiters:
            if not w.done():
                w.set_result(peer)
        self._ready_waiters.clear()
        if self.on_peer:
            self.on_peer(peer, "ready")

    def _on_bye(self, peer: Peer, msg: dict[str, Any]) -> None:
        self._drop_peer(peer, "DISCONNECTED")

    def _drop_peer(self, peer: Peer, code: str) -> None:
        if not peer.alive:
            return
        peer.alive = False
        self.peers.pop(peer.id, None)
        for inc in list(peer.incoming.values()):
            inc.terminal = True
            inc.ctx._cancel()  # pyright: ignore[reportPrivateUsage]
            if inc.task is not None:
                inc.task.cancel()
        for out in list(peer.outgoing.values()):
            self._fail_outgoing(out, RpcError(code, "peer disconnected"))
        peer.incoming.clear()
        peer.outgoing.clear()
        if self.on_peer:
            self.on_peer(peer, "gone")

    # ----------------------------------------------- incoming: execution
    def _admit(self, peer: Peer, msg: dict[str, Any], reply: bool) -> bool:
        rid = msg["id"]
        if rid in peer.incoming or peer.replay.seen(rid):
            log.debug("duplicate request id ignored")
            self.stats["rejected"] += 1
            return False
        if len(peer.incoming) >= self.limits.max_active_per_peer:
            if reply:
                self._enqueue(
                    peer,
                    "error",
                    rid,
                    {"error": {"code": "BUSY", "message": "too many active calls"}},
                )
            peer.replay.add(rid)
            return False
        return True

    def _on_request(self, peer: Peer, msg: dict[str, Any]) -> None:
        if not self._admit(peer, msg, reply=True):
            return
        ctx = RpcContext(self, peer.id, msg["id"], msg["method"], asyncio.get_running_loop())
        inc = _Incoming(
            msg["id"], msg["method"], ctx, stream=msg["stream"], credit=msg.get("credit", 0)
        )
        peer.incoming[inc.id] = inc
        ctx._progress_cb = lambda v: self._progress_out(peer, inc, v)  # pyright: ignore[reportPrivateUsage]
        inc.task = self._spawn(
            self._execute(peer, inc, msg), name=f"rpc:{peer.id}:{inc.id}:{msg['method']}"
        )

    def _on_notify(self, peer: Peer, msg: dict[str, Any]) -> None:
        if not self._admit(peer, msg, reply=False):
            return
        ctx = RpcContext(self, peer.id, msg["id"], msg["method"], asyncio.get_running_loop())
        inc = _Incoming(msg["id"], msg["method"], ctx)
        peer.incoming[inc.id] = inc
        inc.task = self._spawn(
            self._execute(peer, inc, msg, reply=False),
            name=f"rpc-notify:{peer.id}:{inc.id}:{msg['method']}",
        )

    def _on_discover(self, peer: Peer, msg: dict[str, Any]) -> None:
        if not self._admit(peer, msg, reply=True):
            return
        peer.replay.add(msg["id"])
        value = [m.to_json() for m in self.registry.discover()]
        self._enqueue(peer, "result", msg["id"], {"value": value})

    async def _execute(
        self, peer: Peer, inc: _Incoming, msg: dict[str, Any], reply: bool = True
    ) -> None:
        started = time.monotonic() if self.observer is not None else 0.0
        failure: BaseException | None = None
        try:
            method = self.registry.get(msg["method"])
            if method is None:
                raise RpcError("METHOD_NOT_FOUND", f"no method {msg['method']!r}")
            if method.stream != inc.stream and reply:
                raise RpcError("UNSUPPORTED", "stream mode does not match the registration")
            if method.stream and not reply:
                raise RpcError("UNSUPPORTED", "a stream method cannot be notified")
            kwargs = self.registry.bind(method, msg.get("params"))
            if method.accepts_ctx:
                kwargs["ctx"] = inc.ctx
            timeout = method.timeout or self.limits.call_timeout
            if inc.stream:
                item_timeout = method.timeout or self.limits.stream_idle_timeout
                await self._run_stream(peer, inc, method, kwargs, item_timeout)
            else:
                label = f"{peer.id}:{inc.id}:{method.name}"
                deadline = asyncio.timeout(timeout)
                try:
                    async with deadline:
                        value = await self.engine.call(label, method.fn, kwargs)
                except TimeoutError:
                    if not deadline.expired():
                        raise  # the handler's own TimeoutError, not our deadline
                    inc.ctx._cancel()  # pyright: ignore[reportPrivateUsage]
                    raise RpcError(
                        "TIMEOUT", f"handler did not finish within {timeout:g}s"
                    ) from None
                if reply:
                    self._send_result(peer, inc, value)
        except asyncio.CancelledError:
            failure = RpcError("CANCELLED", "cancelled")
            if reply and not inc.terminal and peer.alive:
                self._send_terminal_error(peer, inc, failure)
        except BaseException as e:
            failure = e
            if not isinstance(e, RpcError):
                log.exception("RPC handler %s raised", msg["method"])
            if reply and not inc.terminal and peer.alive:
                self._send_terminal_error(peer, inc, e)
            elif not reply and not isinstance(e, RpcError):
                pass
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
        finally:
            inc.terminal = True
            if inc.progress_timer is not None:
                inc.progress_timer.cancel()
            peer.incoming.pop(inc.id, None)
            peer.replay.add(inc.id)
            if self.observer is not None:
                kind = "request" if reply else "notify"
                self._observe("in", kind, msg["method"], msg.get("params"), started, failure)

    def _send_result(self, peer: Peer, inc: _Incoming, value: Any) -> None:
        if inc.terminal or not peer.alive:
            return
        try:
            check_json(value, max_depth=self.limits.max_json_depth, safe_integers=True)
        except ValidationError as e:
            raise RpcError("INTERNAL_ERROR", f"result is not JSON: {e}") from None
        if len(dumps(value).encode()) > self.limits.max_message_bytes - 1024:
            raise RpcError(
                "INTERNAL_ERROR",
                f"result exceeds the {self.limits.max_message_bytes}-byte RPC limit",
            )
        self._final_progress(peer, inc)
        inc.terminal = True
        self._enqueue(peer, "result", inc.id, {"value": value})

    def _final_progress(self, peer: Peer, inc: _Incoming) -> None:
        """Coalescing may hold back the latest progress; deliver it before the
        terminal message instead of dropping it."""
        if inc.progress_timer is not None:
            inc.progress_timer.cancel()
            inc.progress_timer = None
        if inc.progress_has_pending:
            self._flush_progress(peer, inc)

    def _send_terminal_error(self, peer: Peer, inc: _Incoming, err: BaseException) -> None:
        if inc.terminal:
            return
        self._final_progress(peer, inc)
        inc.terminal = True
        self._enqueue(peer, "error", inc.id, {"error": _error_payload(err)})

    async def _run_stream(
        self,
        peer: Peer,
        inc: _Incoming,
        method: _Method,
        kwargs: dict[str, Any],
        item_timeout: float,
    ) -> None:
        """Pull items from the handler and send them as credit allows.

        Producing each item is bounded by ``item_timeout`` (the method's
        ``timeout`` or ``stream_idle_timeout``); waiting for consumer credit is
        bounded by ``stream_idle_timeout``.
        """
        label = f"{peer.id}:{inc.id}:{method.name}"
        it = self.engine.iterate(label, method.fn, kwargs, inc.ctx)
        seq = 0
        try:
            while True:
                try:
                    item = await asyncio.wait_for(anext(it), item_timeout)
                except StopAsyncIteration:
                    break
                except TimeoutError:
                    inc.ctx._cancel()  # pyright: ignore[reportPrivateUsage]
                    raise RpcError(
                        "TIMEOUT", f"stream produced no item within {item_timeout:g}s"
                    ) from None
                try:
                    check_json(item, max_depth=self.limits.max_json_depth, safe_integers=True)
                except ValidationError as e:
                    raise RpcError("INTERNAL_ERROR", f"stream item is not JSON: {e}") from None
                if len(dumps(item).encode()) > self.limits.max_chunk_bytes:
                    raise RpcError("STREAM_OVERFLOW", "stream item exceeds max chunk size")
                while inc.credit <= 0:
                    inc.credit_event.clear()
                    try:
                        await asyncio.wait_for(
                            inc.credit_event.wait(), self.limits.stream_idle_timeout
                        )
                    except TimeoutError:
                        raise RpcError("TIMEOUT", "consumer granted no credit") from None
                if inc.terminal or not peer.alive:
                    return
                inc.credit -= 1
                self._enqueue(peer, "chunk", inc.id, {"seq": seq, "value": item})
                seq += 1
        finally:
            aclose = getattr(it, "aclose", None)
            if aclose is not None:
                with contextlib.suppress(BaseException):
                    await aclose()
        self._send_result(peer, inc, inc.ctx._return_value)  # pyright: ignore[reportPrivateUsage]

    def _on_credit(self, peer: Peer, msg: dict[str, Any]) -> None:
        inc = peer.incoming.get(msg["id"])
        if inc is None or not inc.stream:
            return
        inc.credit = min(self.limits.max_credit, inc.credit + msg["count"])
        inc.credit_event.set()

    def _on_cancel(self, peer: Peer, msg: dict[str, Any]) -> None:
        inc = peer.incoming.get(msg["id"])
        if inc is None:
            return
        inc.ctx._cancel()  # pyright: ignore[reportPrivateUsage]
        if inc.task is not None and not inc.task.done():
            inc.task.cancel()

    def _progress_out(self, peer: Peer, inc: _Incoming, value: Any) -> None:
        if inc.terminal or not peer.alive:
            return
        try:
            check_json(value, max_depth=8, safe_integers=True)
        except ValidationError:
            log.warning("progress value is not JSON; dropped")
            return
        interval = 1.0 / self.limits.progress_per_second
        now = time.monotonic()
        inc.progress_pending = value
        inc.progress_has_pending = True
        if now - inc.progress_last >= interval:
            self._flush_progress(peer, inc)
        elif inc.progress_timer is None:
            delay = interval - (now - inc.progress_last)
            inc.progress_timer = asyncio.get_running_loop().call_later(
                delay, self._flush_progress, peer, inc
            )

    def _flush_progress(self, peer: Peer, inc: _Incoming) -> None:
        inc.progress_timer = None
        if inc.terminal or not inc.progress_has_pending or not peer.alive:
            return
        inc.progress_has_pending = False
        inc.progress_last = time.monotonic()
        self._enqueue(
            peer, "progress", inc.id, {"seq": inc.progress_seq, "value": inc.progress_pending}
        )
        inc.progress_seq += 1

    # ------------------------------------------------ outgoing: reverse
    def ready_peers(self) -> list[str]:
        return [p.id for p in self.peers.values() if p.alive]

    async def wait_for_peer(self, timeout: float | None = None) -> str:
        if self.peers:
            return next(iter(self.peers))
        fut: asyncio.Future[Peer] = asyncio.get_running_loop().create_future()
        self._ready_waiters.append(fut)
        try:
            peer = await asyncio.wait_for(fut, timeout or self.limits.handshake_timeout)
        finally:
            with contextlib.suppress(ValueError):
                self._ready_waiters.remove(fut)
        return peer.id

    def _pick(self, peer: str | None) -> Peer:
        if peer is not None:
            p = self.peers.get(peer)
            if p is None:
                raise RpcError("DISCONNECTED", f"peer {peer!r} is not connected")
            return p
        alive = list(self.peers.values())
        if len(alive) == 1:
            return alive[0]
        if not alive:
            raise RpcError("DISCONNECTED", "no frontend peer is connected")
        raise UnsupportedError("several frontend peers are connected; pass peer=")

    def _new_outgoing(
        self, p: Peer, method: str, stream: bool, on_progress: Callable[[Any], Any] | None
    ) -> _Outgoing:
        if len(p.outgoing) >= self.limits.max_pending_calls:
            raise RpcError("BUSY", "too many pending calls to this peer")
        if not NAME_RE.fullmatch(method):
            raise ValidationError(f"invalid method name {method!r}")
        out = _Outgoing(
            "r-" + secrets.token_urlsafe(12),
            method,
            asyncio.get_running_loop().create_future(),
            stream=stream,
            queue=asyncio.Queue() if stream else None,
            on_progress=on_progress,
        )
        out.future.add_done_callback(lambda f: f.cancelled() or f.exception())
        p.outgoing[out.id] = out
        return out

    async def invoke(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        peer: str | None = None,
        timeout: float | None = None,
        on_progress: Callable[[Any], Any] | None = None,
    ) -> Any:
        """Call a function the frontend registered with ``backend.register``."""
        p = self._pick(peer)
        payload = None if params is None else dict(params)
        check_json(payload, max_depth=self.limits.max_json_depth, safe_integers=True)
        out = self._new_outgoing(p, method, False, on_progress)
        self._enqueue(p, "request", out.id, {"method": method, "params": payload, "stream": False})
        started = time.monotonic() if self.observer is not None else 0.0
        failure: BaseException | None = None
        try:
            return await asyncio.wait_for(
                asyncio.shield(out.future), timeout or self.limits.call_timeout
            )
        except TimeoutError:
            self._cancel_outgoing(p, out, "timeout")
            failure = RpcError("TIMEOUT", f"frontend call {method} timed out")
            raise failure from None
        except asyncio.CancelledError as e:
            failure = e
            self._cancel_outgoing(p, out, "cancelled")
            raise
        except BaseException as e:
            failure = e
            raise
        finally:
            p.outgoing.pop(out.id, None)
            if self.observer is not None:
                self._observe("out", "request", method, payload, started, failure)

    async def notify(
        self, method: str, params: Mapping[str, Any] | None = None, *, peer: str | None = None
    ) -> None:
        p = self._pick(peer)
        payload = None if params is None else dict(params)
        check_json(payload, max_depth=self.limits.max_json_depth, safe_integers=True)
        if not NAME_RE.fullmatch(method):
            raise ValidationError(f"invalid method name {method!r}")
        self._enqueue(
            p, "notify", "n-" + secrets.token_urlsafe(12), {"method": method, "params": payload}
        )
        if self.observer is not None:
            self._observe("out", "notify", method, payload, 0.0, None)

    async def discover(
        self, *, peer: str | None = None, timeout: float | None = None
    ) -> list[dict[str, Any]]:
        p = self._pick(peer)
        out = self._new_outgoing(p, "discover", False, None)
        self._enqueue(p, "discover", out.id, {})
        try:
            return await asyncio.wait_for(
                asyncio.shield(out.future), timeout or self.limits.call_timeout
            )
        except TimeoutError:
            raise RpcError("TIMEOUT", "discover timed out") from None
        finally:
            p.outgoing.pop(out.id, None)

    def stream(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        peer: str | None = None,
        timeout: float | None = None,
    ) -> RpcStream:
        """Consume a stream the frontend registered (``register(name, fn,
        {stream: true})``). After the ``async for`` loop ends, ``.result`` holds
        the terminal ``result`` value (always ``None`` for page streams today).
        Use ``async with app.frontend.stream(...) as s`` (or ``await
        s.aclose()``) when the loop may be left early."""
        handle = RpcStream()
        handle._gen = self._stream_gen(handle, method, params, peer, timeout)  # pyright: ignore[reportPrivateUsage]
        return handle

    async def _stream_gen(
        self,
        handle: RpcStream,
        method: str,
        params: Mapping[str, Any] | None,
        peer: str | None,
        timeout: float | None,
    ) -> AsyncGenerator[Any]:
        p = self._pick(peer)
        payload = None if params is None else dict(params)
        check_json(payload, max_depth=self.limits.max_json_depth, safe_integers=True)
        out = self._new_outgoing(p, method, True, None)
        self._enqueue(
            p,
            "request",
            out.id,
            {
                "method": method,
                "params": payload,
                "stream": True,
                "credit": self.limits.initial_credit,
            },
        )
        idle = timeout or self.limits.stream_idle_timeout
        assert out.queue is not None
        batch = max(1, self.limits.initial_credit // 2)
        consumed = 0
        try:
            while True:
                try:
                    kind, value = await asyncio.wait_for(out.queue.get(), idle)
                except TimeoutError:
                    self._cancel_outgoing(p, out, "idle timeout")
                    raise RpcError("TIMEOUT", "stream idle timeout") from None
                if kind == "chunk":
                    yield value
                    consumed += 1
                    if not out.terminal and p.alive and consumed >= batch:
                        self._enqueue(p, "credit", out.id, {"count": consumed})
                        consumed = 0
                    continue
                if kind == "error":
                    raise value
                handle.result = value
                return
        finally:
            if not out.terminal:
                self._cancel_outgoing(p, out, "consumer stopped")
            p.outgoing.pop(out.id, None)

    def _cancel_outgoing(self, p: Peer, out: _Outgoing, reason: str) -> None:
        if out.terminal:
            return
        out.terminal = True
        if p.alive:
            self._enqueue(p, "cancel", out.id, {"reason": reason})

    def _fail_outgoing(self, out: _Outgoing, err: RpcError) -> None:
        if out.terminal and out.future.done():
            return
        out.terminal = True
        if not out.future.done():
            out.future.set_exception(err)
        if out.queue is not None:
            out.queue.put_nowait(("error", err))

    def _on_terminal(self, peer: Peer, msg: dict[str, Any]) -> None:
        out = peer.outgoing.get(msg["id"])
        if out is None or out.terminal:
            return  # late or duplicate terminal: first one wins
        out.terminal = True
        if msg["kind"] == "result":
            if not out.future.done():
                out.future.set_result(msg["value"])
            if out.queue is not None:
                out.queue.put_nowait(("result", msg["value"]))
        else:
            e = msg["error"]
            err = RpcError(e["code"], e["message"], e.get("details"))
            if not out.future.done():
                out.future.set_exception(err)
            if out.queue is not None:
                out.queue.put_nowait(("error", err))

    def _on_chunk(self, peer: Peer, msg: dict[str, Any]) -> None:
        out = peer.outgoing.get(msg["id"])
        if out is None or out.terminal:
            return
        if not out.stream or msg["seq"] != out.seq:
            self._fail_outgoing(out, RpcError("PROTOCOL_ERROR", "chunk sequence violated"))
            self._enqueue(peer, "cancel", out.id, {"reason": "protocol error"})
            return
        out.seq += 1
        assert out.queue is not None
        if out.queue.qsize() >= self.limits.max_credit:
            self._fail_outgoing(out, RpcError("STREAM_OVERFLOW", "peer ignored credit"))
            self._enqueue(peer, "cancel", out.id, {"reason": "overflow"})
            return
        out.queue.put_nowait(("chunk", msg["value"]))

    def _on_progress(self, peer: Peer, msg: dict[str, Any]) -> None:
        out = peer.outgoing.get(msg["id"])
        # Progress is advisory and coalesced: a gap (a lost or skipped update)
        # is tolerated; only stale or duplicate sequence numbers are ignored.
        if out is None or out.terminal or msg["seq"] < out.progress_seq:
            return
        out.progress_seq = msg["seq"] + 1
        if out.on_progress is not None:
            try:
                out.on_progress(msg["value"])
            except Exception:
                log.exception("progress callback failed")

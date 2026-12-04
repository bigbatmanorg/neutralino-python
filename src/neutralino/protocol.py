"""Native wire codec and credential parsing (no I/O, no process logic).

The shapes implemented here were captured from the pinned runtime; see
``decisions/ADR-002-native-wire-envelope.md`` and
``decisions/ADR-003-credentials-and-bootstrap.md``.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, cast

from .errors import CredentialsError, NativeError, ProtocolError, ValidationError
from .types import UNSET, Credentials, Unset

__all__ = [
    "EXTENSION_ID_RE",
    "MAX_CREDENTIALS_BYTES",
    "NativeEvent",
    "NativeResponse",
    "build_connect_url",
    "check_json",
    "decode_frame",
    "decode_result",
    "dumps",
    "encode_request",
    "parse_auth_file",
    "parse_stdin_bootstrap",
]

MAX_CREDENTIALS_BYTES: Final = 64 * 1024
EXTENSION_ID_RE: Final = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")
# The runtime extracts query values with [\w.\-_]+; anything else would be cut.
_TOKEN_RE: Final = re.compile(r"^[A-Za-z0-9_.\-]{1,512}$")
_METHOD_RE: Final = re.compile(r"^[A-Za-z][A-Za-z0-9]*\.[A-Za-z][A-Za-z0-9_]*$")
_INT64_MIN: Final = -(2**63)
_UINT64_MAX: Final = 2**64 - 1


@dataclass(frozen=True, slots=True)
class NativeResponse:
    """A response frame: ``{"id", "method", "data"}``."""

    id: str
    method: str | None
    data: Any


@dataclass(frozen=True, slots=True)
class NativeEvent:
    """An event frame: ``{"event", "data"}``."""

    event: str
    data: Any


def check_json(value: Any, *, max_depth: int, path: str = "$", safe_integers: bool = False) -> None:
    """Validate that ``value`` is plain JSON within bounds.

    Rejects non-finite floats, non-string keys, non-JSON objects (no implicit
    ``default=`` serialisation), excessive depth and out-of-range integers.
    ``safe_integers`` restricts integers to +-(2**53-1) for values that must
    survive JavaScript numbers (SDK RPC).
    """
    stack: list[tuple[Any, str, int]] = [(value, path, 0)]
    while stack:
        v, p, depth = stack.pop()
        if depth > max_depth:
            raise ValidationError(f"JSON nesting deeper than {max_depth} at {p}")
        if v is None or isinstance(v, (bool, str)):
            continue
        if isinstance(v, int):
            if safe_integers and not -(2**53 - 1) <= v <= 2**53 - 1:
                raise ValidationError(f"integer outside JavaScript safe range at {p}")
            if not _INT64_MIN <= v <= _UINT64_MAX:
                raise ValidationError(f"integer outside 64-bit range at {p}")
            continue
        if isinstance(v, float):
            if not math.isfinite(v):
                raise ValidationError(f"non-finite number at {p}")
            if safe_integers and v.is_integer() and abs(v) > 2**53 - 1:
                # JavaScript sees 1e20 as an (unsafe) integer: same verdict as the companion.
                raise ValidationError(f"integral number outside JavaScript safe range at {p}")
            continue
        if isinstance(v, Mapping):
            for k, item in cast("Mapping[object, Any]", v).items():
                if not isinstance(k, str):
                    raise ValidationError(f"non-string object key at {p}")
                stack.append((item, f"{p}.{k}", depth + 1))
            continue
        if isinstance(v, (list, tuple)):
            for i, item in enumerate(cast("Sequence[Any]", v)):
                stack.append((item, f"{p}[{i}]", depth + 1))
            continue
        raise ValidationError(f"value of type {type(v).__name__} is not JSON at {p}")


def _to_plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {k: _to_plain(v) for k, v in value.items()}  # type: ignore[misc]
    if isinstance(value, (list, tuple)):
        return [_to_plain(v) for v in value]  # type: ignore[misc]
    return value


def dumps(value: Any) -> str:
    """Serialise validated JSON compactly as UTF-8-safe text."""
    return json.dumps(_to_plain(value), ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def encode_request(
    request_id: str,
    method: str,
    access_token: str,
    data: Any | Unset = UNSET,
    *,
    max_depth: int = 64,
    max_bytes: int | None = None,
) -> str:
    """Build a native request frame. ``UNSET`` data omits the ``data`` field.

    The frame and ``access_token`` are secrets: a rejected request raises its
    :class:`ValidationError` without the frames that hold them (crash reporters
    that capture traceback locals would otherwise record the token).
    """
    try:
        return _encode_request(request_id, method, access_token, data, max_depth, max_bytes)
    except ValidationError as e:
        del access_token  # this frame stays in the traceback
        raise e.with_traceback(None) from None


def _encode_request(
    request_id: str,
    method: str,
    access_token: str,
    data: Any | Unset,
    max_depth: int,
    max_bytes: int | None,
) -> str:
    if not _METHOD_RE.fullmatch(method):
        raise ValidationError(f"invalid native method name {method!r}")
    msg: dict[str, Any] = {"id": request_id, "method": method, "accessToken": access_token}
    if data is not UNSET:
        check_json(data, max_depth=max_depth, path="data")
        msg["data"] = data
    text = dumps(msg)
    try:
        size = len(text.encode())
    except UnicodeEncodeError:
        raise ValidationError(
            f"request for {method} contains a string that is not valid Unicode "
            "(lone surrogate, e.g. an undecodable file name); pass str values only"
        ) from None
    if max_bytes is not None and size > max_bytes:
        raise ValidationError(
            f"request for {method} is {size} bytes, above the {max_bytes}-byte "
            "message limit (raise Limits.max_message_bytes or use a streaming API)"
        )
    return text


class FrameTooDeepError(ProtocolError):
    """A frame's ``data`` nests deeper than the configured limit (or than the
    decoder can handle at all).

    The runtime relays page-originated event data verbatim, so such a frame is
    dropped (and counted) instead of failing the whole session. For a response
    whose envelope could still be read, ``request_id``/``method`` identify the
    call so it can be failed instead of waiting for its timeout."""

    def __init__(
        self, message: str, *, request_id: str | None = None, method: str | None = None
    ) -> None:
        super().__init__(message)
        self.request_id = request_id
        self.method = method


class _DuplicateKeyError(Exception):
    pass


class _NonFiniteError(Exception):
    pass


def _reject_constant(name: str) -> Any:
    raise _NonFiniteError(name)


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise _DuplicateKeyError
    return obj


def _check_incoming(value: Any, max_depth: int) -> str | None:
    """Return why decoded ``value`` is not native-producible JSON, or None.

    ``"depth"`` means only the nesting bound was exceeded (same semantics as
    :func:`check_json` on outgoing data). Messages never contain payload text.
    """
    if not isinstance(value, (dict, list)):
        return _check_scalar(value)
    stack: list[tuple[Any, int]] = [(value, 0)]
    too_deep = False
    while stack:
        container, depth = stack.pop()
        items: Collection[Any] = (
            cast("dict[str, Any]", container).values()
            if isinstance(container, dict)
            else cast("list[Any]", container)
        )
        if depth >= max_depth and items:
            too_deep = True
            continue
        for item in items:
            cls: Any = item.__class__  # exact types: json.loads yields no subclasses
            if cls is dict or cls is list:
                stack.append((item, depth + 1))
            elif cls is int or cls is float:
                problem = _check_scalar(item)
                if problem is not None:
                    return problem
    return "depth" if too_deep else None


def _check_scalar(v: Any) -> str | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int) and not _INT64_MIN <= v <= _UINT64_MAX:
        return "an integer outside the 64-bit range"
    if isinstance(v, float) and not math.isfinite(v):
        return "a non-finite number"
    return None


def decode_frame(text: str, *, max_depth: int = 64) -> NativeResponse | NativeEvent:
    """Classify one incoming text frame. Raises ProtocolError on anything else.

    The pinned runtime serialises every frame with nlohmann::json, which never
    emits NaN/Infinity, duplicate object keys or integers outside
    int64/uint64, and always echoes ``method`` in a response. Frames that break
    those rules raise :class:`ProtocolError` (the transport treats it as fatal).
    ``data`` nested deeper than ``max_depth`` (checked like outgoing data with
    :func:`check_json`) raises :class:`FrameTooDeepError` (the transport drops
    the frame). Valid values, including the full native integer range, are
    returned unchanged.
    """
    try:
        parsed: Any = json.loads(
            text, parse_constant=_reject_constant, object_pairs_hook=_no_duplicate_keys
        )
    except json.JSONDecodeError as e:
        raise ProtocolError(f"runtime sent invalid JSON: {e.msg}") from None
    except RecursionError:
        raise FrameTooDeepError("runtime frame is nested too deeply to decode") from None
    except _NonFiniteError:
        raise ProtocolError("runtime sent a non-finite number (NaN/Infinity)") from None
    except _DuplicateKeyError:
        raise ProtocolError("runtime sent an object with duplicate keys") from None
    except ValueError:  # int() digit limit (sys.set_int_max_str_digits)
        raise ProtocolError("runtime sent a number literal too long to decode") from None
    if not isinstance(parsed, dict):
        raise ProtocolError("runtime frame is not a JSON object")
    msg = cast("dict[str, Any]", parsed)
    if "id" in msg:
        rid = msg.get("id")
        if not isinstance(rid, str):
            raise ProtocolError("runtime response id is not a string")
        method = msg.get("method")
        if method is not None and not isinstance(method, str):
            raise ProtocolError("runtime response method is not a string")
        data = msg.get("data")
        _raise_for_data(data, max_depth, rid, method)
        return NativeResponse(rid, method, data)
    if "event" in msg:
        name = msg["event"]
        if not isinstance(name, str):
            raise ProtocolError("runtime event name is not a string")
        data = msg.get("data")
        _raise_for_data(data, max_depth, None, None)
        return NativeEvent(name, data)
    raise ProtocolError("runtime frame is neither a response nor an event")


def _raise_for_data(data: Any, max_depth: int, rid: str | None, method: str | None) -> None:
    problem = _check_incoming(data, max_depth)
    if problem is None:
        return
    if problem == "depth":
        raise FrameTooDeepError(
            f"runtime frame data nests deeper than {max_depth} (Limits.max_json_depth)",
            request_id=rid,
            method=method,
        )
    raise ProtocolError(f"runtime sent {problem}")


def decode_result(response: NativeResponse, *, request_id: str | None = None) -> Any:
    """Turn a response payload into a value or raise :class:`NativeError`.

    error present -> NativeError (error wins over a returnValue in the same
    payload); success true -> ``returnValue`` when present, else ``None``;
    anything else -> ProtocolError.
    """
    raw: Any = response.data
    if isinstance(raw, dict):
        data = cast("dict[str, Any]", raw)
        err = data.get("error")
        if err is not None:
            if isinstance(err, dict):
                err = cast("dict[str, Any]", err)
                code = err.get("code")
                message = err.get("message")
                details = {k: v for k, v in err.items() if k not in {"code", "message"}}
                return_raise = NativeError(
                    code if isinstance(code, str) else "NE_UNKNOWN",
                    message if isinstance(message, str) else "",
                    method=response.method,
                    request_id=request_id or response.id,
                    details=details or None,
                )
            else:
                return_raise = NativeError(
                    "NE_UNKNOWN",
                    str(err),
                    method=response.method,
                    request_id=request_id or response.id,
                )
            raise return_raise
        if data.get("success") is True:
            return data.get("returnValue")
    try:
        excerpt = dumps(raw)[:200]
    except (TypeError, ValueError):
        excerpt = None
    raise ProtocolError(
        f"unrecognised native response for {response.method}: neither error nor success",
        raw=excerpt,
    )


def _parse_credentials_json(raw: str | bytes, source: str) -> dict[str, Any]:
    if isinstance(raw, bytes):
        if len(raw) > MAX_CREDENTIALS_BYTES:
            raise CredentialsError(f"{source} exceeds {MAX_CREDENTIALS_BYTES} bytes")
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise CredentialsError(f"{source} is not valid UTF-8") from None
    if len(raw.encode()) > MAX_CREDENTIALS_BYTES:
        raise CredentialsError(f"{source} exceeds {MAX_CREDENTIALS_BYTES} bytes")
    try:
        obj = json.loads(raw)  # json.loads rejects trailing garbage
    except ValueError:
        raise CredentialsError(f"{source} is not a single valid JSON document") from None
    if not isinstance(obj, dict):
        raise CredentialsError(f"{source} must be a JSON object")
    return obj  # type: ignore[return-value]


def _parse_port(value: Any, source: str) -> int:
    if isinstance(value, bool):
        raise CredentialsError(f"{source}: nlPort must be a number")
    if isinstance(value, int):
        port = value
    elif isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 5:
        port = int(value)
    else:
        raise CredentialsError(f"{source}: nlPort must be an integer or a decimal string")
    if not 1 <= port <= 65535:
        raise CredentialsError(f"{source}: nlPort out of range")
    return port


def _parse_token(obj: dict[str, Any], key: str, source: str) -> str:
    value = obj.get(key)
    if not isinstance(value, str) or not value:
        raise CredentialsError(f"{source}: {key} must be a non-empty string")
    if not _TOKEN_RE.fullmatch(value):
        raise CredentialsError(f"{source}: {key} has unexpected characters")
    return value


def _check_extension_id(ext: str, source: str) -> str:
    if not EXTENSION_ID_RE.fullmatch(ext):
        raise CredentialsError(f"{source}: extension id must match {EXTENSION_ID_RE.pattern}")
    return ext


def parse_stdin_bootstrap(raw: str | bytes) -> Credentials:
    """Parse the JSON the runtime writes to an extension's stdin."""
    src = "stdin bootstrap"
    obj = _parse_credentials_json(raw, src)
    ext = obj.get("nlExtensionId")
    if not isinstance(ext, str):
        raise CredentialsError(f"{src}: nlExtensionId must be a string")
    return Credentials(
        port=_parse_port(obj.get("nlPort"), src),
        token=_parse_token(obj, "nlToken", src),
        connect_token=_parse_token(obj, "nlConnectToken", src),
        extension_id=_check_extension_id(ext, src),
    )


def parse_auth_file(raw: str | bytes, extension_id: str | None = None) -> Credentials:
    """Parse ``.tmp/auth_info.json`` written by ``exportAuthInfo``.

    The file carries no extension id; it comes from the launch configuration.
    """
    src = "auth file"
    obj = _parse_credentials_json(raw, src)
    return Credentials(
        port=_parse_port(obj.get("nlPort"), src),
        token=_parse_token(obj, "nlToken", src),
        connect_token=_parse_token(obj, "nlConnectToken", src),
        extension_id=None if extension_id is None else _check_extension_id(extension_id, src),
    )


def build_connect_url(credentials: Credentials, extension_id: str, host: str = "127.0.0.1") -> str:
    """Build the extension WebSocket URL. The result contains a secret: never log it."""
    if host not in {"127.0.0.1", "localhost"}:
        raise ValidationError("the runtime only admits localhost/127.0.0.1 connections")
    _check_extension_id(extension_id, "connect")
    if not _TOKEN_RE.fullmatch(credentials.connect_token):
        raise CredentialsError("connect token has unexpected characters")
    return (
        f"ws://{host}:{credentials.port}"
        f"?extensionId={extension_id}&connectToken={credentials.connect_token}"
    )


_QUOTED_RE = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")


def redact_reason(reason: object, limit: int = 200) -> str:
    """A validation reason fit for logs: quoted literals (``repr`` of keys and
    values from a peer's payload) become ``'…'`` and the text is bounded."""
    return _QUOTED_RE.sub("'…'", str(reason))[:limit]


def summarize(value: Any, limit: int = 120) -> str:
    """Short, type-only description for diagnostics (never payload contents)."""
    if isinstance(value, Mapping):
        return f"object({len(value)} keys)"  # type: ignore[arg-type]
    if isinstance(value, Sequence) and not isinstance(value, str):
        return f"array({len(value)})"  # type: ignore[arg-type]
    return type(value).__name__[:limit]

"""Exception hierarchy.

Every exception the SDK raises derives from :class:`NeutralinoError`. Errors
that originate in the Neutralino runtime are :class:`NativeError` and keep the
upstream ``code`` and ``message`` unchanged. Messages never contain tokens,
connect tokens or the connection URL.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "CallCancelledError",
    "CallTimeoutError",
    "ConnectionLostError",
    "CredentialsError",
    "NativeError",
    "NeutralinoError",
    "NotReadyError",
    "ProtocolError",
    "QueueFullError",
    "RpcError",
    "RuntimeIntegrityError",
    "StartupError",
    "UnsupportedError",
    "ValidationError",
]


class NeutralinoError(Exception):
    """Base class of every SDK exception."""


class ConnectionLostError(NeutralinoError, ConnectionError):
    """The runtime connection is closed or failed; outstanding calls cannot complete."""


class ProtocolError(NeutralinoError):
    """A frame or message violated the verified wire contract.

    ``raw`` holds a bounded excerpt of the offending payload when one exists
    (runtime responses never contain the access token; ADR-002).
    """

    def __init__(self, message: str, *, raw: str | None = None) -> None:
        super().__init__(message)
        self.raw = raw


class CallTimeoutError(NeutralinoError, TimeoutError):
    """A call did not complete before its deadline.

    The remote side may already have executed it: ``outcome_unknown`` is always
    true for native calls, and the SDK never retries a call automatically.
    """

    def __init__(self, message: str, *, method: str | None = None, request_id: str | None = None):
        super().__init__(message)
        self.method = method
        self.request_id = request_id
        self.outcome_unknown = True


class CallCancelledError(NeutralinoError):
    """Reserved: a call was cancelled locally; the remote outcome is unknown.

    The async API reports cancellation the asyncio way (``asyncio.CancelledError``
    propagates unchanged); RPC cancellation is ``RpcError("CANCELLED")``. Kept
    in the public hierarchy (spec 03 names a Cancelled error) for catch-all use.
    """


class NotReadyError(NeutralinoError):
    """The session is not READY (not connected yet, closing or closed)."""


class UnsupportedError(NeutralinoError):
    """The operation is not available in this mode, platform or process role."""


class QueueFullError(NeutralinoError):
    """A bounded queue or limit was exceeded; nothing was silently dropped."""


class ValidationError(NeutralinoError, ValueError):
    """Input rejected locally before anything was sent."""


class StreamLimitError(ValidationError):
    """A streaming component reached its configured size: nothing was appended,
    and the stream is shown as failed (no silent truncation)."""


class CredentialsError(ValidationError):
    """Malformed or unusable runtime credentials (auth file or stdin bootstrap)."""


class RuntimeIntegrityError(NeutralinoError):
    """A runtime binary or archive failed integrity or safety checks."""


class StartupError(NeutralinoError):
    """A launched runtime failed to become ready; owned resources were cleaned up."""

    def __init__(self, message: str, *, exit_code: int | None = None, log_tail: str = ""):
        super().__init__(message)
        self.exit_code = exit_code
        self.log_tail = log_tail


class NativeError(NeutralinoError):
    """An error returned by the Neutralino runtime for a native call.

    ``code`` and ``message`` are exactly what the runtime sent (for example
    ``NE_FS_FILRDER``). ``details`` holds any other fields of the error object.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        method: str | None = None,
        request_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(f"{code}: {message}" + (f" ({method})" if method else ""))
        self.code = code
        self.message = message
        self.method = method
        self.request_id = request_id
        self.details: dict[str, Any] = details or {}


class RpcError(NeutralinoError):
    """A terminal ``error`` of an SDK RPC call (either direction).

    ``code`` is one of the RPC v1 codes (``METHOD_NOT_FOUND``, ``INVALID_PARAMS``,
    ``TIMEOUT``, ...) or an application code raised by a handler.
    """

    def __init__(self, code: str, message: str, details: Any = None) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details

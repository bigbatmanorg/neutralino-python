"""Errors of ``neutralino.streaming``. Messages never contain header values."""

from __future__ import annotations

from ..errors import NeutralinoError


class StreamError(NeutralinoError):
    """Base class of every streaming error."""


class StreamStatusError(StreamError):
    """The server answered with a status other than 200. ``body`` holds at most
    ``max_error_body`` bytes of the response; ``truncated`` says whether more came."""

    def __init__(self, status: int, body: bytes = b"", truncated: bool = False) -> None:
        self.status = status
        self.body = body
        self.truncated = truncated
        more = " (truncated)" if truncated else ""
        super().__init__(f"HTTP status {status}; {len(body)} bytes of body kept{more}")


class StreamContentTypeError(StreamError):
    """The response has a media type the reader does not accept."""


class StreamProtocolError(StreamError):
    """The stream is not valid for its format (bad JSON line, strict UTF-8, ...).
    ``line`` and ``offset`` locate the problem when known."""

    def __init__(self, message: str, *, line: int | None = None, offset: int | None = None):
        self.line = line
        self.offset = offset
        where = "".join(
            f" {name} {v}" for name, v in (("at line", line), ("at byte", offset)) if v is not None
        )
        super().__init__(message + where)


class StreamFrameTooLarge(StreamProtocolError):
    """A line, event or the whole stream went over its limit (bytes, or lines
    for ``max_event_lines``)."""

    def __init__(self, what: str, limit: int, offset: int, *, unit: str = "bytes") -> None:
        self.what = what
        self.limit = limit
        super().__init__(f"{what} exceeds the limit of {limit} {unit}", offset=offset)


class StreamTimeoutError(StreamError, TimeoutError):
    """Connect, read-idle, write, pool or overall-deadline timeout."""


class StreamTransportError(StreamError):
    """The connection failed (reset, DNS, TLS, proxy)."""


class StreamCancelledError(StreamError):
    """The stream was closed while a reader waited for it."""


class ReconnectExhausted(StreamError):
    """Reconnecting gave up: too many failed attempts or too long in total."""

    def __init__(self, attempts: int, last_error: BaseException | None) -> None:
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(f"gave up after {attempts} reconnect attempts: {last_error!r}")

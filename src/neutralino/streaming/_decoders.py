"""Bounded incremental decoders for byte streams: SSE, NDJSON, UTF-8 text and raw bytes.

Pure standard library, no I/O. ``feed()`` takes bytes as they arrive and returns the
items completed so far; ``close()`` marks the end of the stream. Every limit is a byte
count checked before bytes are copied into a buffer, so an oversized line or event raises
:class:`StreamFrameTooLarge` while at most the limit is held.

Error rules shared by every decoder:

- **Nothing completed is lost.** When an error is found in the middle of a chunk, the
  items completed before the offending byte are returned by that ``feed()`` call and the
  error is raised by the next ``feed()`` or ``close()``. If no item precedes it, the call
  raises at once. Always call ``close()`` at the end of the stream.
- **Sticky failure.** After a decoder raised once, every later ``feed()`` and ``close()``
  raises the same error object.
- **Closed.** After ``close()``, ``feed()`` raises ``ValueError("decoder is closed")`` and
  ``close()`` returns an empty result again.
- **Offsets** are 0-based byte offsets in the raw stream (a BOM included).

SSE follows the WHATWG "event stream interpretation" rules
(https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation).
"""

from __future__ import annotations

import codecs
import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, TypeAlias, TypeVar

from ._errors import StreamFrameTooLarge, StreamProtocolError

__all__ = ["BytesChunker", "NDJSONDecoder", "SSEDecoder", "SSEEvent", "TextDecoder"]

_EOL = re.compile(rb"\r\n|\r|\n")
_BOM = b"\xef\xbb\xbf"
_CR = 0x0D
_JSON_SPACE = b" \t\r"  # JSON whitespace that can appear inside one NDJSON line
_MALFORMED_KEPT = 100
_T = TypeVar("_T")

Chunk: TypeAlias = bytes | bytearray | memoryview


def _limit(name: str, value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    return value


def _quota(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"max_total_bytes must be None or an integer >= 0, got {value!r}")
    return value


class _Decoder:
    """Shared state: total-byte quota, sticky failure and the closed flag."""

    def __init__(self, max_total_bytes: int | None) -> None:
        self.max_total_bytes = _quota(max_total_bytes)
        self.total_bytes = 0
        self._failed: StreamProtocolError | None = None
        self._closed = False

    def _check_usable(self) -> None:
        if self._failed is not None:
            raise self._failed
        if self._closed:
            raise ValueError("decoder is closed")

    def _admit(self, chunk: Chunk) -> tuple[bytes, int, StreamFrameTooLarge | None]:
        """Returns the part of ``chunk`` inside the quota, its stream offset and the quota
        error when the chunk goes over it."""
        data = chunk if isinstance(chunk, bytes) else bytes(chunk)
        base = self.total_bytes
        over = None
        limit = self.max_total_bytes
        if limit is not None and base + len(data) > limit:
            data = data[: limit - base]
            over = StreamFrameTooLarge("stream total", limit, limit)
        self.total_bytes += len(data)
        return data, base, over

    def _run(self, chunk: Chunk, step: Callable[[bytes, int, list[_T]], None]) -> list[_T]:
        self._check_usable()
        data, base, error = self._admit(chunk)
        out: list[_T] = []
        try:
            if data:
                step(data, base, out)
        except StreamProtocolError as e:
            error = e
        if error is not None:
            self._failed = error
            if not out:
                raise error
        return out


# --------------------------------------------------------------------------- SSE
@dataclass(frozen=True)
class SSEEvent:
    """One dispatched server-sent event.

    ``event`` is the type (``"message"`` by default), ``data`` the data lines joined by
    LF, ``id`` the last event ID in force when the event was dispatched, and ``retry`` a
    valid ``retry:`` value seen in this event's block (``None`` if there was none).
    """

    event: str
    data: str
    id: str
    retry: int | None = None

    def json(self) -> Any:
        """Returns ``json.loads(self.data)``; invalid JSON raises StreamProtocolError."""
        try:
            return json.loads(self.data)
        except (ValueError, RecursionError) as e:
            raise StreamProtocolError(f"event data is not valid JSON: {e}") from e


class SSEDecoder(_Decoder):
    """WHATWG event-stream decoder over bytes, with byte limits.

    Limits (each over-limit input raises :class:`StreamFrameTooLarge`):

    - ``max_line_bytes``: bytes of one line (field name and value, without the line end);
    - ``max_event_bytes``: UTF-8 bytes of one event's data (the data lines joined by LF);
    - ``max_event_lines``: number of ``data`` lines in one event. This limit is a count,
      not bytes, although the error message of StreamFrameTooLarge says "bytes";
    - ``max_total_bytes``: bytes of the whole stream (``None``: unlimited).

    Error offsets: the first byte past the limit for line and total limits, the first
    byte of the offending data line for event limits.

    Lines are decoded one by one as UTF-8 with replacement (the spec's "UTF-8 decode").
    Line ends are ASCII, so splitting before decoding gives the same text as decoding the
    whole stream. A BOM is stripped only at the very start of the stream; while the first
    bytes could still be a BOM (at most 2 bytes), they are held without a line-limit check.

    Attributes kept across events: ``last_event_id`` (updated by each ``id:`` line),
    ``dispatched_id`` (the id when the last block was dispatched, with or without data:
    the value a reconnect sends as ``Last-Event-ID``), ``retry`` (reconnection time in ms
    from the last valid ``retry:`` field, or ``None``), ``comments`` (comment lines such
    as heartbeats: activity, never an event) and ``activity`` (every completed line,
    blank lines, comments and fields included), so a client can treat heartbeats as
    activity.
    """

    def __init__(
        self,
        *,
        max_line_bytes: int = 1 << 20,
        max_event_bytes: int = 4 << 20,
        max_event_lines: int = 100_000,
        max_total_bytes: int | None = None,
    ) -> None:
        super().__init__(max_total_bytes)
        self.max_line_bytes = _limit("max_line_bytes", max_line_bytes)
        self.max_event_bytes = _limit("max_event_bytes", max_event_bytes)
        self.max_event_lines = _limit("max_event_lines", max_event_lines)
        self.last_event_id = ""  # the "last event ID buffer": set by every valid id: line
        self.dispatched_id = ""  # the "last event ID string": set when a block dispatches
        self.retry: int | None = None
        self.comments = 0
        self.activity = 0
        self._pending = bytearray()  # the unfinished line
        self._line_start = 0  # stream offset of the unfinished line
        self._skip_lf = False  # the previous chunk ended with CR
        self._bom_checked = False
        self._head = b""  # the first < 3 bytes while deciding about a BOM
        self._event_type = ""
        self._data: list[str] = []
        self._data_bytes = 0
        self._block_retry: int | None = None

    def feed(self, chunk: Chunk) -> list[SSEEvent]:
        """Decodes the next bytes and returns the events they complete."""
        return self._run(chunk, self._feed)

    def close(self) -> list[SSEEvent]:
        """Ends the stream. An unfinished line or event is discarded (WHATWG: "Once the
        end of the file is reached, any pending data must be discarded"), so this always
        returns ``[]`` unless the decoder failed, in which case it raises."""
        if self._failed is not None:
            raise self._failed
        if not self._closed:
            self._closed = True
            self._pending.clear()
            self._head = b""
            self._data = []
            self._data_bytes = 0
            self._event_type = ""
            self._block_retry = None
        return []

    def _line_too_long(self) -> StreamFrameTooLarge:
        return StreamFrameTooLarge(
            "line", self.max_line_bytes, self._line_start + self.max_line_bytes
        )

    def _feed(self, data: bytes, base: int, out: list[SSEEvent]) -> None:
        if not self._bom_checked:
            head = self._head + data
            if len(head) < 3 and _BOM.startswith(head):
                self._head = head
                return
            self._bom_checked = True
            self._head = b""
            data, base = (head[3:], 3) if head.startswith(_BOM) else (head, 0)
            self._line_start = base
        pos = 0
        if self._skip_lf:
            self._skip_lf = False
            if data[:1] == b"\n":
                pos = 1
                self._line_start = base + 1
        for m in _EOL.finditer(data, pos):
            end = m.start()
            if len(self._pending) + end - pos > self.max_line_bytes:
                raise self._line_too_long()
            if self._pending:
                self._pending += data[pos:end]
                line = bytes(self._pending)
                self._pending.clear()
            else:
                line = data[pos:end]
            start = self._line_start
            pos = m.end()
            self._line_start = base + pos
            if pos == len(data) and m.group() == b"\r":
                self._skip_lf = True
            event = self._line(line, start)
            if event is not None:
                out.append(event)
        tail = len(data) - pos
        if tail:
            if len(self._pending) + tail > self.max_line_bytes:
                raise self._line_too_long()
            self._pending += data[pos:]

    def _line(self, raw: bytes, start: int) -> SSEEvent | None:
        self.activity += 1
        if not raw:
            return self._dispatch()
        if raw[:1] == b":":
            self.comments += 1
            return None
        colon = raw.find(b":")
        if colon >= 0:
            name, value = raw[:colon], raw[colon + 1 :]
            if value[:1] == b" ":
                value = value[1:]
        else:
            name, value = raw, b""
        if name == b"data":
            if len(self._data) >= self.max_event_lines:
                raise StreamFrameTooLarge("event lines", self.max_event_lines, start, unit="lines")
            size = len(value) + 1  # + the LF that joins (or, last, terminates) data lines
            if self._data_bytes + size > self.max_event_bytes + 1:
                raise StreamFrameTooLarge("event data", self.max_event_bytes, start)
            self._data_bytes += size
            self._data.append(value.decode("utf-8", "replace"))
        elif name == b"event":
            self._event_type = value.decode("utf-8", "replace")
        elif name == b"id":
            if b"\0" not in value:
                self.last_event_id = value.decode("utf-8", "replace")
        elif name == b"retry" and value.isdigit():  # bytes.isdigit(): ASCII 0-9 only
            self.retry = self._block_retry = int(value)
        return None  # any other field name is ignored

    def _dispatch(self) -> SSEEvent | None:
        # WHATWG dispatch step 1, before the empty-data check: the "last event ID
        # string" a reconnect sends follows dispatched blocks only.
        self.dispatched_id = self.last_event_id
        retry, self._block_retry = self._block_retry, None
        if not self._data:  # empty data buffer: reset the event type, no event
            self._event_type = ""
            return None
        event = SSEEvent(
            self._event_type or "message", "\n".join(self._data), self.last_event_id, retry
        )
        self._data = []
        self._data_bytes = 0
        self._event_type = ""
        return event


# ------------------------------------------------------------------------ NDJSON
class NDJSONDecoder(_Decoder):
    """Newline-delimited JSON (also JSONL): one value per line, LF or CRLF line ends.

    - ``on_malformed="raise"`` (default) raises StreamProtocolError with the line number
      and byte offset of a line that is not valid JSON or not valid UTF-8; ``"skip"``
      drops the line, counts it exactly in ``malformed_count`` and keeps the first 100
      ``(line number, message)`` pairs in ``malformed``, so nothing is lost silently.
    - ``final_line="parse"`` (default) parses a last line without LF at ``close()``;
      ``"error"`` raises StreamProtocolError for it.
    - Blank lines (only spaces, tabs or CR) are skipped, but they count as line numbers.
    - UTF-8 is strict (RFC 8259 section 8.1).
    - ``max_line_bytes`` bounds one line without its line end (the CR of a CRLF does
      not count); ``max_total_bytes`` bounds the whole stream.
    """

    def __init__(
        self,
        *,
        max_line_bytes: int = 1 << 20,
        max_total_bytes: int | None = None,
        on_malformed: Literal["raise", "skip"] = "raise",
        final_line: Literal["parse", "error"] = "parse",
    ) -> None:
        if on_malformed not in ("raise", "skip"):
            raise ValueError(f"on_malformed must be 'raise' or 'skip', got {on_malformed!r}")
        if final_line not in ("parse", "error"):
            raise ValueError(f"final_line must be 'parse' or 'error', got {final_line!r}")
        super().__init__(max_total_bytes)
        self.max_line_bytes = _limit("max_line_bytes", max_line_bytes)
        self.on_malformed: Literal["raise", "skip"] = on_malformed
        self.final_line: Literal["parse", "error"] = final_line
        self.line_no = 0
        self.malformed: list[tuple[int, str]] = []
        self.malformed_count = 0
        self._pending = bytearray()
        self._line_start = 0

    def feed(self, chunk: Chunk) -> list[Any]:
        """Decodes the next bytes and returns the JSON values of the lines they complete."""
        return self._run(chunk, self._feed)

    def close(self) -> list[Any]:
        """Ends the stream and returns the value of a last line without LF (policy
        ``final_line``). A last line of only whitespace is ignored."""
        if self._failed is not None:
            raise self._failed
        if self._closed:
            return []
        self._closed = True
        out: list[Any] = []
        try:
            if self._pending.strip(_JSON_SPACE):
                if self.final_line == "error":
                    raise StreamProtocolError(
                        "the last line has no line feed",
                        line=self.line_no + 1,
                        offset=self._line_start,
                    )
                self._one(bytes(self._pending), self._line_start, out)
        except StreamProtocolError as e:
            self._failed = e
            raise
        finally:
            self._pending.clear()
        return out

    def _line_too_long(self) -> StreamFrameTooLarge:
        return StreamFrameTooLarge(
            "line", self.max_line_bytes, self._line_start + self.max_line_bytes
        )

    def _feed(self, data: bytes, base: int, out: list[Any]) -> None:
        pos = 0
        while (i := data.find(b"\n", pos)) >= 0:
            length = len(self._pending) + i - pos
            cr = data.endswith(b"\r", pos, i) if i > pos else self._pending.endswith(b"\r")
            if length - cr > self.max_line_bytes:
                raise self._line_too_long()
            if self._pending:
                self._pending += data[pos:i]
                line = bytes(self._pending)
                self._pending.clear()
            else:
                line = data[pos:i]
            start = self._line_start
            pos = i + 1
            self._line_start = base + pos
            self._one(line, start, out)
        tail = len(data) - pos
        if tail:
            length = len(self._pending) + tail
            room = self.max_line_bytes
            # one byte more is held only if it is a CR that a LF may follow
            if length > room + 1 or (length == room + 1 and data[-1] != _CR):
                raise self._line_too_long()
            self._pending += data[pos:]

    def _one(self, line: bytes, start: int, out: list[Any]) -> None:
        self.line_no += 1
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.strip(_JSON_SPACE):
            return
        try:
            text = line.decode("utf-8")
        except UnicodeDecodeError as e:
            self._malformed(f"invalid UTF-8: {e.reason}", start + e.start)
            return
        try:
            value = json.loads(text)
        except json.JSONDecodeError as e:
            where = start + len(text[: e.pos].encode("utf-8"))
            self._malformed(f"invalid JSON: {e.msg}", where)
            return
        except (ValueError, RecursionError) as e:  # too many digits, nested too deeply
            self._malformed(f"invalid JSON: {e}", start)
            return
        out.append(value)

    def _malformed(self, message: str, offset: int) -> None:
        if self.on_malformed == "raise":
            raise StreamProtocolError(message, line=self.line_no, offset=offset)
        self.malformed_count += 1
        if len(self.malformed) < _MALFORMED_KEPT:
            self.malformed.append((self.line_no, message[:200]))


# -------------------------------------------------------------------- text/bytes
class TextDecoder(_Decoder):
    """Incremental UTF-8: at most 3 bytes of an unfinished sequence are held.

    ``errors="replace"`` (default) puts U+FFFD for malformed bytes; ``"strict"`` raises
    StreamProtocolError with the byte offset of the first malformed byte (a sequence cut
    by the end of the stream is reported by ``close()``). ``max_total_bytes`` bounds the
    stream.
    """

    def __init__(
        self,
        *,
        errors: Literal["replace", "strict"] = "replace",
        max_total_bytes: int | None = None,
    ) -> None:
        if errors not in ("replace", "strict"):
            raise ValueError(f"errors must be 'replace' or 'strict', got {errors!r}")
        super().__init__(max_total_bytes)
        self.errors: Literal["replace", "strict"] = errors
        self._dec = codecs.getincrementaldecoder("utf-8")(errors=errors)

    def _held(self) -> int:
        state: tuple[bytes, int] = self._dec.getstate()
        return len(state[0])

    def feed(self, chunk: Chunk) -> str:
        """Decodes the next bytes and returns the complete characters."""
        self._check_usable()
        held = self._held()
        data, base, error = self._admit(chunk)
        text = ""
        try:
            text = self._dec.decode(data)
        except UnicodeDecodeError as e:
            raw: bytes = e.object  # the held bytes, then data
            text = raw[: e.start].decode("utf-8")
            error = StreamProtocolError(f"invalid UTF-8: {e.reason}", offset=base - held + e.start)
        if error is not None:
            self._failed = error
            if not text:
                raise error
        return text

    def close(self) -> str:
        """Ends the stream and returns what is left. A sequence cut by the end of the
        stream becomes U+FFFD, or raises StreamProtocolError when ``errors="strict"``."""
        if self._failed is not None:
            raise self._failed
        if self._closed:
            return ""
        self._closed = True
        held = self._held()
        try:
            return self._dec.decode(b"", True)
        except UnicodeDecodeError as e:
            self._failed = StreamProtocolError(
                f"UTF-8 sequence cut by the end of the stream: {e.reason}",
                offset=self.total_bytes - held + e.start,
            )
            raise self._failed from None


class BytesChunker(_Decoder):
    """Splits raw bytes into chunks of at most ``max_chunk_bytes`` (nothing is held
    between calls). ``max_total_bytes`` bounds the stream."""

    def __init__(
        self, *, max_chunk_bytes: int = 64 << 10, max_total_bytes: int | None = None
    ) -> None:
        super().__init__(max_total_bytes)
        self.max_chunk_bytes = _limit("max_chunk_bytes", max_chunk_bytes)

    def feed(self, chunk: Chunk) -> list[bytes]:
        """Returns ``chunk`` split into pieces of at most ``max_chunk_bytes``."""
        return self._run(chunk, self._split)

    def close(self) -> list[bytes]:
        """Ends the stream; nothing is held, so this returns ``[]`` unless it failed."""
        if self._failed is not None:
            raise self._failed
        self._closed = True
        return []

    def _split(self, data: bytes, base: int, out: list[bytes]) -> None:
        del base
        n = self.max_chunk_bytes
        out.extend(data[i : i + n] for i in range(0, len(data), n))

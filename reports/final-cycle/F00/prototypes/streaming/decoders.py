"""F00-05 prototype: bounded incremental decoders (SSE, NDJSON, text, bytes).

Pure standard library, no I/O: feed() takes bytes as they arrive and returns the
complete items. Every limit is checked BEFORE bytes are copied into a buffer, so
an oversized line/event raises FrameTooLarge with at most `limit` bytes held.
After an error a decoder is failed: further feed() calls raise the same error.

SSE follows the WHATWG "event stream interpretation" rules
(https://html.spec.whatwg.org/multipage/server-sent-events.html#event-stream-interpretation).
"""

from __future__ import annotations

import codecs
import json
import re
from dataclasses import dataclass
from typing import Any

__all__ = [
    "BytesChunker",
    "DecodeError",
    "FrameTooLarge",
    "NDJSONDecoder",
    "SSEDecoder",
    "SSEEvent",
    "StreamDecodeError",
    "TextDecoder",
]


class StreamDecodeError(Exception):
    """Base class of decoder errors."""


class FrameTooLarge(StreamDecodeError):
    def __init__(self, what: str, limit: int, offset: int) -> None:
        super().__init__(f"{what} exceeds the {limit}-byte limit at stream offset {offset}")
        self.what = what
        self.limit = limit
        self.offset = offset


class DecodeError(StreamDecodeError):
    def __init__(self, message: str, line: int | None = None, offset: int | None = None) -> None:
        super().__init__(message)
        self.line = line
        self.offset = offset


_EOL = re.compile(rb"\r\n|\r|\n")
_BOM = b"\xef\xbb\xbf"


class _QuotaMixin:
    max_total_bytes: int | None
    total_bytes: int

    def _count(self, n: int) -> None:
        if self.max_total_bytes is not None and self.total_bytes + n > self.max_total_bytes:
            raise FrameTooLarge("stream total", self.max_total_bytes, self.total_bytes)
        self.total_bytes += n


# --------------------------------------------------------------------- SSE
@dataclass(frozen=True)
class SSEEvent:
    event: str
    data: str
    id: str
    retry: int | None = None  # a valid retry: field seen in this event's block


class SSEDecoder(_QuotaMixin):
    """WHATWG event-stream decoder over bytes with byte limits.

    max_line_bytes bounds one line (field name + value), max_event_bytes bounds
    the data buffer of one event (UTF-8 bytes of the joined data lines). Bytes
    are decoded per line as UTF-8 with replacement (the spec's "UTF-8 decode");
    line terminators are ASCII, so splitting before decoding cannot split a
    multi-byte sequence differently from decoding the whole stream.
    """

    def __init__(
        self,
        *,
        max_line_bytes: int = 1 << 20,
        max_event_bytes: int = 4 << 20,
        max_total_bytes: int | None = None,
    ) -> None:
        self.max_line_bytes = max_line_bytes
        self.max_event_bytes = max_event_bytes
        self.max_total_bytes = max_total_bytes
        self.total_bytes = 0
        self.last_event_id = ""
        self.retry: int | None = None  # reconnection time in ms, persists
        self.comments = 0  # heartbeats/comments seen (activity, never an event)
        self._pending = bytearray()  # unfinished line
        self._skip_lf = False  # previous chunk ended with CR
        self._bom_checked = False
        self._head = b""  # first < 3 bytes while deciding about a BOM
        self._event_type = ""
        self._data: list[str] = []
        self._data_bytes = 0
        self._block_retry: int | None = None
        self._failed: StreamDecodeError | None = None

    # -- public
    def feed(self, chunk: bytes) -> list[SSEEvent]:
        if self._failed is not None:
            raise self._failed
        try:
            self._count(len(chunk))
            return self._feed(chunk)
        except StreamDecodeError as e:
            self._failed = e
            raise

    def close(self) -> list[SSEEvent]:
        """End of stream: an unfinished line/event is discarded (spec: 'Once
        the end of the file is reached, any pending data must be discarded')."""
        self._pending.clear()
        self._data.clear()
        self._data_bytes = 0
        self._event_type = ""
        return []

    # -- internals
    def _feed(self, chunk: bytes) -> list[SSEEvent]:
        if not chunk:
            return []
        if not self._bom_checked:
            head = self._head + chunk
            if len(head) < 3 and _BOM.startswith(head):
                self._head = head
                return []
            self._bom_checked = True
            self._head = b""
            chunk = head[3:] if head.startswith(_BOM) else head
        out: list[SSEEvent] = []
        pos = 0
        if self._skip_lf:
            self._skip_lf = False
            if chunk[:1] == b"\n":
                pos = 1
        for m in _EOL.finditer(chunk, pos):
            seg_len = m.start() - pos
            if len(self._pending) + seg_len > self.max_line_bytes:
                raise FrameTooLarge("SSE line", self.max_line_bytes, self.total_bytes)
            if self._pending:
                self._pending += chunk[pos : m.start()]
                line = bytes(self._pending)
                self._pending.clear()
            else:
                line = chunk[pos : m.start()]
            ev = self._line(line)
            if ev is not None:
                out.append(ev)
            pos = m.end()
            if m.group() == b"\r" and pos == len(chunk):
                self._skip_lf = True
        tail = len(chunk) - pos
        if tail:
            if len(self._pending) + tail > self.max_line_bytes:
                raise FrameTooLarge("SSE line", self.max_line_bytes, self.total_bytes)
            self._pending += chunk[pos:]
        return out

    def _line(self, raw: bytes) -> SSEEvent | None:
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
            size = len(value) + 1  # + the LF that joins/terminates data lines
            if self._data_bytes + size > self.max_event_bytes + 1:
                raise FrameTooLarge("SSE event data", self.max_event_bytes, self.total_bytes)
            self._data_bytes += size
            self._data.append(value.decode("utf-8", "replace"))
        elif name == b"event":
            self._event_type = value.decode("utf-8", "replace")
        elif name == b"id":
            if b"\0" not in value:
                self.last_event_id = value.decode("utf-8", "replace")
        elif name == b"retry" and value and value.isdigit():  # bytes.isdigit(): ASCII 0-9 only
            self.retry = self._block_retry = int(value)
        # any other field name is ignored
        return None

    def _dispatch(self) -> SSEEvent | None:
        retry, self._block_retry = self._block_retry, None
        if not self._data:  # data buffer empty: reset event type, no event
            self._event_type = ""
            return None
        ev = SSEEvent(
            self._event_type or "message", "\n".join(self._data), self.last_event_id, retry
        )
        self._data = []
        self._data_bytes = 0
        self._event_type = ""
        return ev


# ------------------------------------------------------------------ NDJSON
class NDJSONDecoder(_QuotaMixin):
    """Newline-delimited JSON (also JSONL): LF or CRLF, one value per line.

    on_malformed: "raise" (default) raises DecodeError with the line number;
    "skip" drops the line and records (line number, message) in `.malformed`
    (bounded to the first 100 entries; `.malformed_count` is exact) so nothing
    is lost silently. Blank lines (only whitespace) are ignored.
    final_line: "parse" (default) parses a last line without a terminator at
    close(); "error" raises DecodeError for it.
    UTF-8 is strict: JSON text must be valid UTF-8 (RFC 8259 section 8.1).
    """

    def __init__(
        self,
        *,
        max_line_bytes: int = 1 << 20,
        max_total_bytes: int | None = None,
        on_malformed: str = "raise",
        final_line: str = "parse",
    ) -> None:
        if on_malformed not in ("raise", "skip") or final_line not in ("parse", "error"):
            raise ValueError("bad policy")
        self.max_line_bytes = max_line_bytes
        self.max_total_bytes = max_total_bytes
        self.total_bytes = 0
        self.on_malformed = on_malformed
        self.final_line = final_line
        self.line_no = 0
        self.malformed: list[tuple[int, str]] = []
        self.malformed_count = 0
        self._pending = bytearray()
        self._failed: StreamDecodeError | None = None
        self._closed = False

    def feed(self, chunk: bytes) -> list[Any]:
        if self._failed is not None:
            raise self._failed
        try:
            self._count(len(chunk))
            out: list[Any] = []
            pos = 0
            while True:
                i = chunk.find(b"\n", pos)
                if i < 0:
                    break
                if len(self._pending) + (i - pos) > self.max_line_bytes:
                    raise FrameTooLarge("NDJSON line", self.max_line_bytes, self.total_bytes)
                if self._pending:
                    self._pending += chunk[pos:i]
                    line = bytes(self._pending)
                    self._pending.clear()
                else:
                    line = chunk[pos:i]
                pos = i + 1
                self._one(line, out)
            tail = len(chunk) - pos
            if len(self._pending) + tail > self.max_line_bytes:
                raise FrameTooLarge("NDJSON line", self.max_line_bytes, self.total_bytes)
            self._pending += chunk[pos:]
            return out
        except StreamDecodeError as e:
            self._failed = e
            raise

    def close(self) -> list[Any]:
        if self._failed is not None:
            raise self._failed
        if self._closed:
            return []
        self._closed = True
        out: list[Any] = []
        if self._pending.strip():
            if self.final_line == "error":
                self._failed = DecodeError("unterminated final line", self.line_no + 1)
                raise self._failed
            self._one(bytes(self._pending), out)
        self._pending.clear()
        return out

    def _one(self, line: bytes, out: list[Any]) -> None:
        self.line_no += 1
        if line.endswith(b"\r"):
            line = line[:-1]
        if not line.strip():
            return
        try:
            out.append(json.loads(line.decode("utf-8")))
        except (UnicodeDecodeError, ValueError) as e:
            if self.on_malformed == "raise":
                raise DecodeError(f"line {self.line_no}: {e}", self.line_no) from None
            self.malformed_count += 1
            if len(self.malformed) < 100:
                self.malformed.append((self.line_no, str(e)[:200]))


# ------------------------------------------------------------- text/bytes
class TextDecoder(_QuotaMixin):
    """Incremental UTF-8: at most 3 bytes of an unfinished sequence are held.

    errors="replace" (default) or "strict" (raises DecodeError with the offset).
    """

    def __init__(self, *, errors: str = "replace", max_total_bytes: int | None = None) -> None:
        self._dec = codecs.getincrementaldecoder("utf-8")(errors=errors)
        self.max_total_bytes = max_total_bytes
        self.total_bytes = 0

    def feed(self, chunk: bytes) -> str:
        self._count(len(chunk))
        try:
            return self._dec.decode(chunk)
        except UnicodeDecodeError as e:
            raise DecodeError(f"invalid UTF-8: {e.reason}", offset=self.total_bytes) from None

    def close(self) -> str:
        try:
            return self._dec.decode(b"", True)
        except UnicodeDecodeError as e:
            raise DecodeError(f"truncated UTF-8 at end: {e.reason}") from None


class BytesChunker(_QuotaMixin):
    """Re-chunks raw bytes to at most max_chunk_bytes per item (no buffering)."""

    def __init__(self, *, max_chunk_bytes: int = 64 << 10, max_total_bytes: int | None = None):
        self.max_chunk_bytes = max_chunk_bytes
        self.max_total_bytes = max_total_bytes
        self.total_bytes = 0

    def feed(self, chunk: bytes) -> list[bytes]:
        self._count(len(chunk))
        n = self.max_chunk_bytes
        return [chunk[i : i + n] for i in range(0, len(chunk), n)]

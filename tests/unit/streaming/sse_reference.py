"""Oracles for differential tests of the incremental SSE decoder.

``reference_events`` is a literal, whole-input transcription of the WHATWG event-stream
algorithm (ported from the F00 prototype): it decodes the complete byte string at once
(UTF-8 decode with replacement and BOM stripping, as the spec's "UTF-8 decode" does),
splits on CRLF/LF/CR and runs the field rules; a final line without a terminator is
incomplete and discarded, as is an event without its blank line at end of file.

``reference_events_limited`` runs the same rules on whole-input bytes and adds the
decoder's documented limits, so a test can check that the decoder stops exactly at a
limit. With limits that are never hit it must agree with ``reference_events``; the
fuzz test checks that too.
"""

from __future__ import annotations

import re

Events = list[tuple[str, str, str]]

_EOL = re.compile(r"\r\n|\r|\n")
_BEOL = re.compile(rb"\r\n|\r|\n")
_DIGITS = frozenset("0123456789")
_BDIGITS = frozenset(b"0123456789")


def reference_events(stream: bytes) -> tuple[Events, str, int | None]:
    """Returns ([(event, data, id)...], last_event_id, retry)."""
    text = stream.decode("utf-8", "replace")
    if text.startswith("﻿"):
        text = text[1:]
    parts = _EOL.split(text)
    lines = parts[:-1]  # the last part has no terminator (possibly "")
    events: Events = []
    data, etype, last_id, retry = "", "", "", None
    for line in lines:
        if line == "":
            if data == "":
                etype = ""
                continue
            if data.endswith("\n"):
                data = data[:-1]
            events.append((etype or "message", data, last_id))
            data, etype = "", ""
            continue
        if line.startswith(":"):
            continue
        if ":" in line:
            field, value = line.split(":", 1)
            if value.startswith(" "):
                value = value[1:]
        else:
            field, value = line, ""
        if field == "event":
            etype = value
        elif field == "data":
            data += value + "\n"
        elif field == "id":
            if "\0" not in value:
                last_id = value
        elif field == "retry" and value and set(value) <= _DIGITS:
            retry = int(value)
    return events, last_id, retry


def reference_events_limited(
    stream: bytes,
    *,
    max_line_bytes: int,
    max_event_bytes: int,
    max_event_lines: int,
    max_total_bytes: int | None = None,
) -> tuple[Events, str, int | None, tuple[str, int] | None]:
    """Returns (events, last_event_id, retry, error) where error is (what, offset) of the
    first limit hit, or None. Events and state are those before the offending line.

    Limits as documented by SSEDecoder: a line (without its end) over max_line_bytes fails
    at offset line start + max_line_bytes, also when it has no terminator; an event with
    more than max_event_lines data lines or more than max_event_bytes of joined data fails
    at the start of that data line; a stream over max_total_bytes fails at that offset
    once every byte before it was decoded."""
    error: tuple[str, int] | None = None
    if max_total_bytes is not None and len(stream) > max_total_bytes:
        stream = stream[:max_total_bytes]
        error = ("stream total", max_total_bytes)
    pos = 3 if stream.startswith(b"\xef\xbb\xbf") else 0
    events: Events = []
    data, n_data, etype, last_id = b"", 0, b"", b""
    retry: int | None = None

    def result(
        err: tuple[str, int] | None,
    ) -> tuple[Events, str, int | None, tuple[str, int] | None]:
        return events, last_id.decode("utf-8", "replace"), retry, err

    while True:
        m = _BEOL.search(stream, pos)
        line = stream[pos : m.start() if m else len(stream)]
        if len(line) > max_line_bytes:
            return result(("line", pos + max_line_bytes))
        if m is None:
            return result(error)
        start, pos = pos, m.end()
        if line == b"":
            if n_data:
                events.append(
                    (
                        (etype or b"message").decode("utf-8", "replace"),
                        data[:-1].decode("utf-8", "replace"),
                        last_id.decode("utf-8", "replace"),
                    )
                )
            data, n_data, etype = b"", 0, b""
            continue
        if line.startswith(b":"):
            continue
        field, sep, value = line.partition(b":")
        if sep and value.startswith(b" "):
            value = value[1:]
        if field == b"event":
            etype = value
        elif field == b"data":
            if n_data + 1 > max_event_lines:
                return result(("event lines", start))
            if len(data) + len(value) + 1 > max_event_bytes + 1:
                return result(("event data", start))
            data += value + b"\n"
            n_data += 1
        elif field == b"id":
            if b"\0" not in value:
                last_id = value
        elif field == b"retry" and value and set(value) <= _BDIGITS:
            retry = int(value)

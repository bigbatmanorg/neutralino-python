"""A literal, whole-input transcription of the WHATWG event-stream algorithm.

Used only as the oracle for differential tests of the incremental decoders. It
decodes the complete byte string at once (UTF-8 decode with replacement and BOM
stripping, as the spec's "UTF-8 decode" does), splits on CRLF/LF/CR and runs the
field rules; a final line without a terminator is incomplete and discarded, as
is an event without its blank line at end of file.
"""

from __future__ import annotations

import re

_EOL = re.compile(r"\r\n|\r|\n")
_DIGITS = frozenset("0123456789")


def reference_events(stream: bytes) -> tuple[list[tuple[str, str, str]], str, int | None]:
    """Returns ([(event, data, id)...], last_event_id, retry)."""
    text = stream.decode("utf-8", "replace")
    if text.startswith("﻿"):
        text = text[1:]
    parts = _EOL.split(text)
    lines = parts[:-1]  # the last part has no terminator (possibly "")
    events: list[tuple[str, str, str]] = []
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

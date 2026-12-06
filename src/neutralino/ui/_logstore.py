"""The record store behind ``ui.LogViewer`` (F02C wire v1,
reports/final-cycle/F02C/DESIGN.md).

Lossy by design, and explicit about it: past ``max_records`` records or
``max_bytes`` bytes of messages the oldest records are dropped and counted.
Messages longer than ``MAX_MESSAGE_BYTES`` are cut with a visible suffix.
Redaction patterns apply before a record is stored. Thread-safe.
"""

from __future__ import annotations

import itertools
import re
import threading
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

from ..errors import ValidationError

LEVELS = ("debug", "info", "warning", "error")
MAX_MESSAGE_BYTES = 16 * 1024
MAX_QUERY_ROWS = 500
REDACTED = "[redacted]"


def _iso(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{t.microsecond // 1000:03d}Z"


def _cut(message: str) -> str:
    raw = message.encode("utf-8")
    if len(raw) <= MAX_MESSAGE_BYTES:
        return message
    kept = raw[:MAX_MESSAGE_BYTES].decode("utf-8", "ignore")
    return f"{kept}…(cut {len(raw) - len(kept.encode('utf-8'))} bytes)"


def _strings(value: Any, what: str) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ValidationError(f"{what} must be a list of strings")
    items: list[Any] = list(value)  # pyright: ignore[reportUnknownArgumentType]
    if not all(isinstance(v, str) for v in items):
        raise ValidationError(f"{what} must be a list of strings")
    return items


class LogStore:
    def __init__(self, max_records: int, max_bytes: int) -> None:
        for name, v in (("max_records", max_records), ("max_bytes", max_bytes)):
            if isinstance(v, bool) or not isinstance(v, int) or v < 1:  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValidationError(f"{name} must be a positive int, got {v!r}")
        self.max_records = max_records
        self.max_bytes = max_bytes
        self.redact: list[re.Pattern[str]] = []
        self._lock = threading.Lock()
        self._rows: list[dict[str, Any]] = []
        self._sizes: list[int] = []
        self._first = 0  # index of the oldest kept row in _rows
        self._bytes = 0
        self._seq = 0
        self._dropped = 0
        self._rev = 0
        self._sources: Counter[str] = Counter()  # source -> kept records (no scan per query)

    # ---------------------------------------------------------------- state
    @property
    def total(self) -> int:
        return len(self._rows) - self._first

    @property
    def dropped(self) -> int:
        return self._dropped

    @property
    def bytes(self) -> int:
        return self._bytes

    @property
    def rev(self) -> int:
        return self._rev

    # -------------------------------------------------------------- writers
    def _clean(self, text: str) -> str:
        for pattern in self.redact:
            text = pattern.sub(REDACTED, text)
        return text

    def _make(self, message: Any, level: Any, source: Any, time: Any) -> tuple[dict[str, Any], int]:
        if not isinstance(message, str):
            raise ValidationError(f"message must be str, got {type(message).__name__}")
        if level not in LEVELS:
            raise ValidationError(f"level must be one of {', '.join(LEVELS)}, got {level!r}")
        if not isinstance(source, str):
            raise ValidationError(f"source must be str, got {type(source).__name__}")
        if time is None:
            time = datetime.now(UTC)
        elif not isinstance(time, datetime):
            raise ValidationError("time must be a datetime")
        elif time.tzinfo is None:
            raise ValidationError("time must have a timezone (use datetime.now(UTC))")
        msg = _cut(self._clean(message))
        src = self._clean(source)[:200]
        row = {"seq": 0, "time": _iso(time), "level": level, "source": src, "message": msg}
        return row, len(msg.encode("utf-8")) + len(src.encode("utf-8"))

    def add(
        self,
        message: str,
        *,
        level: str = "info",
        source: str = "",
        time: datetime | None = None,
    ) -> None:
        row, size = self._make(message, level, source, time)
        with self._lock:
            self._put(row, size)
            self._rev += 1

    def extend(self, records: Iterable[Mapping[str, Any]]) -> None:
        """Add many records (``message`` and optional ``level``, ``source``,
        ``time``); every record is checked before any is stored."""
        made = [
            self._make(r["message"], r.get("level", "info"), r.get("source", ""), r.get("time"))
            for r in records
        ]
        with self._lock:
            for row, size in made:
                self._put(row, size)
            self._rev += 1

    def _put(self, row: dict[str, Any], size: int) -> None:
        self._seq += 1
        row["seq"] = self._seq
        self._rows.append(row)
        self._sizes.append(size)
        self._bytes += size
        self._sources[row["source"]] += 1
        while self.total > self.max_records or (self._bytes > self.max_bytes and self.total > 1):
            self._bytes -= self._sizes[self._first]
            gone = self._rows[self._first]["source"]
            self._sources[gone] -= 1
            if not self._sources[gone]:
                del self._sources[gone]
            self._first += 1
            self._dropped += 1
        if self._first > 1024 and self._first * 2 > len(self._rows):
            del self._rows[: self._first], self._sizes[: self._first]
            self._first = 0

    def clear(self) -> None:
        with self._lock:
            self._rows, self._sizes = [], []
            self._sources.clear()
            self._first = self._bytes = self._dropped = 0
            self._rev += 1

    # -------------------------------------------------------------- readers
    def _matching(self, levels: Any, sources: Any, search: Any) -> list[dict[str, Any]] | None:
        """The matching rows, or None for 'all' (nothing copied); caller holds the lock."""
        lv = _strings(levels, "levels")
        if any(v not in LEVELS for v in lv):
            raise ValidationError(f"levels must be among {', '.join(LEVELS)}")
        src = set(_strings(sources, "sources"))
        if not isinstance(search, str):
            raise ValidationError("search must be a string")
        if not lv and not src and not search:
            return None
        lvs = set(lv)
        needle = search.casefold()
        return [
            r
            for r in itertools.islice(self._rows, self._first, None)
            if (not lvs or r["level"] in lvs)
            and (not src or r["source"] in src)
            and (not needle or needle in r["message"].casefold())
        ]

    def query(
        self,
        start: int,
        count: int,
        *,
        levels: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        search: str = "",
    ) -> dict[str, Any]:
        """Rows ``start`` .. ``start + count`` of the matching records, oldest
        first, with the totals the page shows."""
        for name, v, top in (("start", start, None), ("count", count, MAX_QUERY_ROWS)):
            if isinstance(v, bool) or not isinstance(v, int) or v < 0 or (top and v > top):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValidationError(f"{name} must be an int 0..{top or 'n'}, got {v!r}")
        with self._lock:
            found = self._matching(levels, sources, search)
            if found is None:
                total = self.total
                rows = (
                    [dict(r) for r in self._rows[self._first + start : self._first + start + count]]
                    if start < total
                    else []
                )
            else:
                total = len(found)
                rows = [dict(r) for r in found[start : start + count]]
            return {
                "total": total,
                "dropped": self._dropped,
                "first_seq": self._rows[self._first]["seq"] if self.total else self._seq + 1,
                "sources": sorted(self._sources),
                "rows": rows,
            }

    def export_text(
        self,
        *,
        levels: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        search: str = "",
    ) -> str:
        """The matching records as text, one per line: ``time level source: message``."""
        with self._lock:
            found = self._matching(levels, sources, search)
            rows = itertools.islice(self._rows, self._first, None) if found is None else found
            return "".join(
                f"{r['time']} {r['level']} {r['source']}: {r['message']}\n"
                if r["source"]
                else f"{r['time']} {r['level']}: {r['message']}\n"
                for r in rows
            )

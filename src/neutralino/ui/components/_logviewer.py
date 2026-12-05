"""``ui.LogViewer`` runtime (F02C, wire v1 in reports/final-cycle/F02C/DESIGN.md).

Records live in a ``LogStore`` in Python. The page holds only the rows it
shows: it fetches them with ``ui_internal.log_query`` and learns about new
records from the internal ``logState`` prop (merged per flush, so a burst of
records costs one patch). Retention is lossy and counted; for output that must
not lose anything use ``Terminal`` or ``StreamingText``.
"""

from __future__ import annotations

import os
import re
import tempfile
import threading
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from ...errors import ValidationError
from .._component import TREE_LOCK, Component
from .._logstore import LogStore
from ._generated import LogViewer as _LogViewer

if TYPE_CHECKING:
    from ...process import ProcessSession

__all__ = ["LogViewer", "LogViewerRuntime"]

DEFAULT_MAX_RECORDS = 10_000
DEFAULT_MAX_BYTES = 16 * 1024 * 1024
Level = Literal["debug", "info", "warning", "error"]


class LogViewerRuntime(Component):
    """Python side of the log viewer."""

    _store_obj: LogStore | None = None

    @property
    def _store(self) -> LogStore:
        def prop(name: str, default: int) -> int:
            value = self.get_prop(name) if name in self.PROPS else None
            return value if isinstance(value, int) else default

        store = self._store_obj
        if store is None:
            store = self._store_obj = LogStore(
                prop("max_records", DEFAULT_MAX_RECORDS), prop("max_bytes", DEFAULT_MAX_BYTES)
            )
        else:  # later limits apply from the next record on
            store.max_records = prop("max_records", DEFAULT_MAX_RECORDS)
            store.max_bytes = prop("max_bytes", DEFAULT_MAX_BYTES)
        return store

    def _state(self) -> dict[str, int]:
        s = self._store
        return {"rev": s.rev, "count": s.total, "dropped": s.dropped}

    def _announce(self) -> None:
        with TREE_LOCK:
            window = self._window
            if window is not None:
                window.queue_set(self, {"logState": self._state()})

    # -------------------------------------------------------------- writers
    def log(
        self,
        message: str,
        *,
        level: Level = "info",
        source: str = "",
        time: datetime | None = None,
    ) -> None:
        """Add one record (thread-safe, never blocks). ``time`` must be
        timezone-aware; default: now. Messages over 16 KiB are cut visibly."""
        self._store.add(message, level=level, source=source, time=time)
        self._announce()

    def extend(self, records: Iterable[Mapping[str, Any]]) -> None:
        """Add many records (dicts with ``message`` and optional ``level``,
        ``source``, ``time``); all are checked before any is stored."""
        self._store.extend(records)
        self._announce()

    def clear_records(self) -> None:
        """Remove every record and reset the dropped count."""
        self._store.clear()
        self._announce()

    def redact(self, *patterns: str | re.Pattern[str]) -> None:
        """Replace matches of these patterns with ``[redacted]`` in records
        added from now on (message and source)."""
        compiled = [p if isinstance(p, re.Pattern) else re.compile(p) for p in patterns]
        self._store.redact = [*self._store.redact, *compiled]

    # -------------------------------------------------------------- readers
    @property
    def total(self) -> int:
        """Records kept now."""
        return self._store.total

    @property
    def dropped(self) -> int:
        """Records dropped by retention since the last :meth:`clear`."""
        return self._store.dropped

    def records(
        self,
        *,
        levels: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        search: str = "",
    ) -> list[dict[str, Any]]:
        """The kept records that match, oldest first (``seq``, ``time``,
        ``level``, ``source``, ``message``)."""
        out: list[dict[str, Any]] = []
        while True:
            page = self._store.query(len(out), 500, levels=levels, sources=sources, search=search)
            out += page["rows"]
            if not page["rows"] or len(out) >= page["total"]:
                return out

    def export(
        self,
        path: str | os.PathLike[str],
        *,
        levels: Sequence[str] | None = None,
        sources: Sequence[str] | None = None,
        search: str = "",
    ) -> int:
        """Write the matching records to ``path`` as UTF-8 text, one per line
        (``time level source: message``), atomically. Returns the record count."""
        text = self._store.export_text(levels=levels, sources=sources, search=search)
        target = Path(path)
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
            Path(tmp).replace(target)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
        return text.count("\n")

    # ------------------------------------------------------- process output
    def attach(self, session: ProcessSession, *, encoding: str = "utf-8") -> threading.Thread:
        """Read a started ``neutralino.process.ProcessSession`` line by line
        into records with source ``stdout`` or ``stderr`` (stderr at level
        ``error``) on a daemon thread, until its output ends. Returns the thread."""
        from ...process import ProcessSession

        if not isinstance(session, ProcessSession):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("attach() takes a neutralino.process.ProcessSession")

        def pump() -> None:
            pending = {"stdout": b"", "stderr": b""}
            while True:
                got = session.read(timeout=1.0)
                if got is None:
                    break
                stream, data = got
                if not data:
                    continue
                lines = (pending[stream] + data).split(b"\n")
                pending[stream] = lines.pop()
                self._lines(stream, lines, encoding)
            for stream, rest in pending.items():
                if rest:
                    self._lines(stream, [rest], encoding)

        thread = threading.Thread(target=pump, name="neutralino-logviewer", daemon=True)
        thread.start()
        return thread

    def _lines(self, stream: str, lines: list[bytes], encoding: str) -> None:
        level = "error" if stream == "stderr" else "info"
        records = [
            {
                "message": ln.rstrip(b"\r").decode(encoding, "replace"),
                "level": level,
                "source": stream,
            }
            for ln in lines
        ]
        if records:
            self.extend(records)


class LogViewer(LogViewerRuntime, _LogViewer):
    __doc__ = _LogViewer.__doc__

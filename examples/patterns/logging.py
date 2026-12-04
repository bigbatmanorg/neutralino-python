"""Logging to the page and to a rotating file: live, bounded, redacted.

Run: uv run python -I examples/patterns/logging.py

(This file is named like the standard module it uses; ``-I`` keeps this folder off
``sys.path`` so ``import logging`` finds the real one. The first lines below do the
same when it is started without ``-I``.)

``LogTail`` is a ``logging.Handler`` with two sinks:

* a bounded in-memory tail (``collections.deque(maxlen=capacity)``) that the page
  shows in a ``ui.ScrollArea`` / ``ui.Code``; records are queued as they are
  emitted (from any thread), and one coalesced update per ``flush_ms`` pushes the
  tail to the page, so a burst of 100 000 records is one or two patches, and
  memory stays at ``capacity`` lines (``dropped`` counts what scrolled out);
* a ``RotatingFileHandler`` in the application's log directory (size-capped, a
  fixed number of backups).

Both receive the *redacted* text: ``password=...``, tokens and bearer values are
masked before they are formatted. ``@app.expose`` lets the page write a record too
(``backend.invoke('log_message', {level, message})``), validated and rate-bounded
by the same handler.
"""

from __future__ import annotations

import sys
from pathlib import Path

if sys.path and Path(sys.path[0] or ".").resolve() == Path(__file__).resolve().parent:
    del sys.path[0]  # this file is called logging.py: never shadow the standard module

import asyncio
import logging
import logging.handlers
import re
import threading
from collections import deque
from collections.abc import Callable
from typing import Any

from neutralino import RpcError, ui

LOGGER = "neutralino.examples.logging"
LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
SECRET = re.compile(r"(?i)\b(password|passwd|token|secret|api[_-]?key)\b(\s*[=:]\s*)\S+")
BEARER = re.compile(r"(?i)\bbearer\s+[\w.~+/=-]+")


def redact(text: str) -> str:
    text = SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}<redacted>", text)
    return BEARER.sub("Bearer <redacted>", text)


class Redact(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = None
        return True


class LogTail(logging.Handler):
    def __init__(
        self,
        loop: asyncio.AbstractEventLoop,
        on_flush: Callable[[str], None],
        *,
        capacity: int = 200,
        flush_ms: int = 100,
    ) -> None:
        super().__init__()
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
        self.addFilter(Redact())
        self.lines: deque[str] = deque(maxlen=capacity)
        self.dropped = 0
        self.flushes = 0
        self._loop = loop
        self._on_flush = on_flush
        self._flush_s = flush_ms / 1000
        self._pending = False
        self._guard = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        line = self.format(record)
        with self._guard:
            if len(self.lines) == self.lines.maxlen:
                self.dropped += 1
            self.lines.append(line)
            if self._pending:
                return  # one flush is already scheduled: the burst is coalesced
            self._pending = True
        try:
            self._loop.call_soon_threadsafe(self._schedule)
        except RuntimeError:  # the loop is closed: nothing can be shown any more
            self._pending = False

    def _schedule(self) -> None:
        self._loop.call_later(self._flush_s, self._flush)

    def _flush(self) -> None:
        with self._guard:
            self._pending = False
            snapshot = "\n".join(self.lines)
        self.flushes += 1
        self._on_flush(snapshot)


def file_handler(directory: Path, *, max_bytes: int = 64_000, backups: int = 2) -> logging.Handler:
    handler = logging.handlers.RotatingFileHandler(
        directory / "app.log", maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    handler.addFilter(Redact())
    return handler


def build(
    app: ui.AsyncApplication,
    directory: Path | None = None,
    *,
    capacity: int = 200,
    max_bytes: int = 64_000,
) -> dict[str, Any]:
    directory = directory or app.paths.log_dir
    log = logging.getLogger(LOGGER)
    log.setLevel(logging.DEBUG)
    log.propagate = False

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Logging", order=3)
        with ui.Group(gap="xs"):
            ui.Button("Info", on_click=lambda ev: log.info("user clicked Info"))
            ui.Button(
                "Warning with secret",
                variant="light",
                on_click=lambda ev: log.warning("login failed password=hunter2 for ada"),
            )
            burst = ui.Button(
                "Burst of 5000", variant="light", on_click=lambda ev: _burst(log, 5000)
            )
        with ui.ScrollArea(h=240) as scroll:
            view = ui.Code("", block=True)

    tail = LogTail(
        asyncio.get_running_loop(), lambda text: view.update(text=text), capacity=capacity
    )
    rotating = file_handler(directory, max_bytes=max_bytes)
    log.addHandler(tail)
    log.addHandler(rotating)

    @app.expose()
    def log_message(level: str, message: str) -> None:
        """Page-callable: ``backend.invoke('log_message', {level: 'INFO', message: 'hi'})``."""
        if level not in LEVELS:
            raise RpcError("INVALID_PARAMS", f"level is one of {', '.join(LEVELS)}")
        log.log(getattr(logging, level), "page: %s", str(message)[:500])

    def dispose() -> None:
        for h in (tail, rotating):
            log.removeHandler(h)
            h.close()

    return {
        "log": log, "tail": tail, "view": view, "scroll": scroll, "burst": burst,
        "file": directory / "app.log", "dispose": dispose,
    }  # fmt: skip


def _burst(log: logging.Logger, n: int) -> None:
    for i in range(n):
        log.debug("burst record %d", i)


async def main() -> None:
    app = ui.AsyncApplication(title="Logging", width=640, height=460)
    c = build(app)
    try:
        await app.run()
    finally:
        c["dispose"]()


if __name__ == "__main__":
    asyncio.run(main())

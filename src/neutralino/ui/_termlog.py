"""The ordered byte log behind ``ui.Terminal`` (wire format v1,
reports/final-cycle/F02A/DESIGN.md).

Every byte written to a terminal gets a monotonically increasing offset. The
log keeps the last ``capacity`` bytes for replay. While a page view is
reading (a stream is open), writers may run at most ``capacity`` bytes ahead
of what the page acknowledged as consumed by the emulator: ``append``
returns False (or waits) instead of dropping or buffering without bound.
Without a reader the ring keeps the newest bytes, and a view that opens
later is told exactly which range is missing (a gap item), never silently.

``reset`` starts a new generation: older streams end, acknowledgements for
the old generation are ignored, offsets keep growing.
"""

from __future__ import annotations

import base64
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

ITEM_BYTES = 32 * 1024
"""Largest decoded payload of one stream item."""


@dataclass(frozen=True)
class TerminalExit:
    reason: str
    returncode: int | None

    def as_dict(self) -> dict[str, Any]:
        return {"reason": self.reason, "returncode": self.returncode}


class TermLog:
    def __init__(self, capacity: int) -> None:
        if capacity < 1:
            raise ValueError("capacity must be positive")
        self.capacity = capacity
        self._cond = threading.Condition()
        self._chunks: deque[tuple[int, bytes]] = deque()  # (offset, data), contiguous
        self._start = 0  # offset of the oldest byte kept
        self._head = 0  # offset after the newest byte
        self._acked = 0
        self._readers = 0
        self._generation = 0
        self._exit: TerminalExit | None = None
        self._closed = False

    # ---------------------------------------------------------------- state
    @property
    def head(self) -> int:
        return self._head

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def exit(self) -> TerminalExit | None:
        return self._exit

    @property
    def closed(self) -> bool:
        return self._closed

    def snapshot(self) -> tuple[int, bytes]:
        """The kept bytes of this epoch: (offset of the first, bytes)."""
        with self._cond:
            return self._start, b"".join(piece for _, piece in self._chunks)

    def room(self) -> int:
        """Bytes ``append`` accepts now without waiting."""
        with self._cond:
            return self._room()

    def _room(self) -> int:
        if self._readers == 0:
            return self.capacity
        return self.capacity - (self._head - self._acked)

    # --------------------------------------------------------------- writing
    def append(self, data: bytes, *, timeout: float | None = 0.0) -> bool:
        """Append ``data`` in order. ``timeout=0``: all or nothing now (False
        when there is no room); otherwise wait up to ``timeout`` seconds
        (None: until room or close) and write in pieces as room appears.
        Returns False if the log was closed or the deadline passed with
        bytes left (the bytes written so far stay written, in order)."""
        if not data:
            return True
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            if timeout == 0:
                if self._closed or len(data) > self._room():
                    return False
                self._put(data)
                return True
            view = memoryview(data)
            while view:
                n = self._write_some(view, deadline)
                if n == 0:
                    return False
                view = view[n:]
            return True

    def write_some(self, data: bytes, *, timeout: float | None) -> int:
        """Write as much of ``data`` as there is room for, waiting up to
        ``timeout`` for some room; returns the count written (0: deadline
        passed or closed). Bytes are taken from the front, in order."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            return self._write_some(memoryview(data), deadline)

    def _write_some(self, view: memoryview, deadline: float | None) -> int:
        while not self._closed and self._room() <= 0:
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return 0
            self._cond.wait(left)
        if self._closed or not view:
            return 0
        n = min(len(view), self._room())
        self._put(bytes(view[:n]))
        return n

    def _put(self, data: bytes) -> None:
        for i in range(0, len(data), ITEM_BYTES):
            piece = data[i : i + ITEM_BYTES]
            self._chunks.append((self._head, piece))
            self._head += len(piece)
        while self._chunks and self._head - (self._chunks[0][0] + len(self._chunks[0][1])) >= (
            self.capacity
        ):
            self._chunks.popleft()
        if self._chunks and self._head - self._chunks[0][0] > self.capacity:
            off, piece = self._chunks[0]
            cut = self._head - self.capacity - off
            self._chunks[0] = (off + cut, piece[cut:])
        self._start = self._chunks[0][0] if self._chunks else self._head
        self._cond.notify_all()

    def finish(self, exit_info: TerminalExit) -> None:
        """The attached process ended: streams send ``exit`` after the bytes."""
        with self._cond:
            self._exit = exit_info
            self._cond.notify_all()

    def reset(self) -> int:
        """Forget the content; returns the new generation."""
        with self._cond:
            self._generation += 1
            self._chunks.clear()
            self._start = self._acked = self._head
            self._exit = None
            self._cond.notify_all()
            return self._generation

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    # --------------------------------------------------------------- reading
    def ack(self, generation: int, offset: int) -> None:
        """The page's emulator consumed every byte before ``offset``."""
        with self._cond:
            if generation != self._generation:
                return
            offset = min(offset, self._head)
            if offset > self._acked:
                self._acked = offset
                self._cond.notify_all()

    def open_reader(self, generation: int, start: int) -> None:
        with self._cond:
            self._readers += 1
            if generation == self._generation:
                self._acked = max(self._acked, min(start, self._head))
            else:
                self._acked = max(self._acked, self._start)
            self._cond.notify_all()

    def close_reader(self) -> None:
        with self._cond:
            self._readers = max(0, self._readers - 1)
            self._cond.notify_all()

    def next_item(
        self, generation: int, position: int, timeout: float | None
    ) -> tuple[dict[str, Any] | None, int]:
        """The next stream item for a reader at ``position``: (item, new
        position). Item None: nothing within ``timeout``. A reader of an
        older generation gets ``{"reset": True}`` and must restart at the
        returned position with the current generation."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                if generation != self._generation:
                    return {"reset": True, "epoch": self._generation}, self._start
                if position < self._start:
                    return {"gap": {"from": position, "to": self._start}}, self._start
                if position < self._head:
                    for off, piece in self._chunks:
                        if off <= position < off + len(piece):
                            data = piece[position - off :]
                            item = {"o": position, "b": base64.b64encode(data).decode("ascii")}
                            return item, position + len(data)
                if self._exit is not None:
                    return {"exit": self._exit.as_dict()}, position
                if self._closed:
                    return None, position
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return None, position
                self._cond.wait(left)

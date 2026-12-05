"""The lossless text behind ``ui.StreamingText`` and ``ui.StreamingMarkdown``
(wire v1, reports/final-cycle/F02C/DESIGN.md).

Unlike the terminal's ring, nothing is ever dropped: the whole text of the
current epoch is kept, bounded by ``max_chars`` (code points). An append that
would pass the limit appends nothing, fails the stream and raises
``StreamLimitError``. Readers (one per open page) keep their own offsets, so
several windows can show one component, and a reloaded page resumes where it
stopped. ``reset`` starts a new epoch with new text; readers of the old epoch
get a ``reset`` item and start again at offset 0.
"""

from __future__ import annotations

import bisect
import threading
import time
from typing import Any

from ..errors import StreamLimitError, ValidationError

ITEM_CHARS = 8 * 1024
"""Most code points in one stream item (at most 32 KiB of UTF-8)."""


class TextLog:
    def __init__(self, max_chars: int, text: str = "") -> None:
        if isinstance(max_chars, bool) or not isinstance(max_chars, int) or max_chars < 1:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"max_chars must be a positive int, got {max_chars!r}")
        self.max_chars = max_chars
        self._cond = threading.Condition()
        self._starts: list[int] = []  # offset of each piece
        self._pieces: list[str] = []
        self._length = 0
        self._epoch = 0
        self._status = "streaming"
        self._message = ""
        self._closed = False
        if text:
            self.append(text)

    # ---------------------------------------------------------------- state
    @property
    def epoch(self) -> int:
        return self._epoch

    @property
    def length(self) -> int:
        return self._length

    @property
    def status(self) -> str:
        return self._status

    @property
    def message(self) -> str:
        return self._message

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def text(self) -> str:
        with self._cond:
            if len(self._pieces) > 1:  # compact, so reading stays cheap
                self._pieces = ["".join(self._pieces)]
                self._starts = [0]
            return self._pieces[0] if self._pieces else ""

    # -------------------------------------------------------------- writers
    def append(self, delta: str) -> None:
        if not isinstance(delta, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"append() takes str, got {type(delta).__name__}")
        if not delta:
            return
        with self._cond:
            if self._status != "streaming":
                raise ValidationError("the stream is finished; call reset() first")
            if self._length + len(delta) > self.max_chars:
                self._end("failed", f"limit of {self.max_chars} characters reached")
                raise StreamLimitError(self._message)
            self._starts.append(self._length)
            self._pieces.append(delta)
            self._length += len(delta)
            self._cond.notify_all()

    def finish(self) -> None:
        with self._cond:
            if self._status == "streaming":
                self._end("finished", "")

    def fail(self, message: str) -> None:
        with self._cond:
            if self._status == "streaming":
                self._end("failed", str(message))

    def _end(self, status: str, message: str) -> None:
        self._status = status
        self._message = message
        self._cond.notify_all()

    def reset(self, text: str = "") -> int:
        """Replace the text; returns the new epoch."""
        if len(text) > self.max_chars:
            raise StreamLimitError(f"limit of {self.max_chars} characters reached")
        with self._cond:
            self._epoch += 1
            self._starts, self._pieces, self._length = [], [], 0
            self._status, self._message = "streaming", ""
            self._cond.notify_all()
        if text:
            self.append(text)
        return self._epoch

    def close(self) -> None:
        """Wake every reader; they end (the component left the page)."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()

    # -------------------------------------------------------------- readers
    def next_item(
        self, epoch: int, position: int, timeout: float | None
    ) -> tuple[dict[str, Any] | None, int]:
        """The next item for a reader of ``epoch`` at ``position``: (item, new
        position). None: nothing within ``timeout`` (or closed)."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            while True:
                if epoch != self._epoch:
                    return {"reset": True, "epoch": self._epoch}, 0
                if position > self._length or position < 0:
                    raise ValidationError(
                        f"offset {position} is outside the text (0..{self._length})"
                    )
                if position < self._length:
                    return self._item(position)
                if self._status != "streaming":
                    return {"finish": {"status": self._status, "message": self._message}}, position
                if self._closed:
                    return None, position
                left = None if deadline is None else deadline - time.monotonic()
                if left is not None and left <= 0:
                    return None, position
                self._cond.wait(left)

    def _item(self, position: int) -> tuple[dict[str, Any], int]:
        i = bisect.bisect_right(self._starts, position) - 1
        parts: list[str] = []
        n = 0
        while i < len(self._pieces) and n < ITEM_CHARS:
            piece = self._pieces[i]
            begin = position + n - self._starts[i]
            take = piece[begin : begin + ITEM_CHARS - n]
            parts.append(take)
            n += len(take)
            i += 1
        return {"o": position, "n": n, "t": "".join(parts)}, position + n

"""``ui.StreamingText`` and ``ui.StreamingMarkdown`` runtime (F02C, wire v1 in
reports/final-cycle/F02C/DESIGN.md).

The text lives in a ``TextLog`` in Python; pages read it through the
``ui_internal.text_stream`` RPC stream, so the text is never part of the tree
snapshot or of the lossy ``append`` op. Every method is thread-safe and never
blocks.
"""

from __future__ import annotations

from typing import Literal, cast

from .._component import TREE_LOCK, Component
from .._textlog import TextLog
from ._generated import StreamingMarkdown as _StreamingMarkdown
from ._generated import StreamingText as _StreamingText

__all__ = ["StreamingMarkdown", "StreamingText", "StreamingTextRuntime"]

DEFAULT_MAX_CHARS = 1_000_000


class StreamingTextRuntime(Component):
    """Python side of the streaming text components."""

    _log_obj: TextLog | None = None

    @property
    def _log(self) -> TextLog:
        value = self.get_prop("max_chars") if "max_chars" in self.PROPS else None
        limit = value if isinstance(value, int) else DEFAULT_MAX_CHARS
        log = self._log_obj
        if log is None:
            log = self._log_obj = TextLog(limit)
            self._add_cleanup(log.close)
        else:
            log.max_chars = limit  # a later max_chars applies to later appends
        return log

    def append(self, delta: str) -> None:
        """Add ``delta`` at the end. Raises ``StreamLimitError`` (appending
        nothing, and showing the stream as failed) past ``max_chars``, and
        ``ValidationError`` after :meth:`finish`/:meth:`fail` until :meth:`reset`."""
        self._log.append(delta)

    def finish(self) -> None:
        """The text is complete: the page shows its final form."""
        self._log.finish()

    def fail(self, message: str) -> None:
        """End the stream with an error shown under the text."""
        self._log.fail(message)

    def reset(self, text: str = "") -> None:
        """Replace the text with ``text`` and start streaming again; updates
        still on their way to the page for the old text are dropped there."""
        epoch = self._log.reset(text)
        # A page whose stream ended (finish/fail) learns of the new text this way.
        with TREE_LOCK:
            window = self._window
            if window is not None:
                window.queue_set(self, {"textEpoch": epoch})

    @property
    def status(self) -> Literal["streaming", "finished", "failed"]:
        return cast('Literal["streaming", "finished", "failed"]', self._log.status)

    @property
    def error(self) -> str:
        """The failure message ('' unless :attr:`status` is ``failed``)."""
        return self._log.message if self._log.status == "failed" else ""


class StreamingText(StreamingTextRuntime, _StreamingText):
    __doc__ = _StreamingText.__doc__

    @property
    def text(self) -> str:
        """The whole text so far."""
        return self._log.text


class StreamingMarkdown(StreamingTextRuntime, _StreamingMarkdown):
    __doc__ = _StreamingMarkdown.__doc__

    @property
    def markdown(self) -> str:
        """The whole Markdown source so far."""
        return self._log.text

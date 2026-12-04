"""Errors and timeouts: typed codes, sanitised messages, one place to map them.

Run: uv run python examples/patterns/errors_timeouts.py

What crosses the boundary is an ``RpcError`` with a ``code``. Raise your own
(``RpcError("NOT_FOUND", message, details)``) for expected failures: code,
message and JSON details reach the page unchanged. Any other exception is an
internal failure: the page sees ``INTERNAL_ERROR`` / "internal error", never
the text or traceback (those stay in the Python log). A call that exceeds its
``timeout`` (per method or the page's ``timeoutMs``) fails with ``TIMEOUT``; a
page that went away gives ``DISCONNECTED``.

``user_message`` is the single mapping from codes to what the user reads, used
by the page-side ``catch`` and by ``app.on_error`` for failures inside UI
callbacks. ``retry`` shows the retry rule: only ``TIMEOUT`` and
``DISCONNECTED`` are worth another attempt.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from neutralino import NativeError, RpcError, ui

T = TypeVar("T")

MESSAGES = {
    "NOT_FOUND": "That item does not exist.",
    "INVALID_PARAMS": "Please check the values you entered.",
    "TIMEOUT": "This is taking too long. Try again.",
    "DISCONNECTED": "The window lost its connection. Reload it.",
    "CANCELLED": "Cancelled.",
    "INTERNAL_ERROR": "Something went wrong. It has been logged.",
}
RETRYABLE = {"TIMEOUT", "DISCONNECTED"}
ITEMS = {"a": "Alpha", "b": "Beta"}


def user_message(err: BaseException) -> str:
    """The text for ``err``; unknown exceptions never leak their own message."""
    if isinstance(err, RpcError):
        return MESSAGES.get(err.code, MESSAGES["INTERNAL_ERROR"])
    if isinstance(err, NativeError):  # the runtime's own error (file missing, ...)
        return f"The system refused: {err.code}."
    if isinstance(err, TimeoutError):
        return MESSAGES["TIMEOUT"]
    return MESSAGES["INTERNAL_ERROR"]


async def retry(call: Callable[[], Awaitable[T]], attempts: int = 3, pause: float = 0.05) -> T:
    """Await ``call()``; retry only transient RpcErrors, at most ``attempts`` times."""
    for n in range(1, attempts + 1):
        try:
            return await call()
        except RpcError as err:
            if err.code not in RETRYABLE or n == attempts:
                raise
            await asyncio.sleep(pause * n)
    raise AssertionError("unreachable")


def build(app: ui.Application | ui.AsyncApplication) -> list[str]:
    shown: list[str] = []  # what on_error told the user, newest last

    @app.expose()
    def lookup(key: str) -> str:
        if key not in ITEMS:
            raise RpcError("NOT_FOUND", f"no item {key!r}", {"key": key})
        return ITEMS[key]

    @app.expose()
    def explode() -> None:
        raise RuntimeError("secret detail: /home/user/.config/token")  # never reaches the page

    @app.expose(timeout=0.3)
    async def slow(seconds: float) -> str:
        await asyncio.sleep(seconds)
        return "finished"

    @app.on_error
    def report(window: Any, err: BaseException) -> None:
        msg = user_message(err)
        shown.append(msg)
        if window is not None:  # the window whose callback failed
            ui.Window(window).notify(msg, title="Error", color="red")

    def not_found(ev: ui.Event) -> None:
        raise RpcError("NOT_FOUND", "no such record")

    def crash(ev: ui.Event) -> None:
        raise RuntimeError("secret detail: /home/user/.config/token")

    with app.page("/"), ui.Group():
        ui.Button("Missing record", on_click=not_found)
        ui.Button("Crash", on_click=crash, color="red")
    return shown


def main() -> None:
    app = ui.Application(title="Errors and timeouts", width=480, height=240)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

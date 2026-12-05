"""Windows stop path of ``stop_session`` (ADR-005), with stand-in client and process.

The pinned runtime on Windows drops ``app.exit`` when it arrives while the window
is still being created: WebView2 setup runs its own message loop
(``webview.h`` ``embed``), which discards the thread message that carries the
close. A hidden window does not hold ``start()`` until it exists, so a quick
``shutdown()`` lost its graceful stop and was killed after the grace period.
``stop_session`` therefore waits for the window (bounded) before ``app.exit``.

The stand-ins keep the real timing contract: ``RuntimeProcess.stop`` bounds the
graceful coroutine with ``wait_for(..., shutdown_grace)`` and
``wait_window_ready(timeout)`` raises ``NotReadyError`` after ``timeout``.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest

from neutralino import application
from neutralino.errors import NotReadyError

GRACE = 0.4


class FakeApp:
    def __init__(self, log: list[str]) -> None:
        self.log = log

    async def exit(self) -> None:
        self.log.append("app.exit")


class FakeClient:
    def __init__(self, log: list[str], *, ready_after: float | None) -> None:
        self.log = log
        self.closed = False
        self.ready_after = ready_after
        self.app = FakeApp(log)
        self.timeouts: list[float | None] = []

    async def wait_window_ready(self, timeout: float | None = None) -> None:
        self.timeouts.append(timeout)
        assert timeout is not None
        if self.ready_after is None or self.ready_after > timeout:
            await asyncio.sleep(timeout)
            raise NotReadyError("the runtime has not created its window yet")
        await asyncio.sleep(self.ready_after)
        self.log.append("window ready")

    async def close(self) -> None:
        self.closed = True
        self.log.append("close")


class FakeLimits:
    shutdown_grace = GRACE


class FakeProcess:
    """``RuntimeProcess.stop`` on Windows: the graceful coroutine gets one grace."""

    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.limits = FakeLimits()

    async def stop(self, *, graceful: Any = None) -> int:
        self.log.append("stop")
        with contextlib.suppress(Exception):
            await asyncio.wait_for(graceful, self.limits.shutdown_grace)
        return 0


@pytest.fixture(autouse=True)
def _windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(application, "is_windows", lambda: True)


async def test_app_exit_waits_for_the_window() -> None:
    log: list[str] = []
    client = FakeClient(log, ready_after=0.05)
    await application.stop_session(client, FakeProcess(log))  # type: ignore[arg-type]
    assert log == ["stop", "window ready", "app.exit", "close"]


async def test_app_exit_is_still_sent_when_the_window_never_appears() -> None:
    # A page without the client library never reports readiness: the wait must
    # end early enough that app.exit still goes out inside the same grace.
    log: list[str] = []
    client = FakeClient(log, ready_after=None)
    await application.stop_session(client, FakeProcess(log))  # type: ignore[arg-type]
    assert log == ["stop", "app.exit", "close"]
    (waited,) = client.timeouts
    assert waited is not None and waited < GRACE

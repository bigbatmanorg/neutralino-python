"""Windows stop path of ``stop_session`` (ADR-005), with stand-in client and process.

The pinned runtime on Windows drops ``app.exit`` when it arrives while the window
is still being created: WebView2 setup runs its own message loop
(``webview.h`` ``embed``), which discards the thread message that carries the
close. A hidden window does not hold ``start()`` until it exists, so a quick
``shutdown()`` lost its graceful stop and was killed after the grace period.
``stop_session`` therefore waits for the window (bounded) before ``app.exit``.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from neutralino import application
from neutralino.errors import NotReadyError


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
        if self.ready_after is None:
            raise NotReadyError("the runtime has not created its window yet")
        await asyncio.sleep(self.ready_after)
        self.log.append("window ready")

    async def close(self) -> None:
        self.closed = True
        self.log.append("close")


class FakeLimits:
    shutdown_grace = 5.0


class FakeProcess:
    def __init__(self, log: list[str]) -> None:
        self.log = log
        self.limits = FakeLimits()

    async def stop(self, *, graceful: Any = None) -> int:
        self.log.append("stop")
        await graceful
        return 0


@pytest.fixture(autouse=True)
def _windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(application, "is_windows", lambda: True)


async def test_app_exit_waits_for_the_window() -> None:
    log: list[str] = []
    client = FakeClient(log, ready_after=0.05)
    await application.stop_session(client, FakeProcess(log))  # type: ignore[arg-type]
    assert log == ["stop", "window ready", "app.exit", "close"]
    assert client.timeouts == [FakeLimits.shutdown_grace]


async def test_app_exit_is_still_sent_when_the_window_never_appears() -> None:
    log: list[str] = []
    client = FakeClient(log, ready_after=None)
    await application.stop_session(client, FakeProcess(log))  # type: ignore[arg-type]
    assert log == ["stop", "app.exit", "close"]

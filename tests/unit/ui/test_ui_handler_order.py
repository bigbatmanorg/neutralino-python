"""Handlers of one component event run one at a time, in event order (like core
event subscriptions); different components still run concurrently."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from neutralino import ui

ENDPOINT = object()


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


class Built:
    def __init__(self, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> None:
        self.loop = loop
        self.app = ui.AsyncApplication(title="order")
        self.session = self.app._core.main  # pyright: ignore[reportPrivateUsage]
        self.log: list[Any] = []
        self.release = threading.Event()
        with self.app.page("/"):
            self.slider = ui.Slider(value=0, on_change=self.slow_first)
            self.other = ui.Button("x", on_click=lambda: self.log.append("other"))
            self.coro = ui.Button("y", on_click=self.async_handler)
        monkeypatch.setattr(self.session, "_kick", lambda: None)
        self.session.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
        self.n = 0

    def slow_first(self, ev: ui.ChangeEvent) -> None:
        if ev.value == 1:
            self.release.wait(5)  # held until the test lets it finish
        self.log.append(ev.value)

    async def async_handler(self) -> None:
        self.n_async = getattr(self, "n_async", 0) + 1
        me = self.n_async
        if me == 1:
            await asyncio.sleep(0.2)
        self.log.append(f"async{me}")

    def send(self, comp: ui.Component, name: str, payload: Any) -> None:
        self.n += 1
        e: dict[str, Any] = {"eid": f"e{self.n}", "id": comp.id, "name": name}
        if payload is not None:
            e["payload"] = payload
        r = self.session.handle_events([e])
        assert r["accepted"] == 1, r

    def until(self, cond: Any, timeout: float = 5) -> None:
        async def wait() -> None:
            end = time.monotonic() + timeout
            while not cond():
                if time.monotonic() > end:
                    raise TimeoutError(self.log)
                await asyncio.sleep(0.01)

        self.loop.run_until_complete(wait())


@pytest.fixture
def b(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> Iterator[Built]:
    built = Built(loop, monkeypatch)
    yield built
    built.release.set()
    loop.run_until_complete(built.app._core.engine.shutdown(grace=1))  # pyright: ignore[reportPrivateUsage]


def test_sync_handlers_of_one_event_run_in_order(b: Built) -> None:
    for v in (1, 2, 3):
        b.send(b.slider, "change", {"value": v})
    b.send(b.other, "click", None)
    # another component is not held up by the slow handler
    b.until(lambda: "other" in b.log)
    assert b.log == ["other"]
    b.release.set()
    b.until(lambda: len(b.log) == 4)
    assert b.log == ["other", 1, 2, 3]


def test_async_handlers_of_one_event_run_in_order(b: Built) -> None:
    b.send(b.coro, "click", None)
    b.send(b.coro, "click", None)
    b.until(lambda: len(b.log) == 2)
    assert b.log == ["async1", "async2"]

"""P05.02: CustomComponent events from the page are validated and bounded;
failures reported by the page reach the component's on_error or, without one,
the application's on_error as ``ui.CustomComponentError``."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._bases import MAX_CUSTOM_EVENT_BYTES  # pyright: ignore[reportPrivateUsage]

ENDPOINT = object()


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


class Built:
    def __init__(self, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = ui.AsyncApplication(title="custom")
        self.session = self.app._core.main  # pyright: ignore[reportPrivateUsage]
        self.app_errors: list[tuple[Any, BaseException]] = []
        self.app.on_error(lambda w, e: self.app_errors.append((w, e)))
        self.ran: list[tuple[str, Any]] = []
        with self.app.page("/"):
            self.plain = ui.CustomComponent("plain-x", props={"a": 1}, on_event=lambda e: None)
            self.handled = ui.CustomComponent("handled-x", on_error=lambda e: None)
        monkeypatch.setattr(self.session, "_kick", lambda: None)
        monkeypatch.setattr(
            self.session, "run_handler", lambda h, ev: self.ran.append((ev.name, ev.payload))
        )
        self.session.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
        self.n = 0

    def send(self, comp: ui.Component, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.n += 1
        return self.session.handle_events(
            [{"eid": f"e{self.n}", "id": comp.id, "name": name, "payload": payload}]
        )


@pytest.fixture
def b(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> Built:
    return Built(loop, monkeypatch)


def test_valid_event_is_delivered(b: Built) -> None:
    r = b.send(b.plain, "event", {"name": "clicked", "data": {"count": 1, "xs": [1, 2.5, None]}})
    assert r == {"accepted": 1, "rejected": 0}
    assert b.ran == [("event", {"name": "clicked", "data": {"count": 1, "xs": [1, 2.5, None]}})]


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "Bad-Name", "data": None},
        {"name": "", "data": None},
        {"name": 3, "data": None},
        {"data": 1},
        {"name": "x" * 65, "data": None},
        {"name": "ok", "data": {"n": float("nan")}},
        {"name": "ok", "data": 2**60},
        {"name": "ok", "data": "x" * (MAX_CUSTOM_EVENT_BYTES + 1)},
    ],
)
def test_invalid_or_oversized_events_are_rejected(b: Built, payload: dict[str, Any]) -> None:
    assert b.send(b.plain, "event", payload) == {"accepted": 0, "rejected": 1}
    assert b.ran == []


def test_event_at_the_limit_is_accepted(b: Built) -> None:
    data = "x" * (MAX_CUSTOM_EVENT_BYTES - 2)  # JSON string quotes count
    assert b.send(b.plain, "event", {"name": "big", "data": data})["accepted"] == 1


def test_error_without_handler_goes_to_the_application_on_error(b: Built) -> None:
    r = b.send(b.plain, "error", {"phase": "mount", "message": "TypeError: boom"})
    assert r["accepted"] == 1 and b.ran == []
    [(window, err)] = b.app_errors
    assert window is b.session
    assert isinstance(err, ui.CustomComponentError)
    assert (err.component, err.phase, err.message) == ("plain-x", "mount", "TypeError: boom")
    assert "plain-x" in str(err)


def test_error_with_a_component_handler_stays_with_the_component(b: Built) -> None:
    b.send(b.handled, "error", {"phase": "render", "message": "m" * 2000})
    assert b.app_errors == []
    assert b.ran == [("error", {"phase": "render", "message": "m" * 500})]


@pytest.mark.parametrize(
    "payload",
    [{"phase": "explode", "message": "x"}, {"phase": "mount"}, {"phase": "mount", "message": 1}],
)
def test_malformed_error_reports_are_rejected(b: Built, payload: dict[str, Any]) -> None:
    assert b.send(b.plain, "error", payload) == {"accepted": 0, "rejected": 1}
    assert b.app_errors == []


def test_error_without_any_on_error_is_logged(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch, caplog: Any
) -> None:
    app = ui.AsyncApplication(title="custom")
    s = app._core.main  # pyright: ignore[reportPrivateUsage]
    with app.page("/"):
        c = ui.CustomComponent("lonely-x")
    monkeypatch.setattr(s, "_kick", lambda: None)
    s.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
    notices: list[Any] = []
    monkeypatch.setattr(s, "notify", lambda *a, **k: notices.append(a))
    with caplog.at_level("WARNING", logger="neutralino.ui"):
        s.handle_events(
            [
                {
                    "eid": "e1",
                    "id": c.id,
                    "name": "error",
                    "payload": {"phase": "update", "message": "m"},
                }
            ]
        )
    assert "lonely-x" in caplog.text and "update" in caplog.text
    assert notices == []  # the page already shows the error in place of the component
    assert app._core.error_count == 1  # pyright: ignore[reportPrivateUsage]

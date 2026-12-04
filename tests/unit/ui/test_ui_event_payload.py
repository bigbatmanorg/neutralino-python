"""Typed event payloads declared in contracts (``events[].payload``)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import ClassVar

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._component import Component, EventSpec, PropSpec


class Pager(Component):
    TYPE: ClassVar[str] = "Pager"
    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "change": EventSpec("change", payload=PropSpec("value", "value", "integer", minimum=1)),
        "ping": EventSpec("ping"),
    }


def make() -> Pager:
    with ui.detached():
        return Pager()


def test_payload_value_is_converted() -> None:
    ev = make()._on_client_event("change", {"value": 3})  # pyright: ignore[reportPrivateUsage]
    assert ev.payload == {"value": 3}


@pytest.mark.parametrize("bad", [{"value": 0}, {"value": "2"}, {"value": True}, {"other": 1}])
def test_payload_invalid_rejected(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make()._on_client_event("change", bad)  # pyright: ignore[reportPrivateUsage]


def test_untyped_event_passes_payload_through() -> None:
    ev = make()._on_client_event("ping", {"x": 1})  # pyright: ignore[reportPrivateUsage]
    assert ev.payload == {"x": 1}


def test_value_constraints_rechecked_server_side() -> None:
    with ui.detached():
        t = ui.TextInput(value="a", max_length=3)
    t._on_client_event("change", {"value": "abc"})  # pyright: ignore[reportPrivateUsage]
    assert t.value == "abc"
    with pytest.raises(ValidationError):
        t._on_client_event("change", {"value": "abcd"})  # pyright: ignore[reportPrivateUsage]
    assert t.value == "abc"


def test_set_theme_accepts_python_keyword_names() -> None:
    from neutralino.ui._theme import normalize_theme

    t = normalize_theme({"colorScheme": "light", "color_scheme": "dark", "primary_color": "red"})
    assert t["colorScheme"] == "dark" and t["primaryColor"] == "red"


@pytest.mark.parametrize(
    "href",
    ["https://example.org/a?b=1", "http://localhost:8080", "mailto:a@b.c", "#/settings", "#top"],
)
def test_url_kind_accepts_safe_links(href: str) -> None:
    with ui.detached():
        assert ui.Anchor(href=href).href == href


@pytest.mark.parametrize(
    "href",
    [
        "javascript:alert(1)",
        "data:text/html,x",
        "file:///etc/passwd",
        "vbscript:x",
        "/local",
        "https://a b",
        'https://x"onmouseover=1',
    ],
)
def test_url_kind_rejects_unsafe_links(href: str) -> None:
    with ui.detached(), pytest.raises(ValidationError):
        ui.Anchor(href=href)

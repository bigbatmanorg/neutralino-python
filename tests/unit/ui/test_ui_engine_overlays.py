"""Engine additions for P03.06: responsive common props, the page ``overlays``
slot that follows the window across routes, and the ``title`` op."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._session import WindowSession

ENDPOINT = object()


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


def mounted(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> WindowSession:
    app = ui.AsyncApplication(title="t")
    with app.page("/"):
        ui.Text("a")
    with app.page("/b"):
        ui.Text("b")
    s: WindowSession = app._core.main  # pyright: ignore[reportPrivateUsage]
    monkeypatch.setattr(s, "_kick", lambda: None)
    s.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
    return s


def take(s: WindowSession) -> list[dict[str, Any]]:
    return s._take_ops()  # pyright: ignore[reportPrivateUsage]


def test_visible_from_hidden_from_are_common_breakpoint_props() -> None:
    with ui.detached():
        t = ui.Text("x", visible_from="sm", hidden_from="lg")
        b = ui.Button("y")
    node = t.to_node()
    assert node["props"]["visibleFrom"] == "sm"
    assert node["props"]["hiddenFrom"] == "lg"
    b.update(visible_from="md")
    assert b.get_prop("visible_from") == "md"
    with pytest.raises(ValidationError):
        b.update(hidden_from="xxl")
    with ui.detached(), pytest.raises(ValidationError):
        ui.Text("x", visible_from="huge")  # type: ignore[arg-type]


def test_page_has_overlays_slot_separate_from_children() -> None:
    page = ui.Page("/")
    with ui.detached():
        m = ui.Modal(opened=True)
    page.add(m, slot="overlays")
    assert page.children == ()
    assert page.slot("overlays") == (m,)
    assert page.to_node()["slots"]["overlays"][0]["id"] == m.id


def test_overlays_follow_navigation(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = mounted(loop, monkeypatch)
    take(s)
    with ui.detached():
        m = ui.Modal(opened=True, title="m")
    s.current_page().add(m, slot="overlays")
    assert [o["op"] for o in take(s)] == ["insert"]
    s.navigate("/b")
    ops = take(s)
    assert [o["op"] for o in ops] == ["remove", "route"]
    route = ops[-1]
    assert route["root"]["slots"]["overlays"][0]["id"] == m.id
    assert s.pages["/"].slot("overlays") == ()
    assert s.nodes[m.id] is m and not m.disposed


def test_title_op_is_a_known_op() -> None:
    from neutralino.ui._protocol import OPS

    assert "title" in OPS

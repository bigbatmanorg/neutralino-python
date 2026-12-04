"""OverlayComponent: page-requested open/close and committed contract values."""

from __future__ import annotations

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._events import ChangeEvent


def test_popover_open_and_close_commit_opened() -> None:
    with ui.detached():
        pop = ui.Popover(opened=False)
    pop._on_client_event("open", {})  # pyright: ignore[reportPrivateUsage]
    assert pop.opened is True
    pop._on_client_event("close", {})  # pyright: ignore[reportPrivateUsage]
    assert pop.opened is False


def test_modal_ignores_open_request() -> None:
    with ui.detached():
        modal = ui.Modal(opened=False)
    modal._on_client_event("open", {})  # pyright: ignore[reportPrivateUsage]
    assert modal.opened is False


def test_tour_step_commits_with_change_event() -> None:
    with ui.detached():
        tour = ui.Tour(opened=True, step=0)
    ev = tour._on_client_event("change", {"value": 2})  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ev, ChangeEvent)
    assert tour.step == 2 and ev.value == 2 and ev.previous == 0
    with pytest.raises(ValidationError):
        tour._on_client_event("change", {})  # pyright: ignore[reportPrivateUsage]
    tour.step = 1  # Python assignment bumps the value revision
    assert tour._value_rev == 1  # pyright: ignore[reportPrivateUsage]

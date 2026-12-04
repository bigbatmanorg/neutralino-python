"""Typed event objects passed to UI callbacks."""

from __future__ import annotations

import datetime as _dt
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Generic, TypeAlias, TypeVar, cast

if TYPE_CHECKING:
    from ._behaviours import Environment
    from ._component import Component
    from ._schedule import ScheduleEvent
    from ._session import WindowSession
    from .components._extensions import DroppedFile, RejectedFile

__all__ = [
    "ChangeEvent",
    "DropEvent",
    "EmojiEvent",
    "EnvironmentEvent",
    "Event",
    "Handler",
    "IdleEvent",
    "ReorderEvent",
    "RowActionEvent",
    "ScheduleEventChange",
    "ScheduleRangeEvent",
    "ScheduleSlotEvent",
    "SpotlightActionEvent",
    "SubmitEvent",
    "TableEvent",
]

T = TypeVar("T")
E = TypeVar("E", bound="Event")


@dataclass
class Event:
    """A frontend event delivered to a Python callback.

    ``payload`` is the validated JSON payload; typed subclasses expose it as
    attributes. ``window`` is the logical window the event came from.
    """

    name: str
    sender: Component
    payload: dict[str, Any] = field(default_factory=dict[str, Any])
    window: WindowSession | None = None


@dataclass
class ChangeEvent(Event, Generic[T]):
    """A committed value change of an input (``value`` is already stored)."""

    value: T | None = None
    previous: T | None = None


@dataclass
class SubmitEvent(Event):
    """Form submission: ``values`` is the validated snapshot keyed by field name."""

    values: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass
class TableEvent(Event):
    """DataTable selection/sort/cell events: ``keys`` are row keys."""

    keys: list[Any] = field(default_factory=list[Any])
    column: str | None = None
    value: Any = None


@dataclass
class EnvironmentEvent(Event):
    """The page reported its environment (``environment_change``).

    ``environment`` is the new snapshot (also ``Window.environment``);
    ``changed`` names the fields that differ from the previous report (all
    fields on the first report of a page load).
    """

    environment: Environment | None = None
    changed: frozenset[str] = frozenset()


@dataclass
class IdleEvent(Event):
    """``idle_change``: ``idle`` is True after the idle timeout without user
    input, False on the next input (see ``Window.set_idle_timeout``)."""

    idle: bool = False


@dataclass
class RowActionEvent(Event):
    action: str = ""
    key: Any = None


@dataclass
class ScheduleRangeEvent(Event):
    """``range_change`` of a schedule view: the user navigated (date or view).

    ``start``..``end`` is the visible range (inclusive dates) computed in
    Python from ``date``, ``view`` and the week settings; a provider set
    with ``set_provider`` has already been asked for it.
    """

    date: _dt.date | None = None
    view: str | None = None
    start: _dt.date | None = None
    end: _dt.date | None = None


@dataclass
class ScheduleEventChange(Event):
    """``event_click``/``event_drop``/``event_resize`` of a schedule view.

    ``event`` is the Python event it refers to (``None`` if Python no longer
    has it); ``start``/``end``/``resource_id`` are the proposed placement
    (the current one for clicks). Nothing changes until Python accepts:
    call :meth:`accept` (or assign ``events``) to apply the move/resize.
    """

    event: ScheduleEvent | None = None
    event_id: str | int | None = None
    start: _dt.datetime | _dt.date | None = None
    end: _dt.datetime | _dt.date | None = None
    resource_id: str | int | None = None

    def accept(self) -> ScheduleEvent | None:
        """Apply the proposed placement to the sender's events; returns the new event."""
        apply = getattr(self.sender, "apply_change", None)
        return cast("ScheduleEvent | None", apply(self)) if callable(apply) else None


@dataclass
class ScheduleSlotEvent(Event):
    """``slot_click``/``slot_select``/``day_click`` of a schedule view: an
    empty time range (or day, ``all_day=True``) the user picked."""

    start: _dt.datetime | _dt.date | None = None
    end: _dt.datetime | _dt.date | None = None
    resource_id: str | int | None = None
    all_day: bool = False


@dataclass
class DropEvent(Event):
    """``drop`` of a Dropzone: validated ``files`` and all ``rejected`` ones."""

    files: list[DroppedFile] = field(default_factory=list["DroppedFile"])
    rejected: list[RejectedFile] = field(default_factory=list["RejectedFile"])


@dataclass
class EmojiEvent(Event):
    """``select`` of an emoji picker: bundled emoji ``id``, the picked
    character ``emoji`` (skin tone applied) and its ``emoji_name``."""

    id: str = ""
    emoji: str = ""
    emoji_name: str = ""


@dataclass
class SpotlightActionEvent(Event):
    """``action`` of a Spotlight: the triggered ``action`` id and its data."""

    action: str = ""
    item: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass
class ReorderEvent(Event):
    """``reorder`` of a DragDropList: the new key ``order`` (already stored
    in ``items``), the moved ``key`` and its ``from_index``/``to_index``."""

    order: list[str] = field(default_factory=list[str])
    previous: list[str] = field(default_factory=list[str])
    key: str = ""
    from_index: int = 0
    to_index: int = 0


Handler: TypeAlias = Callable[[], Awaitable[Any] | Any] | Callable[[E], Awaitable[Any] | Any]
AnyHandler: TypeAlias = Callable[..., Any]
EventFactory: TypeAlias = Callable[[str, "Component", Mapping[str, Any]], Event]

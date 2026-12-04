"""Data and card blocks (P04.07): metrics, cards, people tables, tables, grids.

Every block is a plain composition of ``neutralino.ui`` components with typed
constructor arguments; none adds a renderer adapter, a page command or global
state. The data comes from the application: values are pushed with
``set_stats``/``set_items``/``set_rows`` (Python to page) and user intent comes
back as typed events (``StatsEvent``, ``CardEvent``, ``UserEvent``) or the
inner ``DataTable``'s own events. Large data is always answered by a
``DataTable`` provider in bounded pages (a local ``rows=`` list is served
through the same bounded provider path); nothing sends a whole dataset.

Variants (``StatsCard(variant="ring")`` ...) are selected through parameters,
not copies.
"""

from __future__ import annotations

import datetime as _dt
import inspect
import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, cast

from ...errors import ValidationError
from ...types import UNSET, Unset
from .._bases import Provider, TablePage, TableQuery
from .._component import Component, Container, EventSpec
from .._events import Event, Handler, RowActionEvent, TableEvent
from .._filters import FilterPanel
from .._tables import Column, RowAction
from ..components import (
    ActionIcon,
    Anchor,
    Avatar,
    Badge,
    Box,
    Button,
    Card,
    CardSection,
    Center,
    Collapse,
    DataTable,
    Grid,
    GridColumn,
    Group,
    Icon,
    Image,
    Loader,
    Modal,
    NumberInput,
    Pagination,
    Paper,
    Progress,
    RingProgress,
    SegmentedControl,
    Select,
    SimpleGrid,
    Skeleton,
    Stack,
    Text,
    Textarea,
    TextInput,
    ThemeIcon,
    UnstyledButton,
)
from ..components import EmptyState as _EmptyState

__all__ = [
    "CardEvent",
    "DashboardGrid",
    "EmptyState",
    "FilterPanel",
    "GridAction",
    "InfoCard",
    "StatItem",
    "StatsCard",
    "StatsEvent",
    "StatsGrid",
    "TableBlock",
    "UserCard",
    "UserEvent",
    "UsersTable",
]

_MAX_TEXT = 500
_MAX_ITEMS = 200
_MAX_ROWS = 100_000
_EMAIL = re.compile(r"^[^@\s]{1,100}@[^@\s]{1,100}\.[^@\s]{1,60}$")


# ------------------------------------------------------------------ helpers
def _finite(path: str, v: Any, *, allow_none: bool = False) -> float | None:
    if v is None and allow_none:
        return None
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValidationError(f"{path}: expected a finite number")
    return v


def _number(path: str, v: Any) -> float:
    return cast("float", _finite(path, v))


def _text(path: str, v: Any, *, limit: int = _MAX_TEXT) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise ValidationError(f"{path}: expected text of at most {limit} characters")
    return v


def _choice(path: str, v: Any, allowed: Sequence[str]) -> str:
    if not isinstance(v, str) or v not in allowed:
        raise ValidationError(f"{path}: one of {list(allowed)}")
    return v


def _iso(path: str, v: Any) -> _dt.date:
    if isinstance(v, _dt.datetime):
        raise ValidationError(f"{path}: expected a date, not a datetime")
    if isinstance(v, _dt.date):
        return v
    if isinstance(v, str):
        try:
            return _dt.date.fromisoformat(v)
        except ValueError:
            pass
    raise ValidationError(f"{path}: expected an ISO date (YYYY-MM-DD)")


def _num(v: float, decimals: int = 0, prefix: str = "", suffix: str = "") -> str:
    return f"{prefix}{v:,.{decimals}f}{suffix}"


def _percent(value: float, goal: float | None) -> float:
    if goal is None or goal <= 0:
        return 0.0
    return max(0.0, min(100.0, value / goal * 100))


def _list(path: str, values: Sequence[Any]) -> list[Any]:
    if isinstance(values, (str, Mapping)) or not isinstance(values, Sequence):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError(f"{path}: expected a list")
    out = list(values)
    if len(out) > _MAX_ITEMS:
        raise ValidationError(f"{path}: at most {_MAX_ITEMS}")
    return out


def _strings(path: str, values: Sequence[str], limit: int = 100) -> list[str]:
    return [_text(path, v, limit=limit) for v in _list(path, values)]


def _pairs(path: str, values: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
    return [(_text(path, a, limit=100), _text(path, b, limit=100)) for a, b in _list(path, values)]


def _str(v: Any) -> str:
    return v if isinstance(v, str) else ""


def _icon(name: str, **kw: Any) -> Icon:
    """An ``Icon`` by registry name (unknown names show a placeholder)."""
    return Icon(cast("Any", name), **kw)


class _Emits(Component):
    """Blocks emit typed events from Python (the page never sends them)."""

    def wire_events(self) -> list[str]:
        return []

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        raise ValidationError(f"{self.TYPE}.{name}: not a page event")

    def _emit(self, event: Event) -> None:
        w = self._window
        if w is not None and w.live:
            w.dispatch(self, event)


def _specs(*names: str, cls: str) -> Mapping[str, EventSpec]:
    return {n: EventSpec(n, cls) for n in names}


# ------------------------------------------------------------------- events
@dataclass
class StatsEvent(Event):
    """``goal_change`` (accepted goal), ``period_change``, ``metric_change``,
    ``step`` (the stepper moved to ``date``) and ``action`` (a card button)."""

    goal: float | None = None
    period: str | None = None
    metric: str | None = None
    date: str | None = None
    action: str = ""


@dataclass
class CardEvent(Event):
    """``action`` of a card/tile/empty state: ``action`` names it, ``key`` the
    tile, ``value`` a typed value (favourite flag, note text, page ...)."""

    action: str = ""
    key: Any = None
    value: Any = None


@dataclass
class UserEvent(Event):
    """UsersTable events: ``save`` (action ``add``/``edit``), ``role_change``
    and ``action`` (message, note, terminate, delete ...) about row ``key``;
    ``values`` carries the validated fields."""

    action: str = ""
    key: Any = None
    values: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True)
class StatItem:
    """One metric of a StatsGrid / stepper StatsCard. ``delta`` is a percent
    change (sign sets the trend colour/arrow); ``share`` a percent for
    ``segments``; ``goal`` enables value/goal displays."""

    key: str
    label: str
    value: float
    goal: float | None = None
    delta: float | None = None
    caption: str | None = None
    icon: str | None = None
    color: str | None = None
    share: float | None = None
    prefix: str = ""
    suffix: str = ""
    decimals: int = 0

    def __post_init__(self) -> None:
        _text("StatItem.key", self.key, limit=64)
        _text("StatItem.label", self.label, limit=200)
        _finite("StatItem.value", self.value)
        for n in ("goal", "delta", "share"):
            _finite(f"StatItem.{n}", getattr(self, n), allow_none=True)
        if not 0 <= self.decimals <= 6:
            raise ValidationError("StatItem.decimals: 0..6")

    def show(self, v: float | None = None) -> str:
        return _num(self.value if v is None else v, self.decimals, self.prefix, self.suffix)


def _items(path: str, values: Sequence[StatItem]) -> list[StatItem]:
    out = _list(path, values)
    if not all(isinstance(i, StatItem) for i in out):
        raise ValidationError(f"{path}: expected StatItem objects")
    items = cast("list[StatItem]", out)
    if len({i.key for i in items}) != len(items):
        raise ValidationError(f"{path}: duplicate keys")
    return items


def _trend(delta: float | None) -> tuple[str, str]:
    """(icon, colour) of a delta; flat or missing is neutral."""
    if delta is None or delta == 0:
        return "minus", "gray"
    return ("arrow-up", "teal") if delta > 0 else ("arrow-down", "red")


def _delta_text(delta: float | None) -> str:
    return "" if delta is None else f"{delta:+g}%"


# =================================================================== StatsCard
_STATS_VARIANTS = ("plain", "progress", "progress-colored", "challenge", "stepper", "ring")


class StatsCard(_Emits, Paper):
    """One metric card; ``variant`` picks the layout.

    * ``plain``: title, value, delta arrow, caption (dashboards).
    * ``progress``: value / goal bar with an editable, validated goal
      (``on_goal_change``; ``validate_goal(goal) -> error text | None``).
    * ``progress-colored``: coloured goal card; ``metrics``/``periods`` selectors
      emit ``metric_change``/``period_change`` so Python derives the goal.
    * ``challenge``: delivered/goal with a ``days_left`` badge, period selector.
    * ``stepper``: ``items`` (``StatItem`` with goals) for the day ``date``;
      the arrows emit ``step`` (never past ``max_date``).
    * ``ring``: ring progress with a button (``action`` event).

    Push new numbers with ``set_stats(...)``/``set_items``; ``select_period``/
    ``select_metric`` move the selectors from Python without an event."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs(
        "goal_change", "period_change", "metric_change", "step", "action", cls="StatsEvent"
    )

    def __init__(
        self,
        *,
        variant: Literal[
            "plain", "progress", "progress-colored", "challenge", "stepper", "ring"
        ] = "plain",
        title: str = "",
        value: float = 0,
        goal: float | None = None,
        delta: float | None = None,
        caption: str | None = None,
        prefix: str = "",
        suffix: str = "",
        decimals: int = 0,
        unit: str = "orders",
        icon: str | None = None,
        color: str | None = None,
        period: str | None = None,
        periods: Sequence[str] = (),
        metric: str | None = None,
        metrics: Sequence[str] = (),
        items: Sequence[StatItem] = (),
        date: str | _dt.date | None = None,
        max_date: str | _dt.date | None = None,
        days_left: int | None = None,
        button_label: str | None = None,
        validate_goal: Callable[[float], str | None] | None = None,
        on_goal_change: Handler[StatsEvent] | None = None,
        on_period_change: Handler[StatsEvent] | None = None,
        on_metric_change: Handler[StatsEvent] | None = None,
        on_step: Handler[StatsEvent] | None = None,
        on_action: Handler[StatsEvent] | None = None,
        with_border: bool = True,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("StatsCard.variant", variant, _STATS_VARIANTS)
        super().__init__(
            with_border=with_border,
            p="md",
            radius="md",
            bg=(color or "blue.7") if variant == "progress-colored" else UNSET,
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self._variant = variant
        self._title = _text("title", title, limit=200)
        self._value = _number("value", value)
        self._goal = _finite("goal", goal, allow_none=True)
        self._delta = _finite("delta", delta, allow_none=True)
        self._caption = None if caption is None else _text("caption", caption)
        self._prefix = _text("prefix", prefix, limit=20)
        self._suffix = _text("suffix", suffix, limit=40)
        if not 0 <= decimals <= 6:
            raise ValidationError("decimals: 0..6")
        self._decimals = decimals
        self._unit = _text("unit", unit, limit=40)
        self._icon, self._color = icon, color
        self._days_left = days_left
        self._validate_goal = validate_goal
        self._periods = _strings("periods", periods, 60)
        self._metrics = _strings("metrics", metrics, 60)
        self._period = (
            period if period is not None else (self._periods[0] if self._periods else None)
        )
        self._metric = (
            metric if metric is not None else (self._metrics[0] if self._metrics else None)
        )
        for n, v, allowed in (
            ("period", self._period, self._periods),
            ("metric", self._metric, self._metrics),
        ):
            if v is not None and v not in allowed:
                raise ValidationError(f"{n}: one of {allowed}")
        self._items = _items("items", items)
        self._date = _iso("date", date) if date is not None else None
        self._max_date = _iso("max_date", max_date) if max_date is not None else None
        if variant == "stepper" and self._date is None:
            raise ValidationError("the stepper variant needs date")
        self._button_label = button_label
        # component handles (set by the variant builder)
        self.value_text: Text | None = None
        self.delta_text: Text | None = None
        self.caption_text: Text | None = None
        self.title_text: Text | None = None
        self.percent_text: Text | None = None
        self.day_text: Text | None = None
        self.month_text: Text | None = None
        self.delta_icon: Icon | None = None
        self.progress: Progress | None = None
        self.ring: RingProgress | None = None
        self.goal_input: NumberInput | None = None
        self.save_button: Button | None = None
        self.action_button: Button | None = None
        self.period_control: SegmentedControl | None = None
        self.metric_control: SegmentedControl | None = None
        self.refresh_button: ActionIcon | None = None
        self.days_badge: Badge | None = None
        self.prev_button: UnstyledButton | None = None
        self.next_button: UnstyledButton | None = None
        self._cells: list[tuple[StatItem, Text, Text]] = []
        self._cell_box: Group | None = None
        with self:
            getattr(self, "_build_" + variant.replace("-", "_"))()
        for ev, fn in (
            ("goal_change", on_goal_change),
            ("period_change", on_period_change),
            ("metric_change", on_metric_change),
            ("step", on_step),
            ("action", on_action),
        ):
            if fn is not None:
                self.on(ev, fn)
        self._refresh()

    # ------------------------------------------------------------ read API
    @property
    def variant(self) -> str:
        return self._variant

    @property
    def value(self) -> float:
        return self._value

    @property
    def goal(self) -> float | None:
        return self._goal

    @property
    def delta(self) -> float | None:
        return self._delta

    @property
    def period(self) -> str | None:
        return self._period

    @property
    def metric(self) -> str | None:
        return self._metric

    @property
    def date(self) -> _dt.date | None:
        return self._date

    @property
    def percent(self) -> float:
        return _percent(self._value, self._goal)

    @property
    def stat_items(self) -> tuple[StatItem, ...]:
        return tuple(self._items)

    def _fmt(self, v: float) -> str:
        return _num(v, self._decimals, self._prefix, self._suffix)

    # ----------------------------------------------------------- builders
    def _head(self) -> None:
        light = self._variant == "progress-colored"
        self.title_text = Text(
            self._title, size="xs", fw=700, dimmed=not light, c="white" if light else UNSET
        )

    def _build_plain(self) -> None:
        with Stack(gap=4):
            with Group(justify="space-between"):
                self._head()
                if self._icon:
                    _icon(self._icon, size=20)
            with Group(gap="xs", align="flex-end"):
                self.value_text = Text("", size="xl", fw=700)
                self.delta_text = Text("", size="sm", fw=700)
                self.delta_icon = _icon("minus", size=16)
            self.caption_text = Text("", size="xs", dimmed=True)

    def _build_progress(self) -> None:
        with Stack(gap="sm"):
            self._head()
            self.value_text = Text("", size="lg", fw=500)
            self.progress = Progress(value=0, size="lg", radius="xl", aria_label="Goal progress")
            with Group(align="flex-start", gap="xs", wrap="nowrap"):
                self.goal_input = NumberInput(
                    label="Change goal",
                    placeholder="e.g. 80000",
                    min=0,
                    prefix=self._prefix or UNSET,
                    thousand_separator=",",
                    hide_controls=True,
                    debounce=0,
                )
                self.save_button = Button("Save goal", variant="default", on_click=self._save_goal)

    def _build_progress_colored(self) -> None:
        with Stack(gap="sm"):
            with Group(gap="xs"):
                if self._metrics:
                    self.metric_control = SegmentedControl(
                        value=self._metric,
                        data=list(self._metrics),
                        size="xs",
                        aria_label="Metric",
                        on_change=self._metric_changed,
                    )
                if self._periods:
                    self.period_control = SegmentedControl(
                        value=self._period,
                        data=list(self._periods),
                        size="xs",
                        aria_label="Period",
                        on_change=self._period_changed,
                    )
            self._head()
            self.value_text = Text("", size="lg", fw=500, c="white")
            self.progress = Progress(
                value=0, size="lg", radius="xl", color="gray.0", aria_label="Goal progress"
            )

    def _build_challenge(self) -> None:
        with Stack(gap="xs"):
            with Group(gap="xs", justify="space-between"):
                if self._periods:
                    self.period_control = SegmentedControl(
                        value=self._period,
                        data=list(self._periods),
                        size="xs",
                        aria_label="Period",
                        on_change=self._period_changed,
                    )
                self.refresh_button = ActionIcon(
                    icon="refresh",
                    variant="default",
                    aria_label="Refresh",
                    on_click=lambda: self._emit_stats("action", action="refresh"),
                )
            with Center():
                with ThemeIcon(size=60, radius=60):
                    _icon(self._icon or "truck", size=32)
            self.title_text = Text(self._title, ta="center", fw=700)
            self.caption_text = Text("", ta="center", dimmed=True, size="sm")
            with Group(justify="space-between"):
                Text("Progress", size="sm", dimmed=True)
                self.percent_text = Text("0%", size="sm", dimmed=True)
            self.progress = Progress(value=0, aria_label="Progress")
            with Group(justify="space-between"):
                self.value_text = Text("", size="sm")
                self.days_badge = Badge("", size="sm")

    def _build_stepper(self) -> None:
        with Group(gap="md", align="center", wrap="nowrap"):
            with Stack(gap=2, align="center"):
                self.next_button = UnstyledButton(
                    children=[_icon("chevron-up", size=16)],
                    aria_label="Next day",
                    on_click=lambda: self._step(1),
                )
                self.day_text = Text("", size="xl", fw=700)
                self.month_text = Text("", size="xs", dimmed=True)
                self.prev_button = UnstyledButton(
                    children=[_icon("chevron-down", size=16)],
                    aria_label="Previous day",
                    on_click=lambda: self._step(-1),
                )
            self._cell_box = Group(gap="sm")
        self._build_cells()

    def _build_cells(self) -> None:
        assert self._cell_box is not None
        self._cell_box.clear()
        self._cells = []
        with self._cell_box:
            for item in self._items:
                with Paper(shadow="md", p="xs", radius="md", aria_label=item.label):
                    with Group(gap="sm", wrap="nowrap"):
                        if item.icon:
                            _icon(item.icon, size=32)
                        with Stack(gap=0):
                            Text(item.label, size="sm", fw=700)
                            head = Text("", size="xs", fw=700)
                            tail = Text("", size="xs", dimmed=True)
                self._cells.append((item, head, tail))

    def _build_ring(self) -> None:
        with Group(gap="md", wrap="nowrap"):
            self.ring = RingProgress(
                sections=[{"value": 0, "color": self._color or "blue"}], size=90, thickness=8
            )
            with Stack(gap=4):
                self._head()
                self.value_text = Text("", size="lg", fw=700)
                self.caption_text = Text("", size="xs", dimmed=True)
                if self._button_label:
                    self.action_button = Button(
                        self._button_label,
                        variant="light",
                        size="xs",
                        on_click=lambda: self._emit_stats("action", action="primary"),
                    )

    # ------------------------------------------------------------ rendering
    def _refresh(self) -> None:
        v, g = self._value, self._goal
        pct = _percent(v, g)
        if self.value_text is not None:
            if self._variant == "challenge":
                text = f"{_num(v)} / {_num(g or 0)} {self._unit}"
            elif self._variant in ("plain", "ring") or g is None:
                text = self._fmt(v)
            else:
                text = f"{self._fmt(v)} / {self._fmt(g)}"
            self.value_text.update(text=text)
        if self.progress is not None:
            self.progress.update(value=round(pct, 2))
        if self.ring is not None:
            self.ring.update(
                sections=[{"value": round(pct, 2), "color": self._color or "blue"}],
                label=f"{pct:.0f}%",
            )
        if self.percent_text is not None:
            self.percent_text.update(text=f"{pct:.0f}%")
        icon, colour = _trend(self._delta)
        if self.delta_text is not None:
            self.delta_text.update(text=_delta_text(self._delta), c=colour)
        if self.delta_icon is not None:
            self.delta_icon.update(name=icon, color=colour)
        if self.caption_text is not None:
            if self._variant == "challenge":
                what = self._caption or f"delivered {self._unit}"
                per = f" / {self._period}" if self._period else ""
                self.caption_text.update(text=f"{_num(g or 0)} {what}{per}")
            else:
                self.caption_text.update(text=self._caption or "")
        if self.days_badge is not None:
            self.days_badge.update(text=f"{self._days_left or 0} days left")
        if self._variant == "stepper":
            assert self._date is not None
            if self.day_text is not None:
                self.day_text.update(text=f"{self._date.day:02d}")
            if self.month_text is not None:
                self.month_text.update(text=self._date.strftime("%B %Y"))
            if self.next_button is not None:
                self.next_button.update(
                    disabled=self._max_date is not None and self._date >= self._max_date
                )
            for item, head, tail in self._cells:
                head.update(text=item.show())
                tail.update(text="" if item.goal is None else f"of {item.show(item.goal)}")

    def set_stats(
        self,
        *,
        value: float | Unset = UNSET,
        goal: float | Unset | None = UNSET,
        delta: float | Unset | None = UNSET,
        caption: str | Unset | None = UNSET,
        days_left: int | Unset = UNSET,
        title: str | Unset = UNSET,
    ) -> None:
        """Replace numbers shown by the card (typed, finite) and redraw."""
        if value is not UNSET:
            self._value = _number("value", value)
        if goal is not UNSET:
            self._goal = _finite("goal", goal, allow_none=True)
        if delta is not UNSET:
            self._delta = _finite("delta", delta, allow_none=True)
        if caption is not UNSET:
            self._caption = None if caption is None else _text("caption", caption)
        if days_left is not UNSET:
            self._days_left = days_left
        if title is not UNSET:
            self._title = _text("title", title, limit=200)
            if self.title_text is not None:
                self.title_text.update(text=self._title)
        self._refresh()

    def set_items(self, items: Sequence[StatItem], *, date: str | _dt.date | None = None) -> None:
        """Stepper: replace the metric cards (and optionally the shown day)."""
        if self._variant != "stepper":
            raise ValidationError("set_items: only the stepper variant has items")
        self._items = _items("items", items)
        if date is not None:
            self._date = _iso("date", date)
        self._build_cells()
        self._refresh()

    def select_period(self, period: str) -> None:
        if self.period_control is None or period not in self._periods:
            raise ValidationError(f"period: one of {self._periods}")
        self._period = period
        self.period_control.value = period
        self._refresh()

    def select_metric(self, metric: str) -> None:
        if self.metric_control is None or metric not in self._metrics:
            raise ValidationError(f"metric: one of {self._metrics}")
        self._metric = metric
        self.metric_control.value = metric

    # -------------------------------------------------------------- events
    def _emit_stats(self, name: str, **kw: Any) -> None:
        self._emit(StatsEvent(name=name, sender=self, window=self._window, **kw))

    def _period_changed(self, ev: Any) -> None:
        if ev.value in self._periods:
            self._period = ev.value
            self._refresh()
            self._emit_stats("period_change", period=ev.value)

    def _metric_changed(self, ev: Any) -> None:
        if ev.value in self._metrics:
            self._metric = ev.value
            self._emit_stats("metric_change", metric=ev.value)

    def _step(self, days: int) -> None:
        assert self._date is not None
        nxt = self._date + _dt.timedelta(days=days)
        if self._max_date is not None and nxt > self._max_date:
            return
        self._date = nxt
        self._refresh()
        self._emit_stats("step", date=nxt.isoformat())

    def _save_goal(self) -> None:
        """Validate the typed goal; only an accepted one changes the card."""
        assert self.goal_input is not None
        raw = self.goal_input.value
        err: str | None = None
        goal = 0.0
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            err = "Enter a goal"
        else:
            goal = float(raw)
            if not math.isfinite(goal) or goal < 0:
                err = "Goal must be a number of at least 0"
            elif self._validate_goal is not None:
                err = self._validate_goal(goal)
        if err:
            self.goal_input.update(error=err)
            return
        self._goal = goal
        self.goal_input.update(error="", value=None)
        self._refresh()
        self._emit_stats("goal_change", goal=goal)


# =================================================================== StatsGrid
_GRID_VARIANTS = ("plain", "icons", "group", "ring", "segments")


class StatsGrid(_Emits, Stack):
    """KPI strip from one list of ``StatItem``; ``variant``: ``plain`` (label,
    value, trend), ``icons`` (trend ThemeIcon), ``group`` (headline numbers on
    a coloured band), ``ring`` (value/goal ring) or ``segments`` (shares of a
    total with ``total``/``delta``/``caption``). ``periods`` adds a selector
    that emits ``period_change`` (:class:`StatsEvent`). ``set_items`` updates
    the cards in place when the keys are unchanged."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs("period_change", cls="StatsEvent")

    def __init__(
        self,
        items: Sequence[StatItem],
        *,
        variant: Literal["plain", "icons", "group", "ring", "segments"] = "plain",
        cols: int = 4,
        total: float | None = None,
        delta: float | None = None,
        caption: str | None = None,
        periods: Sequence[str] = (),
        period: str | None = None,
        on_period_change: Handler[StatsEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("StatsGrid.variant", variant, _GRID_VARIANTS)
        if not 1 <= cols <= 12:
            raise ValidationError("cols: 1..12")
        super().__init__(
            gap="md", visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self._variant = variant
        self._cols = cols
        self._items = _items("items", items)
        self._total = _finite("total", total, allow_none=True)
        self._delta = _finite("delta", delta, allow_none=True)
        self._caption = caption
        self._periods = _strings("periods", periods, 60)
        self._period = (
            period if period is not None else (self._periods[0] if self._periods else None)
        )
        if self._period is not None and self._period not in self._periods:
            raise ValidationError(f"period: one of {self._periods}")
        self.period_control: SegmentedControl | None = None
        self.body: Component | None = None
        self.total_text: Text | None = None
        self.delta_text: Text | None = None
        self.caption_text: Text | None = None
        self.bar: Progress | None = None
        self._cells: dict[str, dict[str, Component]] = {}
        with self:
            if self._periods:
                self.period_control = SegmentedControl(
                    value=self._period,
                    data=list(self._periods),
                    size="xs",
                    aria_label="Period",
                    on_change=self._period_changed,
                )
            self._build_body()
        if on_period_change is not None:
            self.on("period_change", on_period_change)
        self._refresh()

    @property
    def variant(self) -> str:
        return self._variant

    @property
    def period(self) -> str | None:
        return self._period

    @property
    def items(self) -> tuple[StatItem, ...]:
        return tuple(self._items)

    def select_period(self, period: str) -> None:
        if self.period_control is None or period not in self._periods:
            raise ValidationError(f"period: one of {self._periods}")
        self._period = period
        self.period_control.value = period

    # ------------------------------------------------------------- building
    def _build_body(self) -> None:
        v = self._variant
        if v == "group":
            self.body = Paper(p="md", radius="md", bg="blue.7")
            with self.body, Group(gap="xl", justify="space-around", wrap="wrap"):
                self._build_cells()
        elif v == "segments":
            self.body = Paper(with_border=True, p="md", radius="md")
            with self.body, Stack(gap="sm"):
                with Group(gap="xs", align="flex-end"):
                    self.total_text = Text("", size="xl", fw=700)
                    self.delta_text = Text("", size="sm", fw=700)
                self.caption_text = Text("", size="sm", dimmed=True)
                self.bar = Progress(sections=[], size=34, aria_label="Shares")
                with SimpleGrid(cols=min(self._cols, 4), spacing="md"):
                    self._build_cells()
        else:
            self.body = SimpleGrid(cols=self._cols, spacing="md")
            with self.body:
                self._build_cells()

    def _build_cells(self) -> None:
        self._cells = {}
        for item in self._items:
            self._cells[item.key] = getattr(self, "_cell_" + self._variant)(item)

    def _cell_plain(self, item: StatItem) -> dict[str, Component]:
        with Paper(with_border=True, p="md", radius="md", aria_label=item.label):
            with Group(justify="space-between"):
                Text(item.label, size="xs", fw=700, dimmed=True)
                if item.icon:
                    _icon(item.icon, size=18)
            with Group(gap="xs", align="flex-end"):
                value = Text("", size="xl", fw=700)
                delta = Text("", size="sm", fw=700)
                arrow = _icon("minus", size=16)
            caption = Text("", size="xs", dimmed=True)
        return {"value": value, "delta": delta, "arrow": arrow, "caption": caption}

    def _cell_icons(self, item: StatItem) -> dict[str, Component]:
        with Paper(with_border=True, p="md", radius="md", aria_label=item.label):
            with Group(justify="space-between"):
                with Stack(gap=0):
                    Text(item.label, size="xs", fw=700, dimmed=True)
                    value = Text("", size="xl", fw=700)
                with ThemeIcon(color="gray", variant="light", size=38, radius="md") as theme:
                    arrow = _icon("minus", size=24)
            with Group(gap=4):
                delta = Text("", size="sm", fw=700)
                caption = Text("", size="xs", dimmed=True)
        return {"value": value, "delta": delta, "arrow": arrow, "caption": caption, "theme": theme}

    def _cell_group(self, item: StatItem) -> dict[str, Component]:
        with Stack(gap=0, align="center", aria_label=item.label):
            value = Text("", size="xl", fw=700, c="white")
            Text(item.label, size="sm", c="white", fw=700)
            caption = Text("", size="xs", c="gray.2")
        return {"value": value, "caption": caption}

    def _cell_ring(self, item: StatItem) -> dict[str, Component]:
        with Paper(with_border=True, p="md", radius="md", aria_label=item.label):
            with Group(gap="md", wrap="nowrap"):
                ring = RingProgress(sections=[{"value": 0, "color": item.color or "blue"}], size=80)
                with Stack(gap=0):
                    Text(item.label, size="xs", fw=700, dimmed=True)
                    value = Text("", size="lg", fw=700)
                    caption = Text("", size="xs", dimmed=True)
        return {"value": value, "caption": caption, "ring": ring}

    def _cell_segments(self, item: StatItem) -> dict[str, Component]:
        with Box(aria_label=item.label):
            Text(item.label, size="xs", fw=700, dimmed=True)
            with Group(justify="space-between", align="flex-end", gap=0):
                value = Text("", fw=700)
                share = Text("", size="sm", fw=700, c=item.color or UNSET)
        return {"value": value, "share": share}

    # ------------------------------------------------------------ rendering
    def _refresh(self) -> None:
        for item in self._items:
            self._apply(item, self._cells[item.key])
        if self._variant == "segments":
            if self.total_text is not None:
                self.total_text.update(text=_num(self._total or 0))
            if self.delta_text is not None:
                self.delta_text.update(text=_delta_text(self._delta), c=_trend(self._delta)[1])
            if self.caption_text is not None:
                self.caption_text.update(text=self._caption or "")
            if self.bar is not None:
                self.bar.update(
                    sections=[
                        {
                            "value": i.share or 0,
                            "color": i.color or "gray",
                            "label": f"{i.share:g}%" if (i.share or 0) > 10 else "",
                        }
                        for i in self._items
                    ]
                )

    def _apply(self, item: StatItem, cell: dict[str, Component]) -> None:
        def put(key: str, **kw: Any) -> None:
            c = cell.get(key)
            if c is not None:
                c.update(**kw)

        put("value", text=item.show())
        icon, colour = _trend(item.delta)
        put("delta", text=_delta_text(item.delta), c=colour)
        put("arrow", name=icon, color=colour)
        put("theme", color=colour)
        if self._variant == "ring":
            pct = _percent(item.value, item.goal)
            put(
                "ring",
                sections=[{"value": round(pct, 2), "color": item.color or "blue"}],
                label=f"{pct:.0f}%",
            )
            put(
                "caption",
                text=item.caption or ("" if item.goal is None else f"of {item.show(item.goal)}"),
            )
        elif self._variant == "segments":
            put("share", text="" if item.share is None else f"{item.share:g}%")
        else:
            put("caption", text=item.caption or "")

    def set_items(
        self,
        items: Sequence[StatItem],
        *,
        total: float | Unset | None = UNSET,
        delta: float | Unset | None = UNSET,
        caption: str | Unset | None = UNSET,
    ) -> None:
        """Replace the metrics: same keys update in place, otherwise the cards are rebuilt."""
        new = _items("items", items)
        if total is not UNSET:
            self._total = _finite("total", total, allow_none=True)
        if delta is not UNSET:
            self._delta = _finite("delta", delta, allow_none=True)
        if caption is not UNSET:
            self._caption = caption
        same = [i.key for i in new] == [i.key for i in self._items]
        self._items = new
        if not same:
            assert self.body is not None
            self.body.remove()
            with self:
                self._build_body()
        self._refresh()

    def update_item(self, key: str, **fields: Any) -> None:
        """Change fields of one metric (``value``, ``delta``, ``goal`` ...)."""
        for i, item in enumerate(self._items):
            if item.key == key:
                data = {f: getattr(item, f) for f in item.__dataclass_fields__}
                data.update(fields)
                new = list(self._items)
                new[i] = StatItem(**data)
                self.set_items(new)
                return
        raise ValidationError(f"no metric {key!r}")

    def _period_changed(self, ev: Any) -> None:
        if ev.value in self._periods:
            self._period = ev.value
            self._emit(
                StatsEvent(name="period_change", sender=self, window=self._window, period=ev.value)
            )


# ==================================================================== InfoCard
_INFO_VARIANTS = ("badge", "features", "stats", "task")


class InfoCard(_Emits, Card):
    """Content card; one parameterised layout.

    * ``badge``: image, title + badge, description, badge list, action button
      and a favourite toggle (``favourite=`` not None).
    * ``features``: like ``badge`` with ``badges`` as feature chips and a CTA.
    * ``stats``: image, title, description, ``stats`` rows and a ring
      (``progress`` percent).
    * ``task``: title, assignee avatar, progress bar and due badge.

    ``action`` events carry ``CardEvent.action`` ``"primary"`` (the button) or
    ``"favourite"`` (``value`` is the new bool; the card keeps the state)."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs("action", cls="CardEvent")

    def __init__(
        self,
        *,
        variant: Literal["badge", "features", "stats", "task"] = "badge",
        title: str,
        description: str | None = None,
        image: str | None = None,
        badge: str | None = None,
        badges: Sequence[str] = (),
        stats: Sequence[tuple[str, str]] = (),
        progress: float | None = None,
        assignee: str | None = None,
        due: str | None = None,
        favourite: bool | None = None,
        action_label: str | None = None,
        on_action: Handler[CardEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("InfoCard.variant", variant, _INFO_VARIANTS)
        super().__init__(
            with_border=True,
            padding="md",
            radius="md",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self._variant = variant
        self._title = _text("title", title, limit=200)
        self._favourite = bool(favourite)
        self._progress = _finite("progress", progress, allow_none=True)
        self.title_text: Text | None = None
        self.description_text: Text | None = None
        self.badge_label: Badge | None = None
        self.progress_bar: Progress | None = None
        self.ring: RingProgress | None = None
        self.due_badge: Badge | None = None
        self.favourite_button: ActionIcon | None = None
        self.action_button: Button | None = None
        self.stat_texts: list[Text] = []
        stat_rows = _pairs("stats", stats)
        chips = _strings("badges", badges)
        with self:
            if variant != "task":
                with CardSection(with_border=not image):
                    if image:
                        Image(src=image, alt=title, h=160, fit="cover")
                    else:
                        Box(h=8)
            with Group(justify="space-between"):
                self.title_text = Text(self._title, fw=500)
                if badge and variant != "task":
                    self.badge_label = Badge(badge, variant="light")
                if variant == "task" and assignee:
                    Avatar(name=assignee, size="sm", color="initials", aria_label=assignee)
            if description:
                self.description_text = Text(description, size="sm", dimmed=True)
            if variant in ("badge", "features") and chips:
                with Group(gap=7):
                    for b in chips:
                        Badge(b, variant="light")
            if variant == "stats":
                with Group(justify="space-between", wrap="nowrap"):
                    with Stack(gap=4):
                        for label, val in stat_rows:
                            with Group(gap="xs"):
                                Text(label, size="xs", dimmed=True)
                                self.stat_texts.append(Text(val, size="sm", fw=700))
                    self.ring = RingProgress(
                        sections=[{"value": self._progress or 0, "color": "blue"}],
                        size=70,
                        thickness=6,
                        label=f"{self._progress or 0:.0f}%",
                    )
            if variant == "task":
                self.progress_bar = Progress(value=self._progress or 0, aria_label="Progress")
                if due:
                    self.due_badge = Badge(f"Due {due}", variant="light", size="sm")
            with Group(gap="xs", wrap="nowrap"):
                if action_label:
                    self.action_button = Button(
                        action_label,
                        radius="md",
                        full_width=True,
                        on_click=lambda: self._act("primary"),
                    )
                if favourite is not None and variant in ("badge", "features"):
                    self.favourite_button = ActionIcon(
                        icon="heart-filled" if self._favourite else "heart",
                        variant="default",
                        color="red" if self._favourite else UNSET,
                        aria_label="Favourite",
                        on_click=self._toggle_favourite,
                    )
        if on_action is not None:
            self.on("action", on_action)

    @property
    def variant(self) -> str:
        return self._variant

    @property
    def favourite(self) -> bool:
        return self._favourite

    @property
    def progress(self) -> float | None:
        return self._progress

    def set_progress(self, percent: float) -> None:
        """Task/stats variants: update the progress bar or ring (0..100)."""
        p = _number("progress", percent)
        if not 0 <= p <= 100:
            raise ValidationError("progress: 0..100")
        self._progress = p
        if self.progress_bar is not None:
            self.progress_bar.update(value=p)
        if self.ring is not None:
            self.ring.update(sections=[{"value": p, "color": "blue"}], label=f"{p:.0f}%")

    def set_favourite(self, value: bool) -> None:
        self._favourite = bool(value)
        if self.favourite_button is not None:
            self.favourite_button.update(
                icon="heart-filled" if value else "heart", color="red" if value else UNSET
            )

    def _act(self, action: str, value: Any = None) -> None:
        self._emit(
            CardEvent(name="action", sender=self, window=self._window, action=action, value=value)
        )

    def _toggle_favourite(self) -> None:
        self.set_favourite(not self._favourite)
        self._act("favourite", self._favourite)


# ==================================================================== UserCard
_USER_VARIANTS = ("image", "action", "icons")


class UserCard(_Emits, Card):
    """Profile card of one person.

    * ``image``: banner image (or a plain band), avatar, name/role, ``stats``
      and a follow toggle (``action`` ``"follow"``, ``value`` the new bool).
    * ``action``: avatar, name, role and an action button (``"primary"``);
      with ``note=True`` it expands a note field whose submit emits ``action``
      ``"note"`` (``value`` the text; empty text is rejected in the field).
    * ``icons``: avatar, name, role and phone/e-mail rows."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs("action", cls="CardEvent")

    def __init__(
        self,
        *,
        variant: Literal["image", "action", "icons"] = "image",
        name: str,
        role: str | None = None,
        email: str | None = None,
        phone: str | None = None,
        avatar: str | None = None,
        image: str | None = None,
        stats: Sequence[tuple[str, str]] = (),
        following: bool = False,
        action_label: str | None = None,
        note: bool = False,
        on_action: Handler[CardEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("UserCard.variant", variant, _USER_VARIANTS)
        super().__init__(
            with_border=True,
            padding="lg",
            radius="md",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self._variant = variant
        self._name = _text("name", name, limit=200)
        self._following = bool(following)
        self.follow_button: Button | None = None
        self.action_button: Button | None = None
        self.note_collapse: Collapse | None = None
        self.note_input: Textarea | None = None
        self.send_button: Button | None = None
        self.name_text: Text | None = None
        self.stat_texts: list[Text] = []
        rows = _pairs("stats", stats)
        with self:
            if variant == "image":
                with CardSection():
                    if image:
                        Image(src=image, alt=name, h=100, fit="cover")
                    else:
                        Box(h=60, bg="blue.2")
                with Stack(gap="xs", align="center"):
                    Avatar(src=avatar, name=name, size=80, radius=80, color="initials")
                    self.name_text = Text(name, ta="center", fw=500, size="lg")
                    if role:
                        Text(role, ta="center", size="sm", dimmed=True)
                    with Group(justify="center", gap=30):
                        for label, val in rows:
                            with Stack(gap=0, align="center"):
                                self.stat_texts.append(Text(val, fw=500, size="lg"))
                                Text(label, size="sm", dimmed=True)
                    self.follow_button = Button(
                        "Unfollow" if self._following else "Follow",
                        variant="default" if self._following else "filled",
                        radius="md",
                        full_width=True,
                        on_click=self._toggle_follow,
                    )
            else:
                with Group(wrap="nowrap", justify="space-between"):
                    with Group(wrap="nowrap", gap="md"):
                        Avatar(src=avatar, name=name, size=60, radius=60, color="initials")
                        with Stack(gap=2):
                            self.name_text = Text(name, fw=500, size="lg")
                            if role:
                                Text(role, size="xs", dimmed=True)
                            if variant == "icons":
                                if phone:
                                    with Group(gap=6, wrap="nowrap"):
                                        _icon("phone", size=14)
                                        Text(phone, size="xs")
                                if email:
                                    with Group(gap=6, wrap="nowrap"):
                                        _icon("mail", size=14)
                                        Text(email, size="xs")
                    if variant == "action" and action_label:
                        self.action_button = Button(
                            action_label,
                            variant="default",
                            size="xs",
                            on_click=self._action_clicked,
                        )
                if variant == "action" and note:
                    self.note_collapse = Collapse(expanded=False)
                    with self.note_collapse, Stack(gap="xs"):
                        self.note_input = Textarea(
                            label="Note", autosize=True, min_rows=2, debounce=0
                        )
                        self.send_button = Button("Send", size="xs", on_click=self._send_note)
        self._has_note = note
        if on_action is not None:
            self.on("action", on_action)

    @property
    def variant(self) -> str:
        return self._variant

    @property
    def following(self) -> bool:
        return self._following

    def set_following(self, value: bool) -> None:
        self._following = bool(value)
        if self.follow_button is not None:
            self.follow_button.update(
                label="Unfollow" if value else "Follow", variant="default" if value else "filled"
            )

    def set_stat(self, index: int, value: str) -> None:
        """Update one stat value (for example the follower count) from Python."""
        self.stat_texts[index].update(text=_text("stat", value, limit=100))

    def _act(self, action: str, value: Any = None) -> None:
        self._emit(
            CardEvent(name="action", sender=self, window=self._window, action=action, value=value)
        )

    def _toggle_follow(self) -> None:
        self.set_following(not self._following)
        self._act("follow", self._following)

    def _action_clicked(self) -> None:
        if self.note_collapse is not None:
            self.note_collapse.update(expanded=not self.note_collapse.expanded)
        self._act("primary")

    def _send_note(self) -> None:
        assert self.note_input is not None and self.note_collapse is not None
        text = _str(self.note_input.value).strip()
        if not text:
            self.note_input.update(error="Write something first")
            return
        self.note_input.update(error="", value="")
        self.note_collapse.update(expanded=False)
        self._act("note", text)


# ============================================================ data table helpers
def _cmp_key(v: Any) -> tuple[int, Any]:
    if v is None:
        return (2, 0)
    if isinstance(v, bool):
        return (0, int(v))
    if isinstance(v, (int, float)):
        return (0, v)
    return (1, str(v).lower())


def _local_provider(
    source: Callable[[], Sequence[Mapping[str, Any]]],
    *,
    search_fields: Sequence[str] = (),
    exact: Sequence[str] = (),
    keys: Sequence[str] = (),
    limit_rows: Callable[[], int | None] | None = None,
    seen: Callable[[Sequence[Mapping[str, Any]]], None] | None = None,
) -> Provider:
    """A bounded-page provider over an in-process list: search (substring over
    ``search_fields``, default all text), per-column filters (``exact`` keys
    match equal, others contain), sort and the requested ``offset``/``limit``
    window. ``keys`` projects every row to the columns the table shows (a
    DataTable page may not carry rows with more keys than its page size, and
    unused fields should not travel anyway). ``limit_rows`` caps the list;
    ``seen`` receives each served page."""

    def provider(q: TableQuery) -> TablePage:
        rows = list(source())
        cap = limit_rows() if limit_rows else None
        if cap is not None:
            rows = rows[:cap]
        if q.search:
            needle = q.search.lower()
            rows = [
                r
                for r in rows
                if any(
                    needle in str(r.get(f, "")).lower()
                    for f in (search_fields or [k for k, v in r.items() if isinstance(v, str)])
                )
            ]
        for key, want in q.filters.items():
            if isinstance(want, str) and want:
                if key in exact:
                    rows = [r for r in rows if str(r.get(key, "")).lower() == want.lower()]
                else:
                    rows = [r for r in rows if want.lower() in str(r.get(key, "")).lower()]
        if q.sort:
            rows.sort(key=lambda r: _cmp_key(r.get(q.sort or "")), reverse=q.direction == "desc")
        page = rows[q.offset : q.offset + q.limit]
        if keys:
            page = [{k: r[k] for k in keys if k in r} for r in page]
        if seen is not None:
            seen(page)
        return TablePage(rows=page, total=len(rows))

    return provider


def _rows(path: str, rows: Sequence[Mapping[str, Any]], key: str) -> list[dict[str, Any]]:
    if isinstance(rows, (str, Mapping)) or not isinstance(rows, Sequence):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError(f"{path}: expected a list of mappings")
    out = [dict(r) for r in rows]
    if len(out) > _MAX_ROWS:
        raise ValidationError(f"{path}: at most {_MAX_ROWS} rows (use a provider for more)")
    seen: set[Any] = set()
    for i, r in enumerate(out):
        if key not in r or r[key] in seen:
            raise ValidationError(f"{path}[{i}]: missing or duplicate {key!r}")
        seen.add(r[key])
    return out


# =================================================================== UsersTable
_USERS_VARIANTS = ("table", "roles", "stack")


def _user_columns(variant: str, roles: Sequence[str]) -> list[Column]:
    if variant == "table":
        return [
            Column("name", "Name", sortable=True, filter="text"),
            Column("email", "Email", sortable=True),
            Column("role", "Role", kind="badge", sortable=True, filter="select", options=roles),
            Column("status", "Status", kind="badge"),
        ]
    if variant == "roles":
        return [
            Column("name", "Name", sortable=True),
            Column("email", "Email"),
            Column("role", "Role", editable=True, filter="select", options=roles),
        ]
    return [
        Column("name", "Name", sortable=True),
        Column("email", "Email"),
        Column("job", "Job"),
        Column("rate", "Rate / hr", kind="number", sortable=True),
    ]


def _user_actions(variant: str) -> list[RowAction]:
    if variant == "table":
        return [
            RowAction("edit", "Edit"),
            RowAction("delete", "Delete", color="red", confirm="Delete {name}?"),
        ]
    if variant == "stack":
        return [
            RowAction("edit", "Edit"),
            RowAction("message", "Message"),
            RowAction("note", "Note"),
            RowAction(
                "terminate", "Terminate", color="red", confirm="Terminate the contract of {name}?"
            ),
        ]
    return []


class UsersTable(_Emits, Stack):
    """People table on a bounded provider.

    ``variant``: ``table`` (sort/search/filter, edit + add modal, delete),
    ``roles`` (the role cell is edited inline and validated against ``roles``)
    or ``stack`` (edit, message, note and terminate row actions). Data is
    ``users`` (in-process list served through a bounded provider; the block
    applies saves, role changes and removals to it) or ``provider`` (a
    ``TableQuery -> TablePage`` callable; the application applies changes and
    calls ``refresh()``). Rows need an ``id``. Events (:class:`UserEvent`):
    ``save`` (add/edit), ``role_change`` and ``action`` (message/note texts,
    delete, terminate)."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs(
        "save", "role_change", "action", cls="UserEvent"
    )

    def __init__(
        self,
        *,
        users: Sequence[Mapping[str, Any]] | None = None,
        provider: Provider | None = None,
        variant: Literal["table", "roles", "stack"] = "table",
        roles: Sequence[str] = ("admin", "user", "guest"),
        page_size: int = 10,
        allow_add: bool = True,
        on_save: Handler[UserEvent] | None = None,
        on_role_change: Handler[UserEvent] | None = None,
        on_action: Handler[UserEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("UsersTable.variant", variant, _USERS_VARIANTS)
        if (users is None) == (provider is None):
            raise ValidationError("UsersTable: pass exactly one of users= and provider=")
        if not 1 <= page_size <= 200:
            raise ValidationError("page_size: 1..200")
        super().__init__(
            gap="sm", visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self._variant = variant
        self._roles = _strings("roles", roles, 60)
        self._local = None if users is None else _rows("users", users, "id")
        self._page: dict[Any, dict[str, Any]] = {}
        self._editing: Any = None
        self._noting: tuple[Any, str] | None = None
        if self._local is not None:
            data = self._local

            def remember(page: Sequence[Mapping[str, Any]]) -> None:
                self._page = {r["id"]: dict(r) for r in page}

            prov: Provider = _local_provider(
                lambda: data,
                search_fields=("name", "email", "role", "job"),
                exact=("role", "status"),
                keys=("id", *(c.key for c in _user_columns(variant, self._roles))),
                seen=remember,
            )
        else:
            assert provider is not None
            inner = provider

            shown = ("id", *(c.key for c in _user_columns(variant, self._roles)))

            def project(res: Any) -> Any:
                rows = res.rows if isinstance(res, TablePage) else res
                self._page = {r["id"]: dict(r) for r in rows if "id" in r}
                slim = [{k: r[k] for k in shown if k in r} for r in rows]
                return TablePage(rows=slim, total=res.total) if isinstance(res, TablePage) else slim

            def wrapped(q: TableQuery) -> Any:
                res = inner(q)
                if not inspect.isawaitable(res):
                    return project(res)

                async def later() -> Any:
                    return project(await res)

                return later()

            prov = wrapped
        self.table: DataTable
        self.add_button: Button | None = None
        self.edit_modal: Modal | None = None
        self.note_modal: Modal | None = None
        self.fields: dict[str, TextInput | Select] = {}
        self.note_input: Textarea | None = None
        self.save_button: Button | None = None
        self.note_button: Button | None = None
        with self:
            if allow_add and variant != "roles":
                with Group(justify="flex-end"):
                    self.add_button = Button(
                        "Add user", size="xs", on_click=lambda: self.open_edit(None)
                    )
            actions = _user_actions(variant)
            self.table = DataTable(
                columns=cast("Any", _user_columns(variant, self._roles)),
                row_actions=cast("Any", actions) if actions else UNSET,
                page_size=page_size,
                searchable=True,
                striped=True,
                provider=prov,
                empty_text="No users",
            )
            if variant != "roles":
                self._build_edit_modal()
            if variant == "stack":
                self._build_note_modal()
        self.table.on("row_action", self._row_action)
        self.table.on("cell_edit", self._cell_edit)
        for ev, fn in (("save", on_save), ("role_change", on_role_change), ("action", on_action)):
            if fn is not None:
                self.on(ev, fn)

    @property
    def variant(self) -> str:
        return self._variant

    @property
    def users(self) -> list[dict[str, Any]]:
        """Copy of the local list (empty when a provider serves the data)."""
        return [dict(r) for r in self._local or []]

    def set_users(self, users: Sequence[Mapping[str, Any]]) -> None:
        if self._local is None:
            raise ValidationError("set_users: the table is served by a provider; use refresh()")
        self._local[:] = _rows("users", users, "id")
        self.refresh()

    def refresh(self) -> None:
        """Re-query the provider (data changed)."""
        self.table.refresh()

    # ------------------------------------------------------------- building
    def _build_edit_modal(self) -> None:
        names = (
            [("name", "Name"), ("email", "Email"), ("role", "Role")]
            if self._variant == "table"
            else [("email", "Email"), ("job", "Job title")]
        )
        self.edit_modal = Modal(opened=False, title="User", centered=True)
        with self.edit_modal, Stack():
            for key, label in names:
                if key == "role":
                    self.fields[key] = Select(label=label, data=list(self._roles))
                else:
                    self.fields[key] = TextInput(label=label, debounce=0)
            self.save_button = Button("Save", on_click=self._submit_edit)

    def _build_note_modal(self) -> None:
        self.note_modal = Modal(opened=False, title="Note", centered=True)
        with self.note_modal, Stack():
            self.note_input = Textarea(autosize=True, min_rows=3, debounce=0, aria_label="Text")
            self.note_button = Button("Save", on_click=self._submit_note)

    # ------------------------------------------------------------- behaviour
    def _row(self, key: Any) -> dict[str, Any] | None:
        if self._local is not None:
            return next((r for r in self._local if r["id"] == key), None)
        return self._page.get(key)

    def open_edit(self, key: Any | None) -> None:
        """Open the add (``None``) or edit modal; fields start from the row."""
        if self.edit_modal is None:
            raise ValidationError("this variant edits inline")
        row = None if key is None else self._row(key)
        if key is not None and row is None:
            raise ValidationError(f"no user {key!r} on this page")
        self._editing = key
        for name, fld in self.fields.items():
            val = "" if row is None else str(row.get(name, "") or "")
            if isinstance(fld, Select):
                fld.update(error="", value=val or None)
            else:
                fld.update(error="", value=val)
        title = "Add user" if row is None else f"Edit {row.get('name', 'user')}"
        self.edit_modal.update(title=title, opened=True)

    def _submit_edit(self) -> None:
        values: dict[str, Any] = {}
        ok = True
        for name, fld in self.fields.items():
            raw = fld.value
            raw = raw.strip() if isinstance(raw, str) else raw
            err = ""
            if name == "email":
                if not raw or not _EMAIL.match(str(raw)):
                    err = "Enter a valid e-mail address"
            elif name == "role":
                if raw not in self._roles:
                    err = f"Choose one of {', '.join(self._roles)}"
            elif not raw:
                err = "Required"
            fld.update(error=err)
            ok = ok and not err
            values[name] = raw
        if not ok:
            return
        assert self.edit_modal is not None
        key = self._editing
        action = "add" if key is None else "edit"
        if self._local is not None:
            if key is None:
                key = max((cast("int", r["id"]) for r in self._local), default=0) + 1
                self._local.append({"id": key, "status": "active", **values})
            else:
                row = self._row(key)
                if row is not None:
                    row.update(values)
            self.refresh()
        self.edit_modal.update(opened=False)
        self._emit(
            UserEvent(
                name="save", sender=self, window=self._window, action=action, key=key, values=values
            )
        )

    def _row_action(self, ev: RowActionEvent) -> None:
        if ev.action == "edit":
            self.open_edit(ev.key)
        elif ev.action in ("message", "note"):
            assert self.note_modal is not None and self.note_input is not None
            row = self._row(ev.key)
            who = (row or {}).get("name", "user")
            self._noting = (ev.key, ev.action)
            self.note_input.update(value="", error="")
            self.note_modal.update(
                title=f"{'Message to' if ev.action == 'message' else 'Note about'} {who}",
                opened=True,
            )
        else:
            if ev.action in ("delete", "terminate") and self._local is not None:
                self._local[:] = [r for r in self._local if r["id"] != ev.key]
                self.refresh()
            self._emit(
                UserEvent(
                    name="action", sender=self, window=self._window, action=ev.action, key=ev.key
                )
            )

    def _submit_note(self) -> None:
        assert self.note_input is not None and self.note_modal is not None and self._noting
        text = _str(self.note_input.value).strip()
        if not text:
            self.note_input.update(error="Text is required")
            return
        key, kind = self._noting
        self.note_modal.update(opened=False)
        self._emit(
            UserEvent(
                name="action",
                sender=self,
                window=self._window,
                action=kind,
                key=key,
                values={"text": text},
            )
        )

    def _cell_edit(self, ev: TableEvent) -> None:
        if ev.column != "role":
            return
        key = ev.keys[0] if ev.keys else None
        if ev.value not in self._roles:  # not an allowed role: revert the cell
            self.refresh()
            return
        if self._local is not None:
            row = self._row(key)
            if row is not None:
                row["role"] = ev.value
            self.refresh()
        self._emit(
            UserEvent(
                name="role_change",
                sender=self,
                window=self._window,
                action="role",
                key=key,
                values={"role": ev.value},
            )
        )


# =================================================================== TableBlock
_TABLE_VARIANTS = ("reviews", "scroll", "selection", "sort")


class TableBlock(_Emits, Stack):
    """Table presets on bounded pages.

    ``reviews``: component rows (title, year, review count and a split
    positive/negative bar) paged with ``Pagination``; rows need ``title``,
    ``year``, ``positive``, ``negative``. The other variants wrap a
    ``DataTable`` (``.table``): ``scroll`` (fixed-height virtual body with a
    sticky header and a row-count input), ``selection`` (select-all and
    per-row checkboxes; ``selected_keys``) and ``sort`` (sortable columns,
    search, paging). Data is ``rows`` (served in pages by the block) or
    ``provider``; the inner table's events (``selection_change``, ``sort``,
    ``row_click``, ``row_action``) are re-emitted with the same typed events."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "selection_change": EventSpec("selection_change", "TableEvent"),
        "sort": EventSpec("sort", "TableEvent"),
        "row_click": EventSpec("row_click", "TableEvent"),
        "row_action": EventSpec("row_action", "RowActionEvent"),
        "page_change": EventSpec("page_change", "CardEvent"),
    }

    def __init__(
        self,
        columns: Sequence[Column | Mapping[str, Any]] | None = None,
        *,
        variant: Literal["reviews", "scroll", "selection", "sort"] = "sort",
        rows: Sequence[Mapping[str, Any]] | None = None,
        provider: Provider | None = None,
        row_key: str = "id",
        page_size: int = 10,
        height: int = 300,
        row_count: int | None = None,
        max_rows: int = 1000,
        row_actions: Sequence[RowAction] = (),
        on_selection_change: Handler[TableEvent] | None = None,
        on_sort: Handler[TableEvent] | None = None,
        on_row_click: Handler[TableEvent] | None = None,
        on_row_action: Handler[RowActionEvent] | None = None,
        on_page_change: Handler[CardEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("TableBlock.variant", variant, _TABLE_VARIANTS)
        if (rows is None) == (provider is None):
            raise ValidationError("TableBlock: pass exactly one of rows= and provider=")
        if variant == "reviews" and rows is None:
            raise ValidationError("TableBlock(variant='reviews') takes rows=")
        if variant != "reviews" and not columns:
            raise ValidationError(f"TableBlock(variant={variant!r}) needs columns")
        if not 1 <= page_size <= 200:
            raise ValidationError("page_size: 1..200")
        super().__init__(
            gap="sm", visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self._variant = variant
        self._row_key = row_key
        self._rows = None if rows is None else _rows("rows", rows, row_key)
        self._page_size = page_size
        self._max_rows = max_rows
        self._row_count: int | None = None
        if variant == "scroll":
            start = row_count or len(self._rows or []) or max_rows
            self._row_count = max(1, min(start, max_rows))
        self.table: DataTable | None = None
        self.pagination: Pagination | None = None
        self.count_input: NumberInput | None = None
        self.selected_text: Text | None = None
        self.review_rows: list[Component] = []
        self._review_box: Stack | None = None
        self._review_page = 1
        with self:
            if variant == "reviews":
                self._build_reviews()
            else:
                self._build_table(columns or [], provider, height, row_actions)
        if variant != "reviews":
            assert self.table is not None
            for ev, fn in (
                ("selection_change", on_selection_change),
                ("sort", on_sort),
                ("row_click", on_row_click),
                ("row_action", on_row_action),
            ):
                self.table.on(ev, self._forward(ev))
                if fn is not None:
                    self.on(ev, fn)
        elif on_page_change is not None:
            self.on("page_change", on_page_change)

    @property
    def variant(self) -> str:
        return self._variant

    @property
    def selected_keys(self) -> list[Any]:
        return [] if self.table is None else self.table.selected_keys

    @property
    def row_count(self) -> int | None:
        return self._row_count

    # ------------------------------------------------------------- DataTable
    def _build_table(
        self,
        columns: Sequence[Column | Mapping[str, Any]],
        provider: Provider | None,
        height: int,
        row_actions: Sequence[RowAction],
    ) -> None:
        v = self._variant
        if self._rows is not None:
            data = self._rows
            prov: Provider = _local_provider(
                lambda: data,
                keys=(
                    self._row_key,
                    *(c.key if isinstance(c, Column) else str(c.get("key")) for c in columns),
                ),
                limit_rows=(lambda: self._row_count) if v == "scroll" else None,
            )
        else:
            assert provider is not None
            prov = provider
        if v == "scroll":
            self.count_input = NumberInput(
                label="Rows",
                value=self._row_count,
                min=1,
                max=self._max_rows,
                allow_decimal=False,
                debounce=0,
                size="xs",
                on_change=self._count_changed,
            )
        if v == "selection":
            self.selected_text = Text("0 selected", size="sm", dimmed=True)
        self.table = DataTable(
            columns=cast("Any", list(columns)),
            row_key=self._row_key,
            page_size=self._page_size,
            provider=prov,
            selection="multiple" if v == "selection" else UNSET,
            searchable=v in ("sort", "scroll"),
            striped=True,
            virtual=True if v == "scroll" else UNSET,
            height=height if v == "scroll" else UNSET,
            row_actions=cast("Any", list(row_actions)) if row_actions else UNSET,
        )

    def _forward(self, name: str) -> Callable[[Any], None]:
        def run(ev: Any) -> None:
            if name == "selection_change" and self.selected_text is not None:
                self.selected_text.update(text=f"{len(ev.keys)} selected")
            extra = {
                k: getattr(ev, k)
                for k in ("keys", "column", "value", "action", "key")
                if hasattr(ev, k)
            }
            self._emit(
                type(ev)(
                    name=name,
                    sender=self,
                    payload=dict(ev.payload),
                    window=self._window,
                    **extra,
                )
            )

        return run

    def _count_changed(self, ev: Any) -> None:
        if ev.value is not None:
            self.set_row_count(int(ev.value))

    def set_row_count(self, n: int) -> None:
        """Scroll variant: how many rows the table holds (bounded to ``max_rows``)."""
        if self._variant != "scroll" or self.table is None:
            raise ValidationError("set_row_count: only the scroll variant")
        n = max(1, min(int(n), self._max_rows))
        if n != self._row_count:
            self._row_count = n
            self.table.refresh()

    def set_rows(self, rows: Sequence[Mapping[str, Any]]) -> None:
        """Replace the local rows (``rows=`` mode) and refresh the page."""
        if self._rows is None:
            raise ValidationError("set_rows: the block is served by a provider; use refresh()")
        self._rows[:] = _rows("rows", rows, self._row_key)
        self.refresh()

    def refresh(self) -> None:
        if self.table is not None:
            self.table.refresh()
        else:
            self._draw_reviews()

    def select(self, keys: Sequence[Any]) -> None:
        """Selection variant: select rows from Python."""
        if self.table is None:
            raise ValidationError("select: no table")
        self.table.update(selected=list(keys))
        if self.selected_text is not None:
            self.selected_text.update(text=f"{len(keys)} selected")

    # --------------------------------------------------------------- reviews
    def _build_reviews(self) -> None:
        with Group(justify="space-between", wrap="nowrap"):
            for h in ("Book title", "Year", "Reviews", "Reviews distribution"):
                Text(h, size="xs", fw=700, dimmed=True)
        self._review_box = Stack(gap="xs", aria_label="Reviews")
        self.pagination = Pagination(value=1, total=1, size="sm", on_change=self._page_changed)
        self._draw_reviews()

    def _draw_reviews(self) -> None:
        assert self._rows is not None and self._review_box is not None
        pages = max(1, math.ceil(len(self._rows) / self._page_size))
        self._review_page = max(1, min(self._review_page, pages))
        start = (self._review_page - 1) * self._page_size
        page = self._rows[start : start + self._page_size]
        self._review_box.clear()
        self.review_rows = []
        with self._review_box:
            for r in page:
                pos, neg = float(r.get("positive", 0)), float(r.get("negative", 0))
                tot = pos + neg
                with Group(
                    justify="space-between", wrap="nowrap", aria_label=str(r.get("title", ""))
                ) as row:
                    Anchor(str(r.get("title", "")), size="sm")
                    Text(str(r.get("year", "")), size="sm")
                    Text(f"{tot:,.0f}", size="sm")
                    Progress(
                        sections=[
                            {"value": round(pos / tot * 100, 2) if tot else 0, "color": "teal"},
                            {"value": round(neg / tot * 100, 2) if tot else 0, "color": "red"},
                        ],
                        aria_label=f"{pos:.0f} positive, {neg:.0f} negative",
                    )
                self.review_rows.append(row)
        if self.pagination is not None:
            self.pagination.update(total=pages, value=self._review_page)

    def _page_changed(self, ev: Any) -> None:
        if isinstance(ev.value, int) and ev.value != self._review_page:
            self._review_page = ev.value
            self._draw_reviews()
            self._emit(
                CardEvent(
                    name="page_change",
                    sender=self,
                    window=self._window,
                    action="page",
                    value=ev.value,
                )
            )


# =============================================================== DashboardGrid
_DASH_VARIANTS = ("asymmetrical", "lead", "subgrid", "actions")


@dataclass(frozen=True)
class GridAction:
    """One tile of ``DashboardGrid(variant="actions")``; clicking it emits
    ``action`` with ``key=id``."""

    id: str
    label: str
    icon: str | None = None
    badge: str | None = None
    color: str | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[a-z][a-z0-9_\-.]{0,63}", self.id):
            raise ValidationError("GridAction.id: lower-case name (a-z, 0-9, _ - .)")
        _text("GridAction.label", self.label, limit=100)


class DashboardGrid(_Emits, Box):
    """Responsive grid of dashboard tiles; the tiles are arbitrary components.

    * ``asymmetrical``: 12-column grid, spans cycle through ``spans``
      (default 4, 8, 8, 4).
    * ``lead``: the first tile beside the other tiles in a 2-column grid.
    * ``subgrid``: a tall lead tile beside the other tiles stacked in rows.
    * ``actions``: ``actions=`` icon tiles (label, badge); a click emits
      ``action`` (:class:`CardEvent`, ``key`` is the tile id).

    ``add_tile`` appends later; ``tiles`` lists the content components."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs("action", cls="CardEvent")

    def __init__(
        self,
        tiles: Sequence[Component] = (),
        *,
        variant: Literal["asymmetrical", "lead", "subgrid", "actions"] = "asymmetrical",
        actions: Sequence[GridAction] = (),
        spans: Sequence[int] = (4, 8, 8, 4),
        lead_span: int = 4,
        cols: int = 3,
        gap: str = "md",
        on_action: Handler[CardEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("DashboardGrid.variant", variant, _DASH_VARIANTS)
        if not spans or not all(isinstance(s, int) and 1 <= s <= 12 for s in spans):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("spans: integers 1..12")
        if not 1 <= lead_span <= 11:
            raise ValidationError("lead_span: 1..11")
        if variant == "actions" and tiles:
            raise ValidationError("DashboardGrid(variant='actions') takes actions=, not tiles=")
        if variant != "actions" and actions:
            raise ValidationError("actions= belongs to variant='actions'")
        super().__init__(visible=visible, classes=classes, styles=styles, aria_label=aria_label)
        self._variant = variant
        self._spans = list(spans)
        self._tiles: list[Component] = []
        self._actions: list[GridAction] = []
        self.layout: Container
        self.rest: Component | None = None
        self.lead: GridColumn | None = None
        with self:
            if variant == "actions":
                self.layout = SimpleGrid(cols=cols, spacing=gap)
            else:
                self.layout = Grid(gap=gap)
                if variant in ("lead", "subgrid"):
                    with self.layout:
                        self.lead = GridColumn(span=lead_span)
                        rest_col = GridColumn(span=12 - lead_span)
                    with rest_col:
                        self.rest = (
                            SimpleGrid(cols=2, spacing=gap) if variant == "lead" else Stack(gap=gap)
                        )
        for t in _list("tiles", tiles):
            self.add_tile(t)
        for a in _list("actions", actions):
            self.add_action(a)
        if on_action is not None:
            self.on("action", on_action)

    @property
    def variant(self) -> str:
        return self._variant

    @property
    def tiles(self) -> tuple[Component, ...]:
        return tuple(self._tiles)

    @property
    def actions(self) -> tuple[GridAction, ...]:
        return tuple(self._actions)

    def add_tile(self, tile: Component, *, span: int | None = None) -> Component:
        """Move ``tile`` into the grid (it may already sit in the surrounding
        ``with`` block); ``span`` (1..12) overrides the cycle for ``asymmetrical``."""
        if self._variant == "actions":
            raise ValidationError("add_action() adds tiles to an actions grid")
        if span is not None and not 1 <= span <= 12:
            raise ValidationError("span: 1..12")
        n = len(self._tiles)
        if self._variant == "asymmetrical":
            with self.layout:
                col = GridColumn(span=span or self._spans[n % len(self._spans)])
            tile.move_to(col)
        elif n == 0:
            assert self.lead is not None
            tile.move_to(self.lead)
        else:
            assert self.rest is not None
            tile.move_to(self.rest)
        self._tiles.append(tile)
        return tile

    def add_action(self, action: GridAction) -> None:
        if self._variant != "actions":
            raise ValidationError("add_action: only variant='actions'")
        if not isinstance(action, GridAction):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("expected a GridAction")
        if any(a.id == action.id for a in self._actions):
            raise ValidationError(f"duplicate action {action.id!r}")
        with self.layout:
            with UnstyledButton(aria_label=action.label, on_click=self._opener(action.id)):
                with Card(with_border=True, padding="md", radius="md"):
                    with Stack(gap=4, align="center"):
                        if action.icon:
                            with ThemeIcon(
                                size=40, radius="md", variant="light", color=action.color or UNSET
                            ):
                                _icon(action.icon, size=24)
                        Text(action.label, size="sm", fw=500)
                        if action.badge:
                            Badge(action.badge, size="xs")
        self._actions.append(action)

    def _opener(self, key: str) -> Callable[[], None]:
        return lambda: self._act(key)

    @staticmethod
    def placeholders(n: int, height: int = 120) -> list[Component]:
        """``n`` skeleton tiles (loading state of a dashboard)."""
        return [Skeleton(height=height, radius="md") for _ in range(n)]

    def _act(self, key: str) -> None:
        self._emit(
            CardEvent(name="action", sender=self, window=self._window, action="open", key=key)
        )


# ==================================================================== EmptyState
_EMPTY_KINDS: dict[str, tuple[str, str]] = {
    "empty": ("inbox", "gray"),
    "error": ("alert-circle", "red"),
    "loading": ("loader", "blue"),
}


class EmptyState(_Emits, _EmptyState):
    """Empty, error or loading placeholder with an optional action.

    ``kind``: ``empty`` (default), ``error`` (red alert icon) or ``loading``
    (adds a loader and disables the action). ``set_kind`` switches in place;
    the action button emits ``action`` (:class:`CardEvent`)."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = _specs("action", cls="CardEvent")

    def __init__(
        self,
        title: str,
        *,
        description: str | None = None,
        kind: Literal["empty", "error", "loading"] = "empty",
        icon: str | None = None,
        action_label: str | None = None,
        on_action: Handler[CardEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        _choice("EmptyState.kind", kind, tuple(_EMPTY_KINDS))
        glyph, colour = _EMPTY_KINDS[kind]
        button = (
            Button(action_label, variant="light", disabled=kind == "loading", on_click=self._act)
            if action_label
            else None
        )
        super().__init__(
            title=_text("title", title, limit=200),
            description=description if description is not None else UNSET,
            icon=icon or glyph,
            color=colour,
            actions=button,
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self._kind: str = kind
        self._custom_icon = icon
        self.action_button = button
        self.loader: Loader | None = None
        if kind == "loading":
            with self:
                self.loader = Loader(size="sm")
        if on_action is not None:
            self.on("action", on_action)

    @property
    def kind(self) -> str:
        return self._kind

    def set_kind(
        self,
        kind: Literal["empty", "error", "loading"],
        *,
        title: str | None = None,
        description: str | None = None,
    ) -> None:
        _choice("EmptyState.kind", kind, tuple(_EMPTY_KINDS))
        glyph, colour = _EMPTY_KINDS[kind]
        props: dict[str, Any] = {"icon": self._custom_icon or glyph, "color": colour}
        if title is not None:
            props["title"] = _text("title", title, limit=200)
        if description is not None:
            props["description"] = description
        self.update(**props)
        if self.loader is not None and kind != "loading":
            self.loader.remove()
            self.loader = None
        elif self.loader is None and kind == "loading":
            with self:
                self.loader = Loader(size="sm")
        if self.action_button is not None:
            self.action_button.update(disabled=kind == "loading")
        self._kind = kind

    def _act(self) -> None:
        self._emit(CardEvent(name="action", sender=self, window=self._window, action="primary"))

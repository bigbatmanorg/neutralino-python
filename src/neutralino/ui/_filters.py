"""``ui.FilterPanel``: one panel of typed filters that emits one snapshot.

The panel is composed of existing typed inputs (SearchInput, Select,
MultiSelect, ChipGroup/Chip, TextInput for ISO dates, Button, Collapse inside
a Paper); it adds no renderer adapter, page command or payload. Every value
still commits through the inputs' own validated ``change`` events; the panel
recomputes its snapshot in Python and dispatches ``change`` to its handlers
only when the snapshot differs. The page cannot send a ``change`` for the
panel itself.
"""

from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, ClassVar, Literal, cast

from ..errors import ValidationError
from ..types import UNSET, Unset
from ._component import TREE_LOCK, EventSpec, _option  # pyright: ignore[reportPrivateUsage]
from ._events import Event, Handler
from .components import (
    Button,
    Chip,
    ChipGroup,
    Collapse,
    Group,
    MultiSelect,
    Paper,
    SearchInput,
    Select,
    Stack,
    TextInput,
)
from .components._types import Option

__all__ = ["DateRange", "Filter", "FilterEvent", "FilterKind", "FilterPanel"]

FilterKind = Literal["search", "select", "multiselect", "chips", "date_range"]
_KINDS: tuple[str, ...] = ("search", "select", "multiselect", "chips", "date_range")
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_MAX_FILTERS = 32
_MAX_OPTIONS = 500
_MAX_TEXT = 200
_MAX_SEARCH = 500


@dataclass(frozen=True)
class DateRange:
    """An inclusive date range; either end may be open (``None``)."""

    start: _dt.date | None = None
    end: _dt.date | None = None

    def __contains__(self, day: object) -> bool:
        d = _as_date(day)
        if d is None:
            return False
        return (self.start is None or d >= self.start) and (self.end is None or d <= self.end)


@dataclass(frozen=True)
class Filter:
    """One filter of a ``FilterPanel``.

    ``kind`` decides the input and the snapshot type: ``search`` -> ``str``,
    ``select`` -> ``str``, ``multiselect`` / ``chips`` -> ``list[str]``,
    ``date_range`` -> ``DateRange``. ``fields`` lists the row keys a search
    looks in (all string values when empty); ``advanced`` filters sit in a
    collapsible "More filters" section.
    """

    key: str
    label: str | None = None
    kind: FilterKind = "search"
    options: Sequence[str | Mapping[str, Any]] = ()
    placeholder: str | None = None
    advanced: bool = False
    fields: Sequence[str] = ()

    def __post_init__(self) -> None:
        where = f"Filter({self.key!r})"
        if not isinstance(self.key, str) or not _KEY_RE.fullmatch(self.key):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"{where}: key must match {_KEY_RE.pattern}")
        if self.kind not in _KINDS:
            raise ValidationError(f"{where}: kind must be one of {list(_KINDS)}")
        for name in ("label", "placeholder"):
            v = getattr(self, name)
            if v is not None and (not isinstance(v, str) or len(v) > _MAX_TEXT):
                raise ValidationError(f"{where}: {name} must be a string <= {_MAX_TEXT} chars")
        opts_in: Any = self.options
        if isinstance(opts_in, (str, bytes)) or not isinstance(opts_in, Sequence):
            raise ValidationError(f"{where}: options must be a list")
        opts = [_option(o, f"{where}.options") for o in self.options]
        if len(opts) > _MAX_OPTIONS:
            raise ValidationError(f"{where}: at most {_MAX_OPTIONS} options")
        if len({o["value"] for o in opts}) != len(opts):
            raise ValidationError(f"{where}: duplicate option values")
        needs = self.kind in ("select", "multiselect", "chips")
        if needs and not opts:
            raise ValidationError(f"{where}: a {self.kind} filter needs options")
        if not needs and opts:
            raise ValidationError(f"{where}: a {self.kind} filter takes no options")
        object.__setattr__(self, "options", tuple(opts))
        fields_in: Any = self.fields
        if isinstance(fields_in, str) or not all(
            isinstance(f, str) and _KEY_RE.fullmatch(f) for f in cast("Iterable[Any]", fields_in)
        ):
            raise ValidationError(f"{where}: fields must be a list of row keys")
        if self.fields and self.kind != "search":
            raise ValidationError(f"{where}: fields applies to search filters only")
        object.__setattr__(self, "fields", tuple(self.fields))
        if not isinstance(self.advanced, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"{where}: advanced must be a boolean")

    @property
    def option_values(self) -> tuple[str, ...]:
        return tuple(cast("Mapping[str, str]", o)["value"] for o in self.options)


@dataclass
class FilterEvent(Event):
    """The panel's typed snapshot changed (``values`` holds active filters only)."""

    values: dict[str, Any] = field(default_factory=dict[str, Any])
    previous: dict[str, Any] = field(default_factory=dict[str, Any])
    changed: tuple[str, ...] = ()


def _as_date(v: object) -> _dt.date | None:
    if isinstance(v, _dt.datetime):
        return v.date()
    if isinstance(v, _dt.date):
        return v
    if isinstance(v, str) and v:
        try:
            return _dt.date.fromisoformat(v[:10])
        except ValueError:
            return None
    return None


def _parse_day(text: Any) -> tuple[_dt.date | None, str | None]:
    """(date, error) of one date box; empty is an open end."""
    if text is None or text is UNSET or (isinstance(text, str) and not text.strip()):
        return None, None
    if isinstance(text, str):
        try:
            return _dt.date.fromisoformat(text.strip()), None
        except ValueError:
            pass
    return None, "Use YYYY-MM-DD"


class FilterPanel(Paper):
    """Reusable panel of search, select, chip and date-range filters.

    Emits one typed snapshot through ``on_change`` (``FilterEvent.values``)
    whenever any filter changes; ``values`` reads it, ``set_values`` and
    ``clear_filters`` change it from Python, and ``matches(row)`` applies it to a
    mapping (handy for static tables)::

        panel = ui.FilterPanel(
            [
                ui.Filter("q", "Search", fields=["name", "email"]),
                ui.Filter("role", "Role", kind="select", options=["admin", "user"]),
                ui.Filter("tags", "Tags", kind="chips", options=["new", "vip"]),
                ui.Filter("joined", "Joined", kind="date_range", advanced=True),
            ],
            on_change=lambda e: table.update(data=[r for r in rows if panel.matches(r)]),
        )
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {"change": EventSpec("change", "FilterEvent")}

    def __init__(
        self,
        filters: Iterable[Filter | Mapping[str, Any]],
        *,
        value: Mapping[str, Any] | None = None,
        on_change: Handler[FilterEvent] | None = None,
        clear_label: str = "Clear filters",
        more_label: str = "More filters",
        expanded: bool = False,
        with_border: bool | Unset = True,
        p: str | float | Unset = "sm",
        radius: str | float | Unset = UNSET,
        shadow: str | Unset = UNSET,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = "Filters",
    ) -> None:
        specs = [f if isinstance(f, Filter) else Filter(**dict(f)) for f in filters]
        if not specs:
            raise ValidationError("FilterPanel: at least one filter")
        if len(specs) > _MAX_FILTERS:
            raise ValidationError(f"FilterPanel: at most {_MAX_FILTERS} filters")
        if len({f.key for f in specs}) != len(specs):
            raise ValidationError("FilterPanel: duplicate filter keys")
        super().__init__(
            with_border=with_border,
            p=p,
            radius=radius,
            shadow=shadow,
            component="section",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self.filters: tuple[Filter, ...] = tuple(specs)
        self._inputs: dict[str, Any] = {}
        self._last: dict[str, Any] = {}
        self.collapse: Collapse | None = None
        self.more_button: Button | None = None
        basic = [f for f in specs if not f.advanced]
        advanced = [f for f in specs if f.advanced]
        with self, Stack(gap="xs"):
            with Group(gap="sm", align="flex-end", wrap="wrap"):
                for f in basic:
                    self._build(f)
            if advanced:
                col = Collapse(expanded=expanded)
                with col, Group(gap="sm", align="flex-end"):
                    for f in advanced:
                        self._build(f)
                self.collapse = col
            with Group(gap="xs", justify="flex-end"):
                if advanced:
                    self.more_button = Button(
                        more_label, variant="subtle", size="xs", on_click=self._toggle
                    )
                self.clear_button = Button(
                    clear_label, variant="default", size="xs", on_click=self.clear_filters
                )
        if on_change is not None:
            self.on("change", on_change)
        if value:
            self.set_values(value, notify=False)
        self._last = self.values

    # ------------------------------------------------------------ building
    def _build(self, f: Filter) -> None:
        label = f.label if f.label is not None else f.key
        ph = f.placeholder if f.placeholder is not None else UNSET
        if f.kind == "search":
            self._inputs[f.key] = SearchInput(
                label=label,
                placeholder=ph,
                clearable=True,
                debounce=250,
                on_change=self._changed,
            )
        elif f.kind == "select":
            self._inputs[f.key] = Select(
                label=label,
                placeholder=ph,
                data=cast("list[Option]", list(f.options)),
                clearable=True,
                on_change=self._changed,
            )
        elif f.kind == "multiselect":
            self._inputs[f.key] = MultiSelect(
                label=label,
                placeholder=ph,
                data=cast("list[Option]", list(f.options)),
                clearable=True,
                on_change=self._changed,
            )
        elif f.kind == "chips":
            with Stack(gap=4, aria_label=label):
                with ChipGroup(multiple=True, value=[], on_change=self._changed) as grp:
                    with Group(gap=4):
                        for o in f.options:
                            o = cast("Mapping[str, str]", o)
                            Chip(o["label"], value=o["value"], size="sm")
                self._inputs[f.key] = grp
        else:
            start = TextInput(
                label=f"{label} from", placeholder="YYYY-MM-DD", max_length=10,
                on_change=self._changed,
            )  # fmt: skip
            end = TextInput(
                label=f"{label} to", placeholder="YYYY-MM-DD", max_length=10,
                on_change=self._changed,
            )  # fmt: skip
            self._inputs[f.key] = (start, end)

    def input(self, key: str) -> Any:
        """The input component(s) of filter ``key`` (a pair for date ranges)."""
        try:
            return self._inputs[key]
        except KeyError:
            raise ValidationError(f"FilterPanel has no filter {key!r}") from None

    # ------------------------------------------------------------ snapshot
    @property
    def values(self) -> dict[str, Any]:
        """Typed snapshot of the active filters (empty filters are left out)."""
        out: dict[str, Any] = {}
        with TREE_LOCK:
            for f in self.filters:
                comp = self._inputs[f.key]
                if f.kind == "date_range":
                    a, b = comp
                    s, ea = _parse_day(a.value)
                    e, eb = _parse_day(b.value)
                    if ea is None and eb is None and s and e and s > e:
                        eb = "Must not be before the start"
                    a.update(error=ea or "")
                    b.update(error=eb or "")
                    if ea is None and eb is None and (s or e):
                        out[f.key] = DateRange(s, e)
                    continue
                v = comp.value
                if f.kind == "search":
                    if isinstance(v, str) and v.strip():
                        out[f.key] = v.strip()[:_MAX_SEARCH]
                elif f.kind == "select":
                    if isinstance(v, str) and v in f.option_values:
                        out[f.key] = v
                elif isinstance(v, list):
                    allowed = f.option_values
                    picked = [x for x in cast("list[Any]", v) if x in allowed]
                    if picked:
                        out[f.key] = picked
        return out

    def set_values(self, values: Mapping[str, Any], *, notify: bool = True) -> None:
        """Set filters from Python (unknown keys and bad values are rejected)."""
        for key in values:
            self.input(key)
        specs = {f.key: f for f in self.filters}
        with TREE_LOCK:
            for key, v in values.items():
                f, comp = specs[key], self._inputs[key]
                where = f"FilterPanel.{key}"
                if f.kind == "date_range":
                    rng = v if isinstance(v, DateRange) else DateRange(*(v or (None, None)))
                    for box, d in zip(comp, (rng.start, rng.end), strict=True):
                        if d is not None and _as_date(d) is None:
                            raise ValidationError(f"{where}: expected dates")
                        box.value = _as_date(d).isoformat() if d is not None else ""  # pyright: ignore[reportOptionalMemberAccess]
                elif f.kind == "search":
                    if v is not None and not isinstance(v, str):
                        raise ValidationError(f"{where}: expected a string")
                    comp.value = v or ""
                elif f.kind == "select":
                    if v is not None and v not in f.option_values:
                        raise ValidationError(f"{where}: not one of the options")
                    comp.value = v
                else:
                    seq = list(v or [])
                    if any(x not in f.option_values for x in seq):
                        raise ValidationError(f"{where}: not one of the options")
                    comp.value = seq
        if notify:
            self._refresh()
        else:
            self._last = self.values

    def clear_filters(self) -> None:
        """Empty every filter (dispatches ``change`` if anything was set)."""
        empty: dict[str, Any] = {}
        for f in self.filters:
            empty[f.key] = None if f.kind in ("search", "select", "date_range") else []
        self.set_values(empty)

    def matches(self, row: Mapping[str, Any], values: Mapping[str, Any] | None = None) -> bool:
        """Whether ``row`` passes the snapshot (``values`` defaults to the current one)."""
        snap = self.values if values is None else values
        specs = {f.key: f for f in self.filters}
        for key, want in snap.items():
            f = specs.get(key)
            if f is None:
                continue
            if f.kind == "search":
                keys = f.fields or tuple(row)
                hay = " ".join(str(row.get(k, "")) for k in keys).casefold()
                if str(want).casefold() not in hay:
                    return False
            elif f.kind == "select":
                if row.get(key) != want:
                    return False
            elif f.kind in ("multiselect", "chips"):
                got = row.get(key)
                got_set = (
                    set(cast("Iterable[Any]", got))
                    if isinstance(got, (list, tuple, set))
                    else {got}
                )
                if not got_set & set(want):
                    return False
            elif row.get(key) not in want:
                return False
        return True

    # ------------------------------------------------------------- events
    def _toggle(self) -> None:
        if self.collapse is not None:
            self.collapse.expanded = not self.collapse.expanded

    async def _changed(self) -> None:
        self._refresh()

    def _refresh(self) -> None:
        now = self.values
        with TREE_LOCK:
            prev, self._last = self._last, now
            w = self._window
        if now == prev:
            return
        keys = tuple(sorted(k for k in now.keys() | prev.keys() if now.get(k) != prev.get(k)))
        ev = FilterEvent(
            name="change", sender=self, values=now, previous=prev, changed=keys, window=w
        )
        if w is not None and w.live:
            w.dispatch(self, ev)

    def wire_events(self) -> list[str]:
        return []  # ``change`` comes from Python, never from the page

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        raise ValidationError(f"FilterPanel.{name}: not a page event")

"""Typed behaviour of the dates and schedule components.

The generated classes declare the contracts; these subclasses (same names,
same ``TYPE``) add what a declarative contract cannot express:

* date/datetime/time values as Python objects (``datetime.date`` etc.),
  ranges as ``(start, end)`` tuples and ``type='multiple'`` values as lists,
  with ISO strings on the wire (see :mod:`neutralino.ui._dates` for the
  time-zone policy);
* server-side re-checks of what the page enforces (min/max, excluded dates,
  time limits, range order): a rejected change puts the Python value back
  in the page;
* schedule views: typed events, visible-range loading through a provider
  (only events of the shown range are sent), and typed click / drag-move /
  resize / slot payloads.
"""

from __future__ import annotations

import datetime as _dt
import inspect
import logging
import threading
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Any, ClassVar, cast

from ...errors import ValidationError
from ...types import UNSET
from .._component import TREE_LOCK, Component, PropSpec
from .._dates import (
    from_wall,
    parse_date,
    parse_datetime,
    parse_time,
    to_wall,
    wire_datetime,
    zone,
)
from .._dates import (
    visible_range as _visible_range,
)
from .._events import Event, ScheduleEventChange, ScheduleRangeEvent, ScheduleSlotEvent
from .._schedule import ScheduleEvent, as_event
from . import _generated as g  # pyright: ignore[reportPrivateUsage]

log = logging.getLogger("neutralino.ui")

__all__ = [
    "AgendaView",
    "Calendar",
    "DateInput",
    "DatePicker",
    "DatePickerInput",
    "DateTimePicker",
    "DayView",
    "EventProvider",
    "InlineDateTimePicker",
    "MaskedDateInput",
    "MiniCalendar",
    "MobileMonthView",
    "MonthPicker",
    "MonthPickerInput",
    "MonthView",
    "QuarterPicker",
    "QuarterPickerInput",
    "ResourcesDayView",
    "ResourcesMonthView",
    "ResourcesSchedule",
    "ResourcesWeekView",
    "Scheduler",
    "TimeGrid",
    "TimeInput",
    "TimePicker",
    "TimeValue",
    "WeekPicker",
    "WeekPickerInput",
    "WeekView",
    "YearPicker",
    "YearPickerInput",
    "YearView",
]

_FIXED = ("timezone", "type")  # the value's meaning depends on them


def _time_wire(v: Any, path: str) -> str:
    if isinstance(v, _dt.time):
        return v.replace(tzinfo=None).isoformat(timespec="seconds")
    if isinstance(v, str) and len(v) <= 16:
        return parse_time(v).isoformat(timespec="seconds")
    raise ValidationError(f"{path}: expected a time (HH:MM[:SS]) or datetime.time")


class _DatesBehaviour(Component):
    """Typed values, time zone and server-side checks for date components."""

    def _tz(self) -> _dt.tzinfo | None:
        name = self._props.get("timezone")
        return zone(name) if isinstance(name, str) else None

    def _datetime_mode(self, name: str) -> bool:
        """Whether a ``dates`` prop holds datetimes (``with_time``) or dates."""
        if self._spec(name).kind == "datetimes":
            return True
        return name in ("value", "presets") and self._props.get("with_time") is True

    # ------------------------------------------------------- python -> wire
    def _one(self, v: Any, datetime_mode: bool, path: str) -> str | None:
        if v is None:
            return None
        if datetime_mode:
            if isinstance(v, str):
                if len(v) > 64:
                    raise ValidationError(f"{path}: invalid datetime")
                try:
                    v = _dt.datetime.fromisoformat(v)
                except ValueError:
                    raise ValidationError(f"{path}: invalid datetime {v[:40]!r}") from None
            if isinstance(v, _dt.datetime):
                return wire_datetime(to_wall(v, self._tz()))
            if isinstance(v, _dt.date):
                return wire_datetime(_dt.datetime.combine(v, _dt.time()))
            raise ValidationError(f"{path}: expected a datetime")
        if isinstance(v, _dt.datetime):
            return to_wall(v, self._tz()).date().isoformat()
        if isinstance(v, _dt.date):
            return v.isoformat()
        if isinstance(v, str) and len(v) <= 64:
            if len(v) == 10:
                return parse_date(v).isoformat()
            return self._one(_dt.datetime.fromisoformat(v), False, path)
        raise ValidationError(f"{path}: expected a date")

    def _shaped(self, name: str, v: Any) -> Any:
        """A value of a ``date(s)``/``datetime(s)`` prop as wire, shaped by ``type``."""
        dtm = self._datetime_mode(name)
        kind = self._spec(name).kind
        if kind in ("date", "datetime"):
            return self._one(v, kind == "datetime", name)
        if name != "value":  # lists of dates (excluded_dates, selected_dates)
            if isinstance(v, (str, _dt.date)) or not isinstance(v, Iterable):
                raise ValidationError(f"{name}: expected a list of dates")
            items = list(cast("Iterable[Any]", v))
            if len(items) > 1000:
                raise ValidationError(f"{name}: more than 1000 dates")
            return [self._one(x, dtm, f"{name}[{i}]") for i, x in enumerate(items)]
        typ = self._props.get("type", "default")
        if typ == "default" or "type" not in self.PROPS:
            if v is not None and not isinstance(v, (str, _dt.date)):
                raise ValidationError("value: expected one date (type='default')")
            return self._one(v, dtm, name)
        if isinstance(v, (str, _dt.date)) or not isinstance(v, Iterable):
            raise ValidationError(f"value: type={typ!r} expects a sequence")
        items = list(cast("Iterable[Any]", v))
        out = [self._one(x, dtm, f"value[{i}]") for i, x in enumerate(items)]
        if typ == "range":
            if len(out) != 2:
                raise ValidationError("value: a range is a (start, end) pair")
            a, b = out
            if a is not None and b is not None and b < a:
                raise ValidationError("value: range end is before its start")
        elif any(x is None for x in out):
            raise ValidationError("value: None in a multiple selection")
        return out

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        spec = spec or self._spec(name)
        if name in _FIXED and name in self._props and value != self._props[name]:
            raise ValidationError(f"{self.TYPE}.{name} is fixed after construction")
        if name == "timezone" and value is not UNSET and value is not None:
            zone(value)
        if spec.kind in ("date", "datetime", "dates", "datetimes") and value is not None:
            value = self._shaped(name, value)
        elif name == "weekend_days":
            value = _weekdays(value, name)
        elif name == "presets" and spec.kind == "records":
            value = self._presets(value)
        elif name == "indicators":
            value = self._indicators(value)
        elif name in ("data", "disable_time", "business_hours") or (
            name == "presets" and spec.kind == "string_list"
        ):
            value = _times(value, name, exact=2 if name == "business_hours" else None)
        elif name == "fields_order":
            if sorted(cast("list[Any]", value)) != ["day", "month", "year"]:
                raise ValidationError("fields_order: a permutation of 'day', 'month', 'year'")
        elif spec.kind == "time" and value is not None:
            value = _time_wire(value, name)
        return super()._convert(name, value, spec)

    def _presets(self, value: Any) -> list[dict[str, Any]]:
        if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
            raise ValidationError("presets: expected a list of {'value', 'label'} mappings")
        out: list[dict[str, Any]] = []
        for i, p in enumerate(cast("Iterable[Any]", value)):
            if not isinstance(p, Mapping) or set(cast("Mapping[str, Any]", p)) != {
                "value",
                "label",
            }:
                raise ValidationError(f"presets[{i}]: expected {{'value': ..., 'label': str}}")
            m = cast("Mapping[str, Any]", p)
            if not isinstance(m["label"], str):
                raise ValidationError(f"presets[{i}].label: expected str")
            out.append({"value": self._shaped("value", m["value"]), "label": m["label"]})
        return out

    def _indicators(self, value: Any) -> list[dict[str, Any]]:
        if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
            raise ValidationError("indicators: expected a list of {'date', 'label'?, 'color'?}")
        out: list[dict[str, Any]] = []
        for i, p in enumerate(cast("Iterable[Any]", value)):
            m = cast("Mapping[str, Any]", p) if isinstance(p, Mapping) else None
            if m is None or "date" not in m or set(m) - {"date", "label", "color"}:
                raise ValidationError(f"indicators[{i}]: expected {{'date', 'label'?, 'color'?}}")
            d: dict[str, Any] = {"date": self._one(m["date"], False, f"indicators[{i}].date")}
            for k in ("label", "color"):
                if k in m:
                    if not isinstance(m[k], str) or len(m[k]) > 64:
                        raise ValidationError(f"indicators[{i}].{k}: a short str")
                    d[k] = m[k]
            out.append(d)
        return out

    # ------------------------------------------------------- wire -> python
    def _typed_one(self, v: Any, kind: str, datetime_mode: bool) -> Any:
        if v is None or not isinstance(v, str):
            return v
        if kind == "time":
            return parse_time(v)
        if kind == "datetime" or datetime_mode:
            return from_wall(parse_datetime(v), self._tz())
        return parse_date(v)

    def _from_wire(self, name: str, wire_value: Any) -> Any:
        spec = self.PROPS.get(name)
        if spec is None or spec.kind not in ("date", "datetime", "time", "dates", "datetimes"):
            return wire_value
        dtm = spec.kind in ("dates", "datetimes") and self._datetime_mode(name)
        if not isinstance(wire_value, list):
            return self._typed_one(wire_value, spec.kind, dtm)
        items = [self._typed_one(x, spec.kind, dtm) for x in cast("list[Any]", wire_value)]
        if name == "value" and self._props.get("type") == "range":
            return tuple(items)
        return items

    # ---------------------------------------------------- page -> python
    def _check_client_value(self, value: Any) -> None:
        try:
            self._check_value(value)
        except ValidationError:
            self._revert_page()
            raise

    def _check_submitted_value(self, value: Any) -> None:
        self._check_value(value)  # a submit reports the error; the draft stays

    def _check_value(self, value: Any) -> None:
        spec = self._spec("value")
        if value is None or value == "":
            return
        if spec.kind == "time":
            t = parse_time(value) if isinstance(value, str) else None
            if t is None:
                raise ValidationError("value: expected a time")
            self._check_time(t)
            return
        wire: Any = self._shaped("value", self._from_wire("value", self._shaped_from_page(value)))
        items = cast("list[str | None]", wire if isinstance(wire, list) else [wire])
        for x in items:
            if x is not None:
                self._check_day(x)

    def _shaped_from_page(self, value: Any) -> Any:
        """Validate the page's wire shape before typing it."""
        typ = self._props.get("type", "default")
        if isinstance(value, list):
            if typ == "default" or "type" not in self.PROPS:
                raise ValidationError("value: a list for a single-value picker")
            items = cast("list[Any]", value)
            if not all(x is None or isinstance(x, str) for x in items):
                raise ValidationError("value: dates are strings")
            return items
        if not isinstance(value, str):
            raise ValidationError("value: expected an ISO date string")
        if typ != "default" and "type" in self.PROPS:
            raise ValidationError(f"value: type={typ!r} expects a list")
        return value

    def _check_day(self, wire: str) -> None:
        day = parse_date(wire)
        lo, hi = self._props.get("min_date"), self._props.get("max_date")
        if isinstance(lo, str):
            if len(lo) > 10 and len(wire) > 10:
                if parse_datetime(wire) < parse_datetime(lo):
                    raise ValidationError(f"value: {wire} is before min_date {lo}")
            elif day < parse_date(lo):
                raise ValidationError(f"value: {wire} is before min_date {lo}")
        if isinstance(hi, str):
            if len(hi) > 10 and len(wire) > 10:
                if parse_datetime(wire) > parse_datetime(hi):
                    raise ValidationError(f"value: {wire} is after max_date {hi}")
            elif day > parse_date(hi):
                raise ValidationError(f"value: {wire} is after max_date {hi}")
        excluded = self._props.get("excluded_dates")
        if isinstance(excluded, list) and day.isoformat() in cast("list[str]", excluded):
            raise ValidationError(f"value: {day} is excluded")

    def _check_time(self, t: _dt.time) -> None:
        w = t.isoformat(timespec="seconds")
        lo = self._props.get("min_time", self._props.get("min"))
        hi = self._props.get("max_time", self._props.get("max"))
        if isinstance(lo, str) and w < lo:
            raise ValidationError(f"value: {w} is before {lo}")
        if isinstance(hi, str) and w > hi:
            raise ValidationError(f"value: {w} is after {hi}")
        data = self._props.get("data")
        if isinstance(data, list) and w not in cast("list[str]", data):
            raise ValidationError(f"value: {w} is not one of the slots")
        off = self._props.get("disable_time")
        if isinstance(off, list) and w in cast("list[str]", off):
            raise ValidationError(f"value: {w} is disabled")

    def _revert_page(self) -> None:
        """Show the Python value again (a rejected page edit)."""
        with TREE_LOCK:
            self._value_rev += 1
            w = self._window
            if w is not None:
                w.queue_set(
                    self,
                    {self._spec("value").wire: self._props.get("value"), "__vrev": self._value_rev},
                )

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        ev = super()._on_client_event(name, payload)
        if not isinstance(ev, Event):
            return ev
        spec = self.EVENTS.get(name)
        if spec is not None and spec.payload is not None and "value" in ev.payload:
            raw = ev.payload["value"]
            if name == "date_change" and "date" in self.PROPS and isinstance(raw, str):
                self._commit_from_client("date", raw)
            ev.payload["value"] = self._typed_one(raw, spec.payload.kind, False)
        return ev


def _weekdays(value: Any, name: str) -> list[int]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        raise ValidationError(f"{name}: expected a list of weekday numbers 0..6")
    out = list(cast("Iterable[Any]", value))
    if any(isinstance(x, bool) or not isinstance(x, int) or not 0 <= x <= 6 for x in out):
        raise ValidationError(f"{name}: weekday numbers are ints 0 (Sunday) .. 6 (Saturday)")
    return [int(x) for x in out]


def _times(value: Any, name: str, exact: int | None = None) -> list[str]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        raise ValidationError(f"{name}: expected a list of times")
    out = [_time_wire(x, f"{name}[{i}]") for i, x in enumerate(cast("Iterable[Any]", value))]
    if exact is not None and len(out) != exact:
        raise ValidationError(f"{name}: expected {exact} times")
    if len(out) > 2000:
        raise ValidationError(f"{name}: more than 2000 times")
    return out


# ------------------------------------------------------------------ dates
def _doc(cls: type) -> str | None:
    return cls.__doc__


class Calendar(_DatesBehaviour, g.Calendar):
    __doc__ = _doc(g.Calendar)


class DatePicker(_DatesBehaviour, g.DatePicker):
    __doc__ = _doc(g.DatePicker)


class DatePickerInput(_DatesBehaviour, g.DatePickerInput):
    __doc__ = _doc(g.DatePickerInput)


class DateInput(_DatesBehaviour, g.DateInput):
    __doc__ = _doc(g.DateInput)


class DateTimePicker(_DatesBehaviour, g.DateTimePicker):
    __doc__ = _doc(g.DateTimePicker)


class InlineDateTimePicker(_DatesBehaviour, g.InlineDateTimePicker):
    __doc__ = _doc(g.InlineDateTimePicker)


class MaskedDateInput(_DatesBehaviour, g.MaskedDateInput):
    __doc__ = _doc(g.MaskedDateInput)


class MiniCalendar(_DatesBehaviour, g.MiniCalendar):
    __doc__ = _doc(g.MiniCalendar)


class MonthPicker(_DatesBehaviour, g.MonthPicker):
    __doc__ = _doc(g.MonthPicker)


class MonthPickerInput(_DatesBehaviour, g.MonthPickerInput):
    __doc__ = _doc(g.MonthPickerInput)


class QuarterPicker(_DatesBehaviour, g.QuarterPicker):
    __doc__ = _doc(g.QuarterPicker)


class QuarterPickerInput(_DatesBehaviour, g.QuarterPickerInput):
    __doc__ = _doc(g.QuarterPickerInput)


class YearPicker(_DatesBehaviour, g.YearPicker):
    __doc__ = _doc(g.YearPicker)


class YearPickerInput(_DatesBehaviour, g.YearPickerInput):
    __doc__ = _doc(g.YearPickerInput)


class WeekPicker(_DatesBehaviour, g.WeekPicker):
    __doc__ = _doc(g.WeekPicker)


class WeekPickerInput(_DatesBehaviour, g.WeekPickerInput):
    __doc__ = _doc(g.WeekPickerInput)


class TimeInput(_DatesBehaviour, g.TimeInput):
    __doc__ = _doc(g.TimeInput)


class TimePicker(_DatesBehaviour, g.TimePicker):
    __doc__ = _doc(g.TimePicker)


class TimeGrid(_DatesBehaviour, g.TimeGrid):
    __doc__ = _doc(g.TimeGrid)


class TimeValue(_DatesBehaviour, g.TimeValue):
    __doc__ = _doc(g.TimeValue)


# --------------------------------------------------------------- schedule
_Loaded = Iterable[ScheduleEvent | Mapping[str, Any]]
EventProvider = Callable[[_dt.date, _dt.date], "_Loaded | Awaitable[_Loaded]"]
MAX_EVENTS = 5_000


class _ScheduleBehaviour(_DatesBehaviour):
    """Typed events, visible-range provider and interaction payloads."""

    DEFAULT_VIEW: ClassVar[str] = "week"

    def _sched_state(self) -> dict[str, Any]:
        st = self.__dict__.get("_sched")
        if st is None:
            st = self.__dict__.setdefault(
                "_sched",
                {"cache": None, "provider": None, "sub": None, "gen": 0, "lock": threading.Lock()},
            )
        return cast("dict[str, Any]", st)

    # ------------------------------------------------------------ events
    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        spec = spec or self._spec(name)
        if name == "events":
            if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
                raise ValidationError("events: expected a list of ScheduleEvent")
            typed = [as_event(e) for e in cast("Iterable[Any]", value)]
            if len(typed) > MAX_EVENTS:
                raise ValidationError(f"events: more than {MAX_EVENTS} events")
            ids = [e.id for e in typed]
            if len(set(ids)) != len(ids):
                raise ValidationError("events: duplicate event ids")
            tz = self._tz()
            wire = Component._convert(self, name, [e.to_wire(tz) for e in typed], spec)
            self._sched_state()["cache"] = (wire, typed)
            return wire
        if name == "resources":
            value = _resources(value)
        elif name == "groups":
            value = _groups(value)
        return super()._convert(name, value, spec)

    def _from_wire(self, name: str, wire_value: Any) -> Any:
        if name == "events":
            cache = self._sched_state()["cache"]
            if cache is not None and cache[0] is wire_value:
                return list(cast("list[ScheduleEvent]", cache[1]))
            return [as_event(_unwire_event(e)) for e in cast("list[Any]", wire_value)]
        return super()._from_wire(name, wire_value)

    @property
    def schedule_events(self) -> list[ScheduleEvent]:
        """The current events as :class:`ScheduleEvent` objects."""
        v = self.get_prop("events")
        return [] if v is UNSET else cast("list[ScheduleEvent]", v)

    def find_event(self, event_id: str | int) -> ScheduleEvent | None:
        for e in self.schedule_events:
            if e.id == event_id or str(e.id) == str(event_id):
                return e
        return None

    def apply_change(self, change: ScheduleEventChange) -> ScheduleEvent | None:
        """Apply a proposed move/resize (``ScheduleEventChange.accept``)."""
        ev = change.event
        if ev is None or change.start is None or change.end is None:
            return None
        events = self.schedule_events
        if ev.recurring_event_id is not None and self.find_event(ev.id) is None:
            # an occurrence generated by the page: store an override for it
            new = ev.moved(change.start, change.end, change.resource_id)
            events.append(new)
        else:
            new = ev.moved(change.start, change.end, change.resource_id)
            events = [new if e.id == ev.id else e for e in events]
        self.update(events=events)
        return new

    # ---------------------------------------------------------- the range
    def visible_range(self) -> tuple[_dt.date, _dt.date]:
        """First and last day this view shows now (inclusive)."""
        if "range_start" in self.PROPS:
            lo, hi = self.get_prop("range_start"), self.get_prop("range_end")
            if not isinstance(lo, _dt.date) or not isinstance(hi, _dt.date):
                raise ValidationError(f"{self.TYPE}: range_start/range_end are not set")
            return lo, hi
        d = self.get_prop("date")
        day = d if isinstance(d, _dt.date) else _dt.date.today()
        fdow = self._props.get("first_day_of_week", 1)
        view = self._view()
        outside = self._props.get("with_outside_days")
        if self.TYPE == "MobileMonthView":
            outside = outside is True
        if self.TYPE in ("ResourcesMonthView",) or (
            self.TYPE == "ResourcesSchedule" and view == "month"
        ):
            outside = False
        return _visible_range(view, day, int(fdow), with_outside_days=outside is not False)

    def _view(self) -> str:
        v = self._props.get("view")
        return v if isinstance(v, str) else self.DEFAULT_VIEW

    def set_provider(self, provider: EventProvider | None) -> None:
        """Load events with ``provider(start, end)`` (inclusive dates) for the
        visible range: now, after every navigation and on :meth:`refresh`.

        Only events touching the range are kept (others are dropped and
        logged), so the page never receives more than it shows. A coroutine
        provider loads on navigation and on ``await refresh_async()``.
        """
        st = self._sched_state()
        old = st["sub"]
        if old is not None:
            old.dispose()
        st["provider"], st["sub"] = provider, None
        if provider is None:
            return
        if inspect.iscoroutinefunction(provider):

            async def load_async(ev: ScheduleRangeEvent) -> None:
                await self.refresh_async()

            st["sub"] = self.on("range_change", load_async)
        else:

            def load(ev: ScheduleRangeEvent) -> None:
                self.refresh()

            st["sub"] = self.on("range_change", load)
            self.refresh()

    def refresh(self) -> None:
        """Ask the (synchronous) provider for the visible range again."""
        st = self._sched_state()
        provider = st["provider"]
        if provider is None:
            return
        if inspect.iscoroutinefunction(provider):
            raise ValidationError("this provider is async: use 'await refresh_async()'")
        start, end = self.visible_range()
        gen = self._next_gen()
        result = provider(start, end)
        if inspect.isawaitable(result):
            close = getattr(result, "close", None)
            if callable(close):
                close()
            raise ValidationError("the provider returned an awaitable: use 'await refresh_async()'")
        self._apply_loaded(gen, start, end, cast("Iterable[Any]", result))

    async def refresh_async(self) -> None:
        st = self._sched_state()
        provider = st["provider"]
        if provider is None:
            return
        start, end = self.visible_range()
        gen = self._next_gen()
        result = provider(start, end)
        if inspect.isawaitable(result):
            result = await result
        self._apply_loaded(gen, start, end, cast("Iterable[Any]", result))

    def _next_gen(self) -> int:
        st = self._sched_state()
        with st["lock"]:
            st["gen"] += 1
            return cast("int", st["gen"])

    def _apply_loaded(
        self, gen: int, start: _dt.date, end: _dt.date, result: Iterable[Any]
    ) -> None:
        st = self._sched_state()
        tz = self._tz()
        events = [as_event(e) for e in result]
        kept = [e for e in events if e.overlaps(start, end, tz)]
        if len(kept) != len(events):
            log.debug(
                "%s: provider returned %d events outside %s..%s (dropped)",
                self.TYPE,
                len(events) - len(kept),
                start,
                end,
            )
        with st["lock"]:
            if gen != st["gen"]:
                return  # a newer navigation won
            self.update(events=kept)

    # --------------------------------------------------- page -> python
    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name == "range_change":
            return self._range_event(payload)
        if name in ("event_click", "event_drop", "event_resize"):
            return self._event_change(name, payload)
        if name in ("slot_click", "slot_select", "day_click"):
            return self._slot_event(name, payload)
        return super()._on_client_event(name, payload)

    def _range_event(self, payload: Mapping[str, Any]) -> ScheduleRangeEvent:
        _keys(payload, {"date", "view"})
        d = payload.get("date")
        if not isinstance(d, str):
            raise ValidationError("range_change: date must be an ISO date")
        day = parse_date(d)
        view = payload.get("view")
        if view is not None:
            spec = self.PROPS.get("view")
            if spec is None or view not in spec.values:
                raise ValidationError(f"range_change: invalid view {view!r}")
            self._commit_from_client("view", view)
        if "date" in self.PROPS:
            self._commit_from_client("date", day.isoformat())
        start, end = self.visible_range()
        return ScheduleRangeEvent(
            name="range_change",
            sender=self,
            payload=dict(payload),
            date=day,
            view=self._view(),
            start=start,
            end=end,
        )

    def _moment(self, v: Any, what: str) -> _dt.datetime:
        if not isinstance(v, str):
            raise ValidationError(f"{what}: expected a datetime string")
        return from_wall(parse_datetime(v), self._tz())

    def _event_change(self, name: str, payload: Mapping[str, Any]) -> ScheduleEventChange:
        _keys(payload, {"id", "start", "end", "resource_id", "series_id", "recurrence_id"})
        eid = _event_id(payload.get("id"), f"{name}.id")
        ev = self.find_event(eid)
        series_id = payload.get("series_id")
        rec_id = payload.get("recurrence_id")
        if ev is None and series_id is not None and isinstance(rec_id, str):
            series = self.find_event(_event_id(series_id, f"{name}.series_id"))
            if series is not None and series.recurrence is not None:
                ev = _occurrence_of(series, parse_datetime(rec_id), self._tz())
        rid = payload.get("resource_id")
        resource = None if rid is None else _event_id(rid, f"{name}.resource_id")
        if name == "event_click":
            start = ev.start if ev is not None else None
            end = ev.end if ev is not None else None
        else:
            s = self._moment(payload.get("start"), f"{name}.start")
            e = self._moment(payload.get("end"), f"{name}.end")
            if e < s:
                raise ValidationError(f"{name}: end before start")
            start, end = s, e
            if ev is not None and ev.all_day:
                # all-day events keep dates: the page's end is the next midnight
                start = s.date()
                end = (e - _dt.timedelta(seconds=1)).date() if e > s else s.date()
        return ScheduleEventChange(
            name=name,
            sender=self,
            payload=dict(payload),
            event=ev,
            event_id=eid,
            start=start,
            end=end,
            resource_id=resource,
        )

    def _slot_event(self, name: str, payload: Mapping[str, Any]) -> ScheduleSlotEvent:
        _keys(payload, {"start", "end", "date", "resource_id"})
        rid = payload.get("resource_id")
        resource = None if rid is None else _event_id(rid, f"{name}.resource_id")
        if name == "day_click":
            d = payload.get("date")
            if not isinstance(d, str):
                raise ValidationError("day_click: date must be an ISO date")
            day = parse_date(d)
            if "selected_date" in self.PROPS:
                self._commit_from_client("selected_date", day.isoformat())
            return ScheduleSlotEvent(
                name=name,
                sender=self,
                payload=dict(payload),
                start=day,
                end=day,
                resource_id=resource,
                all_day=True,
            )
        s = self._moment(payload.get("start"), f"{name}.start")
        e = self._moment(payload.get("end"), f"{name}.end")
        if e < s:
            raise ValidationError(f"{name}: end before start")
        return ScheduleSlotEvent(
            name=name, sender=self, payload=dict(payload), start=s, end=e, resource_id=resource
        )


def _keys(payload: Mapping[str, Any], allowed: set[str]) -> None:
    extra = set(payload) - allowed
    if extra:
        raise ValidationError(f"unexpected payload keys {sorted(extra)}")


def _event_id(v: Any, what: str) -> str | int:
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise ValidationError(f"{what}: expected a str or int id")
    if isinstance(v, str) and len(v) > 300:
        raise ValidationError(f"{what}: too long")
    return v


def _occurrence_of(
    series: ScheduleEvent, start: _dt.datetime, tz: _dt.tzinfo | None
) -> ScheduleEvent:
    s, e = series.wall_span(tz)
    from .._schedule import _occurrence  # pyright: ignore[reportPrivateUsage]

    return _occurrence(series, start, start + (e - s), tz)


def _unwire_event(m: Any) -> dict[str, Any]:
    w = cast("Mapping[str, Any]", m)
    out: dict[str, Any] = {
        "id": w["id"],
        "title": w["title"],
        "start": parse_datetime(w["start"]),
        "end": parse_datetime(w["end"]),
        "color": w.get("color", "blue"),
    }
    for k, py in (("resourceId", "resource_id"), ("variant", "variant"), ("display", "display")):
        if k in w:
            out[py] = w[k]
    return out


def _resources(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        raise ValidationError("resources: expected a list of {'id', 'label', 'color'?}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, r in enumerate(cast("Iterable[Any]", value)):
        m = cast("Mapping[str, Any]", r) if isinstance(r, Mapping) else None
        if m is None or not {"id", "label"} <= set(m) or set(m) - {"id", "label", "color"}:
            raise ValidationError(f"resources[{i}]: expected {{'id', 'label', 'color'?}}")
        rid = _event_id(m["id"], f"resources[{i}].id")
        if str(rid) in seen:
            raise ValidationError(f"resources[{i}]: duplicate id {rid!r}")
        seen.add(str(rid))
        if not isinstance(m["label"], str):
            raise ValidationError(f"resources[{i}].label: expected str")
        d: dict[str, Any] = {"id": rid, "label": m["label"]}
        if "color" in m:
            if not isinstance(m["color"], str):
                raise ValidationError(f"resources[{i}].color: expected str")
            d["color"] = m["color"]
        out.append(d)
    return out


def _groups(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Iterable):
        raise ValidationError("groups: expected a list of {'label', 'resource_ids'}")
    out: list[dict[str, Any]] = []
    for i, r in enumerate(cast("Iterable[Any]", value)):
        m = cast("Mapping[str, Any]", r) if isinstance(r, Mapping) else None
        if m is None or set(m) != {"label", "resource_ids"} or not isinstance(m["label"], str):
            raise ValidationError(f"groups[{i}]: expected {{'label': str, 'resource_ids': [...]}}")
        ids = m["resource_ids"]
        if isinstance(ids, (str, Mapping)) or not isinstance(ids, Sequence):
            raise ValidationError(f"groups[{i}].resource_ids: expected a list")
        out.append(
            {
                "label": m["label"],
                "resourceIds": [
                    _event_id(x, f"groups[{i}].resource_ids") for x in cast("Sequence[Any]", ids)
                ],
            }
        )
    return out


class Scheduler(_ScheduleBehaviour, g.Scheduler):
    __doc__ = _doc(g.Scheduler)


class DayView(_ScheduleBehaviour, g.DayView):
    __doc__ = _doc(g.DayView)
    DEFAULT_VIEW = "day"


class WeekView(_ScheduleBehaviour, g.WeekView):
    __doc__ = _doc(g.WeekView)
    DEFAULT_VIEW = "week"


class MonthView(_ScheduleBehaviour, g.MonthView):
    __doc__ = _doc(g.MonthView)
    DEFAULT_VIEW = "month"


class YearView(_ScheduleBehaviour, g.YearView):
    __doc__ = _doc(g.YearView)
    DEFAULT_VIEW = "year"


class AgendaView(_ScheduleBehaviour, g.AgendaView):
    __doc__ = _doc(g.AgendaView)


class MobileMonthView(_ScheduleBehaviour, g.MobileMonthView):
    __doc__ = _doc(g.MobileMonthView)
    DEFAULT_VIEW = "month"


class ResourcesSchedule(_ScheduleBehaviour, g.ResourcesSchedule):
    __doc__ = _doc(g.ResourcesSchedule)
    DEFAULT_VIEW = "day"


class ResourcesDayView(_ScheduleBehaviour, g.ResourcesDayView):
    __doc__ = _doc(g.ResourcesDayView)
    DEFAULT_VIEW = "day"


class ResourcesWeekView(_ScheduleBehaviour, g.ResourcesWeekView):
    __doc__ = _doc(g.ResourcesWeekView)
    DEFAULT_VIEW = "week"


class ResourcesMonthView(_ScheduleBehaviour, g.ResourcesMonthView):
    __doc__ = _doc(g.ResourcesMonthView)
    DEFAULT_VIEW = "month"

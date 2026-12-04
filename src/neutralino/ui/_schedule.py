"""Typed schedule events and recurrence (``ui.Scheduler`` and the schedule views).

An event is a :class:`ScheduleEvent` (or a mapping with the same keys);
start/end follow the time-zone policy of :mod:`neutralino.ui._dates`.
All-day events use ``datetime.date`` start/end (end inclusive).

Recurrence is a validated RRULE subset (:class:`Recurrence`): ``FREQ``
DAILY/WEEKLY/MONTHLY/YEARLY, ``INTERVAL``, ``COUNT`` or ``UNTIL``, ``BYDAY``
(weekday codes; with an ordinal such as ``2TU``/``-1FR`` for MONTHLY only),
``BYMONTHDAY``, ``BYMONTH`` and ``WKST``. A recurring event may be sent as
is (the page expands it in the visible range) or expanded in Python with
:func:`expand_events` into ordinary events; both give the same
occurrences, in wall time (a 09:00 weekly meeting stays at 09:00 across a
DST change).
"""

from __future__ import annotations

import datetime as _dt
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, cast

from ..errors import ValidationError
from ..types import JSONValue
from ._dates import from_wall, parse_date, parse_datetime, to_wall, wire_datetime
from ._protocol import check_value, to_wire

__all__ = [
    "Recurrence",
    "RecurrenceRule",
    "ScheduleEvent",
    "expand_events",
    "parse_rrule",
]

_ID_STR_MAX = 200
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")  # index = date.weekday()
_FREQS = ("DAILY", "WEEKLY", "MONTHLY", "YEARLY")
_RRULE_KEYS = {"FREQ", "INTERVAL", "COUNT", "UNTIL", "BYDAY", "BYMONTHDAY", "BYMONTH", "WKST"}
_BYDAY_RE = re.compile(r"^([+-]?[1-5])?(MO|TU|WE|TH|FR|SA|SU)$")
_MAX_SCAN_DAYS = 366 * 60
_MAX_OCCURRENCES = 10_000


# ------------------------------------------------------------------- rrule
@dataclass(frozen=True)
class RecurrenceRule:
    """A parsed RRULE of the supported subset."""

    freq: Literal["DAILY", "WEEKLY", "MONTHLY", "YEARLY"]
    interval: int = 1
    count: int | None = None
    until: _dt.datetime | None = None  # wall time, inclusive
    byday: tuple[tuple[int, int], ...] = ()  # (ordinal or 0, weekday 0=MO)
    bymonthday: tuple[int, ...] = ()
    bymonth: tuple[int, ...] = ()
    wkst: int = 0

    def __str__(self) -> str:
        parts = [f"FREQ={self.freq}"]
        if self.interval != 1:
            parts.append(f"INTERVAL={self.interval}")
        if self.count is not None:
            parts.append(f"COUNT={self.count}")
        if self.until is not None:
            parts.append("UNTIL=" + self.until.strftime("%Y%m%dT%H%M%S"))
        if self.byday:
            parts.append("BYDAY=" + ",".join(f"{n or ''}{_WEEKDAYS[w]}" for n, w in self.byday))
        if self.bymonthday:
            parts.append("BYMONTHDAY=" + ",".join(map(str, self.bymonthday)))
        if self.bymonth:
            parts.append("BYMONTH=" + ",".join(map(str, self.bymonth)))
        if self.wkst:
            parts.append(f"WKST={_WEEKDAYS[self.wkst]}")
        return ";".join(parts)


def _int(v: str, key: str, lo: int, hi: int) -> int:
    if not re.fullmatch(r"[+-]?\d{1,6}", v):
        raise ValidationError(f"rrule {key}: expected an integer")
    n = int(v)
    if not lo <= n <= hi:
        raise ValidationError(f"rrule {key}: {n} is outside {lo}..{hi}")
    return n


def parse_rrule(rule: str) -> RecurrenceRule:
    """Parse and validate an RRULE string of the supported subset."""
    raw: Any = rule
    if not isinstance(raw, str) or not 0 < len(raw) <= 500:
        raise ValidationError("rrule: expected a non-empty string (max 500 characters)")
    s = rule.strip()
    if s.upper().startswith("RRULE:"):
        s = s[6:]
    if "\n" in s or "\r" in s:
        raise ValidationError("rrule: a single RRULE line is expected")
    fields: dict[str, str] = {}
    for part in s.split(";"):
        if not part:
            continue
        key, sep, val = part.partition("=")
        key = key.strip().upper()
        if not sep or not val:
            raise ValidationError(f"rrule: malformed part {part[:40]!r}")
        if key not in _RRULE_KEYS:
            raise ValidationError(
                f"rrule: {key} is not supported (supported: {sorted(_RRULE_KEYS)})"
            )
        if key in fields:
            raise ValidationError(f"rrule: {key} given twice")
        fields[key] = val.strip().upper()
    freq = fields.get("FREQ")
    if freq not in _FREQS:
        raise ValidationError(f"rrule: FREQ must be one of {list(_FREQS)}")
    interval = _int(fields["INTERVAL"], "INTERVAL", 1, 1000) if "INTERVAL" in fields else 1
    count = _int(fields["COUNT"], "COUNT", 1, _MAX_OCCURRENCES) if "COUNT" in fields else None
    until: _dt.datetime | None = None
    if "UNTIL" in fields:
        if count is not None:
            raise ValidationError("rrule: COUNT and UNTIL cannot both be given")
        u = fields["UNTIL"].rstrip("Z")
        try:
            if len(u) == 8:
                until = _dt.datetime.strptime(u, "%Y%m%d").replace(hour=23, minute=59, second=59)
            else:
                until = _dt.datetime.strptime(u, "%Y%m%dT%H%M%S")
        except ValueError:
            raise ValidationError("rrule UNTIL: expected YYYYMMDD or YYYYMMDDTHHMMSS") from None
    byday: list[tuple[int, int]] = []
    if "BYDAY" in fields:
        for item in fields["BYDAY"].split(","):
            m = _BYDAY_RE.fullmatch(item)
            if not m:
                raise ValidationError(f"rrule BYDAY: invalid value {item[:10]!r}")
            n = int(m.group(1)) if m.group(1) else 0
            if n and freq != "MONTHLY":
                raise ValidationError(
                    "rrule BYDAY: ordinals (e.g. 2TU) are supported for MONTHLY only"
                )
            byday.append((n, _WEEKDAYS.index(m.group(2))))
        if freq == "YEARLY":
            raise ValidationError("rrule: BYDAY is not supported with FREQ=YEARLY")
    bymonthday = tuple(
        _int(x, "BYMONTHDAY", -31, 31) for x in fields.get("BYMONTHDAY", "").split(",") if x
    )
    if 0 in bymonthday:
        raise ValidationError("rrule BYMONTHDAY: 0 is not a day")
    if bymonthday and byday and freq == "MONTHLY":
        raise ValidationError("rrule: BYMONTHDAY and BYDAY cannot be combined")
    bymonth = tuple(_int(x, "BYMONTH", 1, 12) for x in fields.get("BYMONTH", "").split(",") if x)
    wkst = 0
    if "WKST" in fields:
        if fields["WKST"] not in _WEEKDAYS:
            raise ValidationError("rrule WKST: expected a weekday code")
        wkst = _WEEKDAYS.index(fields["WKST"])
    return RecurrenceRule(
        freq=freq,
        interval=interval,
        count=count,
        until=until,
        byday=tuple(byday),
        bymonthday=bymonthday,
        bymonth=bymonth,
        wkst=wkst,
    )


def _days_in_month(d: _dt.date) -> int:
    nxt = (d.replace(day=1) + _dt.timedelta(days=32)).replace(day=1)
    return (nxt - _dt.timedelta(days=1)).day


def _nth_weekday(d: _dt.date) -> tuple[int, int]:
    """(n-th from the start, n-th from the end as negative) of d's weekday in its month."""
    return (d.day - 1) // 7 + 1, -((_days_in_month(d) - d.day) // 7 + 1)


def _matches(rule: RecurrenceRule, d0: _dt.date, d: _dt.date) -> bool:
    if rule.bymonth and d.month not in rule.bymonth:
        return False
    if rule.freq == "DAILY":
        if (d - d0).days % rule.interval:
            return False
    elif rule.freq == "WEEKLY":
        if ((_week_start(d, rule.wkst) - _week_start(d0, rule.wkst)).days // 7) % rule.interval:
            return False
        days = {w for _, w in rule.byday} or {d0.weekday()}
        return d.weekday() in days and (not rule.bymonthday or _monthday_ok(rule, d))
    elif rule.freq == "MONTHLY":
        if ((d.year - d0.year) * 12 + d.month - d0.month) % rule.interval:
            return False
    elif (d.year - d0.year) % rule.interval or (not rule.bymonth and d.month != d0.month):  # YEARLY
        return False
    if rule.byday:
        first, last = _nth_weekday(d)
        return any(w == d.weekday() and n in (0, first, last) for n, w in rule.byday)
    if rule.bymonthday:
        return _monthday_ok(rule, d)
    if rule.freq in ("MONTHLY", "YEARLY"):
        return d.day == d0.day
    return True


def _week_start(d: _dt.date, wkst: int) -> _dt.date:
    return d - _dt.timedelta(days=(d.weekday() - wkst) % 7)


def _monthday_ok(rule: RecurrenceRule, d: _dt.date) -> bool:
    neg = d.day - _days_in_month(d) - 1
    return d.day in rule.bymonthday or neg in rule.bymonthday


def _starts(
    rule: RecurrenceRule, dtstart: _dt.datetime, until: _dt.datetime
) -> Iterator[_dt.datetime]:
    """Occurrence starts (wall time) from ``dtstart`` up to ``until`` (inclusive)."""
    d0 = dtstart.date()
    t = dtstart.time()
    emitted = 0
    for i in range(_MAX_SCAN_DAYS):
        d = d0 + _dt.timedelta(days=i)
        start = _dt.datetime.combine(d, t)
        if start > until or (rule.until is not None and start > rule.until):
            return
        if _matches(rule, d0, d):
            emitted += 1
            yield start
            if rule.count is not None and emitted >= rule.count:
                return
    raise ValidationError("rrule: the series is too long to expand (over 60 years of days)")


# ---------------------------------------------------------------- events
def _check_id(v: Any, what: str) -> str | int:
    if isinstance(v, bool) or not isinstance(v, (str, int)):
        raise ValidationError(f"{what}: expected a str or int")
    if isinstance(v, str) and not 0 < len(v) <= _ID_STR_MAX:
        raise ValidationError(f"{what}: 1..{_ID_STR_MAX} characters")
    if isinstance(v, int) and not -(2**53 - 1) <= v <= 2**53 - 1:
        raise ValidationError(f"{what}: outside the JavaScript safe integer range")
    return v


def _as_moment(v: Any, what: str) -> _dt.datetime | _dt.date:
    if isinstance(v, (_dt.datetime, _dt.date)):
        return v
    if isinstance(v, str) and len(v) <= 64:
        return parse_date(v) if len(v) == 10 else _dt.datetime.fromisoformat(v)
    raise ValidationError(f"{what}: expected a datetime, a date or an ISO string")


@dataclass(frozen=True)
class Recurrence:
    """Recurrence of a series: ``rrule`` (validated subset), excluded
    occurrence starts and an optional explicit series start."""

    rrule: str
    exdates: tuple[_dt.datetime, ...] = ()
    dtstart: _dt.datetime | None = None
    rule: RecurrenceRule = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "rule", parse_rrule(self.rrule))
        object.__setattr__(self, "rrule", str(self.rule))
        ex: list[_dt.datetime] = []
        for i, v in enumerate(cast("Iterable[Any]", self.exdates)):
            m = _as_moment(v, f"exdates[{i}]")
            ex.append(m if isinstance(m, _dt.datetime) else _dt.datetime.combine(m, _dt.time()))
        if len(ex) > 1000:
            raise ValidationError("exdates: more than 1000")
        object.__setattr__(self, "exdates", tuple(ex))
        ds: Any = self.dtstart
        if ds is not None and not isinstance(ds, _dt.datetime):
            raise ValidationError("dtstart: expected a datetime")


@dataclass(frozen=True)
class ScheduleEvent:
    """One event of a schedule view.

    ``start``/``end`` are datetimes (naive = wall time, aware = converted to
    the view's ``timezone``) or, for ``all_day`` events, dates with an
    inclusive ``end``. ``color`` is a theme colour or CSS colour,
    ``resource_id`` places it in a resource view, ``recurrence`` makes it a
    series; ``recurring_event_id``/``recurrence_id`` mark an override of one
    occurrence of a series. ``data`` is application data kept in Python
    (never sent to the page).
    """

    id: str | int
    title: str
    start: _dt.datetime | _dt.date
    end: _dt.datetime | _dt.date
    all_day: bool = False
    color: str = "blue"
    resource_id: str | int | None = None
    variant: Literal["filled", "light"] | None = None
    display: Literal["default", "background"] | None = None
    recurrence: Recurrence | None = None
    recurring_event_id: str | int | None = None
    recurrence_id: _dt.datetime | None = None
    data: Any = field(default=None, compare=False)

    def __post_init__(self) -> None:
        me: Any = self  # runtime checks of the annotated fields
        _check_id(me.id, "ScheduleEvent.id")
        if not isinstance(me.title, str) or len(me.title) > 500:
            raise ValidationError("ScheduleEvent.title: a str of at most 500 characters")
        start = _as_moment(self.start, "ScheduleEvent.start")
        end = _as_moment(self.end, "ScheduleEvent.end")
        if not isinstance(me.all_day, bool):
            raise ValidationError("ScheduleEvent.all_day: expected a bool")
        if self.all_day:
            start = start.date() if isinstance(start, _dt.datetime) else start
            end = end.date() if isinstance(end, _dt.datetime) else end
        else:
            if not (isinstance(start, _dt.datetime) and isinstance(end, _dt.datetime)):
                raise ValidationError(
                    "ScheduleEvent: timed events need datetime start/end "
                    "(use all_day=True for dates)"
                )
            if (start.utcoffset() is None) != (end.utcoffset() is None):
                raise ValidationError(
                    "ScheduleEvent: start and end must both be naive or both aware"
                )
        if end < start:  # pyright: ignore[reportOperatorIssue]
            raise ValidationError("ScheduleEvent: end is before start")
        object.__setattr__(self, "start", start)
        object.__setattr__(self, "end", end)
        if not isinstance(me.color, str) or not 0 < len(me.color) <= 64:
            raise ValidationError("ScheduleEvent.color: a theme colour name or CSS colour")
        if self.resource_id is not None:
            _check_id(self.resource_id, "ScheduleEvent.resource_id")
        if self.variant not in (None, "filled", "light"):
            raise ValidationError("ScheduleEvent.variant: 'filled' or 'light'")
        if self.display not in (None, "default", "background"):
            raise ValidationError("ScheduleEvent.display: 'default' or 'background'")
        if me.recurrence is not None and not isinstance(me.recurrence, Recurrence):
            object.__setattr__(self, "recurrence", _recurrence(self.recurrence))
        if (self.recurring_event_id is None) != (self.recurrence_id is None):
            raise ValidationError("ScheduleEvent: recurring_event_id and recurrence_id go together")
        if self.recurring_event_id is not None:
            _check_id(self.recurring_event_id, "ScheduleEvent.recurring_event_id")
            if self.recurrence is not None:
                raise ValidationError("ScheduleEvent: an occurrence override cannot recur")

    # ----------------------------------------------------------- helpers
    @classmethod
    def from_mapping(cls, m: Mapping[str, Any]) -> ScheduleEvent:
        """Build from a mapping with the field names (``resourceId`` etc. also accepted)."""
        alias = {
            "resourceId": "resource_id",
            "allDay": "all_day",
            "recurringEventId": "recurring_event_id",
            "recurrenceId": "recurrence_id",
        }
        kw = {alias.get(k, k): v for k, v in m.items()}
        unknown = set(kw) - set(cls.__dataclass_fields__)
        if unknown:
            raise ValidationError(f"ScheduleEvent: unknown keys {sorted(unknown)}")
        rid = kw.get("recurrence_id")
        if isinstance(rid, str):
            kw["recurrence_id"] = parse_datetime(rid)
        return cls(**kw)

    def wall_span(self, tz: _dt.tzinfo | None = None) -> tuple[_dt.datetime, _dt.datetime]:
        """Start and end as naive wall times (all-day: midnight to next midnight)."""
        if self.all_day:
            s = cast("_dt.date", self.start)
            e = cast("_dt.date", self.end)
            return (
                _dt.datetime.combine(s, _dt.time()),
                _dt.datetime.combine(e + _dt.timedelta(days=1), _dt.time()),
            )
        return (
            to_wall(cast("_dt.datetime", self.start), tz),
            to_wall(cast("_dt.datetime", self.end), tz),
        )

    def overlaps(self, start: _dt.date, end: _dt.date, tz: _dt.tzinfo | None = None) -> bool:
        """Whether the event (or its series) touches the inclusive day range."""
        s, e = self.wall_span(tz)
        lo = _dt.datetime.combine(start, _dt.time())
        hi = _dt.datetime.combine(end + _dt.timedelta(days=1), _dt.time())
        if self.recurrence is not None:
            first = to_wall(self.recurrence.dtstart, tz) if self.recurrence.dtstart else s
            rule = self.recurrence.rule
            if first >= hi or (rule.until is not None and rule.until + (e - s) < lo):
                return False
            return any(True for _ in _occurrences(self, lo, hi, tz))
        return s < hi and e >= lo

    def to_wire(self, tz: _dt.tzinfo | None = None) -> dict[str, JSONValue]:
        s, e = self.wall_span(tz)
        out: dict[str, JSONValue] = {
            "id": self.id,
            "title": self.title,
            "start": wire_datetime(s),
            "end": wire_datetime(e),
            "color": self.color,
        }
        if self.resource_id is not None:
            out["resourceId"] = self.resource_id
        if self.variant is not None:
            out["variant"] = self.variant
        if self.display is not None:
            out["display"] = self.display
        if self.recurrence is not None:
            rec: dict[str, JSONValue] = {
                "rrule": self.recurrence.rrule,
                "exdate": [wire_datetime(to_wall(x, tz)) for x in self.recurrence.exdates],
            }
            if self.recurrence.dtstart is not None:
                rec["dtstart"] = wire_datetime(to_wall(self.recurrence.dtstart, tz))
            out["recurrence"] = rec
        if self.recurring_event_id is not None and self.recurrence_id is not None:
            out["recurringEventId"] = self.recurring_event_id
            out["recurrenceId"] = wire_datetime(to_wall(self.recurrence_id, tz))
        check_value(out, path="event")
        return cast("dict[str, JSONValue]", to_wire(out))

    def moved(
        self,
        start: _dt.datetime | _dt.date,
        end: _dt.datetime | _dt.date,
        resource_id: str | int | None = None,
    ) -> ScheduleEvent:
        """A copy at a new placement (same kind of values as the original)."""
        rid = self.resource_id if resource_id is None else resource_id
        return replace(self, start=start, end=end, resource_id=rid)


def _recurrence(v: Any) -> Recurrence:
    if isinstance(v, str):
        return Recurrence(v)
    if isinstance(v, Mapping):
        m = cast("Mapping[str, Any]", v)
        unknown = set(m) - {"rrule", "exdates", "exdate", "dtstart"}
        if unknown:
            raise ValidationError(f"recurrence: unknown keys {sorted(unknown)}")
        ds = m.get("dtstart")
        return Recurrence(
            str(m.get("rrule", "")),
            tuple(m.get("exdates", m.get("exdate", ()))),
            parse_datetime(ds) if isinstance(ds, str) else ds,
        )
    raise ValidationError("recurrence: a Recurrence, an RRULE string or a mapping")


def as_event(v: Any) -> ScheduleEvent:
    if isinstance(v, ScheduleEvent):
        return v
    if isinstance(v, Mapping):
        return ScheduleEvent.from_mapping(cast("Mapping[str, Any]", v))
    raise ValidationError("events: expected ScheduleEvent objects or mappings")


def _occurrences(
    series: ScheduleEvent, lo: _dt.datetime, hi: _dt.datetime, tz: _dt.tzinfo | None
) -> Iterator[tuple[_dt.datetime, _dt.datetime]]:
    """Wall-time (start, end) of the series' occurrences touching [lo, hi)."""
    rec = series.recurrence
    assert rec is not None
    s, e = series.wall_span(tz)
    duration = e - s
    dtstart = to_wall(rec.dtstart, tz) if rec.dtstart is not None else s
    ex = {to_wall(x, tz) for x in rec.exdates}
    for start in _starts(rec.rule, dtstart, hi):
        if start in ex:
            continue
        end = start + duration
        if end >= lo and start < hi:
            yield start, end


def expand_events(
    events: Sequence[ScheduleEvent | Mapping[str, Any]],
    start: _dt.date,
    end: _dt.date,
    tz: _dt.tzinfo | None = None,
) -> list[ScheduleEvent]:
    """Expand recurring series into ordinary events within the inclusive day range.

    Occurrence ids are ``"<series id>::YYYY-MM-DD HH:MM:SS"`` (as in the page),
    excluded dates are skipped and overrides (``recurring_event_id`` +
    ``recurrence_id``) replace their occurrence. Non-recurring events that
    touch the range are returned unchanged. Occurrence times are wall times
    (aware in ``tz`` when given).
    """
    evs = [as_event(e) for e in events]
    lo = _dt.datetime.combine(start, _dt.time())
    hi = _dt.datetime.combine(end + _dt.timedelta(days=1), _dt.time())
    overrides = {
        (str(e.recurring_event_id), wire_datetime(to_wall(e.recurrence_id, tz))): e
        for e in evs
        if e.recurring_event_id is not None and e.recurrence_id is not None
    }
    used: set[int] = set()
    out: list[ScheduleEvent] = []
    for e in evs:
        if e.recurring_event_id is not None:
            continue
        if e.recurrence is None:
            if e.overlaps(start, end, tz):
                out.append(e)
            continue
        for s, f in _occurrences(e, lo, hi, tz):
            rid = wire_datetime(s)
            ov = overrides.get((str(e.id), rid))
            if ov is not None:
                used.add(id(ov))
                if ov.overlaps(start, end, tz):
                    out.append(ov)
                continue
            out.append(_occurrence(e, s, f, tz))
            if len(out) > _MAX_OCCURRENCES:
                raise ValidationError(f"more than {_MAX_OCCURRENCES} occurrences in the range")
    out.extend(
        ov for ov in overrides.values() if id(ov) not in used and ov.overlaps(start, end, tz)
    )
    return out


def _occurrence(
    e: ScheduleEvent, s: _dt.datetime, f: _dt.datetime, tz: _dt.tzinfo | None
) -> ScheduleEvent:
    rid = wire_datetime(s)
    if e.all_day:
        start: _dt.datetime | _dt.date = s.date()
        end: _dt.datetime | _dt.date = (f - _dt.timedelta(days=1)).date()
    else:
        start, end = from_wall(s, tz), from_wall(f, tz)
    return replace(
        e,
        id=f"{e.id}::{rid}",
        start=start,
        end=end,
        recurrence=None,
        recurring_event_id=e.id,
        recurrence_id=s,
    )

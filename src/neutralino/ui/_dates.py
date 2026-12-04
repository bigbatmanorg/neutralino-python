"""Date, time and time-zone values of the dates and schedule components.

Wire format (what the page and ``@mantine/dates`` use): dates ``YYYY-MM-DD``,
datetimes ``YYYY-MM-DD HH:MM:SS`` (wall time, no offset), times ``HH:MM:SS``.

Time-zone policy (one rule for every component):

* A naive ``datetime`` is a wall time and is shown unchanged.
* An aware ``datetime`` is converted to the component's ``timezone`` (an IANA
  name such as ``"Europe/Prague"``) when the component declares one,
  otherwise to this machine's local time zone, and then shown as wall time.
* Values coming back from the page are wall times: naive ``datetime``
  objects, or aware ones in the component's ``timezone`` when it is set.
  A wall time that does not exist (the spring-forward gap) is moved forward
  by the gap (02:30 -> 03:30 in Europe/Prague on the last Sunday of March);
  an ambiguous one (the fall-back hour) is the first occurrence (``fold=0``).
"""

from __future__ import annotations

import datetime as _dt
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..errors import ValidationError

__all__ = [
    "LOCALES",
    "from_wall",
    "parse_date",
    "parse_datetime",
    "parse_time",
    "to_wall",
    "visible_range",
    "wire_datetime",
    "zone",
]

# dayjs locales bundled with the renderer (offline); ``locale`` props accept only these.
LOCALES: tuple[str, ...] = (
    "en",
    "en-gb",
    "cs",
    "sk",
    "de",
    "fr",
    "es",
    "it",
    "pt",
    "pt-br",
    "pl",
    "nl",
    "sv",
    "da",
    "nb",
    "fi",
    "hu",
    "ro",
    "ru",
    "uk",
    "tr",
    "el",
    "ja",
    "ko",
    "zh-cn",
)


@lru_cache(maxsize=64)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def zone(name: object) -> ZoneInfo:
    """The IANA time zone ``name`` (``ValidationError`` if unknown)."""
    if not isinstance(name, str) or not 0 < len(name) <= 64 or ".." in name:
        raise ValidationError(f"timezone: invalid time zone name {name!r}")
    try:
        return _zone(name)
    except (ZoneInfoNotFoundError, ValueError) as err:
        raise ValidationError(f"timezone: unknown time zone {name!r} ({err})") from None


def to_wall(v: _dt.datetime, tz: _dt.tzinfo | None) -> _dt.datetime:
    """Naive wall time of ``v`` as shown by a component (see module policy)."""
    if v.tzinfo is not None and v.utcoffset() is not None:
        v = v.astimezone(tz) if tz is not None else v.astimezone()
    return v.replace(tzinfo=None, microsecond=0)


def from_wall(v: _dt.datetime, tz: _dt.tzinfo | None) -> _dt.datetime:
    """A wall time from the page as a Python datetime (aware in ``tz`` if given).

    Nonexistent wall times move forward by the gap; ambiguous ones take the
    first occurrence.
    """
    if tz is None:
        return v
    aware = v.replace(tzinfo=tz, fold=0)
    return aware.astimezone(_dt.UTC).astimezone(tz)


def wire_datetime(v: _dt.datetime) -> str:
    return v.replace(microsecond=0, tzinfo=None).isoformat(sep=" ")


def parse_date(s: str) -> _dt.date:
    """``YYYY-MM-DD`` (a datetime string's date part is accepted)."""
    try:
        if len(s) == 10:
            return _dt.date.fromisoformat(s)
        return _dt.datetime.fromisoformat(s).date()
    except ValueError:
        raise ValidationError(f"invalid date {s[:40]!r}") from None


def parse_datetime(s: str) -> _dt.datetime:
    """``YYYY-MM-DD HH:MM[:SS]`` (or ``T``) as a naive datetime; a date is midnight."""
    try:
        v = _dt.datetime.fromisoformat(s)
    except ValueError:
        raise ValidationError(f"invalid datetime {s[:40]!r}") from None
    return v.replace(tzinfo=None) if v.tzinfo is None else to_wall(v, None)


def parse_time(s: str) -> _dt.time:
    try:
        return _dt.time.fromisoformat(s)
    except ValueError:
        raise ValidationError(f"invalid time {s[:40]!r}") from None


def start_of_week(d: _dt.date, first_day_of_week: int) -> _dt.date:
    """First day of ``d``'s week; ``first_day_of_week`` 0 = Sunday ... 6 = Saturday."""
    sunday0 = (d.weekday() + 1) % 7
    return d - _dt.timedelta(days=(sunday0 - first_day_of_week) % 7)


def visible_range(
    view: str, date: _dt.date, first_day_of_week: int = 1, *, with_outside_days: bool = True
) -> tuple[_dt.date, _dt.date]:
    """Inclusive first/last day a schedule view shows (as ``@mantine/schedule`` lays it out).

    ``day``: the day; ``week``: the week of ``date``; ``month``: the month
    grid, which ``@mantine/schedule`` always draws as six weeks
    (``consistentWeeks``) when outside days are shown, otherwise just the
    month; ``year``: the twelve month grids (six weeks each with outside
    days, otherwise the calendar year).
    """
    if view == "day":
        return date, date
    if view == "week":
        s = start_of_week(date, first_day_of_week)
        return s, s + _dt.timedelta(days=6)
    if view == "month":
        first = date.replace(day=1)
        if not with_outside_days:
            nxt = (first + _dt.timedelta(days=32)).replace(day=1)
            return first, nxt - _dt.timedelta(days=1)
        s = start_of_week(first, first_day_of_week)
        return s, s + _dt.timedelta(days=41)
    if view == "year":
        if not with_outside_days:
            return date.replace(month=1, day=1), date.replace(month=12, day=31)
        s = start_of_week(date.replace(month=1, day=1), first_day_of_week)
        dec = start_of_week(date.replace(month=12, day=1), first_day_of_week)
        return s, dec + _dt.timedelta(days=41)
    raise ValidationError(f"unknown view {view!r}")

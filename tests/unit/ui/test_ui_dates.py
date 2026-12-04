"""Dates and schedule: value shaping, time zones, RRULE subset, expansion, providers."""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui import _dates as tz
from neutralino.ui._bases import ChangeEvent

PRAGUE = ZoneInfo("Europe/Prague")
D = dt.date
T = dt.datetime

# pyright: reportPrivateUsage=false


def client(c: Any, name: str, payload: dict[str, Any]) -> Any:
    return c._on_client_event(name, payload)


# ------------------------------------------------------------- time zones
def test_to_wall_and_from_wall_across_dst() -> None:
    # aware -> component zone wall time
    assert tz.to_wall(T(2026, 3, 29, 0, 30, tzinfo=dt.UTC), PRAGUE) == T(2026, 3, 29, 1, 30)
    assert tz.to_wall(T(2026, 3, 29, 1, 30, tzinfo=dt.UTC), PRAGUE) == T(2026, 3, 29, 3, 30)
    # naive is a wall time and stays as is
    assert tz.to_wall(T(2026, 3, 29, 2, 30), PRAGUE) == T(2026, 3, 29, 2, 30)
    # the gap moves forward; the overlap takes the first occurrence (CEST)
    gap = tz.from_wall(T(2026, 3, 29, 2, 30), PRAGUE)
    assert gap.astimezone(dt.UTC) == T(2026, 3, 29, 1, 30, tzinfo=dt.UTC)
    amb = tz.from_wall(T(2026, 10, 25, 2, 30), PRAGUE)
    assert amb.utcoffset() == dt.timedelta(hours=2)
    assert tz.from_wall(T(2026, 1, 1, 8), None) == T(2026, 1, 1, 8)


@pytest.mark.parametrize("bad", ["", "Nowhere/City", "../etc/passwd", 3, "x" * 65])
def test_zone_rejects_unknown_names(bad: object) -> None:
    with pytest.raises(ValidationError):
        tz.zone(bad)


@pytest.mark.parametrize(
    ("view", "day", "fdow", "outside", "want"),
    [
        ("day", D(2026, 5, 6), 1, True, (D(2026, 5, 6), D(2026, 5, 6))),
        ("week", D(2026, 5, 6), 1, True, (D(2026, 5, 4), D(2026, 5, 10))),
        ("week", D(2026, 5, 6), 0, True, (D(2026, 5, 3), D(2026, 5, 9))),
        ("month", D(2026, 5, 20), 1, True, (D(2026, 4, 27), D(2026, 6, 7))),
        ("month", D(2026, 5, 20), 1, False, (D(2026, 5, 1), D(2026, 5, 31))),
        ("month", D(2026, 2, 1), 0, False, (D(2026, 2, 1), D(2026, 2, 28))),
        ("year", D(2026, 7, 1), 1, False, (D(2026, 1, 1), D(2026, 12, 31))),
        ("year", D(2026, 7, 1), 1, True, (D(2025, 12, 29), D(2027, 1, 10))),
    ],
)
def test_visible_range(
    view: str, day: dt.date, fdow: int, outside: bool, want: tuple[dt.date, dt.date]
) -> None:
    assert tz.visible_range(view, day, fdow, with_outside_days=outside) == want


# ------------------------------------------------------------ date values
def test_date_picker_shapes_and_typed_values() -> None:
    with ui.detached():
        single = ui.DatePicker(value=D(2026, 3, 12))
        rng = ui.DatePicker(type="range", value=(D(2026, 3, 1), D(2026, 3, 4)))
        multi = ui.DatePicker(type="multiple", value=[D(2026, 3, 1), "2026-03-02"])
    assert single.get_prop("value") == D(2026, 3, 12)
    assert single._props["value"] == "2026-03-12"
    assert rng.value == (D(2026, 3, 1), D(2026, 3, 4))
    assert multi.value == [D(2026, 3, 1), D(2026, 3, 2)]
    ev = client(single, "change", {"value": "2026-03-20"})
    assert isinstance(ev, ChangeEvent)
    assert (ev.value, ev.previous) == (D(2026, 3, 20), D(2026, 3, 12))
    # a partial range while picking
    client(rng, "change", {"value": ["2026-03-09", None]})
    assert rng.value == (D(2026, 3, 9), None)


@pytest.mark.parametrize(
    ("kw", "bad"),
    [
        ({"type": "range"}, (D(2026, 3, 4), D(2026, 3, 1))),
        ({"type": "range"}, [D(2026, 3, 1)]),
        ({"type": "multiple"}, [None]),
        ({}, [D(2026, 3, 1)]),
        ({}, "not a date"),
    ],
)
def test_date_picker_rejects_bad_shapes(kw: dict[str, Any], bad: Any) -> None:
    with ui.detached(), pytest.raises(ValidationError):
        ui.DatePicker(value=bad, **kw)


def test_min_max_and_excluded_dates_rechecked() -> None:
    with ui.detached():
        p = ui.DatePicker(
            value=D(2026, 3, 10),
            min_date=D(2026, 3, 5),
            max_date=D(2026, 3, 28),
            excluded_dates=[D(2026, 3, 25)],
        )
    for bad in ("2026-03-04", "2026-03-29", "2026-03-25"):
        with pytest.raises(ValidationError):
            client(p, "change", {"value": bad})
    assert p.value == D(2026, 3, 10)


def test_type_and_timezone_are_fixed() -> None:
    with ui.detached():
        p = ui.DatePicker(type="range")
        t = ui.DateTimePicker(timezone="Europe/Prague")
    with pytest.raises(ValidationError):
        p.update(type="multiple")
    with pytest.raises(ValidationError):
        t.update(timezone="UTC")


def test_datetime_picker_time_zone_policy() -> None:
    with ui.detached():
        aware = ui.DateTimePicker(
            timezone="Europe/Prague", value=T(2026, 3, 29, 1, 30, tzinfo=dt.UTC)
        )
        naive = ui.DateTimePicker(value=T(2026, 3, 29, 2, 30))
    assert aware._props["value"] == "2026-03-29 03:30:00"
    assert aware.value == T(2026, 3, 29, 3, 30, tzinfo=PRAGUE)
    assert naive._props["value"] == "2026-03-29 02:30:00"
    assert naive.value == T(2026, 3, 29, 2, 30) and naive.value.tzinfo is None
    client(aware, "change", {"value": "2026-03-29 02:30:00"})  # in the gap
    assert aware.value is not None and aware.value.astimezone(dt.UTC) == T(
        2026, 3, 29, 1, 30, tzinfo=dt.UTC
    )


def test_time_components() -> None:
    with ui.detached():
        ti = ui.TimeInput(value=dt.time(9, 30), min_time=dt.time(8), max_time=dt.time(18))
        tg = ui.TimeGrid(data=["09:00", "09:30"], disable_time=[dt.time(9, 30)])
    assert ti._props["value"] == "09:30:00" and ti.value == dt.time(9, 30)
    with pytest.raises(ValidationError):
        client(ti, "change", {"value": "07:00:00"})
    client(tg, "change", {"value": "09:00:00"})
    assert tg.value == dt.time(9)
    for bad in ("09:30:00", "10:00:00"):
        with pytest.raises(ValidationError):
            client(tg, "change", {"value": bad})


def test_locale_is_allowlisted() -> None:
    assert "cs" in ui.LOCALES and "en" in ui.LOCALES
    with ui.detached():
        ui.DatePicker(locale="cs")
        with pytest.raises(ValidationError):
            ui.DatePicker(locale="xx-evil")


# ------------------------------------------------------------- RRULE subset
def test_parse_rrule_subset() -> None:
    r = ui.parse_rrule("RRULE:FREQ=WEEKLY;INTERVAL=2;BYDAY=MO,WE;COUNT=10")
    assert (r.freq, r.interval, r.count, r.byday) == ("WEEKLY", 2, 10, ((0, 0), (0, 2)))
    assert str(ui.parse_rrule(str(r))) == str(r)
    m = ui.parse_rrule("FREQ=MONTHLY;BYDAY=-1FR")
    assert m.byday == ((-1, 4),)
    u = ui.parse_rrule("FREQ=DAILY;UNTIL=20260331T235959")
    assert u.until == T(2026, 3, 31, 23, 59, 59)


@pytest.mark.parametrize(
    "bad",
    [
        "FREQ=HOURLY",
        "FREQ=WEEKLY;BYSETPOS=1",
        "FREQ=WEEKLY;COUNT=2;UNTIL=20260101",
        "FREQ=WEEKLY;BYDAY=1MO",
        "FREQ=YEARLY;BYDAY=MO",
        "FREQ=MONTHLY;BYMONTHDAY=0",
        "FREQ=DAILY;INTERVAL=0",
        "FREQ=DAILY;COUNT=100000",
        "INTERVAL=2",
        "FREQ=DAILY;FREQ=WEEKLY",
        "",
    ],
)
def test_parse_rrule_rejects_outside_subset(bad: str) -> None:
    with pytest.raises(ValidationError):
        ui.parse_rrule(bad)


def series(rule: str, start: dt.datetime, **kw: Any) -> ui.ScheduleEvent:
    return ui.ScheduleEvent(
        id="s",
        title="S",
        start=start,
        end=start + dt.timedelta(hours=1),
        recurrence=ui.Recurrence(rule, **kw),
    )


def starts(events: list[ui.ScheduleEvent]) -> list[Any]:
    return [e.start for e in events]


def test_expand_daily_weekly_monthly_yearly() -> None:
    d = series("FREQ=DAILY;COUNT=3", T(2026, 5, 1, 9))
    assert starts(ui.expand_events([d], D(2026, 4, 1), D(2026, 6, 1))) == [
        T(2026, 5, 1, 9),
        T(2026, 5, 2, 9),
        T(2026, 5, 3, 9),
    ]
    w = series("FREQ=WEEKLY;BYDAY=TU,TH;UNTIL=20260515T235959", T(2026, 5, 5, 9))
    assert [s.day for s in starts(ui.expand_events([w], D(2026, 5, 1), D(2026, 5, 31)))] == [
        5,
        7,
        12,
        14,
    ]
    m = series("FREQ=MONTHLY;BYDAY=-1MO", T(2026, 1, 26, 14))
    assert [s.date() for s in starts(ui.expand_events([m], D(2026, 2, 1), D(2026, 4, 30)))] == [
        D(2026, 2, 23),
        D(2026, 3, 30),
        D(2026, 4, 27),
    ]
    y = series("FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=29", T(2024, 2, 29, 8))
    assert [s.year for s in starts(ui.expand_events([y], D(2024, 1, 1), D(2032, 12, 31)))] == [
        2024,
        2028,
        2032,
    ]


def test_expand_exdates_overrides_and_ids() -> None:
    w = series("FREQ=DAILY", T(2026, 5, 1, 9), exdates=(T(2026, 5, 2, 9),))
    moved = ui.ScheduleEvent(
        id="o",
        title="Moved",
        start=T(2026, 5, 3, 15),
        end=T(2026, 5, 3, 16),
        recurring_event_id="s",
        recurrence_id=T(2026, 5, 3, 9),
    )
    out = ui.expand_events([w, moved], D(2026, 5, 1), D(2026, 5, 4))
    assert [str(e.id) for e in out] == [
        "s::2026-05-01 09:00:00",
        "o",
        "s::2026-05-04 09:00:00",
    ]
    assert out[0].recurring_event_id == "s" and out[0].recurrence_id == T(2026, 5, 1, 9)


def test_expand_keeps_wall_time_across_dst() -> None:
    w = series("FREQ=DAILY;COUNT=3", T(2026, 3, 28, 9, tzinfo=PRAGUE))
    out = ui.expand_events([w], D(2026, 3, 28), D(2026, 3, 30), PRAGUE)
    assert [e.start for e in out] == [
        T(2026, 3, 28, 9, tzinfo=PRAGUE),
        T(2026, 3, 29, 9, tzinfo=PRAGUE),
        T(2026, 3, 30, 9, tzinfo=PRAGUE),
    ]
    assert [e.start.utcoffset() for e in out] == [  # type: ignore[union-attr]
        dt.timedelta(hours=1),
        dt.timedelta(hours=2),
        dt.timedelta(hours=2),
    ]


# ----------------------------------------------------------- schedule events
def test_event_records_wire_and_validation() -> None:
    e = ui.ScheduleEvent(
        id=1, title="A", start=T(2026, 5, 4, 9), end=T(2026, 5, 4, 10), resource_id="r1"
    )
    assert e.to_wire() == {
        "id": 1,
        "title": "A",
        "start": "2026-05-04 09:00:00",
        "end": "2026-05-04 10:00:00",
        "color": "blue",
        "resourceId": "r1",
    }
    allday = ui.ScheduleEvent(
        id="d", title="D", start=D(2026, 5, 4), end=D(2026, 5, 5), all_day=True
    )
    assert allday.to_wire()["end"] == "2026-05-06 00:00:00"  # inclusive end -> next midnight
    with pytest.raises(ValidationError):
        ui.ScheduleEvent(id="x", title="X", start=T(2026, 5, 4, 10), end=T(2026, 5, 4, 9))
    with ui.detached():
        with pytest.raises(ValidationError):
            ui.DayView(events=[e, e])  # duplicate ids
        v = ui.DayView(
            events=[{"id": 2, "title": "M", "start": T(2026, 5, 4, 9), "end": T(2026, 5, 4, 10)}]
        )
    assert isinstance(v.schedule_events[0], ui.ScheduleEvent)


def test_event_change_payloads_and_accept() -> None:
    with ui.detached():
        v = ui.DayView(
            timezone="Europe/Prague",
            events=[
                ui.ScheduleEvent(
                    id="a",
                    title="A",
                    start=T(2026, 3, 29, 0, 30, tzinfo=dt.UTC),
                    end=T(2026, 3, 29, 1, 30, tzinfo=dt.UTC),
                )
            ],
        )
    ev = client(
        v, "event_drop", {"id": "a", "start": "2026-03-29 04:00:00", "end": "2026-03-29 05:00:00"}
    )
    assert isinstance(ev, ui.ScheduleEventChange)
    assert ev.start == T(2026, 3, 29, 2, tzinfo=dt.UTC) and ev.start.utcoffset() == dt.timedelta(
        hours=2
    )
    assert ev.accept() is not None
    assert v.find_event("a").start == T(2026, 3, 29, 4, tzinfo=PRAGUE)  # type: ignore[union-attr]
    for bad in (
        {"id": "a", "start": "x", "end": "y"},
        {"id": "a", "start": "2026-03-29 05:00:00", "end": "2026-03-29 04:00:00"},
        {"id": True, "start": "2026-03-29 04:00:00", "end": "2026-03-29 05:00:00"},
        {"id": "a", "start": "2026-03-29 04:00:00", "end": "2026-03-29 05:00:00", "evil": 1},
    ):
        with pytest.raises(ValidationError):
            client(v, "event_drop", bad)
    slot = client(v, "slot_click", {"start": "2026-03-29 08:00:00", "end": "2026-03-29 08:15:00"})
    assert isinstance(slot, ui.ScheduleSlotEvent) and slot.start == T(2026, 3, 29, 8, tzinfo=PRAGUE)


def test_occurrence_click_and_accept_creates_override() -> None:
    with ui.detached():
        w = ui.WeekView(events=[series("FREQ=DAILY", T(2026, 5, 1, 9))])
    ev = client(
        w,
        "event_drop",
        {
            "id": "s::2026-05-03 09:00:00",
            "series_id": "s",
            "recurrence_id": "2026-05-03 09:00:00",
            "start": "2026-05-03 11:00:00",
            "end": "2026-05-03 12:00:00",
        },
    )
    assert ev.event.recurring_event_id == "s" and ev.event.recurrence_id == T(2026, 5, 3, 9)
    ev.accept()
    assert len(w.schedule_events) == 2
    out = ui.expand_events(w.schedule_events, D(2026, 5, 3), D(2026, 5, 3))
    assert starts(out) == [T(2026, 5, 3, 11)]


def test_range_change_and_provider_bounding() -> None:
    every = [
        ui.ScheduleEvent(
            id=i,
            title="E",
            start=T(2026, 1, 1) + dt.timedelta(hours=7 * i),
            end=T(2026, 1, 1) + dt.timedelta(hours=7 * i + 1),
        )
        for i in range(1200)
    ]
    calls: list[tuple[dt.date, dt.date]] = []

    def provider(start: dt.date, end: dt.date) -> list[ui.ScheduleEvent]:
        calls.append((start, end))
        return every  # a sloppy provider: everything; the view keeps only the range

    with ui.detached():
        s = ui.Scheduler(date=D(2026, 5, 6), view="week")
        s.set_provider(provider)
    assert calls == [(D(2026, 5, 4), D(2026, 5, 10))]
    assert all(e.overlaps(D(2026, 5, 4), D(2026, 5, 10)) for e in s.schedule_events)
    assert 20 < len(s.schedule_events) < 30
    r = client(s, "range_change", {"date": "2026-05-20", "view": "month"})
    assert isinstance(r, ui.ScheduleRangeEvent)
    assert (r.view, r.start, r.end) == ("month", D(2026, 4, 27), D(2026, 6, 7))
    s.refresh()
    assert calls[-1] == (D(2026, 4, 27), D(2026, 6, 7))
    with pytest.raises(ValidationError):
        client(s, "range_change", {"date": "2026-05-20", "view": "decade"})


def test_stale_provider_result_loses_to_newer_navigation() -> None:
    with ui.detached():
        s = ui.WeekView(date=D(2026, 5, 6))
    st = s._sched_state()
    old = s._next_gen()
    s._next_gen()  # a newer navigation started
    ev = ui.ScheduleEvent(id="late", title="L", start=T(2026, 5, 6, 9), end=T(2026, 5, 6, 10))
    s._apply_loaded(old, D(2026, 5, 4), D(2026, 5, 10), [ev])
    assert s.schedule_events == [] and st["gen"] == old + 1


async def test_async_provider_loads_on_refresh() -> None:
    async def provider(start: dt.date, end: dt.date) -> list[dict[str, Any]]:
        return [{"id": "x", "title": "X", "start": T(2026, 5, 6, 9), "end": T(2026, 5, 6, 10)}]

    with ui.detached():
        s = ui.WeekView(date=D(2026, 5, 6))
        s.set_provider(provider)
    assert s.schedule_events == []
    with pytest.raises(ValidationError):
        s.refresh()
    await s.refresh_async()
    assert [e.id for e in s.schedule_events] == ["x"]


def test_resources_and_groups_validated() -> None:
    with ui.detached():
        v = ui.ResourcesDayView(
            resources=[{"id": "r1", "label": "Room 1", "color": "red"}],
            groups=[{"label": "Floor", "resource_ids": ["r1"]}],
        )
        assert v._props["groups"] == [{"label": "Floor", "resourceIds": ["r1"]}]
        with pytest.raises(ValidationError):
            ui.ResourcesDayView(resources=[{"id": "r1", "label": "A"}, {"id": "r1", "label": "B"}])
        with pytest.raises(ValidationError):
            ui.ResourcesDayView(resources=[{"id": "r1", "label": "A", "onclick": "x"}])

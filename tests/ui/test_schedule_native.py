"""Real-runtime behaviour of the schedule family (WebKitGTK under private Xvfb).

Typed events go to the page and come back as typed payloads: event click,
HTML5 drag-and-drop move, pointer resize, slot click and drag-select;
accepting a change in Python is what moves the event (the page is
controlled, there is no global store). A visible-range provider sends only
the events the view shows and is asked again on navigation. Recurring series
are expanded by the page exactly as ``expand_events`` expands them in
Python; DST days in Europe/Prague place events at their wall times.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from neutralino import ui
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import drive, until
from tests.ui.test_dates_native import make_app, mount, settle

pytestmark = [pytest.mark.native, pytest.mark.e2e]
PRAGUE = ZoneInfo("Europe/Prague")
D = dt.date
T = dt.datetime


def slot(t: str) -> str:
    """Selector of a day/week view time slot starting at ``t`` (``HH:MM``)."""
    return f"button[aria-label^='Time slot {t}:00 ']"


def day_cell(d: dt.date) -> str:
    return f"button[aria-label='{d.strftime('%B')} {d.day}, {d.year}']"


async def events_in_page(s: WindowSession, comp: ui.Component) -> list[dict[str, Any]]:
    return await drive(s, "dates_events", id=comp.id)


def page_has(s: WindowSession, comp: ui.Component, **want: Any) -> Any:
    async def ok() -> bool:
        for e in await events_in_page(s, comp):
            if all(e.get(k) == v for k, v in want.items()):
                return True
        return False

    return ok


async def test_provider_sends_only_the_visible_range(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "schedule provider")
    # a year of events, one every 5 hours: far more than any view shows
    every = [
        ui.ScheduleEvent(
            id=i,
            title=f"E{i}",
            start=T(2026, 1, 1) + dt.timedelta(hours=5 * i),
            end=T(2026, 1, 1) + dt.timedelta(hours=5 * i, minutes=45),
        )
        for i in range(1752)
    ]
    calls: list[tuple[dt.date, dt.date]] = []
    ranges: list[ui.ScheduleRangeEvent] = []

    def provider(start: dt.date, end: dt.date) -> list[ui.ScheduleEvent]:
        calls.append((start, end))
        return [e for e in every if e.overlaps(start, end)]

    with app.page("/"):
        sched = ui.Scheduler(
            date=D(2026, 5, 6),
            view="week",
            first_day_of_week=1,
            on_range_change=ranges.append,
        )
        sched.set_provider(provider)
    assert calls == [(D(2026, 5, 4), D(2026, 5, 10))]
    s = await mount(app, sched)
    try:
        want = [e for e in every if e.overlaps(D(2026, 5, 4), D(2026, 5, 10))]
        assert 30 < len(want) < 40
        assert await drive(s, "dates_storeEvents", id=sched.id) == len(want)
        assert [e.id for e in sched.schedule_events] == [e.id for e in want]
        shown = {e["id"] for e in await events_in_page(s, sched)}
        assert shown == {str(e.id) for e in want}

        # next week: typed range event, the provider is asked for the new range only
        await drive(s, "dates_click", id=sched.id, selector="button[aria-label=Next]")
        await until(lambda: len(ranges) >= 1 and len(calls) >= 2)
        assert len(ranges) == 1 and len(calls) == 2, (ranges, calls)
        r = ranges[0]
        assert isinstance(r, ui.ScheduleRangeEvent)
        assert (r.date, r.view, r.start, r.end) == (
            D(2026, 5, 11),  # the page moves to the start of the next week
            "week",
            D(2026, 5, 11),
            D(2026, 5, 17),
        )
        assert calls[-1] == (D(2026, 5, 11), D(2026, 5, 17))
        want = [e for e in every if e.overlaps(D(2026, 5, 11), D(2026, 5, 17))]
        await until(page_has(s, sched, id=str(want[0].id)))
        assert await drive(s, "dates_storeEvents", id=sched.id) == len(want)
        assert sched.date == D(2026, 5, 11)

        # month view: the range is the weeks covering May, as the page draws them
        await drive(
            s, "dates_click", id=sched.id, selector="button[aria-label='Switch to month view']"
        )
        await until(lambda: len(ranges) >= 2 and len(calls) >= 3)
        # everything the page queued is delivered: one switch is one range
        # (@mantine/schedule calls onViewChange twice per switch)
        await drive(s, "flush")
        await s.drain()
        assert len(ranges) == 2 and len(calls) == 3, (ranges, calls)
        assert (ranges[1].view, ranges[1].start, ranges[1].end) == (
            "month",
            D(2026, 4, 27),
            D(2026, 6, 7),  # six weeks: @mantine/schedule keeps month grids consistent
        )
        assert sched.get_prop("view") == "month"
        cells = await drive(s, "probe", id=sched.id, selector="button[aria-label$=', 2026']")
        labels = [c["attrs"]["aria-label"] for c in cells]
        assert labels[0] == "April 27, 2026" and labels[-1] == "June 7, 2026"
        want = [e for e in every if e.overlaps(D(2026, 4, 27), D(2026, 6, 7))]
        await until(lambda: drive_eq(s, sched, len(want)))
        assert len(want) < len(every) / 8

        # Python update reaches the page: replace the events
        sched.set_provider(None)
        sched.events = [
            ui.ScheduleEvent(
                id="only", title="Only", start=T(2026, 5, 20, 9), end=T(2026, 5, 20, 10)
            )
        ]
        await until(lambda: drive_eq(s, sched, 1))
        await until(page_has(s, sched, id="only"))
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


async def drive_eq(s: WindowSession, comp: ui.Component, n: int) -> bool:
    return await drive(s, "dates_storeEvents", id=comp.id) == n


async def test_day_view_click_drag_resize_and_slots(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "schedule day")
    log: list[Any] = []
    accept = {"on": True}

    def on_drop(ev: ui.ScheduleEventChange) -> None:
        log.append(("drop", ev))
        if accept["on"]:
            ev.accept()

    def on_resize(ev: ui.ScheduleEventChange) -> None:
        log.append(("resize", ev))
        ev.accept()

    with app.page("/"):
        day = ui.DayView(
            date=D(2026, 5, 4),
            start_time="08:00:00",
            end_time="18:00:00",
            events=[
                ui.ScheduleEvent(
                    id="a", title="Standup", start=T(2026, 5, 4, 9), end=T(2026, 5, 4, 10)
                ),
                {
                    "id": 7,
                    "title": "Lunch",
                    "start": T(2026, 5, 4, 12),
                    "end": T(2026, 5, 4, 13),
                    "color": "green",
                },
            ],
            with_events_drag_and_drop=True,
            with_event_resize=True,
            with_drag_slot_select=True,
            on_event_click=lambda ev: log.append(("click", ev)),
            on_event_drop=on_drop,
            on_event_resize=on_resize,
            on_slot_click=lambda ev: log.append(("slot", ev)),
            on_slot_select=lambda ev: log.append(("select", ev)),
        )
    s = await mount(app, day)
    try:
        assert await page_has(s, day, id="a", top="10%", height="10%")()
        # click: typed event record
        await drive(s, "dates_click", id=day.id, selector="[data-event-id='7']")
        await until(lambda: any(k == "click" for k, _ in log))
        ev = log[-1][1]
        assert isinstance(ev, ui.ScheduleEventChange)
        assert ev.event_id == 7 and isinstance(ev.event, ui.ScheduleEvent)
        assert (ev.event.title, ev.event.color) == ("Lunch", "green")
        assert (ev.start, ev.end) == (T(2026, 5, 4, 12), T(2026, 5, 4, 13))

        # drag "a" to 11:00: typed proposal; accept() moves it in Python and in the page
        await drive(s, "dates_drag", id=day.id, eventId="a", target=slot("11:00"))
        await until(lambda: any(k == "drop" for k, _ in log))
        ev = log[-1][1]
        assert ev.event_id == "a" and ev.event.start == T(2026, 5, 4, 9)
        assert (ev.start, ev.end) == (T(2026, 5, 4, 11), T(2026, 5, 4, 12))
        await until(lambda: day.find_event("a").start == T(2026, 5, 4, 11))  # type: ignore[union-attr]
        await until(page_has(s, day, id="a", top="30%", height="10%"))

        # not accepted: Python and the page keep the event where it was
        accept["on"] = False
        n = len(log)
        await drive(s, "dates_drag", id=day.id, eventId="a", target=slot("15:00"))
        await until(lambda: len(log) > n)
        assert log[-1][0] == "drop" and log[-1][1].start == T(2026, 5, 4, 15)
        await settle(s)
        assert day.find_event("a").start == T(2026, 5, 4, 11)  # type: ignore[union-attr]
        assert await page_has(s, day, id="a", top="30%")()

        # resize the bottom edge of "a" down to 12:30
        n = len(log)
        await drive(s, "dates_resize", id=day.id, eventId="a", target=slot("12:15"), fy=0.9)
        await until(lambda: any(k == "resize" for k, _ in log[n:]))
        ev = [e for k, e in log[n:] if k == "resize"][-1]
        assert ev.event_id == "a" and ev.start == T(2026, 5, 4, 11)
        assert ev.end == T(2026, 5, 4, 12, 30)
        await until(page_has(s, day, id="a", top="30%", height="15%"))

        # slot click and drag-select: typed datetimes
        await drive(s, "dates_click", id=day.id, selector=slot("14:00"))
        await until(lambda: any(k == "slot" for k, _ in log))
        ev = [e for k, e in log if k == "slot"][-1]
        assert isinstance(ev, ui.ScheduleSlotEvent)
        assert (ev.start, ev.end, ev.all_day) == (T(2026, 5, 4, 14), T(2026, 5, 4, 14, 15), False)
        await drive(
            s,
            "dates_slotDrag",
            id=day.id,
            selector="button[data-drag-slot-index]",
            **{"from": 20, "to": 23},
        )
        await until(lambda: any(k == "select" for k, _ in log))
        ev = [e for k, e in log if k == "select"][-1]
        assert (ev.start, ev.end) == (T(2026, 5, 4, 13), T(2026, 5, 4, 14))

        # forged payloads are rejected (not delivered)
        n = len(log)
        await drive(
            s,
            "dates_emit",
            id=day.id,
            name="event_drop",
            payload={"id": "a", "start": "x", "end": "y"},
        )
        await drive(
            s,
            "dates_emit",
            id=day.id,
            name="event_drop",
            payload={"id": "a", "start": "2026-05-04 12:00:00", "end": "2026-05-04 11:00:00"},
        )
        await settle(s)
        assert len(log) == n
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


async def test_dst_event_placement_and_drop(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    """Europe/Prague 2026-03-29: 02:00 CET -> 03:00 CEST; 2026-10-25: 03:00 CEST -> 02:00 CET."""
    app = make_app(sandbox, runtime_bin, "schedule dst")
    log: list[ui.ScheduleEventChange] = []
    with app.page("/"), ui.Stack():
        spring = ui.DayView(
            timezone="Europe/Prague",
            date=D(2026, 3, 29),
            start_time="00:00:00",
            end_time="06:00:00",
            with_header=False,
            with_events_drag_and_drop=True,
            events=[
                # 00:30Z..01:30Z = 01:30 CET .. 03:30 CEST (one real hour across the gap)
                ui.ScheduleEvent(
                    id="s",
                    title="Night",
                    start=T(2026, 3, 29, 0, 30, tzinfo=dt.UTC),
                    end=T(2026, 3, 29, 1, 30, tzinfo=dt.UTC),
                ),
            ],
            on_event_drop=log.append,
        )
        autumn = ui.DayView(
            timezone="Europe/Prague",
            date=D(2026, 10, 25),
            start_time="00:00:00",
            end_time="06:00:00",
            with_header=False,
            events=[
                # 01:00Z..02:00Z = 02:00 CET (second 02:00) .. 03:00 CET
                ui.ScheduleEvent(
                    id="f",
                    title="Late",
                    start=T(2026, 10, 25, 1, 0, tzinfo=dt.UTC),
                    end=T(2026, 10, 25, 2, 0, tzinfo=dt.UTC),
                ),
            ],
        )
    s = await mount(app, spring, autumn)
    try:
        # placed by wall time: 01:30 -> 03:30 on a 00:00-06:00 grid
        sp = (await events_in_page(s, spring))[0]
        assert float(sp["top"].rstrip("%")) == pytest.approx(25.0, abs=0.01)
        assert float(sp["height"].rstrip("%")) == pytest.approx(100 * 2 / 6, abs=0.01)
        au = (await events_in_page(s, autumn))[0]
        assert float(au["top"].rstrip("%")) == pytest.approx(100 * 2 / 6, abs=0.01)
        assert float(au["height"].rstrip("%")) == pytest.approx(100 / 6, abs=0.01)
        # the typed event is aware in the component zone
        ev = spring.find_event("s")
        assert ev is not None and ev.start == T(2026, 3, 29, 1, 30, tzinfo=PRAGUE)
        # drop at 04:00 wall time: back in Python as aware Prague time (CEST)
        await drive(s, "dates_drag", id=spring.id, eventId="s", target=slot("04:00"))
        await until(lambda: bool(log))
        ch = log[-1]
        assert ch.start is not None and isinstance(ch.start, dt.datetime)
        assert ch.start == T(2026, 3, 29, 2, 0, tzinfo=dt.UTC)
        assert ch.start.utcoffset() == dt.timedelta(hours=2)
        # a wall time in the gap from the page (forged) moves forward by the gap
        await drive(
            s,
            "dates_emit",
            id=spring.id,
            name="event_drop",
            payload={"id": "s", "start": "2026-03-29 02:30:00", "end": "2026-03-29 04:30:00"},
        )
        await until(lambda: len(log) == 2)
        assert log[-1].start == T(2026, 3, 29, 1, 30, tzinfo=dt.UTC)  # 03:30 CEST
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


async def test_month_resources_and_recurrence(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "schedule month")
    log: list[Any] = []
    series = ui.ScheduleEvent(
        id="weekly",
        title="Sync",
        start=T(2026, 4, 1, 9),
        end=T(2026, 4, 1, 10),
        recurrence=ui.Recurrence("FREQ=WEEKLY;BYDAY=MO,WE,FR", exdates=(T(2026, 5, 8, 9),)),
    )
    rooms = [{"id": "r1", "label": "Room 1"}, {"id": "r2", "label": "Room 2", "color": "red"}]

    def accept(ev: ui.ScheduleEventChange) -> None:
        log.append(ev)
        ev.accept()

    with app.page("/"), ui.Stack():
        month = ui.MonthView(
            date=D(2026, 5, 1),
            first_day_of_week=1,
            with_events_drag_and_drop=True,
            events=[
                ui.ScheduleEvent(
                    id="m", title="Trip", start=T(2026, 5, 6, 9), end=T(2026, 5, 6, 11)
                )
            ],
            on_day_click=log.append,
            on_event_drop=accept,
        )
        res = ui.ResourcesDayView(
            date=D(2026, 5, 6),
            resources=rooms,
            start_time="08:00:00",
            end_time="12:00:00",
            with_events_drag_and_drop=True,
            events=[
                ui.ScheduleEvent(
                    id="x",
                    title="Talk",
                    start=T(2026, 5, 6, 9),
                    end=T(2026, 5, 6, 10),
                    resource_id="r1",
                )
            ],
            on_event_drop=accept,
        )
        week = ui.WeekView(
            date=D(2026, 5, 6),
            first_day_of_week=1,
            start_time="08:00:00",
            end_time="12:00:00",
            with_events_drag_and_drop=True,
            events=[series],
            on_event_click=log.append,
            on_event_drop=accept,
        )
    s = await mount(app, month, res, week)
    try:
        # month: a day click is a typed date
        await drive(s, "dates_click", id=month.id, selector=day_cell(D(2026, 5, 13)))
        await until(lambda: any(isinstance(e, ui.ScheduleSlotEvent) for e in log))
        ev = log[-1]
        assert (ev.start, ev.end, ev.all_day) == (D(2026, 5, 13), D(2026, 5, 13), True)
        # drop between days keeps the time of day
        await drive(s, "dates_drag", id=month.id, eventId="m", target=day_cell(D(2026, 5, 14)))
        await until(lambda: any(isinstance(e, ui.ScheduleEventChange) for e in log))
        assert (log[-1].start, log[-1].end) == (T(2026, 5, 14, 9), T(2026, 5, 14, 11))
        await until(lambda: month.find_event("m").start == T(2026, 5, 14, 9))  # type: ignore[union-attr]

        # resources: dropping into another resource's row carries its id
        n = len(log)
        await drive(
            s,
            "dates_drag",
            id=res.id,
            eventId="x",
            target="button[aria-label='Resource time slot Room 2 2026-05-06 10:00:00 - 11:00:00']",
            fy=0.5,
        )
        await until(lambda: len(log) > n)
        assert log[-1].resource_id == "r2" and log[-1].event_id == "x"
        assert log[-1].start == T(2026, 5, 6, 10) and log[-1].end == T(2026, 5, 6, 11)
        await until(lambda: res.find_event("x").resource_id == "r2")  # type: ignore[union-attr]

        # recurrence: the page shows exactly what Python expands (Fri excluded)
        expected = ui.expand_events([series], D(2026, 5, 4), D(2026, 5, 10))
        assert [e.start for e in expected] == [T(2026, 5, 4, 9), T(2026, 5, 6, 9)]
        shown = await events_in_page(s, week)
        assert sorted(e["id"] for e in shown) == sorted(str(e.id) for e in expected)
        # clicking an occurrence gives the typed occurrence
        occ_id = str(expected[1].id)
        n = len(log)
        await drive(s, "dates_click", id=week.id, selector=f"[data-event-id='{occ_id}']")
        await until(lambda: len(log) > n)
        ev = log[-1]
        assert ev.event == expected[1]
        assert ev.event.recurring_event_id == "weekly" and ev.event.recurrence_id == T(
            2026, 5, 6, 9
        )
        # moving one occurrence (accepted) stores an override; the series is unchanged
        n = len(log)
        await drive(
            s,
            "dates_drag",
            id=week.id,
            eventId=occ_id,
            target="button[aria-label^='Time slot 2026-05-06 11:00:00 ']",
        )
        await until(lambda: len(log) > n)
        assert log[-1].event.recurring_event_id == "weekly"
        await until(lambda: len(week.schedule_events) == 2)
        override = week.schedule_events[1]
        assert override.recurrence_id == T(2026, 5, 6, 9) and override.start == T(2026, 5, 6, 11)
        after = ui.expand_events(week.schedule_events, D(2026, 5, 4), D(2026, 5, 10))
        assert [e.start for e in after] == [T(2026, 5, 4, 9), T(2026, 5, 6, 11)]
        await until(lambda: shown_count(s, week, len(after)))
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


async def shown_count(s: WindowSession, comp: ui.Component, n: int) -> bool:
    return len(await events_in_page(s, comp)) == n


async def test_other_views(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "schedule views")
    log: list[Any] = []
    ev = [
        ui.ScheduleEvent(
            id="a", title="Review", start=T(2026, 5, 6, 9), end=T(2026, 5, 6, 10), resource_id="r1"
        )
    ]
    rooms = [{"id": "r1", "label": "Room 1"}, {"id": "r2", "label": "Room 2"}]
    with app.page("/"), ui.Stack():
        agenda = ui.AgendaView(
            range_start=D(2026, 5, 1),
            range_end=D(2026, 5, 31),
            events=ev,
            on_event_click=lambda e: log.append(("agenda", e)),
        )
        year = ui.YearView(
            date=D(2026, 1, 1), events=ev, on_day_click=lambda e: log.append(("year", e))
        )
        mobile = ui.MobileMonthView(
            date=D(2026, 5, 1), events=ev, on_day_click=lambda e: log.append(("mobile", e))
        )
        rweek = ui.ResourcesWeekView(
            date=D(2026, 5, 6),
            resources=rooms,
            events=ev,
            first_day_of_week=1,
            on_event_click=lambda e: log.append(("rweek", e)),
        )
        rmonth = ui.ResourcesMonthView(
            date=D(2026, 5, 6),
            resources=rooms,
            events=ev,
            on_event_click=lambda e: log.append(("rmonth", e)),
        )
        rsched = ui.ResourcesSchedule(
            date=D(2026, 5, 6),
            resources=rooms,
            events=ev,
            view="day",
            start_time="08:00:00",
            end_time="12:00:00",
            on_event_click=lambda e: log.append(("rsched", e)),
            on_range_change=lambda e: log.append(("rrange", e)),
        )
    s = await mount(app, agenda, year, mobile, rweek, rmonth, rsched)
    try:
        assert agenda.visible_range() == (D(2026, 5, 1), D(2026, 5, 31))
        await drive(s, "dates_click", id=agenda.id, selector="p", text="Review")
        await until(lambda: any(k == "agenda" for k, _ in log))
        assert next(e for k, e in log if k == "agenda").event.title == "Review"

        await drive(s, "dates_click", id=year.id, selector=day_cell(D(2026, 5, 6)))
        await until(lambda: any(k == "year" for k, _ in log))
        assert next(e for k, e in log if k == "year").start == D(2026, 5, 6)
        # twelve six-week grids with outside days: 2025-12-29 .. 2027-01-10
        assert year.visible_range() == (D(2025, 12, 29), D(2027, 1, 10))

        await drive(s, "dates_click", id=mobile.id, selector=day_cell(D(2026, 5, 6)))
        await until(lambda: ("mobile", D(2026, 5, 6)) in [(k, e.start) for k, e in log])
        assert mobile.get_prop("selected_date") == D(2026, 5, 6)
        assert mobile.visible_range() == (D(2026, 5, 1), D(2026, 5, 31))

        for comp, key in ((rweek, "rweek"), (rmonth, "rmonth"), (rsched, "rsched")):
            await until(page_has(s, comp, id="a"))
            await drive(s, "dates_click", id=comp.id, selector="[data-event-id='a']")
            await until(lambda key=key: any(k == key for k, _ in log))
            got = next(e for k, e in log if k == key)
            assert got.event_id == "a" and got.event.resource_id == "r1"
        # ResourcesSchedule: switching to week view is a typed range change
        await drive(
            s, "dates_click", id=rsched.id, selector="button[aria-label='Switch to week view']"
        )
        await until(lambda: any(k == "rrange" for k, _ in log))
        r = next(e for k, e in log if k == "rrange")
        assert (r.view, r.start, r.end) == ("week", D(2026, 5, 4), D(2026, 5, 10))
        await asyncio.sleep(0)
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


def _load_example() -> Any:
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "examples" / "patterns" / "recurring_events.py"
    spec = importlib.util.spec_from_file_location("recurring_events_example", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


async def test_recurring_events_example(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    """examples/patterns/recurring_events.py: page and Python expansion agree."""
    ex = _load_example()
    app = make_app(sandbox, runtime_bin, "schedule recurring")
    paged, python, store = ex.build(app)
    s = await mount(app, paged, python)
    try:
        lo, hi = paged.visible_range()
        want = sorted(str(e.id) for e in ui.expand_events(ex.series(), lo, hi))
        assert len(want) == 4  # Mon-Thu standups; Friday is an excluded date
        assert sorted(e["id"] for e in await events_in_page(s, paged)) == want
        assert sorted(e["id"] for e in await events_in_page(s, python)) == want
        assert await drive(s, "dates_storeEvents", id=python.id) == 4  # concrete occurrences only
        # same positions in both views
        pos = {e["id"]: (e["top"], e["height"]) for e in await events_in_page(s, paged)}
        assert {e["id"]: (e["top"], e["height"]) for e in await events_in_page(s, python)} == pos

        # move Wednesday's standup to 11:00 in the Python-expanded view
        occ = "standup::2026-03-25 09:00:00"
        await drive(
            s,
            "dates_drag",
            id=python.id,
            eventId=occ,
            target="button[aria-label^='Time slot 2026-03-25 11:00:00 ']",
        )
        await until(lambda: any(e.recurrence_id is not None for e in store.events))
        await until(lambda: drive_top(s, python, occ, pos[occ][0], differs=True))
        moved = next(e for e in python.schedule_events if str(e.id) == occ)
        assert moved.start == T(2026, 3, 25, 11) and moved.recurring_event_id == "standup"
        # next week: the provider sends that week's occurrences (the override stays put)
        await drive(s, "dates_click", id=python.id, selector="button[aria-label=Next]")
        await until(lambda: python.visible_range() == (D(2026, 3, 30), D(2026, 4, 5)))
        await until(lambda: drive_eq(s, python, 6))  # 5 standups + the last-Monday review
        ids = sorted(str(e.id) for e in python.schedule_events)
        assert "review::2026-03-30 14:00:00" in ids
        assert not (await drive(s, "state"))["errors"]
    finally:
        await app.shutdown()


async def drive_top(
    s: WindowSession, comp: ui.Component, eid: str, top: str, differs: bool
) -> bool:
    for e in await events_in_page(s, comp):
        if e["id"] == eid:
            return (e["top"] != top) if differs else (e["top"] == top)
    return False

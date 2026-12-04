"""Recurring events in a schedule: two ways, same result.

Run: uv run python examples/patterns/recurring_events.py

1. Page expansion: give the view series with a ``Recurrence`` (an RRULE
   subset plus excluded dates); ``@mantine/schedule`` expands them for the
   visible range. Clicks and drags on an occurrence reach Python as a typed
   occurrence (``recurring_event_id`` + ``recurrence_id``); accepting a move
   stores an override event, the series itself is unchanged.
2. Python expansion: keep the series in Python and send concrete occurrences
   for the visible range only, with ``expand_events`` inside a range
   provider. Use this when Python must see every occurrence (conflict checks,
   exports) or when a rule is outside the supported subset.

Both produce identical occurrences (ids ``"<series id>::YYYY-MM-DD HH:MM:SS"``).

Limitations (see ``neutralino.ui.parse_rrule``): FREQ DAILY / WEEKLY / MONTHLY
/ YEARLY with INTERVAL, COUNT or UNTIL, BYDAY (ordinals only with MONTHLY,
not with YEARLY), BYMONTHDAY, BYMONTH and WKST. BYSETPOS, BYHOUR/BYMINUTE,
BYWEEKNO, BYYEARDAY and RDATE are rejected with a ValidationError rather than
silently ignored. Occurrences keep their wall-clock time across DST changes.
"""

from __future__ import annotations

import datetime as dt

from neutralino import ui

MONDAY = dt.date(2026, 3, 23)  # the week of the spring DST change


def series() -> list[ui.ScheduleEvent]:
    """The stored series: what an app would keep in its database."""
    return [
        ui.ScheduleEvent(
            id="standup",
            title="Standup",
            start=dt.datetime(2026, 3, 2, 9, 0),
            end=dt.datetime(2026, 3, 2, 9, 15),
            color="teal",
            recurrence=ui.Recurrence(
                "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
                exdates=(dt.datetime(2026, 3, 27, 9, 0),),  # cancelled on Friday
            ),
        ),
        ui.ScheduleEvent(
            id="review",
            title="Monthly review",
            start=dt.datetime(2026, 1, 26, 14, 0),
            end=dt.datetime(2026, 1, 26, 15, 0),
            color="grape",
            recurrence=ui.Recurrence("FREQ=MONTHLY;BYDAY=-1MO;COUNT=12"),  # last Monday
        ),
    ]


class Store:
    """Series plus overrides (moved occurrences), as an app would persist them."""

    def __init__(self) -> None:
        self.events: list[ui.ScheduleEvent] = series()

    def occurrences(self, start: dt.date, end: dt.date) -> list[ui.ScheduleEvent]:
        return ui.expand_events(self.events, start, end)

    def move(self, change: ui.ScheduleEventChange) -> None:
        ev = change.event
        if ev is None or change.start is None or change.end is None:
            return
        moved = ev.moved(change.start, change.end)
        # an occurrence becomes an override of its series; a plain event is replaced
        self.events = [e for e in self.events if e.id != moved.id] + [moved]


def build(app: ui.Application | ui.AsyncApplication) -> tuple[ui.WeekView, ui.WeekView, Store]:
    store = Store()
    with app.page("/"), ui.Stack(gap="md"):
        ui.Title("Page expansion (Recurrence on the event)", order=4)
        paged = ui.WeekView(
            date=MONDAY,
            first_day_of_week=1,
            start_time="08:00:00",
            end_time="17:00:00",
            events=series(),
            with_events_drag_and_drop=True,
            on_event_drop=lambda ev: ev.accept(),  # stores an override for an occurrence
        )
        ui.Title("Python expansion (expand_events in a range provider)", order=4)
        python = ui.WeekView(
            date=MONDAY,
            first_day_of_week=1,
            start_time="08:00:00",
            end_time="17:00:00",
            with_events_drag_and_drop=True,
        )
        python.set_provider(store.occurrences)  # only the visible week is sent

        def on_drop(ev: ui.ScheduleEventChange) -> None:
            store.move(ev)
            python.refresh()

        python.on("event_drop", on_drop)
    return paged, python, store


def main() -> None:
    app = ui.Application(title="Recurring events", width=1100, height=900)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

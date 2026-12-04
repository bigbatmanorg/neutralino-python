"""Workspace calendar: week schedule, rooms, overlap warnings and recurring series on sqlite.

Run: uv run python examples/workspace/calendar/app.py

Single events and recurring series live in one sqlite file (a temp file by default).
``ui.Scheduler`` shows the visible week from a range provider; recurring series are
stored as an RRULE text and expanded by ``ui.expand_events`` in Python, so conflict
checks see every occurrence. The header tabs (``ui.blocks.Header``) pick a room.
"New event" opens a drawer form: title, start/end (``YYYY-MM-DD HH:MM``), room and an
optional repeat. Invalid data is shown on the field. While you edit, an overlap in the
same room is a warning; saving then refuses with a conflict unless "Save anyway" is
pressed. Dragging an event re-checks in Python and refuses a move that would overlap
(the event snaps back); series occurrences cannot be dragged. Clicking an event opens a
detail drawer; deletes ask for confirmation. The app's fixed "now" is 2026-12-04 08:00.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any

from neutralino import ui

FMT = "%Y-%m-%d %H:%M"
ROOMS = ["Room A", "Room B", "Room C", "Online"]
COLORS = {"Room A": "blue", "Room B": "teal", "Room C": "grape", "Online": "orange"}
REPEATS = {
    "daily": "FREQ=DAILY",
    "weekly": "FREQ=WEEKLY",
    "weekdays": "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
}
MAX_DAYS = 7
MAX_COUNT = 60
NOW = dt.datetime(2026, 12, 4, 8, 0)


class Invalid(Exception):
    """Bad input: ``fields`` maps a form field to its message."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__("; ".join(fields.values()))
        self.fields = fields


class Conflict(Exception):
    """The room is busy: ``clashes`` are the overlapping events."""

    def __init__(self, clashes: list[ui.ScheduleEvent]) -> None:
        super().__init__(f"{clashes[0].resource_id} is busy: {describe(clashes[0])}")
        self.clashes = clashes


def describe(e: ui.ScheduleEvent) -> str:
    start, end = _dt(e.start), _dt(e.end)
    return f"{e.title} {start:%d %b %H:%M}-{end:%H:%M}"


def _dt(v: dt.datetime | dt.date) -> dt.datetime:
    return v if isinstance(v, dt.datetime) else dt.datetime.combine(v, dt.time())


def parse_time(text: Any, field: str, errors: dict[str, str]) -> dt.datetime | None:
    try:
        return dt.datetime.strptime(str(text or "").strip(), FMT)
    except ValueError:
        errors[field] = "Use YYYY-MM-DD HH:MM"
        return None


def validate(
    title: str, start: Any, end: Any, room: str, repeat: str = "none", count: Any = 1
) -> tuple[dt.datetime, dt.datetime, int]:
    """The authoritative check of the form (and of drag moves): parsed values or ``Invalid``."""
    errors: dict[str, str] = {}
    if len(title.strip()) < 2:
        errors["title"] = "Title needs at least 2 characters"
    s, e = parse_time(start, "start", errors), parse_time(end, "end", errors)
    if room not in ROOMS:
        errors["room"] = "Unknown room"
    if s and e:
        if e <= s:
            errors["end"] = "End must be after the start"
        elif e - s > dt.timedelta(days=MAX_DAYS if repeat == "none" else 1):
            errors["end"] = (
                f"An event can last at most {MAX_DAYS} days"
                if repeat == "none"
                else "A recurring event can last at most one day"
            )
    n = 1
    if repeat != "none":
        if repeat not in REPEATS:
            errors["repeat"] = "Repeat must be daily, weekly or weekdays"
        ok = isinstance(count, (int, float)) and not isinstance(count, bool)
        if not ok or not 2 <= int(count) <= MAX_COUNT:
            errors["count"] = f"Occurrences: 2 to {MAX_COUNT}"
        else:
            n = int(count)
    if errors or s is None or e is None:
        raise Invalid(errors)
    return s, e, n


class Store:
    """Events and series in one sqlite file, one connection, one lock."""

    def __init__(self, path: Path, seed: bool = True) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, title TEXT NOT NULL,"
                " start TEXT NOT NULL, end TEXT NOT NULL, room TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS series (id INTEGER PRIMARY KEY, title TEXT NOT NULL,"
                " start TEXT NOT NULL, end TEXT NOT NULL, room TEXT NOT NULL, rule TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS skipped (series_id INTEGER NOT NULL, at TEXT NOT NULL,"
                " PRIMARY KEY (series_id, at));"
            )
            if (
                seed
                and not self._db.execute(
                    "SELECT 1 FROM events UNION SELECT 1 FROM series"
                ).fetchone()
            ):
                self._seed()

    def _seed(self) -> None:
        self._db.execute(
            "INSERT INTO series (title, start, end, room, rule) VALUES (?,?,?,?,?)",
            ("Daily standup", "2026-11-30 09:00", "2026-11-30 09:15", "Online",
             REPEATS["weekdays"] + ";COUNT=30"),
        )  # fmt: skip
        self._db.executemany(
            "INSERT INTO events (title, start, end, room) VALUES (?,?,?,?)",
            [
                ("Design review", "2026-12-04 10:00", "2026-12-04 11:00", "Room A"),
                ("Client call", "2026-12-04 14:00", "2026-12-04 15:00", "Room B"),
                ("Offsite planning", "2026-12-08 13:00", "2026-12-08 15:00", "Room A"),
            ],
        )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # ------------------------------------------------------------- reading
    def _series(self) -> list[ui.ScheduleEvent]:
        out: list[ui.ScheduleEvent] = []
        with self._lock:
            for r in self._db.execute("SELECT * FROM series ORDER BY id"):
                skips = [
                    dt.datetime.strptime(x[0], FMT)
                    for x in self._db.execute(
                        "SELECT at FROM skipped WHERE series_id=?", (r["id"],)
                    )
                ]
                out.append(
                    ui.ScheduleEvent(
                        id=f"s{r['id']}", title=r["title"], color=COLORS[r["room"]],
                        start=dt.datetime.strptime(r["start"], FMT),
                        end=dt.datetime.strptime(r["end"], FMT), resource_id=r["room"],
                        recurrence=ui.Recurrence(r["rule"], exdates=tuple(skips)),
                    )
                )  # fmt: skip
        return out

    def events(self, lo: dt.date, hi: dt.date, room: str | None = None) -> list[ui.ScheduleEvent]:
        """Events and series occurrences touching ``lo``..``hi`` (inclusive dates)."""
        a, b = lo.strftime("%Y-%m-%d 00:00"), (hi + dt.timedelta(days=1)).strftime("%Y-%m-%d 00:00")
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM events WHERE start < ? AND end > ? ORDER BY start, id", (b, a)
            ).fetchall()
        plain = [
            ui.ScheduleEvent(
                id=f"e{r['id']}", title=r["title"], color=COLORS[r["room"]],
                start=dt.datetime.strptime(r["start"], FMT),
                end=dt.datetime.strptime(r["end"], FMT), resource_id=r["room"],
            )
            for r in rows
        ]  # fmt: skip
        out = plain + ui.expand_events(self._series(), lo, hi)
        return sorted(
            (e for e in out if room is None or e.resource_id == room),
            key=lambda e: (_dt(e.start), str(e.id)),
        )

    def row(self, event_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._db.execute(
                "SELECT * FROM events WHERE id=?", (_num(event_id, "e"),)
            ).fetchone()
        return dict(r) if r else None

    def count(self) -> tuple[int, int]:
        with self._lock:
            return (
                self._db.execute("SELECT COUNT(*) FROM events").fetchone()[0],
                self._db.execute("SELECT COUNT(*) FROM series").fetchone()[0],
            )

    def skipped(self, series_id: str) -> list[str]:
        with self._lock:
            return [
                r[0]
                for r in self._db.execute(
                    "SELECT at FROM skipped WHERE series_id=? ORDER BY at", (_num(series_id, "s"),)
                )
            ]

    def clashes(
        self,
        start: dt.datetime,
        end: dt.datetime,
        room: str,
        ignore: str | None = None,
        repeat: str = "none",
        count: int = 1,
    ) -> list[ui.ScheduleEvent]:
        """Events (and occurrences) in ``room`` that overlap the proposed time; for a
        repeat, the clashes of the first occurrence that has any."""
        proposed = [(start, end)]
        if repeat != "none":
            rule = f"{REPEATS[repeat]};COUNT={count}"
            probe = ui.ScheduleEvent(
                id="new", title="new", start=start, end=end, recurrence=ui.Recurrence(rule)
            )
            last = start.date() + dt.timedelta(days=366 * 2)
            proposed = [
                (_dt(o.start), _dt(o.end)) for o in ui.expand_events([probe], start.date(), last)
            ]
        for a, b in proposed:
            found = [
                e
                for e in self.events(a.date(), b.date(), room)
                if _dt(e.start) < b and a < _dt(e.end) and str(e.id) != ignore
            ]
            if found:
                return found
        return []

    def upcoming(self, now: dt.datetime, limit: int = 6) -> list[ui.ScheduleEvent]:
        found = self.events(now.date(), now.date() + dt.timedelta(days=30))
        return [e for e in found if _dt(e.end) > now][:limit]

    # ------------------------------------------------------------ changing
    def create(
        self, title: str, start: Any, end: Any, room: str, repeat: str = "none", count: Any = 1,
        allow_overlap: bool = False,
    ) -> str:  # fmt: skip
        s, e, n = validate(title, start, end, room, repeat, count)
        if not allow_overlap and (found := self.clashes(s, e, room, None, repeat, n)):
            raise Conflict(found)
        with self._lock, self._db:
            if repeat == "none":
                cur = self._db.execute(
                    "INSERT INTO events (title, start, end, room) VALUES (?,?,?,?)",
                    (title.strip(), s.strftime(FMT), e.strftime(FMT), room),
                )
                return f"e{cur.lastrowid}"
            cur = self._db.execute(
                "INSERT INTO series (title, start, end, room, rule) VALUES (?,?,?,?,?)",
                (
                    title.strip(),
                    s.strftime(FMT),
                    e.strftime(FMT),
                    room,
                    f"{REPEATS[repeat]};COUNT={n}",
                ),
            )
            return f"s{cur.lastrowid}"

    def move(self, event_id: str, start: dt.datetime, end: dt.datetime) -> None:
        """Move or resize a single event; refused when it would overlap another one."""
        row = self.row(event_id)
        if row is None:
            raise Invalid({"title": "Event not found"})
        s, e, _ = validate(row["title"], start.strftime(FMT), end.strftime(FMT), row["room"])
        if found := self.clashes(s, e, row["room"], ignore=event_id):
            raise Conflict(found)
        with self._lock, self._db:
            self._db.execute(
                "UPDATE events SET start=?, end=? WHERE id=?",
                (s.strftime(FMT), e.strftime(FMT), row["id"]),
            )

    def delete(self, event_id: str) -> bool:
        with self._lock, self._db:
            return (
                self._db.execute("DELETE FROM events WHERE id=?", (_num(event_id, "e"),)).rowcount
                == 1
            )

    def delete_occurrence(self, series_id: str, at: dt.datetime) -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT OR IGNORE INTO skipped (series_id, at) VALUES (?,?)",
                (_num(series_id, "s"), at.strftime(FMT)),
            )

    def delete_series(self, series_id: str) -> bool:
        n = _num(series_id, "s")
        with self._lock, self._db:
            self._db.execute("DELETE FROM skipped WHERE series_id=?", (n,))
            return self._db.execute("DELETE FROM series WHERE id=?", (n,)).rowcount == 1


def text(v: object) -> str:
    """A component value as text (an unset or empty value is the empty string)."""
    return v if isinstance(v, str) else ""


def _num(event_id: str, prefix: str) -> int:
    if not event_id.startswith(prefix) or not event_id[1:].isdigit():
        raise Invalid({"title": "Unknown event"})
    return int(event_id[1:])


def split_id(event_id: str) -> tuple[str, dt.datetime | None]:
    """``"s1::2026-12-07 09:00:00"`` -> (``"s1"``, that start); a plain id has no start."""
    base, _, at = event_id.partition("::")
    return base, (dt.datetime.strptime(at, "%Y-%m-%d %H:%M:%S") if at else None)


def build(
    app: ui.Application | ui.AsyncApplication, path: Path | None = None, now: dt.datetime = NOW
) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-calendar-")) / "calendar.db")
    room: dict[str, str | None] = {"value": None}  # the room tab: None = all rooms
    selected: dict[str, str | None] = {"id": None}

    def refresh() -> None:
        sched.refresh()
        lines = [
            f"- **{_dt(e.start):%a %d %b %H:%M}** {e.title} ({e.resource_id})"
            for e in store.upcoming(now)
        ]
        upcoming.update(markdown="\n".join(lines) or "Nothing coming up.")

    def confirm(title: str, message: str, action: Any) -> None:
        pending = app.main_window.confirm(
            title, message, confirm_label="Delete", confirm_color="red"
        )
        pending.add_done_callback(lambda p: action() if p.result() else None)

    # ------------------------------------------------------------ the form
    def fields() -> tuple[str, str, str, str, str, int]:
        count = count_input.value
        return (
            text(title.value), text(start.value), text(end.value), text(room_select.value),
            text(repeat.value) or "none",
            int(count) if isinstance(count, (int, float)) else 1,
        )  # fmt: skip

    def show_errors(errors: dict[str, str]) -> None:
        for key, comp in inputs.items():
            comp.update(error=errors.get(key, ""))

    def check(*_: Any) -> None:
        """Live check while editing: an overlap is a warning, not a failure."""
        t, s_, e_, r, rep, n = fields()
        try:
            s, e, n = validate(t or "ok", s_, e_, r, rep, n)
        except Invalid:
            warning.update(visible=False)
            return
        found = store.clashes(s, e, r, None, rep, n)
        if found:
            more = f" (+{len(found) - 1} more)" if len(found) > 1 else ""
            warning.update(text=f"{r} is busy: {describe(found[0])}{more}", visible=True)
        else:
            warning.update(visible=False)

    def save(allow: bool = False) -> None:
        t, s_, e_, r, rep, n = fields()
        try:
            new_id = store.create(t, s_, e_, r, rep, n, allow_overlap=allow)
        except Invalid as err:
            show_errors(err.fields)
            return
        except Conflict as err:
            show_errors({})
            more = f" (+{len(err.clashes) - 1} more)" if len(err.clashes) > 1 else ""
            warning.update(text=f"{err}{more}", visible=True)
            save_anyway.update(visible=True)
            status.update(text=f"not saved: {err}")
            return
        show_errors({})
        drawer.close()
        status.update(text=f"saved {new_id}")
        refresh()

    def open_form(start_at: dt.datetime | None = None, end_at: dt.datetime | None = None) -> None:
        a = start_at or now.replace(hour=9, minute=0)
        b = end_at or a + dt.timedelta(hours=1)
        title.update(value="")
        start.update(value=a.strftime(FMT))
        end.update(value=b.strftime(FMT))
        room_select.update(value=room["value"] or ROOMS[0])
        repeat.update(value="none")
        count_input.update(value=4)
        show_errors({})
        warning.update(visible=False)
        save_anyway.update(visible=False)
        drawer.open()

    # --------------------------------------------------------- the schedule
    def provider(lo: dt.date, hi: dt.date) -> list[ui.ScheduleEvent]:
        return store.events(lo, hi, room["value"])

    def on_room(ev: ui.blocks.LinkEvent) -> None:
        room["value"] = {"all": None, "room-a": "Room A", "room-b": "Room B",
                         "room-c": "Room C", "online": "Online"}[ev.value]  # fmt: skip
        refresh()

    def on_drop(ev: ui.ScheduleEventChange) -> None:
        if ev.event_id is None or ev.start is None or ev.end is None:
            return
        if "::" in str(ev.event_id):
            status.update(text="not moved: a series occurrence cannot be moved")
            return
        try:
            store.move(str(ev.event_id), _dt(ev.start), _dt(ev.end))
        except (Invalid, Conflict) as err:
            status.update(text=f"not moved: {err}")
            refresh()  # snap the event back
            return
        status.update(text=f"moved {ev.event_id}")
        refresh()

    def on_click(ev: ui.ScheduleEventChange) -> None:
        if ev.event is None:
            return
        selected["id"] = str(ev.event.id)
        recurring = "::" in selected["id"]
        detail_text.update(text=f"{describe(ev.event)} in {ev.event.resource_id}")
        delete_one.update(visible=True)
        delete_one.update(label="Delete this one" if recurring else "Delete")
        delete_all.update(visible=recurring)
        detail.open()

    def delete_selected() -> None:
        eid = selected["id"] or ""
        base, at = split_id(eid)

        def go() -> None:
            if at is None:
                store.delete(base)
            else:
                store.delete_occurrence(base, at)
            detail.close()
            status.update(text=f"deleted {eid}")
            refresh()

        confirm("Delete event", "Delete this event?", go)

    def delete_series() -> None:
        base, _ = split_id(selected["id"] or "")

        def go() -> None:
            store.delete_series(base)
            detail.close()
            status.update(text=f"deleted series {base}")
            refresh()

        confirm("Delete series", "Delete every occurrence of this series?", go)

    # ---------------------------------------------------------------- page
    with app.page("/"), ui.Stack(gap="sm"):
        header = ui.blocks.Header(
            "Calendar",
            [ui.blocks.HeaderLink("all", "All rooms")]
            + [ui.blocks.HeaderLink(r.lower().replace(" ", "-"), r) for r in ROOMS],
            variant="tabs",
            active="all",
            on_link=on_room,
        )
        with ui.Group(align="flex-start", wrap="nowrap", gap="md"):
            sched = ui.Scheduler(
                date=now.date(), view="week", first_day_of_week=1, start_time="08:00:00",
                end_time="18:00:00", with_events_drag_and_drop=True, with_drag_slot_select=True,
                on_event_click=on_click, on_event_drop=on_drop,
                on_slot_select=lambda ev: open_form(
                    _dt(ev.start) if ev.start else None, _dt(ev.end) if ev.end else None
                ),
            )  # fmt: skip
            with ui.Stack(gap="xs", p="xs"):
                new_button = ui.Button("New event", on_click=lambda: open_form())
                ui.Text("Upcoming", fw=600)
                upcoming = ui.Markdown("")
                status = ui.Text("", size="xs", dimmed=True)
        drawer = ui.Drawer(title="New event", opened=False, position="right")
        with drawer:
            with ui.Form(on_submit=lambda ev: save()) as form, ui.Stack(gap="xs"):
                title = ui.TextInput(name="title", label="Title")
                start = ui.TextInput(name="start", label="Start", placeholder="YYYY-MM-DD HH:MM")
                end = ui.TextInput(name="end", label="End", placeholder="YYYY-MM-DD HH:MM")
                room_select = ui.Select(name="room", label="Room", data=ROOMS, value=ROOMS[0])
                repeat = ui.Select(name="repeat", label="Repeat",
                                   data=["none", *REPEATS], value="none")  # fmt: skip
                count_input = ui.NumberInput(
                    name="count", label="Occurrences", value=4, min=2, max=MAX_COUNT
                )
                warning = ui.Alert(text="", color="yellow", title="Overlap", visible=False)
                with ui.Group():
                    save_button = ui.Button("Save", type="submit")
                    save_anyway = ui.Button(
                        "Save anyway", variant="default", visible=False, on_click=lambda: save(True)
                    )
        inputs: dict[str, Any] = {
            "title": title, "start": start, "end": end, "room": room_select,
            "repeat": repeat, "count": count_input,
        }  # fmt: skip
        for comp in (title, start, end, room_select, repeat, count_input):
            comp.on("change", check)
        detail = ui.Drawer(title="Event", opened=False, position="right")
        with detail, ui.Stack(gap="xs"):
            detail_text = ui.Text("")
            delete_one = ui.Button("Delete", color="red", on_click=delete_selected)
            delete_all = ui.Button("Delete the whole series", color="red", variant="light",
                                   visible=False, on_click=delete_series)  # fmt: skip
    sched.set_provider(provider)
    refresh()
    return {
        "store": store, "sched": sched, "header": header, "new": new_button, "drawer": drawer,
        "form": form, "title": title, "start": start, "end": end, "room": room_select,
        "repeat": repeat, "count": count_input, "warning": warning, "save": save_button,
        "save_anyway": save_anyway, "upcoming": upcoming, "status": status, "detail": detail,
        "delete_one": delete_one, "delete_all": delete_all, "detail_text": detail_text,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(
        title="Calendar", width=1180, height=880, profile="restricted",
        app_id="neutralino_workspace_calendar",
    )  # fmt: skip
    build(app)
    app.run()


if __name__ == "__main__":
    main()

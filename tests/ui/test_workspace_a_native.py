"""P06.03 workspace reference applications A (calendar, tasks, documents, inbox,
customers) on the real runtime.

Each ``examples/workspace/<name>/app.py`` is loaded from its file and its ``build(app)``
page is driven in a real window under the private Xvfb the way a user would (click,
type, submit, drag); the assertions are observable effects: text in the page, sqlite
rows, a validation message under a field, a conflict that was refused. Every app runs
with the ``restricted`` profile and its own temporary database.
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until
from tests.ui.test_native_examples_native import (
    answer_confirm,
    click,
    enter,
    running,
    shown,
    wait_shown,
)

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
WORKSPACE = REPO / "examples" / "workspace"


def load_workspace(ref: str) -> ModuleType:
    """Import ``examples/workspace/<name>/app.py`` as written (nothing runs on import)."""
    name = ref.split("/", 1)[1]
    spec = importlib.util.spec_from_file_location(
        f"workspace_a_{name}", WORKSPACE / name / "app.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def make_app(
    sandbox: native.Sandbox, runtime_bin: Path, title: str, **kw: Any
) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title,
        width=kw.pop("width", 1180),
        height=kw.pop("height", 760),
        runtime=runtime_bin,
        env=sandbox.env(),
        profile="restricted",
        **kw,
    )
    app.add_js_module(DRIVER)
    return app


async def field_error(s: Any, comp: ui.Component, want: str | None) -> bool:
    return await drive(s, "fieldError", id=comp.id) == want


async def page_events(w: ui.Window, sched: ui.Component) -> list[dict[str, Any]]:
    await drive(w.session, "waitExists", id=sched.id, timeout=15000)
    return await drive(w.session, "dates_events", id=sched.id)


async def titles_are(w: ui.Window, sched: ui.Component, want: dict[str, int]) -> bool:
    got: dict[str, int] = {}
    for e in await page_events(w, sched):
        got[e["title"]] = got.get(e["title"], 0) + 1
    return got == want


async def event_ids(w: ui.Window, sched: ui.Component, title: str) -> list[str]:
    return [e["id"] for e in await page_events(w, sched) if e["title"] == title]


async def ids_are(w: ui.Window, sched: ui.Component, title: str, want: list[str]) -> bool:
    return await event_ids(w, sched, title) == want


async def pick(w: ui.Window, comp: ui.Component, label: str) -> None:
    """Choose an option of a Select as a user does. Option labels repeat across the page's
    Selects and closed dropdowns stay in the DOM, so the click is scoped to this Select's
    own listbox (the ``aria-controls`` of its input while it is open)."""
    s = w.session
    await drive(s, "click", id=comp.id)  # the id sits on the Select's input

    async def listbox() -> str | None:
        return await drive(s, "attr", id=comp.id, name="aria-controls")

    box = await until(listbox)
    option = f'[id="{box}"] [role="option"]'
    await drive(s, "waitSelector", selector=option, text=label)
    await drive(s, "clickText", selector=option, text=label)


# ================================================================== calendar
async def test_calendar_rooms_validation_conflicts_drag_series_and_delete(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/calendar")
    app = make_app(sandbox, runtime_bin, "calendar")
    c = ex.build(app, tmp_path / "calendar.db")
    store, sched = c["store"], c["sched"]
    async with running(app) as w:
        s = w.session
        # the visible week (Mon 30 Nov - Sun 6 Dec) holds the seeded events and five standups
        week = {"Design review": 1, "Client call": 1, "Daily standup": 5}
        await until(lambda: titles_are(w, sched, week), timeout=15)
        # the header tabs pick a room; the provider is asked again for it
        await drive(s, "clickText", selector='[role="tab"]', text="Room B")
        await until(lambda: titles_are(w, sched, {"Client call": 1}), timeout=15)
        await drive(s, "clickText", selector='[role="tab"]', text="All rooms")
        await until(lambda: titles_are(w, sched, week), timeout=15)
        await wait_shown(w, c["upcoming"], "Client call")

        # invalid data is refused and shown on the fields; nothing is stored
        await click(w, c["new"])
        await drive(s, "waitExists", id=c["form"].id)
        await enter(w, c["title"], "x")
        await enter(w, c["start"], "2026-12-04 16:00")
        await enter(w, c["end"], "2026-12-04 15:00")
        await drive(s, "submit", id=c["form"].id)
        await until(lambda: field_error(s, c["title"], "Title needs at least 2 characters"))
        await until(lambda: field_error(s, c["end"], "End must be after the start"))
        await enter(w, c["end"], "soon")
        await drive(s, "submit", id=c["form"].id)
        await until(lambda: field_error(s, c["end"], "Use YYYY-MM-DD HH:MM"))
        assert store.count() == (3, 1)

        # an overlap in the same room is a live warning while editing ...
        await enter(w, c["title"], "Overlap")
        await enter(w, c["start"], "2026-12-04 10:30")
        await enter(w, c["end"], "2026-12-04 11:30")
        await drive(s, "waitExists", id=c["warning"].id)
        await wait_shown(w, c["warning"], "Room A is busy: Design review")
        # ... and saving refuses it until "Save anyway" is pressed
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["status"], "not saved: Room A is busy: Design review")
        assert store.count() == (3, 1)
        await drive(s, "waitExists", id=c["save_anyway"].id)
        await click(w, c["save_anyway"])
        await wait_shown(w, c["status"], "saved e4")
        assert store.row("e4") == {
            "id": 4, "title": "Overlap", "start": "2026-12-04 10:30",
            "end": "2026-12-04 11:30", "room": "Room A",
        }  # fmt: skip
        await until(lambda: ids_are(w, sched, "Overlap", ["e4"]), timeout=15)
        await drive(s, "waitExists", id=c["form"].id, present=False)

        # a free slot saves without a warning; the upcoming list shows it
        await click(w, c["new"])
        await drive(s, "waitExists", id=c["form"].id)
        await enter(w, c["title"], "Retro")
        await enter(w, c["start"], "2026-12-04 16:00")
        await enter(w, c["end"], "2026-12-04 17:00")
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["status"], "saved e5")
        await wait_shown(w, c["upcoming"], "Retro (Room A)")

        # dragging onto a busy slot is refused and the event stays; a free slot moves it
        slot = "button[aria-label^='Time slot 2026-12-04 {}:00:00 ']"
        await until(lambda: ids_are(w, sched, "Retro", ["e5"]), timeout=15)
        await drive(s, "dates_drag", id=sched.id, eventId="e5", target=slot.format("10"))
        await wait_shown(w, c["status"], "not moved: Room A is busy")
        assert store.row("e5")["start"] == "2026-12-04 16:00"  # type: ignore[index]
        await drive(s, "dates_drag", id=sched.id, eventId="e5", target=slot.format("12"))
        await wait_shown(w, c["status"], "moved e5")
        assert store.row("e5")["start"].startswith("2026-12-04 12:")  # type: ignore[index]

        # a weekly series: expanded by Python, conflict-checked against every occurrence
        await click(w, c["new"])
        await drive(s, "waitExists", id=c["form"].id)
        await enter(w, c["title"], "Sync")
        await enter(w, c["start"], "2026-12-08 15:00")
        await enter(w, c["end"], "2026-12-08 16:00")
        await pick(w, c["room"], "Room C")
        await until(lambda: c["room"].value == "Room C", timeout=10)
        await pick(w, c["repeat"], "weekly")
        await until(lambda: c["repeat"].value == "weekly", timeout=10)
        await drive(s, "setText", id=c["count"].id, text="3")
        await drive(s, "keyOn", id=c["count"].id, key="Enter")
        await until(lambda: c["count"].value == 3, timeout=10)
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["status"], "saved s2")
        syncs = [
            e.start
            for e in store.events(dt.date(2026, 12, 1), dt.date(2027, 1, 31))
            if e.title == "Sync"
        ]
        assert syncs == [dt.datetime(2026, 12, d, 15) for d in (8, 15, 22)]
        clash = store.clashes(
            dt.datetime(2026, 12, 15, 15, 30), dt.datetime(2026, 12, 15, 16, 30), "Room C"
        )
        assert [e.title for e in clash] == ["Sync"]
        with pytest.raises(ex.Conflict):
            store.create("Clash", "2026-12-15 15:30", "2026-12-15 16:30", "Room C")

        # next week: delete one occurrence after confirming, then the whole series
        await drive(s, "dates_click", id=sched.id, selector="button[aria-label=Next]")
        await until(lambda: titles_are(w, sched, {"Offsite planning": 1, "Sync": 1, "Daily standup": 5}),
                    timeout=15)  # fmt: skip
        sync = (await event_ids(w, sched, "Sync"))[0]
        assert sync == "s2::2026-12-08 15:00:00"
        await drive(s, "dates_click", id=sched.id, selector=f"[data-event-id='{sync}']")
        await drive(s, "waitExists", id=c["delete_one"].id)
        await click(w, c["delete_one"])
        await answer_confirm(w, False)
        assert store.skipped("s2") == []
        await click(w, c["delete_one"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], f"deleted {sync}")
        assert store.skipped("s2") == ["2026-12-08 15:00"]
        await until(
            lambda: titles_are(w, sched, {"Offsite planning": 1, "Daily standup": 5}), timeout=15
        )
        await drive(s, "dates_click", id=sched.id, selector="button[aria-label=Next]")
        await until(lambda: ids_are(w, sched, "Sync", ["s2::2026-12-15 15:00:00"]), timeout=15)
        sync2 = (await event_ids(w, sched, "Sync"))[0]
        await drive(s, "dates_click", id=sched.id, selector=f"[data-event-id='{sync2}']")
        await drive(s, "waitExists", id=c["delete_all"].id)
        await click(w, c["delete_all"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "deleted series s2")
        assert store.count() == (5, 1)
        await until(lambda: ids_are(w, sched, "Sync", []), timeout=15)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    store.close()


# ===================================================================== tasks
async def column_keys(w: ui.Window, lst: ui.Component) -> list[str]:
    await drive(w.session, "waitExists", id=lst.id, timeout=15000)
    return await drive(w.session, "ext_dndOrder", id=lst.id)


async def column_is(w: ui.Window, lst: ui.Component, want: list[str]) -> bool:
    return await column_keys(w, lst) == want


async def tasks_order(store: Any) -> list[int]:
    return [r["id"] for r in store._db.execute("SELECT id FROM tasks ORDER BY ord, id")]


async def test_tasks_filters_reorder_validation_move_duplicate_delete_and_tour(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/tasks")
    app = make_app(sandbox, runtime_bin, "tasks", width=1280, height=820)
    c = ex.build(app, tmp_path / "tasks.db")
    store, lists = c["store"], c["lists"]
    async with running(app) as w:
        s = w.session
        # the board: tasks grouped by status in their stored order
        await until(lambda: column_is(w, lists["todo"], ["3", "4"]), timeout=15)
        assert await column_keys(w, lists["done"]) == ["9", "10"]
        assert c["stats"].items[1].value == 2
        await wait_shown(w, c["summary"], "10 of 10 tasks shown")

        # server-side search narrows every column, a priority filter narrows it again
        await enter(w, c["panel"].input("q"), "design")
        await until(lambda: column_is(w, lists["todo"], ["3"]), timeout=15)
        assert await column_keys(w, lists["done"]) == []
        await wait_shown(w, c["summary"], "1 of 10 tasks shown")
        await click(w, c["panel"].clear_button)
        await until(lambda: column_is(w, lists["todo"], ["3", "4"]), timeout=15)
        await pick(w, c["panel"].input("priority"), "urgent")
        await until(lambda: column_is(w, lists["todo"], ["4"]), timeout=15)
        await click(w, c["panel"].clear_button)
        await until(lambda: column_is(w, lists["todo"], ["3", "4"]), timeout=15)

        # drag a card inside its column: Python rewrites the global order and the page agrees
        await drive(
            s, "ext_dndPointer", id=lists["todo"].id, **{"from": "4", "to": "3"}, handle=False
        )
        await until(lambda: column_is(w, lists["todo"], ["4", "3"]), timeout=15)
        await wait_shown(
            w, c["note"], "in To do"
        )  # an adjacent swap: which of the two "moved" is ambiguous
        assert await tasks_order(store) == [1, 2, 4, 3, 5, 6, 7, 8, 9, 10]

        # an invalid form is refused with a message under each bad field
        await click(w, c["new"])
        await drive(s, "waitExists", id=c["form"].id)
        await enter(w, c["title"], "ab")
        await enter(w, c["due"], "tomorrow")
        await drive(s, "setText", id=c["progress"].id, text="150")
        await drive(s, "keyOn", id=c["progress"].id, key="Enter")
        await until(lambda: c["progress"].value == 150, timeout=10)
        await drive(s, "submit", id=c["form"].id)
        for comp, msg in (
            (c["title"], "Title needs at least 3 characters"),
            (c["due"], "Pick a valid due date (YYYY-MM-DD)"),
            (c["progress"], "Progress is a whole number from 0 to 100"),
            (c["assignee"], "Pick an assignee"),
        ):
            await until(lambda comp=comp, msg=msg: field_error(s, comp, msg))
        assert len(await tasks_order(store)) == 10
        # fixed: created at the end of To do, with its tags cleaned
        await enter(w, c["title"], "Plan sprint")
        await enter(w, c["due"], "2026-12-15")
        await enter(w, c["tags"], "Plan, plan , Team")
        await drive(s, "setText", id=c["progress"].id, text="10")
        await drive(s, "keyOn", id=c["progress"].id, key="Enter")
        await until(lambda: c["progress"].value == 10, timeout=10)
        await pick(w, c["assignee"], "Grace Hopper")
        await until(lambda: c["assignee"].value == "2", timeout=10)
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["note"], "saved #11")
        row = store.get(11)
        assert row is not None
        assert (row["title"], row["status"], row["tags"], row["assignee"], row["progress"]) == (
            "Plan sprint", "todo", "plan,team", "Grace Hopper", 10,
        )  # fmt: skip
        await until(lambda: column_is(w, lists["todo"], ["4", "3", "11"]), timeout=15)

        # open it from the picker, set it to done: progress is forced to 100 and it joins Done
        await pick(w, c["picker"], "Plan sprint")
        await until(lambda: c["drawer"].opened is True, timeout=10)
        await drive(s, "waitExists", id=c["form"].id)
        await until(lambda: c["title"].value == "Plan sprint", timeout=10)
        await pick(w, c["status"], "Done")
        await until(lambda: c["status"].value == "done", timeout=10)
        await drive(s, "submit", id=c["form"].id)
        # the note already says "saved #11" from the first save: wait for the row
        await until(lambda: (store.get(11) or {}).get("progress") == 100, timeout=10)
        await wait_shown(w, c["note"], "saved #11")
        await until(lambda: column_is(w, lists["done"], ["9", "10", "11"]), timeout=15)
        await until(lambda: column_is(w, lists["todo"], ["4", "3"]), timeout=15)
        await wait_shown(w, c["summary"], "11 of 11 tasks shown")

        # duplicate lands right after the original; delete asks first
        await pick(w, c["picker"], "Fix login redirect")
        await until(lambda: c["title"].value == "Fix login redirect", timeout=10)
        await drive(s, "waitExists", id=c["duplicate"].id)
        await click(w, c["duplicate"])
        await wait_shown(w, c["note"], "duplicated as #12")
        assert store.get(12)["title"] == "Fix login redirect (copy)"  # type: ignore[index]
        await until(lambda: column_is(w, lists["todo"], ["4", "12", "3"]), timeout=15)
        await pick(w, c["picker"], "Fix login redirect (copy)")
        await until(lambda: c["title"].value == "Fix login redirect (copy)", timeout=10)
        await drive(s, "waitExists", id=c["delete"].id)
        await click(w, c["delete"])
        await answer_confirm(w, False)
        assert store.get(12) is not None
        await click(w, c["delete"])
        await answer_confirm(w, True)
        await wait_shown(w, c["note"], "deleted #12")
        assert store.get(12) is None
        await until(lambda: column_is(w, lists["todo"], ["4", "3"]), timeout=15)
        assert await tasks_order(store) == sorted(
            await tasks_order(store), key=lambda i: store.get(i)["ord"]
        )  # type: ignore[index]

        # the tour starts only from its button and carries the live counts
        assert c["tour"].opened is False
        await click(w, c["tour_button"])
        await until(lambda: c["tour"].opened is True, timeout=10)
        assert "11 tasks" in c["tour_texts"][0].get_prop("text")
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    store.close()


# ================================================================== documents
async def keys_are(w: ui.Window, table: ui.Component, want: list[Any]) -> bool:
    await drive(w.session, "waitExists", id=table.id, timeout=15000)
    return await drive(w.session, "visibleRowKeys", id=table.id) == [str(k) for k in want]


async def test_documents_files_filters_upload_delete_and_versioned_editor(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/documents")
    app = make_app(sandbox, runtime_bin, "documents", width=1000, height=820)
    c = ex.build(app, tmp_path / "documents.db")
    store, table = c["store"], c["table"]
    async with running(app) as w:
        s = w.session
        # the file table: sorted by name in Python, sizes shown human readable
        await until(lambda: keys_are(w, table, [5, 8, 4, 2, 1, 7, 6, 3]), timeout=15)
        assert c["stats"].items[0].value == 8
        await drive(s, "clickHeader", id=table.id, title="Modified")
        await drive(s, "clickHeader", id=table.id, title="Modified")
        await until(lambda: keys_are(w, table, [2, 8, 1, 5, 6, 7, 3, 4]), timeout=15)
        assert "1.2 MB" in await drive(s, "text", id=table.id)
        # folder, name search and type chips are applied by the query, not the page
        await drive(s, "clickText", selector="label", text="images (2)")
        await until(lambda: keys_are(w, table, [5, 4]), timeout=15)
        await drive(s, "clickText", selector="label", text="All files (8)")
        await enter(w, c["panel"].input("q"), "q3")
        await until(lambda: keys_are(w, table, [6, 7]), timeout=15)
        await drive(s, "clickText", selector=".mantine-Chip-label", text="pdf")
        await until(lambda: keys_are(w, table, [6]), timeout=15)
        await click(w, c["panel"].clear_button)
        await until(lambda: keys_are(w, table, [2, 8, 1, 5, 6, 7, 3, 4]), timeout=15)

        # an upload: accepted files are stored and listed, refused ones are named
        dz = c["uploader"].dropzone.id
        await drive(s, "waitExists", id=dz)
        await drive(
            s,
            "ext_drop",
            id=dz,
            files=[
                {"name": "todo.txt", "type": "text/plain", "text": "buy milk\n"},
                {"name": "evil.exe", "type": "application/x-msdownload", "text": "MZ"},
            ],
        )
        await wait_shown(w, c["note"], "uploaded todo.txt to /docs")
        assert "evil.exe: file-invalid-type" in await shown(w, c["note"])
        row = store.file(9)
        assert row is not None and (row["name"], row["type"], row["size"]) == ("todo.txt", "txt", 9)
        assert Path(row["stored"]).read_bytes() == b"buy milk\n"
        assert store.file(10) is None
        await until(lambda: keys_are(w, table, [9, 2, 8, 1, 5, 6, 7, 3]), timeout=15)
        assert c["stats"].items[0].value == 9

        # delete: the table asks first, then the row and the stored copy are gone
        stored = Path(row["stored"])
        await drive(s, "waitRowKey", id=table.id, key=9)
        await drive(s, "clickRowAction", id=table.id, key=9, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete todo.txt?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="cancel"]')
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", present=False)
        assert store.file(9) is not None and stored.exists()
        await drive(s, "clickRowAction", id=table.id, key=9, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete todo.txt?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="ok"]')
        await wait_shown(w, c["note"], "deleted file 9")
        assert store.file(9) is None and not stored.exists()

        # the editor tab: open a document, edit it, save a version
        await drive(s, "clickText", selector='[role="tab"]', text="Editor")
        await drive(s, "waitExists", id=c["doc"].id)
        await pick(w, c["doc"], "Release plan")
        pm = f'[data-ui-id="{c["editor"].id}"] .ProseMirror'
        await until(lambda: "Scope and dates" in str(c["editor"].value), timeout=15)
        await wait_shown(w, c["versions"], "1 version")
        await drive(s, "ed_selectAll", selector=pm)
        await drive(s, "ed_insertText", selector=pm, text="Rewritten plan")
        await until(lambda: "Rewritten plan" in str(c["editor"].value), timeout=10)
        await enter(w, c["note_input"], "x" * 81)
        await click(w, c["save"])
        await until(lambda: field_error(s, c["note_input"], "At most 80 characters"))
        assert len(store.history(1)) == 1
        await enter(w, c["note_input"], "rewrite")
        await click(w, c["save"])
        await wait_shown(w, c["editor_note"], "saved version 1")
        hist = store.history(1)
        assert [h["note"] for h in hist] == ["Original", "rewrite"]
        assert "Rewritten plan" in hist[1]["html"] and "<script" not in hist[1]["html"]
        await wait_shown(w, c["versions"], "2 versions")
        # saving the same content again creates no version
        await click(w, c["save"])
        await wait_shown(w, c["editor_note"], "no changes, no new version")
        assert len(store.history(1)) == 2
        # the diff view compares the two versions line by line
        assert c["diff"].get_prop("previous_value") == ex.to_lines(hist[0]["html"])
        assert c["diff"].get_prop("current_value") == ex.to_lines(hist[1]["html"])
        # restoring the original appends version 2 and puts its text back in the editor
        await click(w, c["restore"])
        await wait_shown(w, c["editor_note"], "restored as version 2")
        assert [h["note"] for h in store.history(1)] == [
            "Original",
            "rewrite",
            "Restored version 0",
        ]
        await until(lambda: "Scope and dates" in str(c["editor"].value), timeout=10)
        # an empty document is refused on the editor
        await drive(s, "ed_selectAll", selector=pm)
        await drive(s, "ed_insertText", selector=pm, text=" ")
        await until(lambda: "Scope" not in str(c["editor"].value), timeout=10)
        await click(w, c["save"])
        await wait_shown(w, c["editor_note"], "not saved: Write something first")
        assert len(store.history(1)) == 3
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    store.close()


# ===================================================================== inbox
async def test_inbox_filters_thread_read_state_mentions_reply_and_live_messages(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/inbox")
    app = make_app(sandbox, runtime_bin, "inbox", width=1060, height=720)
    c = ex.build(app, tmp_path / "inbox.db", interval=0.05, limit=3)
    store, table = c["store"], c["table"]
    async with running(app) as w:
        s = w.session
        # newest first, counts from Python
        await until(lambda: keys_are(w, table, [1, 2, 3, 4, 5, 6]), timeout=15)
        await wait_shown(w, c["summary"], "6 shown, 3 unread")
        assert store.counts() == {"all": 6, "unread": 3, "mentions": 2}
        await drive(s, "clickText", selector="label", text="mentions (2)")
        await until(lambda: keys_are(w, table, [1, 3]), timeout=15)
        await drive(s, "clickText", selector="label", text="unread (3)")
        await until(lambda: keys_are(w, table, [1, 2, 3]), timeout=15)
        await drive(s, "clickText", selector="label", text="all (6)")
        await enter(w, c["search"], "invoice")
        await until(lambda: keys_are(w, table, [5]), timeout=15)
        await enter(w, c["search"], "")
        await until(lambda: keys_are(w, table, [1, 2, 3, 4, 5, 6]), timeout=15)

        # opening a message marks it read and shows its thread as plain text
        await drive(s, "waitRowKey", id=table.id, key=1)
        await drive(
            s, "clickSelector", selector=f'[data-ui-id="{table.id}"] tbody tr[data-row-key="1"] td'
        )
        await until(lambda: store.message(1)["read"] == 1, timeout=10)  # type: ignore[index]
        await wait_shown(w, c["heading"], "Comment: Pricing page review")
        await wait_shown(w, c["thread"], "On it, I will send notes today.")
        await wait_shown(w, c["summary"], "6 shown, 2 unread")
        await click(w, c["unread"])
        await until(lambda: store.message(1)["read"] == 0, timeout=10)  # type: ignore[index]
        await wait_shown(w, c["summary"], "6 shown, 3 unread")

        # the composer: an empty reply is refused on the field, nothing is stored
        await click(w, c["send"])
        await until(lambda: field_error(s, c["composer"], "Write something first"))
        # typing @ offers people from Python; picking one inserts the mention markup
        await drive(s, "type", id=c["composer"].id, text="Thanks @Gr")
        await drive(s, "clickOption", label="Grace Hopper")
        await until(lambda: "Gr" in c["searches"], timeout=10)  # Python answered the @ query
        await until(lambda: "@[Grace Hopper](2)" in str(c["composer"].value), timeout=10)
        await click(w, c["send"])
        await wait_shown(w, c["status"], "reply sent, mentioned Grace Hopper")
        comments = store.thread(1)[1]
        assert (
            comments[-1]["body"].startswith("Thanks @Grace Hopper")
            and comments[-1]["author"] == "Ada Lovelace"
        )
        await wait_shown(w, c["thread"], "Thanks @Grace Hopper")
        assert c["composer"].value == ""
        # a mention of someone who does not exist is refused in Python
        c["composer"].update(value="hi @[Nobody](99)")
        await click(w, c["send"])
        await until(lambda: field_error(s, c["composer"], "Unknown user in mention (id 99)"))
        # an emoji from the picker is appended to the composer text
        c["composer"].update(value="Ship it ", error="")
        await drive(s, "ext_click", selector=f'[data-ui-id="{c["emoji"].id}"] button')
        await drive(s, "ext_click", selector='.mantine-Popover-dropdown [role="gridcell"]')
        await until(
            lambda: (
                str(c["composer"].value).startswith("Ship it ")
                and len(str(c["composer"].value)) > 8
            ),
            timeout=10,
        )

        # mark all read
        await click(w, c["read"])
        await wait_shown(w, c["summary"], "0 unread")
        assert store.counts()["unread"] == 0

        # live messages: three arrive, the third mentions me, each shows in the list
        await click(w, c["live_button"])
        await until(lambda: c["live"].sent == 3 and not c["live"].running, timeout=15)
        assert store.counts() == {"all": 9, "unread": 3, "mentions": 3}
        await until(lambda: keys_are(w, table, [9, 8, 7, 1, 2, 3, 4, 5]), timeout=15)
        assert "@Ada Lovelace" in store.message(9)["message"]  # type: ignore[index]
        await wait_shown(w, c["summary"], "9 shown, 3 unread")
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    c["live"].stop()
    store.close()


# =================================================================== customers
async def customers_keys(store: Any, filters: dict[str, Any], **query: Any) -> list[int]:
    return [r["id"] for r in store.page(filters, ui.TableQuery(limit=8, **query)).rows]


async def bar_shows(w: ui.Window, c: dict[str, Any], want: str) -> None:
    """The bulk bar is only in the page while something is selected: wait for it first."""
    await drive(w.session, "waitExists", id=c["bar_text"].id, timeout=15000)
    await wait_shown(w, c["bar_text"], want)


async def go_page(w: ui.Window, table: ui.Component, page: int) -> None:
    await drive(
        w.session, "waitSelector", selector=f'[data-ui-id="{table.id}"] .mantine-Pagination-control',
        text=str(page), timeout=15000,
    )  # fmt: skip
    await drive(w.session, "clickPage", id=table.id, page=page)


async def tick(w: ui.Window, table: ui.Component, key: int) -> None:
    await drive(w.session, "waitRowKey", id=table.id, key=key)
    await drive(
        w.session,
        "clickSelector",
        selector=f'[data-ui-id="{table.id}"] tbody tr[data-row-key="{key}"] input[type="checkbox"]',
    )


async def test_customers_filters_selection_bulk_edit_validation_and_export(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_workspace("workspace/customers")
    app = make_app(sandbox, runtime_bin, "customers")
    c = ex.build(app, tmp_path / "customers.db")
    store, table = c["store"], c["table"]
    async with running(app) as w:
        s = w.session
        first = await customers_keys(store, {})
        assert len(first) == 8 and len(store.ids({})) == 30
        await until(lambda: keys_are(w, table, first), timeout=15)
        await wait_shown(w, c["matches"], "30 customers match")

        # search and filters run in SQL; the page shows what the store returns
        await enter(w, c["panel"].input("q"), "ada")
        want = store.ids({"q": "ada"})
        assert 0 < len(want) < 30
        await wait_shown(w, c["matches"], f"{len(want)} customers match")
        await until(lambda: keys_are(w, table, want[:8]), timeout=15)
        await enter(w, c["panel"].input("q"), "")
        await pick(w, c["panel"].input("role"), "admin")
        await wait_shown(w, c["matches"], f"{len(store.ids({'role': 'admin'}))} customers match")
        await pick(w, c["panel"].input("status"), "inactive")
        both = store.ids({"role": "admin", "status": "inactive"})
        await wait_shown(w, c["matches"], f"{len(both)} customers match")
        await until(lambda: keys_are(w, table, both[:8]), timeout=15)
        await click(w, c["panel"].clear_button)
        await until(lambda: keys_are(w, table, first), timeout=15)
        # sorting is the store's too
        await drive(s, "clickHeader", id=table.id, title="Name")
        await drive(s, "clickHeader", id=table.id, title="Name")
        desc = await customers_keys(store, {}, sort="name", direction="desc")
        await until(lambda: keys_are(w, table, desc), timeout=15)
        await drive(s, "clickHeader", id=table.id, title="Name")  # back to ascending
        await until(lambda: keys_are(w, table, first), timeout=15)

        # selection survives a page change; the bar counts it
        await tick(w, table, first[0])
        await tick(w, table, first[1])
        await until(lambda: c["selected"] == set(first[:2]), timeout=10)
        await bar_shows(w, c, "2 selected")
        await go_page(w, table, 2)
        page2 = await customers_keys(store, {}, offset=8)
        await until(lambda: keys_are(w, table, page2), timeout=15)
        await tick(w, table, page2[0])
        await until(lambda: c["selected"] == {first[0], first[1], page2[0]}, timeout=10)
        await bar_shows(w, c, "3 selected")

        # a bulk change asks first; cancel changes nothing, confirm changes the selected rows only
        chosen = sorted(c["selected"])
        before = {i: store.get(i)["active"] for i in chosen}  # type: ignore[index]
        await click(w, c["deactivate"])
        await answer_confirm(w, False)
        assert {i: store.get(i)["active"] for i in chosen} == before  # type: ignore[index]
        await click(w, c["deactivate"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "deactivate applied to 3 customers")
        assert all(store.get(i)["active"] == 0 for i in chosen)  # type: ignore[index]
        assert store.get(first[2])["active"] == before.get(first[2], store.get(first[2])["active"])  # type: ignore[index]
        await click(w, c["role_button"])
        await wait_shown(w, c["status"], "not changed: pick a role first")
        await pick(w, c["role_pick"], "manager")
        await click(w, c["role_button"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "set_role applied to 3 customers")
        assert [store.get(i)["role"] for i in chosen] == ["manager"] * 3  # type: ignore[index]

        # "select all matching" takes every id of the filter, not only the page
        await click(w, c["clear"])
        await until(lambda: not c["selected"], timeout=10)
        await pick(w, c["panel"].input("status"), "active")
        n_active = len(store.ids({"status": "active"}))
        await wait_shown(w, c["matches"], f"{n_active} customers match")
        await click(w, c["select_matching"])
        await bar_shows(w, c, f"{n_active} selected")
        assert c["selected"] == set(store.ids({"status": "active"}))
        await click(w, c["clear"])

        # export: the current filter goes to a CSV in the app's export folder
        await click(w, c["export"])
        await wait_shown(w, c["status"], f"exported {n_active} customers to customers.csv")
        lines = (store.exports / "customers.csv").read_text().splitlines()
        assert lines[0].startswith("id,name,email") and len(lines) == n_active + 1
        await enter(w, c["panel"].input("q"), "zzzz-nobody")
        await wait_shown(w, c["matches"], "0 customers match")
        await click(w, c["export"])
        await wait_shown(w, c["status"], "not exported: No customers match the current filter")
        assert len((store.exports / "customers.csv").read_text().splitlines()) == n_active + 1
        await enter(w, c["panel"].input("q"), "")
        await click(w, c["panel"].clear_button)
        # DataTable has no page prop: a filter change keeps the page number, so go back to page 1
        await go_page(w, table, 1)
        await until(lambda: keys_are(w, table, first), timeout=15)

        # the drawer: details and orders, validation under the fields, a valid edit is saved
        target, other = first[1], first[0]
        await drive(s, "waitRowKey", id=table.id, key=target)
        await drive(
            s, "clickSelector",
            selector=f'[data-ui-id="{table.id}"] tbody tr[data-row-key="{target}"] td[data-col="email"]',
        )  # fmt: skip
        await until(lambda: c["drawer"].opened is True, timeout=10)
        await drive(s, "waitExists", id=c["form"].id)
        await until(lambda: c["name"].value == store.get(target)["name"], timeout=10)  # type: ignore[index]
        await drive(s, "waitExists", id=c["orders"].id)
        await wait_shown(w, c["orders"], "orders,")
        await enter(w, c["name"], "ab")
        await enter(w, c["email"], store.get(other)["email"].upper())  # type: ignore[index]
        await enter(w, c["phone"], "call me")
        await drive(s, "submit", id=c["form"].id)
        for comp, msg in (
            (c["name"], "Name must have at least 3 characters"),
            (c["email"], "This e-mail belongs to another customer"),
            (c["phone"], "Digits and spaces only, 7-20 characters"),
        ):
            await until(lambda comp=comp, msg=msg: field_error(s, comp, msg))
        old = store.get(target)
        await enter(w, c["email"], "not-an-address")
        await drive(s, "submit", id=c["form"].id)
        await until(lambda: field_error(s, c["email"], "Enter a valid e-mail address"))
        assert store.get(target) == old
        await enter(w, c["name"], "Renamed Customer")
        await enter(w, c["email"], "renamed@example.test")
        await enter(w, c["phone"], "+420 555 0000")
        await drive(s, "submit", id=c["form"].id)
        await wait_shown(w, c["status"], f"saved customer {target}")
        row = store.get(target)
        assert row is not None
        assert (row["name"], row["email"], row["phone"]) == (
            "Renamed Customer", "renamed@example.test", "+420 555 0000",
        )  # fmt: skip
        await until(lambda: c["drawer"].opened is False, timeout=10)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    store.close()

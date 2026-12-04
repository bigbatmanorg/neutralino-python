"""Pure logic of the workspace reference apps A (no window): validation, conflicts and
recurrence expansion, ordering, sanitizing, versions, mentions, filters and bulk changes.
The apps are loaded from their files as written; each test uses its own sqlite file."""

from __future__ import annotations

import datetime as dt
import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

from neutralino import ui

WORKSPACE = Path(__file__).resolve().parents[2] / "examples" / "workspace"


def load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        f"unit_workspace_a_{name}", WORKSPACE / name / "app.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# ================================================================== calendar
def test_calendar_validation_messages_and_limits() -> None:
    cal = load("calendar")
    with pytest.raises(cal.Invalid) as err:
        cal.validate("x", "2026-12-04 16:00", "2026-12-04 15:00", "Nowhere")
    assert err.value.fields == {
        "title": "Title needs at least 2 characters",
        "room": "Unknown room",
        "end": "End must be after the start",
    }
    with pytest.raises(cal.Invalid) as err:
        cal.validate("Long", "2026-12-04 08:00", "2026-12-20 08:00", "Room A")
    assert err.value.fields == {"end": "An event can last at most 7 days"}
    with pytest.raises(cal.Invalid) as err:
        cal.validate("Series", "2026-12-04 08:00", "2026-12-06 08:00", "Room A", "daily", 4)
    assert err.value.fields == {"end": "A recurring event can last at most one day"}
    with pytest.raises(cal.Invalid) as err:
        cal.validate("Series", "2026-12-04 08:00", "2026-12-04 09:00", "Room A", "yearly", 1)
    assert set(err.value.fields) == {"repeat", "count"}
    s, e, n = cal.validate("Ok", "2026-12-04 08:00", "2026-12-04 09:00", "Room A", "weekly", 3)
    assert (s, e, n) == (dt.datetime(2026, 12, 4, 8), dt.datetime(2026, 12, 4, 9), 3)


def test_calendar_series_expansion_conflicts_skips_and_moves(tmp_path: Path) -> None:
    cal = load("calendar")
    store = cal.Store(tmp_path / "c.db")
    week = store.events(dt.date(2026, 11, 30), dt.date(2026, 12, 6))
    assert [e.title for e in week].count("Daily standup") == 5  # Mon-Fri only
    new = store.create("Sync", "2026-12-08 15:00", "2026-12-08 16:00", "Room C", "weekly", 3)
    assert new == "s2"
    starts = [
        e.start
        for e in store.events(dt.date(2026, 12, 1), dt.date(2027, 1, 31))
        if e.title == "Sync"
    ]
    assert starts == [dt.datetime(2026, 12, d, 15) for d in (8, 15, 22)]
    # every occurrence takes part in the conflict check; another room is free
    with pytest.raises(cal.Conflict) as clash:
        store.create("Clash", "2026-12-22 15:30", "2026-12-22 16:30", "Room C")
    assert [x.title for x in clash.value.clashes] == ["Sync"]
    assert store.create("Other room", "2026-12-22 15:30", "2026-12-22 16:30", "Room B") == "e4"
    # a new series is refused when one of its occurrences hits an event
    with pytest.raises(cal.Conflict):
        store.create("Weekly", "2026-12-01 15:00", "2026-12-01 16:00", "Room B", "weekly", 5)
    # skipping one occurrence removes it, the rest stay
    store.delete_occurrence("s2", dt.datetime(2026, 12, 15, 15))
    left = [
        e.start
        for e in store.events(dt.date(2026, 12, 1), dt.date(2027, 1, 31))
        if e.title == "Sync"
    ]
    assert left == [dt.datetime(2026, 12, d, 15) for d in (8, 22)]
    # moving an event onto a busy slot is refused, onto a free one it moves; touching is no overlap
    with pytest.raises(cal.Conflict):
        store.move("e3", dt.datetime(2026, 12, 4, 10, 30), dt.datetime(2026, 12, 4, 11, 30))
    store.move("e1", dt.datetime(2026, 12, 4, 11), dt.datetime(2026, 12, 4, 12))
    assert (store.row("e1") or {})["start"] == "2026-12-04 11:00"
    store.move("e3", dt.datetime(2026, 12, 4, 12), dt.datetime(2026, 12, 4, 13))  # touches e1
    assert (store.row("e3") or {})["start"] == "2026-12-04 12:00"
    assert store.delete("e1") and not store.delete("e1")
    assert store.delete_series("s2") and not store.delete_series("s2")
    with pytest.raises(cal.Invalid):
        store.row("x7")
    store.close()


# ===================================================================== tasks
def test_tasks_validation_done_progress_and_ordering(tmp_path: Path) -> None:
    tasks = load("tasks")
    store = tasks.Store(tmp_path / "t.db")
    good = {"title": "A task", "status": "todo", "priority": "low", "assignee_id": 1,
            "progress": 20, "due": "2026-12-20", "tags": "a, A ,b"}  # fmt: skip
    for bad, field in (
        ({"title": "ab"}, "title"), ({"status": "x"}, "status"), ({"priority": "x"}, "priority"),
        ({"assignee_id": 99}, "assignee"), ({"progress": 101}, "progress"),
        ({"progress": True}, "progress"), ({"due": "2026-13-40"}, "due"),
        ({"tags": "a,b,c,d,e,f"}, "tags"), ({"tags": "x" * 21}, "tags"),
    ):  # fmt: skip
        with pytest.raises(tasks.Invalid) as err:
            store.save(None, {**good, **bad})
        assert set(err.value.fields) == {field}, bad
    new = store.save(None, good)
    assert new == 11 and store.get(11)["tags"] == "a,b"  # type: ignore[index]
    # done forces 100 percent; the card moves to the end of Done
    store.save(11, {**good, "status": "done", "progress": 5})
    assert store.get(11)["progress"] == 100  # type: ignore[index]
    assert [t["id"] for t in store.board()["done"]] == [9, 10, 11]
    # moving before a task of the column, and to the end when the neighbour is elsewhere
    store.move(11, "done", before_id=9)
    assert [t["id"] for t in store.board()["done"]] == [11, 9, 10]
    store.move(11, "todo", before_id=9)  # 9 is not in 'todo': end of the column
    assert [t["id"] for t in store.board()["todo"]] == [3, 4, 11]
    with pytest.raises(tasks.Invalid):
        store.move(11, "nowhere")
    # duplicate sits right after the original; delete renumbers
    dup = store.duplicate(3)
    order = [r[0] for r in store._db.execute("SELECT id FROM tasks ORDER BY ord, id")]
    assert order.index(dup) == order.index(3) + 1
    assert store.delete(dup) and not store.delete(dup)
    ords = [r[0] for r in store._db.execute("SELECT ord FROM tasks ORDER BY ord")]
    assert ords == list(range(1, len(ords) + 1))
    # filters: assignee, priority and text (title or tag)
    assert [t["id"] for ts in store.board(assignee=1).values() for t in ts] == [1, 3, 11, 7]
    assert [t["id"] for t in store.board(priority="urgent")["todo"]] == [4]
    assert [t["id"] for ts in store.board(search="BUG").values() for t in ts] == [4]
    store.close()


# ================================================================== documents
def test_documents_sanitizer_names_and_versions(tmp_path: Path) -> None:
    docs = load("documents")
    dirty = (
        '<p onclick="x()">hi <b>there</b></p><script>alert(1)</script>'
        '<a href="javascript:alert(1)">bad</a><a href="https://ok.example/">good</a>'
        '<img src="x" onerror="y()"><iframe src="z"></iframe>'
    )
    safe = docs.sanitize(dirty)
    assert "<script" not in safe and "onclick" not in safe and "javascript:" not in safe
    assert "<img" not in safe and "<iframe" not in safe and "alert(1)" not in safe
    assert 'href="https://ok.example/"' in safe and "<b>there</b>" in safe
    assert docs.sanitize("<p>unclosed <em>text") == "<p>unclosed <em>text</em></p>"
    assert docs.to_lines("<h2>A</h2><p>B</p>") == "<h2>A</h2>\n<p>B</p>"
    assert docs.safe_name("../../etc/passwd") == "passwd"
    assert docs.safe_name("a<b>.txt") == "a_b_.txt"
    assert docs.safe_name("...") == "upload"

    store = docs.Store(tmp_path / "d.db")
    assert [h["note"] for h in store.history(1)] == ["Original"]
    with pytest.raises(docs.Invalid) as err:
        store.save(1, "<p> </p>")
    assert err.value.fields == {"html": "Write something first"}
    with pytest.raises(docs.Invalid) as err:
        store.save(1, "<p>x</p>", note="n" * 81)
    assert err.value.fields == {"note": "At most 80 characters"}
    assert store.save(1, "<p>new</p><script>1</script>") == 1
    assert store.history(1)[1]["html"] == "<p>new</p>"
    assert store.save(1, "<p>new</p>") is None  # unchanged: no version
    assert store.restore(1, 0) == 2
    assert store.history(1)[2]["html"] == store.history(1)[0]["html"]
    with pytest.raises(docs.Invalid):
        store.restore(1, 7)
    with pytest.raises(docs.Invalid):
        store.history(99)
    # uploads: only known types, a known folder; the stored copy goes with the row
    with pytest.raises(docs.Invalid):
        store.add_upload("a.exe", b"x", "/docs")
    with pytest.raises(docs.Invalid):
        store.add_upload("a.txt", b"x", "/nowhere")
    new = store.add_upload("../up.txt", b"hello", "/docs")
    stored = Path((store.file(new) or {})["stored"])
    assert stored.parent == store.uploads and stored.read_bytes() == b"hello"
    assert store.delete_file(new) and not stored.exists() and not store.delete_file(new)
    assert store.delete_file(1) and (store.file(1) is None)  # a seeded row has no stored copy
    q = ui.TableQuery(search=None, limit=500, sort="size; DROP TABLE files", direction="desc")
    assert store.page("", "100%", [], q).total == 0  # LIKE wildcards are escaped
    assert store.page("", "", ["png"], q).total == 2
    store.close()


# ===================================================================== inbox
def test_inbox_reply_validation_filters_and_live_messages(tmp_path: Path) -> None:
    inbox = load("inbox")
    users = {1, 2}
    assert inbox.validate_reply("Hi @[Grace Hopper](2) and @[Grace Hopper](2)", users) == (
        "Hi @Grace Hopper and @Grace Hopper", [2],
    )  # fmt: skip
    for body, msg in (
        ("   ", "Write something first"),
        ("x" * 501, "At most 500 characters (now 501)"),
        ("@[Nobody](9) hi", "Unknown user in mention (id 9)"),
    ):
        with pytest.raises(inbox.Invalid) as err:
            inbox.validate_reply(body, users)
        assert err.value.fields == {"body": msg}
    store = inbox.Store(tmp_path / "i.db")
    assert store.counts() == {"all": 6, "unread": 3, "mentions": 2}
    assert [m["id"] for m in store.messages("mentions")] == [1, 3]
    assert [m["id"] for m in store.messages("unread", "pricing")] == [1]
    with pytest.raises(inbox.Invalid):
        store.messages("nope")
    store.set_read(1, True)
    assert store.counts()["unread"] == 2
    store.mark_all_read()
    assert store.counts()["unread"] == 0
    with pytest.raises(inbox.Invalid):
        store.set_read(99, True)
    assert [u["display"] for u in store.search_users("ra")] == [
        "Grace Hopper",
        "Edsger Dijkstra",
        "Barbara Liskov",
    ]
    _, names = store.reply(1, "ok @[Alan Turing](3)")
    assert names == ["Alan Turing"] and store.thread(1)[1][-1]["body"] == "ok @Alan Turing"
    with pytest.raises(inbox.Invalid):
        store.reply(99, "hello")
    # live messages: every third one mentions me and is a mention in the filter
    ids = [store.add_live(n) for n in (1, 2, 3)]
    assert [bool(store.message(i)["mention"]) for i in ids] == [False, False, True]  # type: ignore[index]
    store.close()


# =================================================================== customers
def test_customers_validation_filters_bulk_and_export(tmp_path: Path) -> None:
    cust = load("customers")
    base = {"name": "Jane Doe", "email": "jane@example.test", "phone": "+420 555 0100",
            "department": "Sales", "role": "user", "job": "", "active": True}  # fmt: skip
    for bad, field in (
        ({"name": "ab"}, "name"), ({"email": "nope"}, "email"), ({"email": "TAKEN@x.test"}, "email"),
        ({"phone": "abc"}, "phone"), ({"phone": "1" * 21}, "phone"),
        ({"department": "Zoo"}, "department"), ({"role": "root"}, "role"),
    ):  # fmt: skip
        with pytest.raises(cust.Invalid) as err:
            cust.clean({**base, **bad}, {"taken@x.test"})
        assert set(err.value.fields) == {field}, bad
    assert cust.clean({**base, "phone": ""}, set())["active"] == 1

    store = cust.Store(tmp_path / "c.db")
    assert len(store.ids({})) == 30
    assert store.ids({"q": "%"}) == [] and store.ids({"q": "_"}) == []  # wildcards are literals
    assert set(store.ids({"departments": ["Sales"]})) <= set(store.ids({}))
    assert store.ids({"role": "admin", "status": "inactive"}) == [
        i for i in store.ids({"status": "inactive"}) if (store.get(i) or {})["role"] == "admin"
    ]
    q = ui.TableQuery(limit=500, sort="1; DROP TABLE customers", direction="desc")
    assert store.page({}, q).total == 30  # an unknown sort column falls back to the name
    # unique e-mail on update, case-insensitive; the customer keeps their own address
    other = (store.get(2) or {})["email"]
    with pytest.raises(cust.Invalid) as err:
        store.update(1, {**base, "email": other.upper()})
    assert err.value.fields == {"email": "This e-mail belongs to another customer"}
    store.update(1, {**base, "email": (store.get(1) or {})["email"]})
    assert (store.get(1) or {})["name"] == "Jane Doe"
    # bulk: unknown action, empty selection and bad role are refused; duplicates count once
    for ids, action, role in (([], "activate", ""), ([1], "burn", ""), ([1], "set_role", "root")):
        with pytest.raises(cust.Invalid):
            store.bulk(ids, action, role)
    assert store.bulk([1, 1, 2, 999], "deactivate") == 2
    assert (store.get(2) or {})["active"] == 0
    orders, spent = store.orders(2)
    assert len(orders) == 1 and spent == orders[0]["total"]
    # export: header plus one line per matching customer; nothing to export is refused
    target, n = store.export_csv({"status": "inactive"})
    assert (
        n == len(store.ids({"status": "inactive"}))
        and len(target.read_text().splitlines()) == n + 1
    )
    with pytest.raises(cust.Invalid):
        store.export_csv({"q": "no such customer"})
    store.close()

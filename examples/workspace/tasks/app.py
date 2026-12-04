"""Workspace tasks: a board of five status columns on sqlite, with filters, validation and order.

Run: uv run python examples/workspace/tasks/app.py

Tasks live in one sqlite table with a global ``ord`` (1..n). The board is five
``ui.DragDropList`` columns (backlog / todo / in-progress / review / done); dragging a
card inside its column reorders it and Python rewrites ``ord`` (``Store.move``). A
``ui.FilterPanel`` (search, assignee, priority) filters on the Python side and the
counts above the board are a ``ui.blocks.StatsGrid``. "New task" and the "Edit task"
picker open a drawer form validated in Python (errors appear under the fields); saving
with status "done" forces progress to 100, and moving a task to another status puts it
at the end of that column. Duplicate and delete (after a confirmation) are in the
drawer. "Take the tour" starts a ``ui.Tour`` whose texts carry the live counts.
The app's fixed "today" is 2026-12-04.
"""

from __future__ import annotations

import datetime as dt
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any, Literal

from neutralino import ui

STATUSES = ["backlog", "todo", "in-progress", "review", "done"]
LABELS = {"backlog": "Backlog", "todo": "To do", "in-progress": "In progress",
          "review": "Review", "done": "Done"}  # fmt: skip
PRIORITIES = ["low", "medium", "high", "urgent"]
TODAY = dt.date(2026, 12, 4)
USERS = ["Ada Lovelace", "Grace Hopper", "Alan Turing", "Edsger Dijkstra"]
SEED = [
    ("Write onboarding guide", "backlog", "low", 1, "docs", 0, "2026-12-20"),
    ("Collect customer feedback", "backlog", "medium", 2, "research", 0, "2026-12-18"),
    ("Design settings page", "todo", "medium", 1, "design,ui", 0, "2026-12-09"),
    ("Fix login redirect", "todo", "urgent", 3, "bug", 0, "2026-12-03"),
    ("Migrate invoices table", "in-progress", "high", 4, "backend", 40, "2026-12-11"),
    ("Review pricing copy", "in-progress", "low", 2, "docs", 70, "2026-12-08"),
    ("Accessibility audit", "review", "high", 1, "ui", 90, "2026-12-07"),
    ("Release notes 2.4", "review", "medium", 3, "docs", 80, "2026-12-10"),
    ("Set up CI cache", "done", "medium", 4, "backend", 100, "2026-12-01"),
    ("Update dependencies", "done", "low", 3, "backend", 100, "2026-11-28"),
]  # fmt: skip


class Invalid(Exception):
    """Bad input: ``fields`` maps a form field to its message."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__("; ".join(fields.values()))
        self.fields = fields


def check(data: dict[str, Any], users: list[int]) -> dict[str, Any]:
    """The authoritative validation of a task form: cleaned values or ``Invalid``."""
    errors: dict[str, str] = {}
    title = str(data.get("title") or "").strip()
    if len(title) < 3:
        errors["title"] = "Title needs at least 3 characters"
    elif len(title) > 120:
        errors["title"] = "Title is too long (120 max)"
    if data.get("status") not in STATUSES:
        errors["status"] = "Unknown status"
    if data.get("priority") not in PRIORITIES:
        errors["priority"] = "Unknown priority"
    assignee = data.get("assignee_id")
    if not isinstance(assignee, int) or assignee not in users:
        errors["assignee"] = "Pick an assignee"
    progress = data.get("progress")
    if isinstance(progress, float) and progress.is_integer():
        progress = int(progress)
    if not isinstance(progress, int) or isinstance(progress, bool) or not 0 <= progress <= 100:
        errors["progress"] = "Progress is a whole number from 0 to 100"
    try:
        dt.date.fromisoformat(str(data.get("due")))
    except ValueError:
        errors["due"] = "Pick a valid due date (YYYY-MM-DD)"
    tags = [t.strip().lower() for t in str(data.get("tags") or "").split(",") if t.strip()]
    if len(tags) > 5:
        errors["tags"] = "At most 5 tags"
    elif any(len(t) > 20 for t in tags):
        errors["tags"] = "Tags are 1-20 characters"
    if errors:
        raise Invalid(errors)
    status = data["status"]
    return {
        "title": title, "description": str(data.get("description") or "").strip(),
        "status": status, "priority": data["priority"], "assignee_id": assignee,
        "progress": 100 if status == "done" else progress,
        "due": str(data["due"]), "tags": ",".join(dict.fromkeys(tags)),
    }  # fmt: skip


class Store:
    """Users and tasks in one sqlite file, one connection, one lock."""

    def __init__(self, path: Path, seed: bool = True) -> None:
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS tasks (id INTEGER PRIMARY KEY, title TEXT NOT NULL,"
                " description TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,"
                " priority TEXT NOT NULL, assignee_id INTEGER NOT NULL REFERENCES users(id),"
                " tags TEXT NOT NULL DEFAULT '',"
                " progress INTEGER NOT NULL, due TEXT NOT NULL, ord INTEGER NOT NULL);"
            )
            if seed and not self._db.execute("SELECT 1 FROM users").fetchone():
                self._db.executemany("INSERT INTO users (name) VALUES (?)", [(n,) for n in USERS])
                self._db.executemany(
                    "INSERT INTO tasks (title, status, priority, assignee_id, tags, progress, due,"
                    " ord) VALUES (?,?,?,?,?,?,?,?)",
                    [(*row, i) for i, row in enumerate(SEED, start=1)],
                )

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def users(self) -> dict[int, str]:
        with self._lock:
            return {r["id"]: r["name"] for r in self._db.execute("SELECT * FROM users ORDER BY id")}

    def get(self, task_id: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._db.execute(
                "SELECT t.*, u.name AS assignee FROM tasks t JOIN users u ON u.id = t.assignee_id"
                " WHERE t.id=?", (task_id,),
            ).fetchone()  # fmt: skip
        return dict(r) if r else None

    def board(
        self, assignee: int | None = None, priority: str | None = None, search: str = ""
    ) -> dict[str, list[dict[str, Any]]]:
        """Tasks grouped by status in ``ord`` order, after the filters."""
        q = search.strip().lower()
        with self._lock:
            rows = self._db.execute(
                "SELECT t.*, u.name AS assignee FROM tasks t JOIN users u ON u.id = t.assignee_id"
                " ORDER BY t.ord, t.id"
            ).fetchall()  # fmt: skip
        out: dict[str, list[dict[str, Any]]] = {s: [] for s in STATUSES}
        for r in rows:
            if assignee and r["assignee_id"] != assignee:
                continue
            if priority and r["priority"] != priority:
                continue
            if q and q not in r["title"].lower() and q not in r["tags"]:
                continue
            out[r["status"]].append(dict(r))
        return out

    def counts(self) -> dict[str, int]:
        with self._lock:
            got = dict(
                self._db.execute("SELECT status, COUNT(*) FROM tasks GROUP BY status").fetchall()
            )
        return {s: int(got.get(s, 0)) for s in STATUSES}

    def _order(self) -> list[int]:
        return [r[0] for r in self._db.execute("SELECT id FROM tasks ORDER BY ord, id")]

    def _renumber(self, ids: list[int]) -> None:
        self._db.executemany(
            "UPDATE tasks SET ord=? WHERE id=?", [(i, t) for i, t in enumerate(ids, 1)]
        )

    def save(self, task_id: int | None, data: dict[str, Any]) -> int:
        """Create (``task_id`` None, at the end of its column) or update; ``Invalid`` if bad."""
        clean = check(data, list(self.users()))
        with self._lock, self._db:
            if task_id is None:
                cur = self._db.execute(
                    "INSERT INTO tasks (title, description, status, priority, assignee_id, tags,"
                    " progress, due, ord) VALUES (?,?,?,?,?,?,?,?,0)",
                    (clean["title"], clean["description"], clean["status"], clean["priority"],
                     clean["assignee_id"], clean["tags"], clean["progress"], clean["due"]),
                )  # fmt: skip
                new_id = int(cur.lastrowid or 0)
                self._place(new_id, clean["status"], None)
                return new_id
            old = self._db.execute("SELECT status FROM tasks WHERE id=?", (task_id,)).fetchone()
            if old is None:
                raise Invalid({"title": "Task not found"})
            self._db.execute(
                "UPDATE tasks SET title=?, description=?, status=?, priority=?, assignee_id=?,"
                " tags=?, progress=?, due=? WHERE id=?",
                (clean["title"], clean["description"], clean["status"], clean["priority"],
                 clean["assignee_id"], clean["tags"], clean["progress"], clean["due"], task_id),
            )  # fmt: skip
            if old["status"] != clean["status"]:
                self._place(task_id, clean["status"], None)
            return task_id

    def _place(self, task_id: int, status: str, before_id: int | None) -> None:
        """Put the task in the global order: before ``before_id`` (a task of that status) or at
        the end of the ``status`` column."""
        ids = [i for i in self._order() if i != task_id]
        by = {r["id"]: r["status"] for r in self._db.execute("SELECT id, status FROM tasks")}
        if before_id in ids and by[before_id] == status:
            pos = ids.index(before_id)
        else:
            last = [i for i, t in enumerate(ids) if by[t] == status]
            pos = last[-1] + 1 if last else len(ids)
        ids.insert(pos, task_id)
        self._renumber(ids)

    def move(self, task_id: int, status: str, before_id: int | None = None) -> None:
        if status not in STATUSES:
            raise Invalid({"status": "Unknown status"})
        with self._lock, self._db:
            if not self._db.execute("SELECT 1 FROM tasks WHERE id=?", (task_id,)).fetchone():
                raise Invalid({"title": "Task not found"})
            extra = ", progress=100" if status == "done" else ""
            self._db.execute(f"UPDATE tasks SET status=?{extra} WHERE id=?", (status, task_id))
            self._place(task_id, status, before_id)

    def duplicate(self, task_id: int) -> int:
        """A copy ('... (copy)') right after the original, with progress reset unless done."""
        with self._lock, self._db:
            t = self._db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if t is None:
                raise Invalid({"title": "Task not found"})
            cur = self._db.execute(
                "INSERT INTO tasks (title, description, status, priority, assignee_id, tags,"
                " progress, due, ord) VALUES (?,?,?,?,?,?,?,?,0)",
                (f"{t['title']} (copy)"[:120], t["description"], t["status"], t["priority"],
                 t["assignee_id"], t["tags"], 100 if t["status"] == "done" else 0, t["due"]),
            )  # fmt: skip
            new_id = int(cur.lastrowid or 0)
            ids = [i for i in self._order() if i != new_id]
            ids.insert(ids.index(task_id) + 1, new_id)
            self._renumber(ids)
            return new_id

    def delete(self, task_id: int) -> bool:
        with self._lock, self._db:
            gone = self._db.execute("DELETE FROM tasks WHERE id=?", (task_id,)).rowcount == 1
            self._renumber(self._order())
            return gone


def card(t: dict[str, Any]) -> dict[str, str]:
    overdue = t["status"] != "done" and t["due"] < TODAY.isoformat()
    tags = f" [{t['tags'].replace(',', ', ')}]" if t["tags"] else ""
    return {
        "key": str(t["id"]),
        "label": t["title"],
        "description": f"{t['priority']} / {t['assignee']} / due {t['due']}"
        f"{' (overdue)' if overdue else ''} / {t['progress']}%{tags}",
    }


def build(app: ui.Application | ui.AsyncApplication, path: Path | None = None) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-tasks-")) / "tasks.db")
    people = store.users()
    editing: dict[str, int | None] = {"id": None}

    def refresh() -> None:
        f = panel.values
        who = next((i for i, n in people.items() if n == f.get("assignee")), None)
        board = store.board(who, f.get("priority"), f.get("q", ""))
        shown = 0
        for status, lst in lists.items():
            lst.update(items=[card(t) for t in board[status]])
            shown += len(board[status])
        counts = store.counts()
        stats.set_items([ui.blocks.StatItem(s, LABELS[s], counts[s]) for s in STATUSES])
        picker.update(
            data=[{"value": str(t["id"]), "label": t["title"]} for ts in board.values() for t in ts]
        )
        summary.update(text=f"{shown} of {sum(counts.values())} tasks shown")

    def confirm(title: str, message: str, action: Any) -> None:
        pending = app.main_window.confirm(
            title, message, confirm_label="Delete", confirm_color="red"
        )
        pending.add_done_callback(lambda p: action() if p.result() else None)

    def reordered(status: str, ev: ui.ReorderEvent) -> None:
        keys = [int(k) for k in ev.order]
        i = keys.index(int(ev.key))
        before = keys[i + 1] if i + 1 < len(keys) else None
        try:
            store.move(int(ev.key), status, before)
            note.update(text=f"moved #{ev.key} in {LABELS[status]}")
        except Invalid as err:
            note.update(text=f"not moved: {err}")
        refresh()

    def show_errors(errors: dict[str, str]) -> None:
        for key, comp in inputs.items():
            comp.update(error=errors.get(key, ""))

    def open_form(task_id: int | None) -> None:
        editing["id"] = task_id
        t = store.get(task_id) if task_id is not None else None
        drawer.update(title="Edit task" if t else "New task")
        title.update(value=t["title"] if t else "")
        description.update(value=t["description"] if t else "")
        status.update(value=t["status"] if t else "todo")
        priority.update(value=t["priority"] if t else "medium")
        assignee.update(value=str(t["assignee_id"]) if t else None)
        tags.update(value=t["tags"].replace(",", ", ") if t else "")
        progress.update(value=t["progress"] if t else 0)
        due.update(value=t["due"] if t else "")
        show_errors({})
        duplicate.update(visible=t is not None)
        delete.update(visible=t is not None)
        drawer.open()

    def submit() -> None:
        who = assignee.value if isinstance(assignee.value, str) else ""
        data = {
            "title": title.value, "description": description.value, "status": status.value,
            "priority": priority.value, "assignee_id": int(who) if who else None,
            "tags": tags.value,
            "progress": progress.value if isinstance(progress.value, (int, float)) else None,
            "due": due.value,
        }  # fmt: skip
        try:
            new_id = store.save(editing["id"], data)
        except Invalid as err:
            show_errors(err.fields)
            note.update(text=f"not saved: {err}")
            return
        show_errors({})
        drawer.close()
        note.update(text=f"saved #{new_id}")
        refresh()

    def after_close() -> None:
        picker.update(value=None)

    def pick(ev: ui.ChangeEvent[Any]) -> None:
        if isinstance(ev.value, str) and ev.value:
            open_form(int(ev.value))

    def do_duplicate() -> None:
        try:
            new_id = store.duplicate(editing["id"] or 0)
        except Invalid as err:
            note.update(text=f"not duplicated: {err}")
            return
        drawer.close()
        note.update(text=f"duplicated as #{new_id}")
        refresh()

    def do_delete() -> None:
        task_id = editing["id"] or 0
        t = store.get(task_id)

        def go() -> None:
            store.delete(task_id)
            drawer.close()
            note.update(text=f"deleted #{task_id}")
            refresh()

        confirm("Delete task", f"Delete '{t['title'] if t else task_id}'?", go)

    def start_tour() -> None:
        c = store.counts()
        tour_texts[0].update(text=f"Narrow {sum(c.values())} tasks by text, assignee or priority.")
        tour_texts[1].update(
            text=f"{c['in-progress']} tasks are in progress; drag a card to reorder its column."
        )
        tour_texts[2].update(text=f"{c['done']} tasks are done. Use New task to add one.")
        tour.update(step=0, opened=True)

    # ---------------------------------------------------------------- page
    lists: dict[str, ui.DragDropList] = {}
    with app.page("/"), ui.Stack(gap="sm"):
        with ui.Group(justify="space-between"):
            ui.Title("Tasks", order=3)
            with ui.Group(gap="xs"):
                picker = ui.Select(placeholder="Edit task", searchable=True, clearable=True,
                                   data=[], on_change=pick, aria_label="Edit task")  # fmt: skip
                new_button = ui.Button("New task", on_click=lambda: open_form(None))
                tour_button = ui.Button("Take the tour", variant="default", on_click=start_tour)
        stats = ui.blocks.StatsGrid([ui.blocks.StatItem(s, LABELS[s], 0) for s in STATUSES], cols=5)
        panel = ui.FilterPanel(
            [
                ui.Filter("q", "Search", fields=["title", "tags"]),
                ui.Filter("assignee", "Assignee", kind="select", options=list(people.values())),
                ui.Filter("priority", "Priority", kind="select", options=PRIORITIES),
            ],
            on_change=lambda ev: refresh(),
        )
        with ui.Group(gap="xs"):
            summary = ui.Text("", size="sm", dimmed=True)
            note = ui.Text("", size="xs", dimmed=True)
        with ui.Group(align="flex-start", wrap="nowrap", gap="sm", grow=True):
            for s in STATUSES:
                with ui.Stack(gap="xs"):
                    ui.Text(LABELS[s], fw=600)
                    lists[s] = ui.DragDropList(
                        items=[], label=LABELS[s], on_reorder=lambda ev, s=s: reordered(s, ev)
                    )
        drawer = ui.Drawer(title="New task", opened=False, position="right", on_close=after_close)
        with drawer:
            with ui.Form(on_submit=lambda ev: submit()) as form, ui.Stack(gap="xs"):
                title = ui.TextInput(name="title", label="Title")
                description = ui.Textarea(name="description", label="Description", min_rows=2)
                status = ui.Select(
                    name="status", label="Status", allow_deselect=False,
                    data=[{"value": s, "label": LABELS[s]} for s in STATUSES],
                )  # fmt: skip
                priority = ui.Select(
                    name="priority", label="Priority", data=PRIORITIES, allow_deselect=False
                )
                assignee = ui.Select(
                    name="assignee", label="Assignee",
                    data=[{"value": str(i), "label": n} for i, n in people.items()],
                )  # fmt: skip
                tags = ui.TextInput(name="tags", label="Tags (comma separated)")
                progress = ui.NumberInput(name="progress", label="Progress (%)")
                due = ui.TextInput(name="due", label="Due date", placeholder="YYYY-MM-DD")
                with ui.Group():
                    save_button = ui.Button("Save", type="submit")
                    duplicate = ui.Button("Duplicate", variant="default", on_click=do_duplicate)
                    delete = ui.Button("Delete", color="red", variant="light", on_click=do_delete)
        tour = ui.Tour(opened=False, step=0)
        tour_texts: list[ui.Text] = []
        with tour:
            steps: list[tuple[str, str, Literal["bottom", "right"]]] = [
                (panel.id, "Filters", "bottom"),
                (lists["in-progress"].id, "Columns", "right"),
                (new_button.id, "New task", "bottom"),
            ]
            for target, name, side in steps:
                with ui.TourStep(target=f'[data-ui-id="{target}"]', title=name, position=side):
                    tour_texts.append(ui.Text(""))
    inputs: dict[str, Any] = {
        "title": title, "status": status, "priority": priority, "assignee": assignee,
        "tags": tags, "progress": progress, "due": due,
    }  # fmt: skip
    refresh()
    return {
        "store": store, "lists": lists, "stats": stats, "panel": panel, "summary": summary,
        "note": note, "picker": picker, "new": new_button, "tour_button": tour_button,
        "drawer": drawer, "form": form, "title": title, "description": description,
        "status": status, "priority": priority, "assignee": assignee, "tags": tags,
        "progress": progress, "due": due, "save": save_button, "duplicate": duplicate,
        "delete": delete, "tour": tour, "tour_texts": tour_texts,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(
        title="Tasks", width=1280, height=820, profile="restricted",
        app_id="neutralino_workspace_tasks",
    )  # fmt: skip
    build(app)
    app.run()


if __name__ == "__main__":
    main()

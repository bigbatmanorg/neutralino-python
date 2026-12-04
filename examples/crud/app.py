"""SQLite CRUD: an editable, filterable, virtualized table over 100 000 synthetic rows.

Run: python app.py [DATABASE]      (without DATABASE: a fresh temporary file)

Ported from ``examples/patterns/sqlite.py`` and extended. The database is a ``sqlite3``
file that only Python opens: the page never sees a path, SQL or the connection.
``ui.DataTable(provider=..., virtual=True)`` renders only the rows in view and asks
``Store.page`` for one bounded window at a time (offset/limit, a whitelisted sort column,
the search text and the per-column filters as bound parameters). Create: a validated
``ui.Form``. Update: inline cell edits (name, quantity), checked again in Python. Delete: a
row action that asks for confirmation first.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from neutralino import ui

CATEGORIES = ["hardware", "software", "service", "spare part"]
SORTABLE = {"id", "name", "category", "qty"}
MAX_PAGE = 200
SEED_ROWS = 100_000


class Invalid(ValueError):
    """A value the store refuses (the message is shown to the user)."""


def check_name(name: object) -> str:
    text = str(name or "").strip()
    if not text:
        raise Invalid("the name is empty")
    if len(text) > 80:
        raise Invalid("the name is longer than 80 characters")
    return text


def check_qty(qty: object) -> int:
    if isinstance(qty, bool) or not isinstance(qty, (int, float)) or qty != int(qty):
        raise Invalid("the quantity must be a whole number")
    if not 0 <= qty <= 1_000_000:
        raise Invalid("the quantity must be between 0 and 1,000,000")
    return int(qty)


class Store:
    """One sqlite file, one connection, one lock."""

    def __init__(self, path: Path, seed: int = SEED_ROWS) -> None:
        self.path = path
        self.fetched = 0  # rows returned by ``page`` since the start
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS items (id INTEGER PRIMARY KEY, name TEXT NOT NULL,"
                " category TEXT NOT NULL, qty INTEGER NOT NULL)"
            )
            if self._db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0 and seed:
                self._db.executemany(
                    "INSERT INTO items (name, category, qty) VALUES (?, ?, ?)",
                    (
                        (f"item {i:06d}", CATEGORIES[i % len(CATEGORIES)], i % 97)
                        for i in range(seed)
                    ),
                )

    def _where(self, q: ui.TableQuery) -> tuple[str, list[Any]]:
        parts: list[str] = []
        args: list[Any] = []
        if q.search:
            parts.append("name LIKE ? ESCAPE '\\'")
            args.append(_like(q.search))
        name = q.filters.get("name")
        if isinstance(name, str) and name:
            parts.append("name LIKE ? ESCAPE '\\'")
            args.append(_like(name))
        category = q.filters.get("category")
        if isinstance(category, str) and category in CATEGORIES:
            parts.append("category = ?")
            args.append(category)
        return (" WHERE " + " AND ".join(parts) if parts else ""), args

    def count(self, q: ui.TableQuery | None = None) -> int:
        where, args = self._where(q or ui.TableQuery())
        with self._lock:
            return int(self._db.execute(f"SELECT COUNT(*) FROM items{where}", args).fetchone()[0])

    def page(self, q: ui.TableQuery) -> ui.TablePage:
        """One window of rows. ``limit`` is capped, ``sort`` is checked against ``SORTABLE``."""
        order = (
            f" ORDER BY {q.sort} {'DESC' if q.direction == 'desc' else 'ASC'}, id"
            if q.sort in SORTABLE
            else " ORDER BY id"
        )
        where, args = self._where(q)
        limit = max(1, min(int(q.limit), MAX_PAGE))
        with self._lock:
            rows = self._db.execute(
                f"SELECT id, name, category, qty FROM items{where}{order} LIMIT ? OFFSET ?",
                [*args, limit, max(0, int(q.offset))],
            ).fetchall()
            total = int(self._db.execute(f"SELECT COUNT(*) FROM items{where}", args).fetchone()[0])
        self.fetched += len(rows)
        return ui.TablePage(rows=[dict(r) for r in rows], total=total)

    def add(self, name: object, category: object, qty: object) -> int:
        if category not in CATEGORIES:
            raise Invalid("choose a category")
        values = (check_name(name), category, check_qty(qty))
        with self._lock, self._db:
            cur = self._db.execute(
                "INSERT INTO items (name, category, qty) VALUES (?, ?, ?)", values
            )
        return int(cur.lastrowid or 0)

    def update(self, item_id: int, column: str, value: object) -> None:
        checked: Any
        if column == "name":
            checked = check_name(value)
        elif column == "qty":
            checked = check_qty(value)
        else:
            raise Invalid(f"{column} cannot be edited")
        with self._lock, self._db:
            cur = self._db.execute(
                f"UPDATE items SET {column} = ? WHERE id = ?", (checked, item_id)
            )
        if cur.rowcount != 1:
            raise Invalid(f"item {item_id} does not exist")

    def delete(self, item_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM items WHERE id = ?", (item_id,)).rowcount == 1

    def get(self, item_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT id, name, category, qty FROM items WHERE id = ?", (item_id,)
            ).fetchone()
        return dict(row) if row else None

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _like(text: str) -> str:
    return "%" + text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def build(
    app: ui.Application | ui.AsyncApplication, path: Path | None = None, seed: int = SEED_ROWS
) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-crud-")) / "items.db", seed)
    columns = [
        ui.Column("id", "ID", kind="number", sortable=True, width=90),
        ui.Column("name", "Name", sortable=True, editable=True, filter="text"),
        ui.Column("category", "Category", sortable=True, filter="select", options=CATEGORIES),
        ui.Column("qty", "Qty", kind="number", sortable=True, editable=True, width=110),
    ]

    def show_total() -> None:
        total.update(text=f"{store.count():,} items")

    def added(ev: ui.SubmitEvent) -> None:
        v = ev.values
        try:
            new_id = store.add(v.get("name"), v.get("category"), v.get("qty"))
        except Invalid as err:
            status.update(text=f"not added: {err}")
            return
        table.refresh()
        show_total()
        status.update(text=f"added #{new_id}")

    def edited(ev: ui.TableEvent) -> None:
        item_id, column = int(ev.keys[0]), str(ev.column)
        try:
            store.update(item_id, column, ev.value)
        except Invalid as err:
            status.update(text=f"not saved: {err}")
        else:
            status.update(text=f"saved #{item_id} {column}")
        table.refresh()

    def acted(ev: ui.RowActionEvent) -> None:
        if ev.action == "delete" and store.delete(int(ev.key)):
            show_total()
            status.update(text=f"deleted #{ev.key}")
            table.refresh()

    with app.page("/"), ui.Stack(gap="sm", p="md"):
        ui.Title("Inventory", order=3)
        with ui.Form(on_submit=added) as form, ui.Group(align="flex-end"):
            name = ui.TextInput(name="name", label="Name", required=True)
            category = ui.Select(name="category", label="Category", data=CATEGORIES,
                                 value=CATEGORIES[0])  # fmt: skip
            qty = ui.NumberInput(name="qty", label="Qty", value=1, min=0)
            add = ui.Button("Add item", type="submit")
        total = ui.Text("", size="sm", dimmed=True)
        status = ui.Text("", size="xs", dimmed=True)
        table = ui.DataTable(
            columns=[c.to_json() for c in columns],
            provider=store.page,
            page_size=100,
            virtual=True,
            height=420,
            row_height=36,
            searchable=True,
            row_actions=[
                ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?").to_json()
            ],
            on_cell_edit=edited,
            on_row_action=acted,
        )
        show_total()
    return {
        "store": store, "table": table, "form": form, "name": name, "category": category,
        "qty": qty, "add": add, "total": total, "status": status,
    }  # fmt: skip


def main(argv: list[str] | None = None) -> None:
    args = sys.argv[1:] if argv is None else argv
    app = ui.AsyncApplication(
        title="Inventory", width=860, height=760, app_id="neutralino_example_crud",
        profile="restricted",
    )  # fmt: skip
    build(app, Path(args[0]).resolve() if args else None)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

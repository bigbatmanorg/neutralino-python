"""SQLite CRUD behind a server-paged table: 100 000 rows, a few on the page.

Run: uv run python examples/patterns/sqlite.py

The database is a ``sqlite3`` file that only Python opens: the page never sees a
path, SQL or the connection. ``ui.DataTable(provider=...)`` asks ``Store.page``
for one window of rows at a time (``offset``/``limit``, sort on a whitelisted
column, search text as a bound parameter), so only the visible page travels, and
``Store.fetched`` counts every row ever returned to prove it. A ``ui.Form`` adds a
row (validated), inline cell edits and a confirmed "delete" row action update or
remove it, and the table asks for its page again. All SQL uses parameters; column
names for sorting come from a fixed set.

The default database is a temporary file; pass ``path`` for a real one.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any

from neutralino import ui

SORTABLE = {"id", "name", "qty"}
MAX_PAGE = 200
SEED_ROWS = 100_000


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
                "CREATE TABLE IF NOT EXISTS items ("
                "id INTEGER PRIMARY KEY, name TEXT NOT NULL, qty INTEGER NOT NULL)"
            )
            if self._db.execute("SELECT COUNT(*) FROM items").fetchone()[0] == 0 and seed:
                self._db.executemany(
                    "INSERT INTO items (name, qty) VALUES (?, ?)",
                    ((f"item {i:06d}", i % 97) for i in range(seed)),
                )

    def count(self, search: str | None = None) -> int:
        sql, args = "SELECT COUNT(*) FROM items", []
        if search:
            sql, args = sql + " WHERE name LIKE ? ESCAPE '\\'", [_like(search)]
        with self._lock:
            return int(self._db.execute(sql, args).fetchone()[0])

    def page(self, q: ui.TableQuery) -> ui.TablePage:
        """One window of rows. ``limit`` is capped, ``sort`` is checked against ``SORTABLE``."""
        order = (
            f" ORDER BY {q.sort} {'DESC' if q.direction == 'desc' else 'ASC'}"
            if (q.sort in SORTABLE)
            else " ORDER BY id"
        )
        where, args = "", []
        if q.search:
            where, args = " WHERE name LIKE ? ESCAPE '\\'", [_like(q.search)]
        limit = max(1, min(int(q.limit), MAX_PAGE))
        with self._lock:
            rows = self._db.execute(
                f"SELECT id, name, qty FROM items{where}{order} LIMIT ? OFFSET ?",
                [*args, limit, max(0, int(q.offset))],
            ).fetchall()
            total = int(self._db.execute(f"SELECT COUNT(*) FROM items{where}", args).fetchone()[0])
        self.fetched += len(rows)
        return ui.TablePage(rows=[dict(r) for r in rows], total=total)

    def add(self, name: str, qty: int) -> int:
        with self._lock, self._db:
            return int(
                self._db.execute(
                    "INSERT INTO items (name, qty) VALUES (?, ?)", (name, qty)
                ).lastrowid
                or 0
            )

    def update(self, item_id: int, column: str, value: Any) -> bool:
        if column not in ("name", "qty"):
            return False
        with self._lock, self._db:
            cur = self._db.execute(f"UPDATE items SET {column} = ? WHERE id = ?", (value, item_id))
        return cur.rowcount == 1

    def delete(self, item_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM items WHERE id = ?", (item_id,)).rowcount == 1

    def get(self, item_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT id, name, qty FROM items WHERE id = ?", (item_id,)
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
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-sqlite-")) / "items.db", seed)
    columns = [
        ui.Column("id", "ID", kind="number", sortable=True),
        ui.Column("name", "Name", sortable=True, editable=True),
        ui.Column("qty", "Qty", kind="number", sortable=True, editable=True),
    ]

    def added(ev: ui.SubmitEvent) -> None:
        name, qty = str(ev.values.get("name", "")).strip(), ev.values.get("qty")
        if not name or not isinstance(qty, (int, float)) or isinstance(qty, bool) or qty < 0:
            status.update(text="not added: a name and a quantity of 0 or more")
            return
        new_id = store.add(name, int(qty))
        table.refresh()
        total.update(text=f"{store.count():,} rows")
        status.update(text=f"added #{new_id}")

    def edited(ev: ui.TableEvent) -> None:
        item_id, column, value = ev.keys[0], str(ev.column), ev.value
        if column == "name" and not str(value).strip():
            status.update(text="not saved: the name is empty")
        elif store.update(int(item_id), column, value.strip() if isinstance(value, str) else value):
            status.update(text=f"saved #{item_id} {column}")
        table.refresh()

    def acted(ev: ui.RowActionEvent) -> None:
        if ev.action == "delete" and store.delete(int(ev.key)):
            total.update(text=f"{store.count():,} rows")
            status.update(text=f"deleted #{ev.key}")
            table.refresh()

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Items", order=3)
        with ui.Form(on_submit=added) as form, ui.Group(align="flex-end"):
            name = ui.TextInput(name="name", label="Name", required=True)
            qty = ui.NumberInput(name="qty", label="Qty", value=1, min=0)
            add = ui.Button("Add item", type="submit")
        total = ui.Text(f"{store.count():,} rows", size="sm", dimmed=True)
        status = ui.Text("", size="xs", dimmed=True)
        table = ui.DataTable(
            columns=[c.to_json() for c in columns],
            provider=store.page,
            page_size=25,
            searchable=True,
            row_actions=[
                ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?").to_json()
            ],
            on_cell_edit=edited,
            on_row_action=acted,
        )
    return {
        "store": store, "table": table, "form": form, "name": name, "qty": qty, "add": add,
        "total": total, "status": status,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(title="SQLite", width=760, height=720)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

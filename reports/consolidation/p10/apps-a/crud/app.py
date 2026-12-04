"""SQLite CRUD: editable, filterable, sortable table over 20 000 synthetic rows."""

from __future__ import annotations

import logging
import sqlite3
import threading

from neutralino import ui
from neutralino.ui import validators as v

APP_ID = "cleanroom.crud"
CATEGORIES = ["Tool", "Part", "Fastener", "Paint", "Cable"]
SEED_ROWS = 20_000
SORTABLE = {"id", "name", "category", "qty"}
MAX_PAGE = 200


class Store:
    """Items table behind one lock and one connection (check_same_thread=False)."""

    def __init__(self, path: str) -> None:
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        with self.lock, self.db:
            self.db.execute(
                "CREATE TABLE IF NOT EXISTS items ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,"
                "category TEXT NOT NULL, qty INTEGER NOT NULL)"
            )
            (n,) = self.db.execute("SELECT COUNT(*) FROM items").fetchone()
            if n == 0:
                self.db.executemany(
                    "INSERT INTO items(name, category, qty) VALUES (?,?,?)",
                    ((f"Item {i:05d}", CATEGORIES[i % len(CATEGORIES)], i % 97) for i in range(SEED_ROWS)),
                )

    @staticmethod
    def _where(search: str | None, category: str | None) -> tuple[str, list]:
        parts, args = [], []
        if search:
            esc = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            parts.append("name LIKE ? ESCAPE '\\'")
            args.append(f"%{esc}%")
        if category:
            parts.append("category = ?")
            args.append(category)
        return (" WHERE " + " AND ".join(parts)) if parts else "", args

    def page(self, q: ui.TableQuery) -> ui.TablePage:
        page = self._page(q)
        log.info(
            "query offset=%s limit=%s sort=%s dir=%s search=%r filters=%s total=%s rows=%s",
            q.offset, q.limit, q.sort, q.direction, q.search, q.filters, page.total, len(page.rows),
        )
        return page

    def _page(self, q: ui.TableQuery) -> ui.TablePage:
        cat = q.filters.get("category")
        if isinstance(cat, list):
            cat = cat[0] if cat else None
        where, args = self._where(q.search, cat if cat in CATEGORIES else None)
        order = ""
        if q.sort in SORTABLE:  # whitelist, never interpolate user text
            order = f" ORDER BY {q.sort} {'DESC' if q.direction == 'desc' else 'ASC'}, id"
        else:
            order = " ORDER BY id"
        limit = max(1, min(int(q.limit), MAX_PAGE))
        offset = max(0, int(q.offset))
        with self.lock:
            (total,) = self.db.execute("SELECT COUNT(*) FROM items" + where, args).fetchone()
            cur = self.db.execute(
                "SELECT id, name, category, qty FROM items" + where + order + " LIMIT ? OFFSET ?",
                [*args, limit, offset],
            )
            rows = [dict(zip(("id", "name", "category", "qty"), r)) for r in cur]
        return ui.TablePage(rows=rows, total=total)

    def add(self, name: str, category: str, qty: int) -> int:
        with self.lock, self.db:
            return self.db.execute(
                "INSERT INTO items(name, category, qty) VALUES (?,?,?)", (name, category, qty)
            ).lastrowid

    def update(self, item_id: int, column: str, value) -> str | None:
        """Returns an error message or None. Validation happens here: the page is advisory."""
        if column == "name":
            value = str(value).strip()
            if not value or len(value) > 60:
                return "name must be 1-60 characters"
        elif column == "qty":
            try:
                value = int(value)
            except (TypeError, ValueError):
                return "qty must be an integer"
            if not 0 <= value <= 1_000_000:
                return "qty must be 0..1000000"
        else:
            return f"column {column!r} is not editable"
        with self.lock, self.db:
            cur = self.db.execute(f"UPDATE items SET {column} = ? WHERE id = ?", (value, item_id))
        return None if cur.rowcount else "row no longer exists"

    def delete(self, item_id: int) -> bool:
        with self.lock, self.db:
            return self.db.execute("DELETE FROM items WHERE id = ?", (item_id,)).rowcount == 1

    def count(self) -> int:
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM items").fetchone()[0]


log = logging.getLogger("crud")
app = ui.Application(title="Items CRUD", width=1000, height=720, profile="restricted", app_id=APP_ID)
logging.basicConfig(
    filename=str(app.paths.log_dir / "crud.log"), level=logging.INFO, format="%(asctime)s %(message)s"
)


@app.on_error
def _log_handler_error(window, exc: Exception) -> None:
    log.error("handler error: %r", exc)


store = Store(str(app.paths.data_dir / "crud.db"))


@app.page("/")
def home() -> None:
    columns = [
        ui.Column("id", "ID", kind="number", sortable=True, width=80),
        ui.Column("name", "Name", sortable=True, editable=True),
        ui.Column("category", "Category", sortable=True, filter="select", options=CATEGORIES),
        ui.Column("qty", "Qty", kind="number", sortable=True, editable=True, align="right"),
    ]
    actions = [ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?")]

    def refresh_count() -> None:
        total.text = f"{store.count()} items in the database"

    def edited(ev: ui.TableEvent) -> None:
        log.info("cell edit keys=%r column=%r value=%r", ev.keys, ev.column, ev.value)
        err = store.update(int(ev.keys[0]), str(ev.column), ev.value)
        status.update(text=err or f"Updated {ev.column} of #{ev.keys[0]}", c="red" if err else "green")
        table.refresh()

    def acted(ev: ui.RowActionEvent) -> None:
        log.info("row action %s key=%r", ev.action, ev.key)
        if ev.action == "delete":
            ok = store.delete(int(ev.key))
            status.update(text=f"Deleted #{ev.key}" if ok else "Row was already gone", c="green" if ok else "red")
            refresh_count()
            table.refresh()

    def added(ev: ui.SubmitEvent) -> None:
        new_id = store.add(str(ev.values["name"]).strip(), str(ev.values["category"]), int(ev.values["qty"]))
        status.update(text=f"Added #{new_id}", c="green")
        form.reset()
        refresh_count()
        table.refresh()

    with ui.Stack(gap="sm", p="md"):
        ui.Title("Items", order=3)
        with ui.Form(on_submit=added) as form:
            with ui.Group(align="flex-end", gap="sm"):
                ui.TextInput(
                    name="name", label="Name", placeholder="New item",
                    validator=v.all_of(v.required(), v.length(min=2, max=60)),
                )
                ui.Select(name="category", label="Category", data=CATEGORIES, value=CATEGORIES[0], allow_deselect=False)
                ui.NumberInput(name="qty", label="Qty", value=1, min=0, max=1_000_000, allow_decimal=False)
                ui.Button("Add", type="submit")
        with ui.Group(gap="md"):
            status = ui.Text("Ready", size="sm")
            total = ui.Text(size="sm", dimmed=True)
        table = ui.DataTable(
            columns=[c.to_json() for c in columns],
            row_actions=[a.to_json() for a in actions],
            on_row_action=acted,
            on_cell_edit=edited,
            provider=store.page,
            row_key="id",
            searchable=True,
            virtual=True,
            height=400,
            row_height=36,
            striped=True,
        )
    refresh_count()


if __name__ == "__main__":
    app.run()

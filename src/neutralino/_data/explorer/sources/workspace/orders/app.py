"""Workspace / Orders: status filter, server-paged table, order creation and status history.

Run: uv run python examples/workspace/orders/app.py

Everything is Python: a sqlite file owns customers, products, orders, their lines and
the status history; the page only shows it. A ``SegmentedControl`` filters by status
and carries the count of each status (counts follow the search text). The
``DataTable`` asks ``Store.page`` for one window of rows. "Advance" and "Cancel" are
row actions behind a confirmation; the store refuses transitions that are not allowed
(pending -> paid -> shipped -> delivered, cancel only before shipping) and the page
says so. Clicking a row shows its history as a ``Timeline``. The "New order" form
prices the draft on every change (5 % discount from 500, free shipping from 100,
21 % tax), validates again on create and shows each error on its own field.

Data lives in a temporary directory unless ``path`` is given.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from neutralino import ui

CHANNELS = ["web", "mobile", "partner", "store"]
STATUSES = ["pending", "paid", "shipped", "delivered", "cancelled", "refunded"]
FLOW = ["pending", "paid", "shipped", "delivered"]
TRANSITIONS: dict[str, list[str]] = {
    "pending": ["paid", "cancelled"],
    "paid": ["shipped", "refunded", "cancelled"],
    "shipped": ["delivered", "refunded"],
    "delivered": ["refunded"],
    "cancelled": [],
    "refunded": [],
}
TAX_RATE, SHIPPING, FREE_SHIPPING_FROM = 0.21, 9.9, 100.0
DISCOUNT_FROM, DISCOUNT_RATE = 500.0, 0.05
SORTABLE = {"number", "status", "total", "created"}
SEED_CUSTOMERS = [
    ("Ada Lovelace", 1),
    ("Grace Hopper", 1),
    ("Alan Turing", 1),
    ("Edsger Dijkstra", 0),
]
SEED_PRODUCTS = [
    ("Notebook", "NB-1", 4.5, 120),
    ("Desk lamp", "DL-2", 39.0, 30),
    ("Monitor", "MN-3", 219.0, 12),
    ("Keyboard", "KB-4", 79.9, 40),
    ("Cable set", "CB-5", 12.0, 3),
]
SEED_ORDERS = [  # (customer, [(product, qty)], channel, status)
    (1, [(1, 10)], "web", "pending"),
    (2, [(3, 2)], "mobile", "paid"),
    (3, [(2, 1), (4, 1)], "partner", "shipped"),
    (1, [(4, 2)], "store", "delivered"),
    (2, [(5, 1)], "web", "cancelled"),
    (3, [(3, 1)], "web", "refunded"),
    (1, [(2, 3)], "mobile", "pending"),
    (2, [(1, 4)], "store", "paid"),
]
_PATH = {
    "pending": ["pending"], "paid": ["pending", "paid"],
    "shipped": ["pending", "paid", "shipped"],
    "delivered": ["pending", "paid", "shipped", "delivered"],
    "cancelled": ["pending", "cancelled"], "refunded": ["pending", "paid", "refunded"],
}  # fmt: skip


def next_status(status: str) -> str | None:
    """The next step of the normal flow, or ``None`` at its end (or off the flow)."""
    if status in FLOW and FLOW.index(status) < len(FLOW) - 1:
        return FLOW[FLOW.index(status) + 1]
    return None


def _round(x: float) -> float:
    return round(x + 1e-9, 2)


def price(lines: list[dict[str, Any]], products: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Line totals, 5 % discount from 500, free shipping from 100, 21 % tax."""
    out: list[dict[str, Any]] = []
    subtotal = 0.0
    for ln in lines:
        p, qty = products.get(int(ln.get("product_id") or 0)), int(ln.get("qty") or 0)
        if p is None or qty < 1:
            continue
        total = _round(p["price"] * qty)
        subtotal += total
        out.append({"product_id": p["id"], "name": p["name"], "qty": qty, "line_total": total})
    subtotal = _round(subtotal)
    discount = _round(subtotal * DISCOUNT_RATE) if subtotal >= DISCOUNT_FROM else 0.0
    taxable = subtotal - discount
    shipping = 0.0 if (taxable >= FREE_SHIPPING_FROM or not out) else SHIPPING
    tax = _round(taxable * TAX_RATE)
    return {
        "lines": out, "subtotal": subtotal, "discount": discount, "shipping": shipping,
        "tax": tax, "total": _round(taxable + shipping + tax),
    }  # fmt: skip


class Store:
    """One sqlite file, one connection, one lock."""

    def __init__(self, path: Path) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS customers (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, active INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, sku TEXT NOT NULL,
                    price REAL NOT NULL, stock INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE,
                    customer_id INTEGER NOT NULL, status TEXT NOT NULL, channel TEXT NOT NULL,
                    created TEXT NOT NULL, total REAL NOT NULL, items INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS lines (
                    order_id INTEGER NOT NULL, product_id INTEGER NOT NULL, qty INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS history (
                    order_id INTEGER NOT NULL, status TEXT NOT NULL, at TEXT NOT NULL,
                    note TEXT NOT NULL);
                """
            )
            if self._db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
                self._seed()

    def _seed(self) -> None:
        self._db.executemany("INSERT INTO customers (name, active) VALUES (?, ?)", SEED_CUSTOMERS)
        self._db.executemany(
            "INSERT INTO products (name, sku, price, stock) VALUES (?, ?, ?, ?)", SEED_PRODUCTS
        )
        prods = {r["id"]: dict(r) for r in self._db.execute("SELECT * FROM products")}
        start = datetime(2026, 11, 1, 9, 0)
        for i, (cust, lines, channel, status) in enumerate(SEED_ORDERS):
            priced = price([{"product_id": p, "qty": q} for p, q in lines], prods)
            created = start + timedelta(days=2 * i)
            oid = self._insert_order(f"ORD-{1001 + i}", cust, priced, channel, created, status)
            for step, st in enumerate(_PATH[status]):
                at = created + timedelta(hours=6 * step)
                note = "Order placed" if step == 0 else f"Moved to {st}"
                self._db.execute(
                    "INSERT INTO history VALUES (?, ?, ?, ?)", (oid, st, at.isoformat(), note)
                )

    def _insert_order(
        self, number: str, cust: int, priced: dict[str, Any], channel: str, created: datetime,
        status: str,
    ) -> int:  # fmt: skip
        cur = self._db.execute(
            "INSERT INTO orders (number, customer_id, status, channel, created, total, items)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (number, cust, status, channel, created.isoformat(), priced["total"],
             sum(ln["qty"] for ln in priced["lines"])),
        )  # fmt: skip
        oid = int(cur.lastrowid or 0)
        self._db.executemany(
            "INSERT INTO lines VALUES (?, ?, ?)",
            [(oid, ln["product_id"], ln["qty"]) for ln in priced["lines"]],
        )
        return oid

    # ------------------------------------------------------------- reads
    def customers(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT * FROM customers ORDER BY name")]

    def products(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute("SELECT * FROM products ORDER BY id")]

    def by_number(self, number: str) -> dict[str, Any]:
        with self._lock:
            row = self._db.execute("SELECT * FROM orders WHERE number = ?", (number,)).fetchone()
        if row is None:
            raise KeyError(number)
        return dict(row)

    def history(self, order_id: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT status, at, note FROM history WHERE order_id = ? ORDER BY rowid",
                (order_id,),
            )
            return [dict(r) for r in rows]

    def counts(self, search: str = "") -> dict[str, int]:
        where, args = self._search(search)
        with self._lock:
            rows = self._db.execute(
                f"SELECT status, COUNT(*) AS n FROM orders o JOIN customers c"
                f" ON c.id = o.customer_id{where} GROUP BY status",
                args,
            ).fetchall()
        counts = {s: 0 for s in STATUSES} | {r["status"]: r["n"] for r in rows}
        return {"all": sum(counts.values()), **counts}

    @staticmethod
    def _search(search: str, status: str = "all") -> tuple[str, list[Any]]:
        clauses: list[str] = []
        args: list[Any] = []
        if search.strip():
            like = "%" + search.strip().replace("%", "\\%").replace("_", "\\_") + "%"
            clauses.append("(o.number LIKE ? ESCAPE '\\' OR c.name LIKE ? ESCAPE '\\')")
            args += [like, like]
        if status != "all":
            clauses.append("o.status = ?")
            args.append(status)
        return (" WHERE " + " AND ".join(clauses)) if clauses else "", args

    def page(self, q: ui.TableQuery, status: str = "all") -> ui.TablePage:
        where, args = self._search(q.search or "", status)
        order = f"o.{q.sort} {'DESC' if q.direction == 'desc' else 'ASC'}"
        if q.sort not in SORTABLE:
            order = "o.created DESC"
        limit = max(1, min(int(q.limit), 100))
        sql = (
            "SELECT o.id, o.number, c.name AS customer, o.status, o.channel, o.items, o.total,"
            f" o.created FROM orders o JOIN customers c ON c.id = o.customer_id{where}"
        )
        with self._lock:
            rows = self._db.execute(
                f"{sql} ORDER BY {order} LIMIT ? OFFSET ?", [*args, limit, max(0, int(q.offset))]
            ).fetchall()
            total = self._db.execute(
                f"SELECT COUNT(*) FROM orders o JOIN customers c ON c.id = o.customer_id{where}",
                args,
            ).fetchone()[0]
        out: list[dict[str, Any]] = []
        for r in rows:
            nxt = next_status(r["status"])
            out.append({**dict(r), "created": r["created"][:10], "next": nxt or "-"})
        return ui.TablePage(rows=out, total=int(total))

    # ------------------------------------------------------------ writes
    def create(self, customer_id: int, lines: list[dict[str, Any]], channel: str, note: str) -> str:
        prods = {p["id"]: p for p in self.products()}
        priced = price(lines, prods)
        now = datetime.now().replace(microsecond=0)
        with self._lock, self._db:
            top = self._db.execute("SELECT MAX(id) FROM orders").fetchone()[0] or 0
            number = f"ORD-{1001 + top}"
            oid = self._insert_order(number, customer_id, priced, channel, now, "pending")
            for ln in priced["lines"]:
                self._db.execute(
                    "UPDATE products SET stock = stock - ? WHERE id = ?",
                    (ln["qty"], ln["product_id"]),
                )
            self._db.execute(
                "INSERT INTO history VALUES (?, 'pending', ?, ?)",
                (oid, now.isoformat(), note.strip() or "Order placed"),
            )
        return number

    def set_status(self, order_id: int, status: str, note: str = "") -> None:
        """Move along ``TRANSITIONS`` and append to the history, or raise ``ValueError``."""
        with self._lock, self._db:
            row = self._db.execute("SELECT status FROM orders WHERE id = ?", (order_id,)).fetchone()
            if row is None:
                raise ValueError("Order not found")
            if status not in TRANSITIONS[row["status"]]:
                raise ValueError(f"An order that is {row['status']} cannot become {status}")
            self._db.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
            now = datetime.now().replace(microsecond=0).isoformat()
            self._db.execute(
                "INSERT INTO history VALUES (?, ?, ?, ?)",
                (order_id, status, now, note.strip() or f"Moved to {status}"),
            )

    def close(self) -> None:
        with self._lock:
            self._db.close()


def validate_order(
    store: Store, customer_id: int | None, lines: list[dict[str, Any]], channel: str, note: str
) -> dict[str, str]:
    """Errors by field (empty when the order may be created): the authoritative check."""
    errors: dict[str, str] = {}
    customers = {c["id"]: c for c in store.customers()}
    if customer_id is None:
        errors["customer"] = "Choose a customer"
    elif customer_id not in customers:
        errors["customer"] = "Unknown customer"
    elif not customers[customer_id]["active"]:
        errors["customer"] = f"{customers[customer_id]['name']} is inactive"
    prods = {p["id"]: p for p in store.products()}
    priced = price(lines, prods)
    if not priced["lines"]:
        errors["lines"] = "Add at least one product with quantity 1 or more"
    for ln in priced["lines"]:
        if ln["qty"] > prods[ln["product_id"]]["stock"]:
            errors["lines"] = f"Only {prods[ln['product_id']]['stock']} in stock for {ln['name']}"
    if channel not in CHANNELS:
        errors["channel"] = "Unknown channel"
    if len(note) > 200:
        errors["note"] = "Note is limited to 200 characters"
    return errors


def picked(select: ui.Select) -> int | None:
    """The id held by a Select of numeric ids (``None`` when nothing is chosen)."""
    v = select.value
    return int(v) if isinstance(v, str) and v else None


def money(x: float) -> str:
    return f"{x:,.2f}"


def build(app: ui.Application | ui.AsyncApplication, path: Path | None = None) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-orders-")) / "orders.db")
    filt = {"status": "all", "search": ""}
    draft: list[dict[str, Any]] = []
    prods = {p["id"]: p for p in store.products()}
    columns = [
        ui.Column("number", "Number", sortable=True),
        ui.Column("customer", "Customer"),
        ui.Column("status", "Status", kind="badge", sortable=True),
        ui.Column("channel", "Channel"),
        ui.Column("items", "Items", kind="number"),
        ui.Column("total", "Total", kind="number", sortable=True),
        ui.Column("created", "Created", sortable=True),
    ]

    def labels() -> list[ui.Option]:
        counts = store.counts(filt["search"])
        return [{"value": s, "label": f"{s} ({counts[s]})"} for s in ["all", *STATUSES]]

    def reload() -> None:
        table.refresh()
        segments.update(data=labels())

    def provider(q: ui.TableQuery) -> ui.TablePage:
        filt["search"] = q.search or ""
        return store.page(q, filt["status"])

    def show_history(number: str) -> None:
        order = store.by_number(number)
        history_box.clear()
        with history_box:
            ui.Title(f"{number}: {order['status']}", order=5)
            with ui.Timeline(active=len(store.history(order["id"])) - 1, bullet_size=14):
                for h in store.history(order["id"]):
                    ui.TimelineItem(title=h["status"], children=[ui.Text(
                        f"{h['at'].replace('T', ' ')} {h['note']}", size="xs", dimmed=True
                    )])  # fmt: skip

    def clicked(ev: ui.TableEvent) -> None:
        number = str(ev.keys[0]) if ev.keys else ""
        if number:
            show_history(number)

    def acted(ev: ui.RowActionEvent) -> None:
        number = str(ev.key)
        order = store.by_number(number)
        target = next_status(order["status"]) if ev.action == "advance" else "cancelled"
        try:
            if target is None:
                raise ValueError(f"{number} is {order['status']}: nothing to advance to")
            store.set_status(order["id"], target)
        except ValueError as err:
            status.update(text=f"refused: {err}")
            return
        status.update(text=f"{number} is now {target}")
        reload()
        show_history(number)

    def set_filter(ev: ui.ChangeEvent[str]) -> None:
        filt["status"] = ev.value or "all"
        table.refresh()

    def reprice() -> None:
        p = price(draft, prods)
        lines_text.update(
            text="\n".join(
                f"{ln['qty']} x {ln['name']}: {money(ln['line_total'])}" for ln in p["lines"]
            )
            or "no lines yet"
        )
        totals.update(
            text=f"Subtotal {money(p['subtotal'])}, discount {money(p['discount'])}, "
            f"shipping {money(p['shipping'])}, tax {money(p['tax'])}, total {money(p['total'])}"
        )

    def add_line(ev: ui.Event) -> None:
        pid, qty = picked(product), qty_input.value
        if pid is None or not isinstance(qty, (int, float)) or int(qty) < 1:
            lines_error.update(text="Choose a product and a quantity of 1 or more")
            return
        lines_error.update(text="")
        for ln in draft:
            if ln["product_id"] == pid:
                ln["qty"] += int(qty)
                break
        else:
            draft.append({"product_id": pid, "qty": int(qty)})
        reprice()

    def clear_lines(ev: ui.Event) -> None:
        draft.clear()
        lines_error.update(text="")
        reprice()

    def create(ev: ui.Event) -> None:
        cid = picked(customer)
        errors = validate_order(store, cid, draft, str(channel.value or ""), str(note.value or ""))
        customer.update(error=errors.get("customer", ""))
        channel.update(error=errors.get("channel", ""))
        note.update(error=errors.get("note", ""))
        lines_error.update(text=errors.get("lines", ""))
        if errors or cid is None:
            status.update(text="not created: fix the marked fields")
            return
        number = store.create(cid, draft, str(channel.value), str(note.value or ""))
        draft.clear()
        reprice()
        note.update(value="")
        status.update(text=f"created {number}")
        reload()
        show_history(number)

    with app.page("/"), ui.Stack(gap="md"):
        ui.Title("Orders", order=3)
        status = ui.Text("", size="sm", dimmed=True)
        segments = ui.SegmentedControl(value="all", data=labels(), on_change=set_filter)
        table = ui.DataTable(
            columns=[c.to_json() for c in columns],
            provider=provider,
            page_size=6,
            searchable=True,
            row_key="number",
            row_actions=[
                ui.RowAction("advance", "Advance", confirm="Move {number} to {next}?").to_json(),
                ui.RowAction("cancel", "Cancel", color="red", confirm="Cancel {number}?").to_json(),
            ],
            on_row_click=clicked,
            on_row_action=acted,
        )
        history_box = ui.Stack(gap="xs")
        ui.Divider()
        ui.Title("New order", order=4)
        customer = ui.Select(
            label="Customer", placeholder="Choose",
            data=[{"value": str(c["id"]), "label": c["name"]} for c in store.customers()],
        )  # fmt: skip
        channel = ui.Select(label="Channel", value="web", data=CHANNELS)
        with ui.Group(align="flex-end"):
            product = ui.Select(
                label="Product", placeholder="Choose",
                data=[
                    {"value": str(p["id"]), "label": f"{p['name']} ({money(p['price'])})"}
                    for p in prods.values()
                ],
            )  # fmt: skip
            qty_input = ui.NumberInput(label="Quantity", value=1, min=1)
            add_button = ui.Button("Add line", variant="light", on_click=add_line)
            clear_button = ui.Button("Clear lines", variant="subtle", on_click=clear_lines)
        lines_text = ui.Text("no lines yet", size="sm")
        lines_error = ui.Text("", size="xs", c="red")
        totals = ui.Text("Subtotal 0.00, discount 0.00, shipping 0.00, tax 0.00, total 0.00")
        note = ui.Textarea(label="Note", placeholder="optional, up to 200 characters")
        create_button = ui.Button("Create order", on_click=create)
    return {
        "store": store, "table": table, "segments": segments, "status": status,
        "customer": customer, "channel": channel, "product": product, "qty": qty_input,
        "add_line": add_button, "clear": clear_button, "lines": lines_text,
        "lines_error": lines_error,
        "totals": totals, "note": note, "create": create_button, "history": history_box,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(
        title="Orders", width=1000, height=900, app_id="neutralino_workspace_orders",
        profile="restricted",
    )  # fmt: skip
    build(app)
    app.run()


if __name__ == "__main__":
    main()

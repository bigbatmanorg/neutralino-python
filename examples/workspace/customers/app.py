"""Workspace customers: a server-side table with filters, selection, bulk actions, edit drawer.

Run: uv run python examples/workspace/customers/app.py

Customers and their orders live in sqlite. ``ui.blocks.TableBlock`` (variant
``selection``) is served page by page by ``Store.page``: search, department / role /
status / city filters (a ``ui.FilterPanel``), sorting and paging all run in SQL, the
page never holds more than one page. Selection is kept as ids across pages and filter
changes; "Select all N matching" selects every id of the current filter. A bulk bar
(activate, deactivate, set role) asks for confirmation before it changes anything.
Clicking a row opens a drawer with the customer, their orders and an edit form that is
validated in Python (name, unique e-mail, phone, department, role): the messages appear
under the fields. "Export CSV" writes the current filter into the app's own export
folder, without a native dialog (this example runs with the restricted profile).
"""

from __future__ import annotations

import csv
import io
import re
import sqlite3
import tempfile
import threading
from pathlib import Path
from typing import Any

from neutralino import ui

DEPARTMENTS = ["Sales", "Support", "Engineering", "Finance"]
ROLES = ["admin", "manager", "user"]
CITIES = ["Prague", "Berlin", "Lisbon", "Vienna", "Oslo"]
SORTABLE = {"name", "email", "department", "role", "city", "active", "joined"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"\+?[0-9 ]{7,20}")
FIRST = ["Ada", "Grace", "Alan", "Edsger", "Barbara", "Linus", "Margaret", "Dennis", "Ken", "Radia"]
LAST = ["Lovelace", "Hopper", "Turing", "Dijkstra", "Liskov", "Torvalds", "Hamilton", "Ritchie",
        "Thompson", "Perlman"]  # fmt: skip
CSV_COLUMNS = [
    "id",
    "name",
    "email",
    "phone",
    "department",
    "role",
    "job",
    "city",
    "active",
    "joined",
]


class Invalid(Exception):
    """Bad input: ``fields`` maps a form field to its message."""

    def __init__(self, fields: dict[str, str]) -> None:
        super().__init__("; ".join(fields.values()))
        self.fields = fields


def clean(data: dict[str, Any], others: set[str]) -> dict[str, Any]:
    """The authoritative validation of the edit form (``others``: other customers' e-mails)."""
    errors: dict[str, str] = {}
    name = str(data.get("name") or "").strip()
    email = str(data.get("email") or "").strip()
    phone = str(data.get("phone") or "").strip()
    if len(name) < 3:
        errors["name"] = "Name must have at least 3 characters"
    if not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid e-mail address"
    elif email.lower() in others:
        errors["email"] = "This e-mail belongs to another customer"
    if phone and not PHONE_RE.fullmatch(phone):
        errors["phone"] = "Digits and spaces only, 7-20 characters"
    if data.get("department") not in DEPARTMENTS:
        errors["department"] = "Pick a department"
    if data.get("role") not in ROLES:
        errors["role"] = "Pick a role"
    if errors:
        raise Invalid(errors)
    return {
        "name": name, "email": email, "phone": phone, "department": data["department"],
        "role": data["role"], "job": str(data.get("job") or "").strip(),
        "active": 1 if data.get("active") else 0,
    }  # fmt: skip


class Store:
    """Customers and orders in one sqlite file, one connection, one lock."""

    def __init__(self, path: Path, seed: bool = True) -> None:
        self.exports = path.parent / "exports"
        self._lock = threading.RLock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                "CREATE TABLE IF NOT EXISTS customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL,"
                " email TEXT NOT NULL UNIQUE, phone TEXT NOT NULL DEFAULT '',"
                " department TEXT NOT NULL, role TEXT NOT NULL, job TEXT NOT NULL DEFAULT '',"
                " city TEXT NOT NULL, active INTEGER NOT NULL, joined TEXT NOT NULL);"
                "CREATE TABLE IF NOT EXISTS orders (id INTEGER PRIMARY KEY,"
                " customer_id INTEGER NOT NULL REFERENCES customers(id), number TEXT NOT NULL,"
                " status TEXT NOT NULL, total REAL NOT NULL, created TEXT NOT NULL);"
            )
            if seed and not self._db.execute("SELECT 1 FROM customers").fetchone():
                self._seed()

    def _seed(self) -> None:
        for i in range(30):
            name = f"{FIRST[i % 10]} {LAST[(i * 3 + i // 10) % 10]}"
            self._db.execute(
                "INSERT INTO customers (name, email, phone, department, role, job, city, active,"
                " joined) VALUES (?,?,?,?,?,?,?,?,?)",
                (name, f"{name.lower().replace(' ', '.')}{i}@example.test", f"+420 555 01{i:02d}",
                 DEPARTMENTS[i % 4], ROLES[i % 3],
                 f"{DEPARTMENTS[i % 4]} lead" if i % 5 == 0 else "",
                 CITIES[i % 5], 0 if i % 7 == 0 else 1, f"2025-{i % 12 + 1:02d}-{i % 27 + 1:02d}"),
            )  # fmt: skip
            for k in range(i % 4):
                self._db.execute(
                    "INSERT INTO orders (customer_id, number, status, total, created)"
                    " VALUES (?,?,?,?,?)",
                    (i + 1, f"A-{i + 1:03d}{k}", ("paid", "shipped", "pending")[k % 3],
                     round(40 + 17.5 * (i + k), 2), f"2026-{k + 9:02d}-{i % 27 + 1:02d}"),
                )  # fmt: skip

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -------------------------------------------------------------- reading
    @staticmethod
    def _where(f: dict[str, Any]) -> tuple[str, list[Any]]:
        where: list[str] = ["1=1"]
        args: list[Any] = []
        if q := str(f.get("q") or "").strip():
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append(
                "(name LIKE ? ESCAPE '\\' OR email LIKE ? ESCAPE '\\' OR job LIKE ? ESCAPE '\\')"
            )
            args += [like, like, like]
        for key, values in (("department", f.get("departments")), ("city", f.get("cities"))):
            if values:
                where.append(f"{key} IN ({','.join('?' * len(values))})")
                args += list(values)
        if f.get("role"):
            where.append("role = ?")
            args.append(f["role"])
        if f.get("status") in ("active", "inactive"):
            where.append("active = ?")
            args.append(1 if f["status"] == "active" else 0)
        return " AND ".join(where), args

    def page(self, f: dict[str, Any], q: ui.TableQuery) -> ui.TablePage:
        where, args = self._where(f)
        col = q.sort if q.sort in SORTABLE else "name"
        order = f"{col} COLLATE NOCASE {'DESC' if q.direction == 'desc' else 'ASC'}, id"
        limit = max(1, min(int(q.limit), 200))
        with self._lock:
            rows = self._db.execute(
                f"SELECT c.*, (SELECT COUNT(*) FROM orders o WHERE o.customer_id = c.id) AS orders"
                f" FROM customers c WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                [*args, limit, max(0, int(q.offset))],
            ).fetchall()
            total = int(
                self._db.execute(f"SELECT COUNT(*) FROM customers WHERE {where}", args).fetchone()[
                    0
                ]
            )
        return ui.TablePage(
            rows=[
                {"id": r["id"], "name": r["name"], "email": r["email"],
                 "department": r["department"],
                 "role": r["role"], "city": r["city"], "active": "yes" if r["active"] else "no",
                 "orders": r["orders"]}
                for r in rows
            ],
            total=total,
        )  # fmt: skip

    def ids(self, f: dict[str, Any]) -> list[int]:
        """Every id matching the filter (for "Select all N matching")."""
        where, args = self._where(f)
        with self._lock:
            return [
                r[0]
                for r in self._db.execute(
                    f"SELECT id FROM customers WHERE {where} ORDER BY name, id", args
                )
            ]

    def get(self, customer_id: int) -> dict[str, Any] | None:
        with self._lock:
            r = self._db.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
        return dict(r) if r else None

    def orders(self, customer_id: int) -> tuple[list[dict[str, Any]], float]:
        """The customer's orders (newest first) and what they spent on paid or shipped ones."""
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM orders WHERE customer_id=? ORDER BY created DESC, id DESC",
                (customer_id,),
            ).fetchall()
        done = [r["total"] for r in rows if r["status"] in ("paid", "shipped")]
        return [dict(r) for r in rows], round(sum(done), 2)

    # ------------------------------------------------------------- changing
    def update(self, customer_id: int, data: dict[str, Any]) -> None:
        with self._lock:
            if self.get(customer_id) is None:
                raise Invalid({"name": "Customer not found"})
            others = {
                r[0].lower()
                for r in self._db.execute(
                    "SELECT email FROM customers WHERE id != ?", (customer_id,)
                )
            }
            c = clean(data, others)
            with self._db:
                self._db.execute(
                    "UPDATE customers SET name=?, email=?, phone=?, department=?, role=?, job=?,"
                    " active=? WHERE id=?",
                    (c["name"], c["email"], c["phone"], c["department"], c["role"], c["job"],
                     c["active"], customer_id),
                )  # fmt: skip

    def bulk(self, ids: list[int], action: str, role: str = "") -> int:
        """Activate, deactivate or set the role of ``ids``; returns how many changed."""
        if not ids:
            raise Invalid({"selection": "Nothing selected"})
        if action == "set_role":
            if role not in ROLES:
                raise Invalid({"role": "Pick a valid role"})
            sql, args = "UPDATE customers SET role=? WHERE id=?", role
        elif action in ("activate", "deactivate"):
            sql, args = "UPDATE customers SET active=? WHERE id=?", 1 if action == "activate" else 0
        else:
            raise Invalid({"action": f"Unknown action: {action}"})
        with self._lock, self._db:
            return sum(self._db.execute(sql, (args, i)).rowcount for i in dict.fromkeys(ids))

    def export_csv(self, f: dict[str, Any]) -> tuple[Path, int]:
        """Write the customers of the filter into the export folder; refuses an empty result."""
        ids = self.ids(f)
        if not ids:
            raise Invalid({"export": "No customers match the current filter"})
        out = io.StringIO()
        writer = csv.DictWriter(
            out, fieldnames=CSV_COLUMNS, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        for i in ids:
            writer.writerow(self.get(i) or {})
        self.exports.mkdir(parents=True, exist_ok=True)
        target = self.exports / "customers.csv"
        target.write_text(out.getvalue(), encoding="utf-8")
        return target, len(ids)


def build(app: ui.Application | ui.AsyncApplication, path: Path | None = None) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-customers-")) / "customers.db")
    filters: dict[str, Any] = {}
    selected: set[int] = set()  # kept across pages and filter changes
    editing: dict[str, int | None] = {"id": None}

    def provider(q: ui.TableQuery) -> ui.TablePage:
        return store.page(filters, q)

    def sync_bar() -> None:
        bar_text.update(text=f"{len(selected)} selected")
        bar.update(visible=bool(selected))

    def apply_filters(ev: ui.FilterEvent) -> None:
        filters.clear()
        filters.update(
            q=ev.values.get("q", ""), departments=ev.values.get("departments", []),
            role=ev.values.get("role", ""), status=ev.values.get("status", ""),
            cities=ev.values.get("cities", []),
        )  # fmt: skip
        matches.update(text=f"{len(store.ids(filters))} customers match")
        block.refresh()

    def selection_changed(ev: ui.TableEvent) -> None:
        selected.clear()
        selected.update(int(k) for k in ev.keys)
        sync_bar()

    def select_matching() -> None:
        ids = store.ids(filters)
        selected.clear()
        selected.update(ids)
        block.select(sorted(selected))
        sync_bar()
        status.update(text=f"selected all {len(ids)} matching customers")

    def clear_selection() -> None:
        selected.clear()
        block.select([])
        sync_bar()

    def bulk(action: str, role: str = "") -> None:
        ids = sorted(selected)
        if not ids:
            status.update(text="not changed: nothing selected")
            return
        label = {
            "activate": "Activate",
            "deactivate": "Deactivate",
            "set_role": f"Set role {role} for",
        }[action]

        def go() -> None:
            try:
                n = store.bulk(ids, action, role)
            except Invalid as err:
                status.update(text=f"not changed: {err}")
                return
            status.update(text=f"{action} applied to {n} customers")
            block.refresh()

        pending = app.main_window.confirm(
            "Bulk change", f"{label} {len(ids)} customers?", confirm_label="Apply"
        )
        pending.add_done_callback(lambda p: go() if p.result() else None)

    def set_role() -> None:
        role = role_pick.value
        if not isinstance(role, str) or not role:
            status.update(text="not changed: pick a role first")
            return
        bulk("set_role", role)

    # -------------------------------------------------------------- drawer
    def show_errors(errors: dict[str, str]) -> None:
        for key, comp in inputs.items():
            comp.update(error=errors.get(key, ""))

    def open_customer(ev: ui.TableEvent) -> None:
        cid = int(ev.keys[0])
        c = store.get(cid)
        if c is None:
            return
        editing["id"] = cid
        orders, spent = store.orders(cid)
        drawer.update(title=c["name"])
        name.update(value=c["name"])
        email.update(value=c["email"])
        phone.update(value=c["phone"])
        department.update(value=c["department"])
        role.update(value=c["role"])
        job.update(value=c["job"])
        active.update(checked=bool(c["active"]))
        show_errors({})
        lines = [f"- {o['number']} {o['status']} {o['total']:.2f} ({o['created']})" for o in orders]
        order_list.update(
            markdown=f"**{len(orders)} orders, {spent:.2f} spent**\n\n"
            + ("\n".join(lines) or "No orders yet")
        )
        drawer.open()

    def save() -> None:
        data = {
            "name": name.value, "email": email.value, "phone": phone.value,
            "department": department.value, "role": role.value, "job": job.value,
            "active": active.checked,
        }  # fmt: skip
        try:
            store.update(editing["id"] or 0, data)
        except Invalid as err:
            show_errors(err.fields)
            status.update(text=f"not saved: {err}")
            return
        show_errors({})
        drawer.close()
        status.update(text=f"saved customer {editing['id']}")
        block.refresh()

    def export() -> None:
        try:
            target, n = store.export_csv(filters)
        except Invalid as err:
            status.update(text=f"not exported: {err}")
            return
        status.update(text=f"exported {n} customers to {target.name}")

    # ---------------------------------------------------------------- page
    columns = [
        ui.Column("name", "Name", sortable=True),
        ui.Column("email", "E-mail", sortable=True),
        ui.Column("department", "Department", sortable=True),
        ui.Column("role", "Role", sortable=True),
        ui.Column("city", "City", sortable=True),
        ui.Column("active", "Active", sortable=True),
        ui.Column("orders", "Orders", kind="number"),
    ]
    with app.page("/"), ui.Stack(gap="sm"):
        with ui.Group(justify="space-between"):
            ui.Title("Customers", order=3)
            export_button = ui.Button("Export CSV", variant="default", on_click=export)
        panel = ui.FilterPanel(
            [
                ui.Filter("q", "Search", fields=["name", "email", "job"]),
                ui.Filter("departments", "Department", kind="multiselect", options=DEPARTMENTS),
                ui.Filter("role", "Role", kind="select", options=ROLES),
                ui.Filter("status", "Status", kind="select", options=["active", "inactive"]),
                ui.Filter("cities", "City", kind="multiselect", options=CITIES, advanced=True),
            ],
            on_change=apply_filters,
        )
        with ui.Group(gap="sm") as bar:
            bar_text = ui.Text("0 selected", size="sm", fw=600)
            activate = ui.Button(
                "Activate", size="xs", variant="light", on_click=lambda: bulk("activate")
            )
            deactivate = ui.Button("Deactivate", size="xs", variant="light", color="red",
                                   on_click=lambda: bulk("deactivate"))  # fmt: skip
            role_pick = ui.Select(placeholder="Role", data=ROLES, size="xs")
            role_button = ui.Button("Set role", size="xs", variant="light", on_click=set_role)
            clear = ui.Button("Clear", size="xs", variant="subtle", on_click=clear_selection)
        bar.update(visible=False)
        with ui.Group(gap="sm"):
            matches = ui.Text(f"{len(store.ids({}))} customers match", size="sm", dimmed=True)
            status = ui.Text("", size="xs", dimmed=True)
            select_matching_button = ui.Button("Select all matching", size="xs", variant="subtle",
                                               on_click=select_matching)  # fmt: skip
        block = ui.blocks.TableBlock(
            columns, variant="selection", provider=provider, row_key="id", page_size=8,
            on_selection_change=selection_changed, on_row_click=open_customer,
        )  # fmt: skip
        drawer = ui.Drawer(title="Customer", opened=False, position="right")
        with drawer, ui.Stack(gap="xs"):
            with ui.Form(on_submit=lambda ev: save()) as form, ui.Stack(gap="xs"):
                name = ui.TextInput(name="name", label="Name")
                email = ui.TextInput(name="email", label="E-mail")
                phone = ui.TextInput(name="phone", label="Phone")
                department = ui.Select(name="department", label="Department", data=DEPARTMENTS)
                role = ui.Select(name="role", label="Role", data=ROLES)
                job = ui.TextInput(name="job", label="Job")
                active = ui.Switch(name="active", label="Active", checked=True)
                save_button = ui.Button("Save", type="submit")
            order_list = ui.Markdown("")
    inputs: dict[str, Any] = {
        "name": name, "email": email, "phone": phone, "department": department, "role": role,
    }  # fmt: skip
    return {
        "store": store, "filters": filters, "selected": selected, "panel": panel, "block": block,
        "table": block.table, "bar": bar, "bar_text": bar_text, "activate": activate,
        "deactivate": deactivate, "role_pick": role_pick, "role_button": role_button,
        "select_matching": select_matching_button, "clear": clear,
        "matches": matches, "status": status, "export": export_button, "drawer": drawer,
        "form": form, "name": name, "email": email, "phone": phone, "department": department,
        "role": role, "job": job, "active": active, "save": save_button, "orders": order_list,
    }  # fmt: skip


def main() -> None:
    app = ui.Application(
        title="Customers", width=1180, height=780, profile="restricted",
        app_id="neutralino_workspace_customers",
    )  # fmt: skip
    build(app)
    app.run()


if __name__ == "__main__":
    main()

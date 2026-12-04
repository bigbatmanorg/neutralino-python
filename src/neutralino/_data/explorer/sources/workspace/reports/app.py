"""Workspace / Reports: filtered report board with five charts and a CSV export.

Run: uv run python examples/workspace/reports/app.py

Category, channel and period (30 days, 90 days, 1 year) filters re-query Python on every
change. ``board`` aggregates order lines (revenue = quantity x price of the lines that match
the category filter; cancelled and refunded orders earn nothing) into one dataset per chart:
a line of revenue per day, bars per category, a donut per channel, a radar of the categories
on three metrics and a funnel of the order stages. The charts sit in a resizable
``SplitPane`` beside a summary and ``Tabs`` with the category and daily tables.

"Export CSV" shows the native save dialog (``os.showSaveDialog``) and then Python writes
the filtered daily report itself; cancelling writes nothing. ``ROUTES`` is the exact native
allow list the example needs.

Data lives in a temporary directory unless ``path`` is given.
"""

from __future__ import annotations

import asyncio
import csv
import io
import random
import sqlite3
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from neutralino import NativeError, ui

ROUTES = ["os.showSaveDialog"]
TODAY = date(2026, 12, 4)
SEED_DAYS = 400
SOLD = ("pending", "paid", "shipped", "delivered")
CHANNELS = ["web", "mobile", "partner", "store"]
CATEGORIES = ["Office", "Electronics", "Accessories"]
PRODUCTS = [  # (name, category, price)
    ("Notebook", "Office", 4.5), ("Desk lamp", "Office", 39.0), ("Monitor", "Electronics", 219.0),
    ("Keyboard", "Electronics", 79.9), ("Cable set", "Accessories", 12.0),
    ("Laptop stand", "Accessories", 45.0),
]  # fmt: skip
STAGES = [
    ("Placed", ("pending", "paid", "shipped", "delivered", "cancelled", "refunded")),
    ("Paid", ("paid", "shipped", "delivered", "refunded")),
    ("Shipped", ("shipped", "delivered", "refunded")),
    ("Delivered", ("delivered", "refunded")),
]
STATUS_WEIGHTS = {"delivered": 50, "shipped": 12, "paid": 14, "pending": 10, "cancelled": 8,
                  "refunded": 6}  # fmt: skip
METRIC_COLORS = {"revenue": "indigo.6", "units": "teal.6", "orders": "orange.6"}
CSV_COLUMNS = ["date", "orders", "units", "revenue"]
PERIODS = {"30": "30 days", "90": "90 days", "365": "1 year"}
DIALOG_TIMEOUT = 24 * 3600.0


class Store:
    """Orders, their lines and the products in one sqlite file (seeded deterministically)."""

    def __init__(self, path: Path) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS products (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
                    price REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY, day TEXT NOT NULL, channel TEXT NOT NULL,
                    status TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS lines (
                    order_id INTEGER NOT NULL, product_id INTEGER NOT NULL, qty INTEGER NOT NULL,
                    price REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS orders_day ON orders (day);
                """
            )
            if self._db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
                self._seed()

    def _seed(self) -> None:
        self._db.executemany(
            "INSERT INTO products (name, category, price) VALUES (?, ?, ?)", PRODUCTS
        )
        rnd = random.Random(11)
        statuses = list(STATUS_WEIGHTS)
        for back in range(SEED_DAYS - 1, -1, -1):
            day = (TODAY - timedelta(days=back)).isoformat()
            for _ in range(rnd.randint(2, 5)):
                cur = self._db.execute(
                    "INSERT INTO orders (day, channel, status) VALUES (?, ?, ?)",
                    (day, rnd.choice(CHANNELS),
                     rnd.choices(statuses, [STATUS_WEIGHTS[s] for s in statuses])[0]),
                )  # fmt: skip
                for _ in range(rnd.randint(1, 3)):
                    pid = rnd.randint(1, len(PRODUCTS))
                    self._db.execute(
                        "INSERT INTO lines VALUES (?, ?, ?, ?)",
                        (cur.lastrowid, pid, rnd.randint(1, 4), PRODUCTS[pid - 1][2]),
                    )

    def lines(
        self, lo: date, hi: date, category: str | None, channel: str | None, sold_only: bool = True
    ) -> list[dict[str, Any]]:
        """One row per order line in the period, after the filters."""
        sql = (
            "SELECT o.id AS order_id, o.day, o.channel, o.status, p.category, l.qty, l.price"
            " FROM lines l JOIN orders o ON o.id = l.order_id"
            " JOIN products p ON p.id = l.product_id"
            " WHERE o.day BETWEEN ? AND ?"
        )
        args: list[Any] = [lo.isoformat(), hi.isoformat()]
        if category:
            sql, args = sql + " AND p.category = ?", [*args, category]
        if channel:
            sql, args = sql + " AND o.channel = ?", [*args, channel]
        if sold_only:
            sql += f" AND o.status IN ({','.join('?' * len(SOLD))})"
            args += list(SOLD)
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args)]

    def close(self) -> None:
        with self._lock:
            self._db.close()


def _filters(days: int, category: str | None, channel: str | None) -> tuple[date, date]:
    if not 1 <= days <= SEED_DAYS:
        raise ValueError(f"days must be 1..{SEED_DAYS}")
    if category is not None and category not in CATEGORIES:
        raise ValueError(f"unknown category: {category}")
    if channel is not None and channel not in CHANNELS:
        raise ValueError(f"unknown channel: {channel}")
    return TODAY - timedelta(days=days - 1), TODAY


def daily(lines: list[dict[str, Any]], lo: date, days: int) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {
        (lo + timedelta(days=i)).isoformat(): {"orders": set(), "units": 0, "revenue": 0.0}
        for i in range(days)
    }
    for ln in lines:
        d = out[ln["day"]]
        d["orders"].add(ln["order_id"])
        d["units"] += ln["qty"]
        d["revenue"] += ln["qty"] * ln["price"]
    return [
        {
            "date": k,
            "orders": len(v["orders"]),
            "units": v["units"],
            "revenue": round(v["revenue"], 2),
        }
        for k, v in out.items()
    ]


def board(
    store: Store, days: int = 90, category: str | None = None, channel: str | None = None
) -> dict[str, Any]:
    """Every dataset of the report board for the period and filters."""
    lo, hi = _filters(days, category, channel)
    lines = store.lines(lo, hi, category, channel)
    per_day = daily(lines, lo, days)
    cats: dict[str, dict[str, Any]] = {}
    chans: dict[str, float] = {}
    for ln in lines:
        amount = ln["qty"] * ln["price"]
        c = cats.setdefault(
            ln["category"],
            {"category": ln["category"], "revenue": 0.0, "units": 0, "orders": set()},
        )
        c["revenue"] += amount
        c["units"] += ln["qty"]
        c["orders"].add(ln["order_id"])
        chans[ln["channel"]] = chans.get(ln["channel"], 0.0) + amount
    by_category = sorted(
        (
            {"category": c["category"], "revenue": round(c["revenue"], 2), "units": c["units"],
             "orders": len(c["orders"])}
            for c in cats.values()
        ),
        key=lambda r: -r["revenue"],
    )  # fmt: skip
    tops = {
        k: max((r[k] for r in by_category), default=0) or 1 for k in ("revenue", "units", "orders")
    }
    radar = [
        {"category": r["category"], **{k: round(100 * r[k] / tops[k]) for k in tops}}
        for r in by_category
    ]
    stage_of: dict[int, str] = {
        ln["order_id"]: ln["status"]
        for ln in store.lines(lo, hi, category, channel, sold_only=False)
    }
    return {
        "from": lo.isoformat(), "to": hi.isoformat(),
        "summary": {
            "revenue": round(sum(d["revenue"] for d in per_day), 2),
            "orders": len({ln["order_id"] for ln in lines}),
            "units": sum(d["units"] for d in per_day),
        },
        "daily": per_day, "by_category": by_category,
        "by_channel": [
            {"name": k, "value": round(v, 2), "color": f"{CH_COLORS[k]}.6"}
            for k, v in sorted(chans.items(), key=lambda kv: -kv[1])
        ],
        "radar": radar,
        "funnel": [
            {"name": n, "value": sum(1 for s in stage_of.values() if s in reached),
             "color": f"{color}.6"}
            for (n, reached), color in zip(STAGES, ("blue", "cyan", "teal", "green"), strict=True)
        ],
    }  # fmt: skip


CH_COLORS = {"web": "blue", "mobile": "teal", "partner": "grape", "store": "orange"}


def build_csv(
    store: Store, days: int = 90, category: str | None = None, channel: str | None = None
) -> str:
    lo, hi = _filters(days, category, channel)
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(daily(store.lines(lo, hi, category, channel), lo, days))
    return out.getvalue()


def money(x: float) -> str:
    return f"{x:,.2f}"


def build(
    app: ui.AsyncApplication, path: Path | None = None, export_dir: Path | None = None
) -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix="neutralino-reports-"))
    store = Store(path or root / "reports.db")
    out_dir = export_dir or root / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    state: dict[str, Any] = {"days": 90, "category": None, "channel": None, "board": None}

    def refresh() -> None:
        b = state["board"] = board(store, state["days"], state["category"], state["channel"])
        s = b["summary"]
        summary.update(
            text=f"{b['from']} to {b['to']}: revenue {money(s['revenue'])}, "
            f"{s['orders']} orders, {s['units']} units"
        )
        line.update(data=[{"date": d["date"], "revenue": d["revenue"]} for d in b["daily"]])
        bars.update(
            data=[{"category": r["category"], "revenue": r["revenue"]} for r in b["by_category"]]
        )
        donut.update(data=b["by_channel"])
        radar.update(data=b["radar"])
        funnel.update(data=b["funnel"])
        category_table.update(
            data={
                "head": ["Category", "Orders", "Units", "Revenue"],
                "body": [
                    [r["category"], str(r["orders"]), str(r["units"]), money(r["revenue"])]
                    for r in b["by_category"]
                ],
            }
        )
        daily_table.update(
            data={
                "head": ["Date", "Orders", "Units", "Revenue"],
                "body": [
                    [d["date"], str(d["orders"]), str(d["units"]), money(d["revenue"])]
                    for d in reversed(b["daily"][-14:])
                ],
            }
        )

    def set_period(ev: ui.ChangeEvent[str]) -> None:
        state["days"] = int(ev.value or 90)
        refresh()

    def set_category(ev: ui.ChangeEvent[str]) -> None:
        state["category"] = None if ev.value in (None, "", "all") else ev.value
        refresh()

    def set_channel(ev: ui.ChangeEvent[str]) -> None:
        state["channel"] = None if ev.value in (None, "", "all") else ev.value
        refresh()

    async def export(ev: ui.Event) -> None:
        text = build_csv(store, state["days"], state["category"], state["channel"])
        try:
            target = await app.native.os.show_save_dialog(
                "Export report",
                filters=[{"name": "CSV", "extensions": ["csv"]}],
                default_path=out_dir / "report.csv",
                timeout=DIALOG_TIMEOUT,
            )
            if not target:
                status.update(text="export cancelled, nothing written")
                return
            await asyncio.to_thread(Path(target).write_text, text, "utf-8")
        except NativeError as err:
            status.update(text=f"export failed: {err.code}")
            return
        except OSError as err:
            status.update(text=f"could not write: {err.strerror}")
            return
        status.update(text=f"exported {text.count(chr(10)) - 1} days to {target}")

    all_option: ui.Option = {"value": "all", "label": "All"}
    with app.page("/"), ui.Stack(gap="sm", p="md"):
        ui.Title("Reports", order=3)
        with ui.Group(align="flex-end"):
            category = ui.Select(
                label="Category", value="all", on_change=set_category,
                data=[all_option, *({"value": c, "label": c} for c in CATEGORIES)],
            )  # fmt: skip
            channel = ui.Select(
                label="Channel", value="all", on_change=set_channel,
                data=[all_option, *({"value": c, "label": c} for c in CHANNELS)],
            )  # fmt: skip
            period = ui.SegmentedControl(
                value="90",
                data=[{"value": k, "label": v} for k, v in PERIODS.items()],
                on_change=set_period,
            )  # fmt: skip
            export_button = ui.Button("Export CSV", variant="light", on_click=export)
        status = ui.Text("", size="xs", dimmed=True)
        with ui.SplitPane(sizes=[62, 38], h=760) as split:
            with ui.SplitterPane(size=62, min=30):
                with ui.ScrollArea(h=760), ui.Stack(gap="md", p="xs"):
                    ui.Text("Revenue per day", fw=600, size="sm")
                    line = ui.LineChart(
                        data=[], data_key="date", h=180,
                        series=[{"name": "revenue", "color": "indigo.6"}],
                    )  # fmt: skip
                    ui.Text("Revenue per category", fw=600, size="sm")
                    bars = ui.BarChart(
                        data=[], data_key="category", h=180,
                        series=[{"name": "revenue", "color": "teal.6"}],
                    )  # fmt: skip
                    ui.Text("Revenue per channel", fw=600, size="sm")
                    donut = ui.DonutChart(data=[], with_tooltip=True, with_legend=True)
                    ui.Text("Categories on three metrics (100 = leader)", fw=600, size="sm")
                    radar = ui.RadarChart(
                        data=[], data_key="category", h=240,
                        series=[
                            {"name": m, "color": c} for m, c in METRIC_COLORS.items()
                        ],
                    )  # fmt: skip
                    ui.Text("Order stages", fw=600, size="sm")
                    funnel = ui.FunnelChart(data=[], with_labels=True, h=200)
            with ui.SplitterPane(size=38, min=20), ui.Stack(gap="sm", p="xs"):
                summary = ui.Text("", size="sm")
                with ui.Tabs(value="categories"):
                    with ui.TabsList():
                        ui.TabsTab(value="categories", label="Categories")
                        ui.TabsTab(value="days", label="Last 14 days")
                    with ui.TabsPanel(value="categories"):
                        category_table = ui.Table(data={"head": [], "body": []}, striped=True)
                    with ui.TabsPanel(value="days"):
                        daily_table = ui.Table(data={"head": [], "body": []}, striped=True)
        refresh()
    return {
        "store": store, "state": state, "category": category, "channel": channel, "period": period,
        "export": export_button, "status": status, "summary": summary, "line": line, "bars": bars,
        "donut": donut, "radar": radar, "funnel": funnel, "split": split, "export_dir": out_dir,
        "category_table": category_table, "daily_table": daily_table,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Reports", width=1300, height=900, app_id="neutralino_workspace_reports",
        profile="custom", native_allow_list=ROUTES,
    )  # fmt: skip
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

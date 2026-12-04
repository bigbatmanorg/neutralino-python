"""Workspace / Dashboard: period filter, stats with change, charts, top products and live orders.

Run: uv run python examples/workspace/dashboard/app.py

Python computes every number from a sqlite file of orders (200 days up to a fixed "today",
2026-12-04, so the page is reproducible): ``overview`` aggregates the chosen period, compares
it with the previous period of equal length (the change on each card) and returns the daily
series, the channel and status splits, the top products and the latest orders. The page only
formats it. "Start live orders" runs an asyncio task that adds simulated orders to the Revenue
card until "Stop live orders"; nothing is written to the database. Cancelled and refunded
orders earn nothing.

The page is a ``ui.AppShell``: the header holds the title and the period, the navbar a
``ui.blocks.Sidebar`` whose sections (Overview, Sales, Orders) choose which cards of the
``ui.blocks.DashboardGrid`` are shown.

Data lives in a temporary directory unless ``path`` is given.
"""

from __future__ import annotations

import asyncio
import random
import sqlite3
import tempfile
import threading
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from neutralino import ui

TODAY = date(2026, 12, 4)
SOLD = {"pending", "paid", "shipped", "delivered"}
MAX_DAYS = 366
SEED_DAYS = 2 * MAX_DAYS
LIVE_DELAY = 0.4
CHANNELS = ["web", "mobile", "partner", "store"]
STATUS_COLORS = {
    "pending": "yellow.6", "paid": "teal.6", "shipped": "blue.6", "delivered": "green.7",
    "cancelled": "red.6", "refunded": "grape.6",
}  # fmt: skip
PRODUCTS = [("Notebook", 4.5), ("Desk lamp", 39.0), ("Monitor", 219.0), ("Keyboard", 79.9),
            ("Cable set", 12.0)]  # fmt: skip
WEIGHTS = {"delivered": 50, "shipped": 12, "paid": 14, "pending": 10, "cancelled": 8, "refunded": 6}
# card title -> sidebar section that shows it ("all" shows every card)
SECTIONS = {
    "Revenue per day": "sales", "Revenue by channel": "sales", "Orders by status": "orders",
    "Top products": "sales", "Latest orders": "orders", "Live orders": "orders",
}  # fmt: skip


def diff(cur: float, prev: float) -> float:
    """Percent change against the previous period (100 when it started from nothing)."""
    if not prev:
        return 0.0 if not cur else 100.0
    return round((cur - prev) / prev * 100, 1)


class Store:
    """Orders and their items in one sqlite file (seeded deterministically)."""

    def __init__(self, path: Path) -> None:
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock, self._db:
            self._db.executescript(
                """
                CREATE TABLE IF NOT EXISTS orders (
                    id INTEGER PRIMARY KEY, number TEXT NOT NULL, day TEXT NOT NULL,
                    channel TEXT NOT NULL, status TEXT NOT NULL, total REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS items (
                    order_id INTEGER NOT NULL, product TEXT NOT NULL, qty INTEGER NOT NULL,
                    price REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS orders_day ON orders (day);
                """
            )
            if self._db.execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0:
                self._seed()

    def _seed(self) -> None:
        rnd = random.Random(7)
        statuses = list(WEIGHTS)
        n = 0
        for back in range(SEED_DAYS - 1, -1, -1):
            day = (TODAY - timedelta(days=back)).isoformat()
            for _ in range(rnd.randint(2, 5)):
                n += 1
                lines = [
                    (rnd.choice(PRODUCTS), rnd.randint(1, 4)) for _ in range(rnd.randint(1, 3))
                ]
                total = round(sum(p[1] * q for p, q in lines), 2)
                cur = self._db.execute(
                    "INSERT INTO orders (number, day, channel, status, total) VALUES (?,?,?,?,?)",
                    (f"ORD-{n:05d}", day, rnd.choice(CHANNELS),
                     rnd.choices(statuses, [WEIGHTS[s] for s in statuses])[0], total),
                )  # fmt: skip
                self._db.executemany(
                    "INSERT INTO items VALUES (?,?,?,?)",
                    [(cur.lastrowid, p[0], q, p[1]) for p, q in lines],
                )

    def orders(self, lo: date, hi: date) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM orders WHERE day BETWEEN ? AND ? ORDER BY day, id",
                (lo.isoformat(), hi.isoformat()),
            )
            return [dict(r) for r in rows]

    def top_products(self, lo: date, hi: date, limit: int = 5) -> list[dict[str, Any]]:
        placeholders = ",".join("?" * len(SOLD))
        with self._lock:
            rows = self._db.execute(
                "SELECT i.product AS name, SUM(i.qty) AS units, ROUND(SUM(i.qty * i.price), 2)"
                " AS revenue FROM items i JOIN orders o ON o.id = i.order_id"
                f" WHERE o.day BETWEEN ? AND ? AND o.status IN ({placeholders})"
                " GROUP BY i.product ORDER BY revenue DESC, name LIMIT ?",
                (lo.isoformat(), hi.isoformat(), *sorted(SOLD), limit),
            )
            return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._db.close()


def overview(store: Store, days: int = 30, end: date = TODAY) -> dict[str, Any]:
    """Everything the dashboard shows for the last ``days`` days up to ``end``."""
    if not 1 <= days <= MAX_DAYS:
        raise ValueError(f"days must be 1..{MAX_DAYS}")
    lo = end - timedelta(days=days - 1)
    plo, phi = lo - timedelta(days=days), lo - timedelta(days=1)
    every = store.orders(lo, end)
    cur = [o for o in every if o["status"] in SOLD]
    prev = [o for o in store.orders(plo, phi) if o["status"] in SOLD]
    daily: list[dict[str, Any]] = [
        {"date": (lo + timedelta(days=i)).isoformat(), "revenue": 0.0, "orders": 0}
        for i in range(days)
    ]
    index = {d["date"]: d for d in daily}
    for o in cur:
        index[o["day"]]["revenue"] = round(index[o["day"]]["revenue"] + o["total"], 2)
        index[o["day"]]["orders"] += 1
    rev = round(sum(o["total"] for o in cur), 2)
    prev_rev = round(sum(o["total"] for o in prev), 2)
    aov = rev / len(cur) if cur else 0.0
    prev_aov = prev_rev / len(prev) if prev else 0.0
    by_status = Counter(o["status"] for o in every)
    delivered = by_status.get("delivered", 0)
    online = sum(1 for o in cur if o["channel"] in ("web", "mobile"))
    channels: dict[str, float] = {}
    for o in cur:
        channels[o["channel"]] = round(channels.get(o["channel"], 0.0) + o["total"], 2)
    return {
        "days": days, "from": lo.isoformat(), "to": end.isoformat(),
        "stats": [
            {"key": "revenue", "title": "Revenue", "value": rev, "diff": diff(rev, prev_rev)},
            {"key": "orders", "title": "Orders", "value": len(cur),
             "diff": diff(len(cur), len(prev))},
            {"key": "aov", "title": "Average order", "value": round(aov, 2),
             "diff": diff(aov, prev_aov)},
        ],
        "rings": {
            "delivered": round(100 * delivered / len(every), 1) if every else 0.0,
            "online": round(100 * online / len(cur), 1) if cur else 0.0,
        },
        "daily": daily,
        "channels": [
            {"channel": k, "revenue": v}
            for k, v in sorted(channels.items(), key=lambda kv: (-kv[1], kv[0]))
        ],
        "status": [
            {"name": k, "value": v, "color": STATUS_COLORS[k]} for k, v in sorted(by_status.items())
        ],
        "top_products": store.top_products(lo, end),
        "latest": [o for o in reversed(every)][:5],
    }  # fmt: skip


def revenue_rows(ov: dict[str, Any]) -> list[dict[str, Any]]:
    """Chart rows may only hold the x key and the series: the daily order counts stay out."""
    return [{"date": d["date"], "revenue": d["revenue"]} for d in ov["daily"]]


def money(x: float) -> str:
    return f"{x:,.2f}"


def build(
    app: ui.Application | ui.AsyncApplication,
    path: Path | None = None,
    live_delay: float = LIVE_DELAY,
) -> dict[str, Any]:
    store = Store(path or Path(tempfile.mkdtemp(prefix="neutralino-dashboard-")) / "dash.db")
    state: dict[str, Any] = {"days": 30, "ov": None, "live_revenue": 0.0, "live_orders": 0}
    live_task: list[asyncio.Task[None]] = []

    def items() -> list[ui.blocks.StatItem]:
        ov = state["ov"]
        out: list[ui.blocks.StatItem] = []
        for s in ov["stats"]:
            value = s["value"] + (state["live_revenue"] if s["key"] == "revenue" else 0.0)
            out.append(
                ui.blocks.StatItem(
                    s["key"],
                    s["title"],
                    value,
                    delta=s["diff"],
                    decimals=0 if s["key"] == "orders" else 2,
                )
            )
        return out

    def refresh() -> None:
        ov = state["ov"] = overview(store, state["days"])
        stats.set_items(items())
        revenue.update(data=revenue_rows(ov))
        by_channel.update(data=ov["channels"])
        by_status.update(data=ov["status"])
        delivered_ring.update(
            sections=[{"value": ov["rings"]["delivered"], "color": "green"}],
            label=f"{ov['rings']['delivered']:.0f}%",
        )
        online_ring.update(
            sections=[{"value": ov["rings"]["online"], "color": "blue"}],
            label=f"{ov['rings']['online']:.0f}%",
        )
        top.update(
            data={
                "head": ["Product", "Units", "Revenue"],
                "body": [
                    [p["name"], str(p["units"]), money(p["revenue"])] for p in ov["top_products"]
                ],
            }
        )
        latest.clear()
        with latest:
            for o in ov["latest"]:
                ui.TimelineItem(
                    title=f"{o['number']} {o['status']}",
                    children=[
                        ui.Text(f"{o['day']}, {o['channel']}, {money(o['total'])}", size="xs")
                    ],
                )
        period_text.update(text=f"{ov['from']} to {ov['to']} ({ov['days']} days)")

    def set_days(ev: ui.ChangeEvent[str]) -> None:
        state["days"] = int(ev.value or 30)
        refresh()

    async def feed() -> None:
        rnd = random.Random(TODAY.toordinal())
        while True:
            await asyncio.sleep(live_delay)
            state["live_orders"] += 1
            state["live_revenue"] = round(
                state["live_revenue"] + rnd.choice([39.0, 79.9, 219.0, 12.0]), 2
            )
            stats.set_items(items())
            live_text.update(
                text=f"live: {state['live_orders']} orders, +{money(state['live_revenue'])} revenue"
            )

    async def toggle(ev: ui.Event) -> None:
        if live_task and not live_task[0].done():
            live_task[0].cancel()
            live_button.update(label="Start live orders")
            live_text.update(text=f"live: stopped after {state['live_orders']} orders")
            return
        state["live_revenue"], state["live_orders"] = 0.0, 0
        live_task[:] = [asyncio.ensure_future(feed())]
        live_button.update(label="Stop live orders")
        live_text.update(text="live: waiting for orders")

    def card(title: str, *body: ui.Component) -> ui.Paper:
        return ui.Paper(with_border=True, p="md", children=[ui.Title(title, order=5), *body])

    def show_section(ev: ui.blocks.NavigateEvent) -> None:
        for key, paper in cards.items():
            paper.update(visible=ev.value == "all" or SECTIONS[key] == ev.value)

    with (
        app.page("/"),
        ui.AppShell(
            header_height=60, navbar_width=200, navbar_breakpoint="xs", padding="md"
        ) as shell,
    ):
        with ui.detached():
            header = ui.Group(justify="space-between", p="sm")
            sidebar = ui.blocks.Sidebar(
                [ui.blocks.NavItem("all", "Overview", icon="dashboard"),
                 ui.blocks.NavItem("sales", "Sales", icon="chart-bar"),
                 ui.blocks.NavItem("orders", "Orders", icon="receipt")],
                active="all", on_navigate=show_section,
            )  # fmt: skip
        with header:
            ui.Title("Dashboard", order=3)
            period = ui.SegmentedControl(
                value="30",
                data=[{"value": "7", "label": "7 days"}, {"value": "30", "label": "30 days"},
                      {"value": "90", "label": "90 days"}],
                on_change=set_days,
            )  # fmt: skip
        shell.add(header, slot="header")
        shell.add(sidebar, slot="navbar")
        with ui.Stack(gap="md"):
            period_text = ui.Text("", size="xs", dimmed=True)
            state["ov"] = overview(store, state["days"])
            stats = ui.blocks.StatsGrid(items(), cols=3)
            with ui.Group(gap="xl"):
                delivered_ring = ui.RingProgress(
                    sections=[{"value": 0, "color": "green"}], label="0%", size=90, thickness=10
                )
                ui.Text("Delivered share of all orders", size="sm")
                online_ring = ui.RingProgress(
                    sections=[{"value": 0, "color": "blue"}], label="0%", size=90, thickness=10
                )
                ui.Text("Web and mobile share of sold orders", size="sm")
            revenue = ui.AreaChart(
                data=revenue_rows(state["ov"]), data_key="date", h=220,
                series=[{"name": "revenue", "color": "indigo.6"}],
            )  # fmt: skip
            by_channel = ui.BarChart(
                data=state["ov"]["channels"], data_key="channel", h=220,
                series=[{"name": "revenue", "color": "teal.6"}],
            )  # fmt: skip
            by_status = ui.DonutChart(
                data=state["ov"]["status"], with_tooltip=True, with_legend=True, size=150,
                styles={"marginTop": 24},
            )  # fmt: skip
            top = ui.Table(data={"head": ["Product", "Units", "Revenue"], "body": []}, striped=True)
            latest = ui.Timeline(bullet_size=12)
            live_button = ui.Button("Start live orders", variant="light", on_click=toggle)
            live_text = ui.Text("live: off", size="sm")
            cards = {
                "Revenue per day": card("Revenue per day", revenue),
                "Revenue by channel": card("Revenue by channel", by_channel),
                "Orders by status": card("Orders by status", by_status),
                "Top products": card("Top products", top),
                "Latest orders": card("Latest orders", latest),
                "Live orders": card("Live orders", live_button, live_text),
            }
            ui.blocks.DashboardGrid(list(cards.values()), spans=(8, 4, 4, 4, 4, 4))
            refresh()
    return {
        "store": store, "period": period, "period_text": period_text, "stats": stats,
        "revenue": revenue, "by_channel": by_channel, "by_status": by_status, "top": top,
        "latest": latest, "delivered": delivered_ring, "online": online_ring,
        "live": live_button, "live_text": live_text, "state": state, "sidebar": sidebar,
        "cards": cards,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Dashboard", width=1200, height=900, app_id="neutralino_workspace_dashboard",
        profile="restricted",
    )  # fmt: skip
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

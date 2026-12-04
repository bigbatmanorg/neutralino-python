"""Server-driven dashboard: validated schema widgets in real dashboard blocks.

The page layout is ``ui.blocks.DashboardGrid`` and the headline numbers are
``ui.blocks.StatsCard`` blocks updated from Python. The chart, table and
header widgets come from validated plain-data schemas (``ui.schema``) whose
``key``s let Python update them live. A widget type the application does not
know ("Gauge" from a newer server) is shown as a neutral placeholder instead
of failing the dashboard. The Refresh button is bound to a *registered*
action.

Run: ``uv run python examples/patterns/dynamic_dashboard.py``
"""

from __future__ import annotations

import math
from typing import Any

from neutralino import ui

HEADER: dict[str, Any] = {
    "type": "Group",
    "props": {"justify": "space-between"},
    "children": [
        {"type": "Title", "props": {"text": "Operations", "order": 2}},
        {
            "type": "Button",
            "props": {"label": "Refresh"},
            "key": "refresh",
            "on": {"click": "dashboard.refresh"},
        },
    ],
}

CHART: dict[str, Any] = {
    "type": "LineChart",
    "key": "cpu",
    "props": {
        "data_key": "t",
        "series": [{"name": "cpu", "color": "blue.6"}],
        "max_points": 60,
        "h": 200,
    },
}

UNKNOWN: dict[str, Any] = {"type": "Gauge", "props": {"value": 3}}  # not known to this app

TABLE: dict[str, Any] = {
    "type": "Table",
    "key": "top",
    "props": {"data": {"head": ["Service", "Latency ms"], "body": []}, "striped": True},
}

STATS = (("users", "Active users"), ("orders", "Orders today"), ("errors", "Errors"))


class Dashboard:
    def __init__(
        self,
        refs: dict[str, ui.Component],
        stats: dict[str, ui.blocks.StatsCard],
        grid: ui.blocks.DashboardGrid,
        placeholders: list[str],
    ) -> None:
        self.refs = refs  # keyed schema widgets: refresh, cpu, top
        self.stats = stats  # the StatsCard blocks: users, orders, errors
        self.grid = grid
        self.placeholders = placeholders
        self.tick = 0

    def refresh(self) -> None:
        """Live update of the keyed widgets (as a timer or a push would do)."""
        self.tick += 1
        t = self.tick
        refs = self.refs
        self.stats["users"].set_stats(value=1200 + 7 * t, delta=round(0.5 * t, 1))
        self.stats["orders"].set_stats(value=310 + t)
        self.stats["errors"].set_stats(value=t % 3)
        chart = refs["cpu"]
        assert isinstance(chart, ui.LineChart)
        chart.append({"t": t, "cpu": round(50 + 30 * math.sin(t / 3), 1)})
        refs["top"].update(
            data={"head": ["Service", "Latency ms"], "body": [["api", 40 + t], ["db", 12 + t % 5]]}
        )


def build() -> Dashboard:
    actions = ui.schema.Actions()
    holder: list[Dashboard] = []
    actions.add("dashboard.refresh", lambda: holder[0].refresh())
    refs: dict[str, ui.Component] = {}
    placeholders: list[str] = []

    def widget(spec: dict[str, Any]) -> ui.Component:
        tree = ui.schema.build(spec, actions=actions, unknown="placeholder")
        refs.update(tree.refs)
        placeholders.extend(tree.placeholders)
        return tree.root

    with ui.Stack():
        widget(HEADER)
        cards = {
            key: ui.blocks.StatsCard(title=label, value=0, caption="live") for key, label in STATS
        }
        grid = ui.blocks.DashboardGrid(
            [*cards.values(), widget(CHART), widget(UNKNOWN), widget(TABLE)],
            spans=(4, 4, 4, 8, 4, 12),
        )
    holder.append(Dashboard(refs, cards, grid, placeholders))
    return holder[0]


def main() -> None:
    app = ui.Application(title="Dynamic dashboard", width=1100, height=800)
    with app.page("/"):
        build()
    app.run()


if __name__ == "__main__":
    main()

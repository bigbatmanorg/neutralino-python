# Project dashboard: an AppShell with a sidebar, stat cards, charts, rings and a live order feed

A `neutralino.ui` app. The page is a `ui.AppShell`: the header holds the title and the
period (7, 30, 90 days), the navbar a `ui.blocks.Sidebar` whose sections (Overview, Sales,
Orders) choose the cards of a `ui.blocks.DashboardGrid`. Python computes every number from a
synthetic SQLite file of orders (200 days up to a fixed "today", 2026-12-04): a
`ui.blocks.StatsGrid` with the change against the previous period, rings, an area chart, a
bar chart, a donut chart, top products and the latest orders. "Start live orders" runs an
asyncio task that adds simulated orders to the Revenue card until "Stop live orders". Pure
Python, no Node.js.

## Run

```sh
neutralino runtime install        # once: the pinned Neutralino runtime
python app.py
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

## Expected output

A window titled `Dashboard`: the sidebar (`Overview`, `Sales`, `Orders`), the period
control, the stat cards and the cards `Revenue per day`, `Revenue by channel`,
`Orders by status`, `Top products`, `Latest orders` and `Live orders`. "Sales" shows only
the revenue, channel and product cards; "Orders" only the status, latest and live cards.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (window, shell,
sidebar and cards). Behaviour: `tests/ui/test_workspace_b_native.py`,
`tests/unit/test_workspace_b.py`.

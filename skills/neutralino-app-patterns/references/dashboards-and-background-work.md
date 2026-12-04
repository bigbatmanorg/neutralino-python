# Dashboards and background work

## Dashboards

- Python computes every number; the page only formats it. the packaged `dashboard` example aggregates
  the chosen period, compares it with the previous period of equal length and returns series, splits and
  top rows.
- Building blocks: `ui.blocks.StatsGrid([ui.blocks.StatItem(key, label, value, delta=...)], cols=3)`,
  `ui.LineChart`/`BarChart`/`DonutChart` (`data`, `data_key`, `series`), `ui.DataTable`, `ui.blocks.DashboardGrid`,
  `ui.blocks.InfoCard`. Update by assigning new data (`chart.update(data=new_rows)`), batch several updates with
  `with app.batch():` so the page gets one patch.
- Schema-driven dashboards (widgets as validated data): `examples/patterns/dynamic_dashboard.py`.
- A period filter is a `ui.SegmentedControl` or `ui.blocks.FilterPanel`; recompute in its handler.

## Background work in a UI app

| Work | Where it runs |
|---|---|
| Blocking CPU or I/O | sync handler (worker thread) or `asyncio.to_thread` |
| Long task with progress/cancel | worker thread polling a cancel flag, reporting to a `ui.Progress`; `ui.current_window().notify(...)` at the end (`patterns/long_tasks.py`) |
| Periodic push | asyncio task started from an async handler; `State.set(...)` patches bound components; keep the task and cancel it in `dispose()` (`patterns/python_push.py`) |
| Native events to pages | `await app.events.broadcast("reading", {...})`; add `events.broadcast` to the allow list |
| Recurring jobs | one scheduler task, next due time from the previous due time, skip and count missed runs, jobs never overlap themselves (`patterns/scheduled_jobs.py`) |

```python
import asyncio

from neutralino import ui

reading: ui.State[int] = ui.State(0)


async def pump(app: ui.AsyncApplication) -> None:
    for n in range(1, 21):
        reading.set(n)  # patches every bound component
        await app.events.broadcast("reading", {"n": n})  # needs native route events.broadcast
        await asyncio.sleep(0.05)
```

Source: `examples/patterns/python_push.py` (also shows `dispose()` and `Window.notify`).
`ui.AsyncApplication(..., profile="custom", native_allow_list=["events.broadcast"])` is what that example uses.

## Several windows

`app.window("/route", title=..., width=..., height=...)` opens another window (`Window`); component trees are
per window. Keep the shared data in Python (a `ui.State` or your own store) and push it to every window
(`examples/patterns/multi_window_sync.py`, `examples/multi_window`). `ui.current_window()` inside a handler is
the window that caused it.

## Pitfalls

- Starting an asyncio task from a sync handler: it has no running loop; make the handler async.
- Forgetting to cancel the task when the window closes leaves a loop spinning; follow the `dispose()` pattern.
- Cooperative cancel only: check the flag between steps; a blocking call cannot be interrupted.
- Progress is advisory and coalesced to 10 per second; do not use it as a log.

---
name: neutralino-app-patterns
description: Proven application patterns for neutralino-python apps - paged data tables, CRUD with forms, dashboards with live updates, background and long tasks, scheduled jobs, persistence and settings, multi-window state. Use it when building a real app screen and you want the tested shape and a runnable example to start from.
---

# neutralino-app-patterns

Every pattern below exists as a tested example. Prefer exporting and adapting one to writing from
scratch.

```bash
neutralino examples list
neutralino examples export <name> ./my-app        # copies the folder; never overwrites without --force
```

Names such as `settings`, `crud`, `file-manager`, `monitor`, `editor`, `dashboard`, `hybrid`, `react`,
`vanilla`, `updater` are the packaged examples of this version family; `examples list` is the
authority for the installed version. Paths written `examples/patterns/*.py`, `examples/native/*.py`,
`examples/workspace/<name>/app.py` and `examples/monitor` below are in the framework's source repository
only (the wheel does not ship them); with only the wheel, use the packaged example named next to them or the
snippet shown here.

## Choose the pattern

| Screen | Pattern | Example (repository path) |
|---|---|---|
| Thousands of rows, search, sort, edit, delete | `ui.DataTable(provider=...)` with a Python paging function | `examples/patterns/sqlite.py`, `dynamic_table.py` |
| Add/edit record | `ui.Form` + validators; table `refresh()` after a write | `examples/workspace/customers/app.py`, `orders`, `tasks` |
| Settings | validated form or `ui.blocks.SettingsPanel`; atomic JSON | the packaged `settings` example, `patterns/settings_page.py`, `persistence.py` |
| Dashboard | `ui.blocks.StatsGrid`, charts, period filter; Python computes every number | the packaged `dashboard` example, `patterns/dynamic_dashboard.py` |
| Long task with cancel | worker thread + `ctx.progress`, or an async task + `ui.Progress` | `patterns/long_tasks.py`, `streaming.py` |
| Python pushes updates | `ui.State.bind` plus `app.events.broadcast` from an asyncio task | `patterns/python_push.py` |
| Recurring jobs | one asyncio scheduler, per-job outcome | `patterns/scheduled_jobs.py` |
| Several windows | Python owns the state, pushes to every window | `patterns/multi_window_sync.py` |
| Optimistic UI | change first, ask Python, roll back on failure | `patterns/optimistic_updates.py` |
| Files and folders | native dialogs or file-drop with checked paths | the packaged `file-manager` example, `patterns/file_drop.py` |
| Interactive shell or console | `ui.blocks.TerminalPanel` + `neutralino.process.TerminalSession`, started by the app on a user action | docs `terminal.md` |
| Run a program, show its output | `ui.blocks.ProcessOutput` + `neutralino.process.ProcessSession` (argv list, explicit `cwd`) | docs `terminal.md` |
| Read an SSE/NDJSON API (LLM tokens, feeds) | `neutralino.streaming.SSEClient` (`[streaming]` extra), limits and timeouts by default; to the page: `@app.expose(stream=True)` + `relay_events` | docs `streaming.md` |
| Show a growing answer or transcript | `ui.StreamingMarkdown` / `ui.StreamingText`: `append(delta)`, `finish()`, `fail(msg)`, `reset()`; lossless up to `max_chars` | `patterns/streaming_chat.py` |
| Rolling log with filters | `ui.LogViewer`: `log()`, `attach(ProcessSession)`, `redact()`; lossy, shows the dropped count | docs `streaming.md` |

## Minimal paged table with a provider

```python
from neutralino import ui

ROWS = [{"id": i, "name": f"Item {i}", "qty": i % 7} for i in range(1, 5001)]


def page(q: ui.TableQuery) -> ui.TablePage:
    rows = [r for r in ROWS if not q.search or q.search.lower() in r["name"].lower()]
    if q.sort in ("id", "name", "qty"):  # whitelist: never put q.sort into SQL or getattr
        rows.sort(key=lambda r: r[q.sort], reverse=q.direction == "desc")
    limit = max(1, min(q.limit, 200))
    return ui.TablePage(rows=rows[q.offset : q.offset + limit], total=len(rows))


app = ui.Application(title="Items", profile="restricted")
with app.page("/"):
    columns = [
        ui.Column("id", "ID", kind="number", sortable=True),
        ui.Column("name", "Name", sortable=True),
        ui.Column("qty", "Qty", kind="number", sortable=True),
    ]
    table = ui.DataTable(
        columns=[c.to_json() for c in columns], provider=page, page_size=25, searchable=True
    )

if __name__ == "__main__":
    app.run()
```

Adapted from `examples/patterns/sqlite.py` (`Store.page`): only the visible page travels to the window;
the provider runs in Python and caps `limit`. After a write call `table.refresh()`.

## Rules that every pattern follows

- **Python owns the data.** The page reflects it. Validate again in Python (submit snapshot, table edit,
  row action); client checks are advisory. Browser `localStorage` is a cache at best.
- **Persist atomically.** `app.settings` (JSON, atomic write) or `State.persist(app.settings, key,
  decode=...)`; a corrupt file is renamed aside and defaults are used. For a database use the standard
  library (`sqlite3`) behind a lock, one connection per owner; keep the file under `app.paths.data_dir`.
- **Never block the loop.** Sync handlers already run on worker threads; in async code use
  `asyncio.to_thread` for blocking work. Start background tasks from an async handler so they get the
  running loop; keep a handle, cancel and `gather` it in a `dispose()`.
- **Bound everything.** Cap page sizes, list lengths, upload sizes; whitelist sort columns and edit fields.
- **Confirm destructive actions** with `RowAction(confirm="Delete {name}?")` or `ui.current_window().confirm(...)`.
- **Errors.** Show a short sanitised message in the UI; log the detail. Map error codes in one place
  (`patterns/errors_timeouts.py`). Native errors are `NativeError` with `.code`.
- **Permissions.** List only the routes the screen uses (`ROUTES` in each `examples/native/*.py`).

## Pitfalls

- Reading `input.value` in a button handler for a debounced input returns the committed value, not the
  draft; use a `ui.Form` submit (CRUD) or `await input.fetch_value()`.
- Updating a table by mutating `rows` in place does nothing; assign a new list or call `refresh()`.
- Row keys must be unique and stable (`row_key`), or selection and row actions hit the wrong row.
- Scheduling with `sleep(interval)` drifts; compute the next due time from the previous due time.
- Several windows: component trees are per window; keep shared data in Python (a `ui.State`) and push it to each window.
- Terminals: `ui.Terminal` never starts a program; the app starts a session and calls `attach_session`. A shell
  is trusted execution with the user's rights; never feed it untrusted input. `write()` returns `False` when the
  page is behind (use `await write_async()`); on Windows `TerminalSession` needs `neutralino-python[terminal]`.

## References

- [references/tables-and-crud.md](references/tables-and-crud.md): provider contract, columns, row actions, edit flow, forms.
- [references/dashboards-and-background-work.md](references/dashboards-and-background-work.md): stats, charts, live updates, tasks, schedulers, multi-window.
- [references/storage-and-settings.md](references/storage-and-settings.md): settings file, `State.persist`, native storage, app directories, SQLite.
- [references/terminal-and-processes.md](references/terminal-and-processes.md): Terminal, TerminalPanel, ProcessOutput, sessions; which one loses nothing.
- [references/streaming-and-logs.md](references/streaming-and-logs.md): SSE/NDJSON clients, reconnecting, StreamingMarkdown, LogViewer.

Starting from scratch? `neutralino templates list` shows working app templates for most of these
patterns (dashboard, crud-sqlite, monitoring, ai-chat, terminal-console, ...).

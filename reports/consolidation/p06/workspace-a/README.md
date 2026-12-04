# P06.03 workspace reference apps A (calendar, tasks, documents, inbox, customers)

Environment: Linux, private Xvfb for the GUI shots, stock Neutralino runtime, `profile="restricted"`.
Apps: `examples/workspace/{calendar,tasks,documents,inbox,customers}/app.py` (stdlib sqlite3, seeded, no network).
Tests: `tests/ui/test_workspace_a_native.py` (5 native), `tests/unit/test_workspace_a.py` (6 unit).

| Log | Command | Result |
|---|---|---|
| pytest.log | `nice -n 10 uv run pytest -q -p no:cacheprovider` on both files | 11 passed, 0 failed, 41 s |
| ruff-check.log / ruff-format.log | `ruff check`, `ruff format` on own paths | clean |
| pyright.log | `uv run pyright` (strict) on own paths | 0 errors |
| close_coverage.log / coverage-grep.log | `close_coverage.py --phases P06` (no --write) | gaps 0; no GAP line for the five rows |

Screens (`screens/`, all read): calendar, calendar-conflict, tasks, documents-files, documents-editor, inbox,
customers, customers-drawer. Finding: the calendar week grid was clipped at 760 px; fixed with a 08:00-18:00
range and an 880 px window (the existing native test still passes). No other layout findings.

## Limitations (Python API / scope cap)
- Tasks: DragDropList is a single sortable list, no cross-column drag and no item-click event; status changes use the
  edit drawer, tasks open through the "Edit task" picker. Avatar/Progress cards reduced to text; Tour progress not recorded.
- Documents: Gallery/Carousel/Lightbox tab omitted (scope cap). Uploads are chunked inside UploadPanel, not through Python-visible begin/chunk/finish calls.
- Customers: DataTable has no `page` prop; a filter change keeps the page number unless the new total ends before it (the renderer then moves to the last page; fixed by the lead, `tests/ui/test_tables_native.py`). No native save dialog under the restricted profile; CSV goes to `<db dir>/exports`. TagsInput replaced by MultiSelect.
- Inbox: native desktop-notification switch omitted (needs a native route); live messages use a worker thread and an in-window notify.
- Calendar: ResourcesSchedule, MiniCalendar busy-day dots and series editing beyond deleting one occurrence/all not built; rooms are Header tabs.

## Deviation
Apps were written before their native tests (not strictly test-first); each test was then written against observable state.

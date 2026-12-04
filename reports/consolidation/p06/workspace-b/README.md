# P06.03 workspace reference apps (orders, dashboard, reports, settings, system): evidence

Environment: Linux, private Xvfb, pinned Neutralino runtime, run serially under `nice -n 10`.
Apps: `examples/workspace/{orders,dashboard,reports,settings,system}/app.py` (one file each, no helper
modules). Tests: `tests/ui/test_workspace_b_native.py` (5 native, one per app) and
`tests/unit/test_workspace_b.py` (12 unit tests of the pure logic).

| Log | Command | Result |
| --- | --- | --- |
| `pytest.log` | `pytest -q tests/ui/test_workspace_b_native.py tests/unit/test_workspace_b.py` | 17 passed (5 native, 12 unit); also 3 consecutive full passes after fixing one test race |
| `ruff-check.log`, `ruff-format.log`, `pyright.log` | ruff check, ruff format --check, pyright (strict) | clean, 0 errors |
| `close-coverage.log` | `tools/close_coverage.py --phases P06` (no `--write`) | `gaps 0`; no line mentions the five rows |

What each native test drives (real window, observable effects):
- orders: status filter with counts, row click shows a Timeline, confirmed Advance/Cancel, a refused
  transition (shipped -> cancelled) leaves the sqlite row unchanged, new order with field errors (customer
  inactive, stock), live pricing, created row, stock and history in sqlite.
- dashboard: period switch re-queries Python; cards equal sqlite sums; chart points; live orders add to the
  Revenue card and stop on request; nothing written to the database.
- reports: category/channel/period filters, charts and tables follow, SplitPane resized by keyboard, CSV export
  through the (stubbed zenity) save dialog written by Python, cancel writes nothing, unwritable path reported.
- settings: all five tabs; field errors, atomic JSON persistence (re-read by a second `Settings`), password
  change checks, notification switch saved, accent colour validation, all-or-nothing config, reset behind a confirm.
- system: runtime facts incl. native pid, live samples with bounded history, pause stops them, job run saved to
  `last-run.json`, cancel leaves it untouched, validated log writes and the level filter.

Screens (`screens/`, each read): `orders.png` (filter counts, table, history timeline, new-order form),
`dashboard.png`, `reports.png`, `settings.png` (profile tab), `system.png`.
Findings fixed: dashboard donut had no legend and overlapped its card title (legend + size + margin; tests assert
the legend is on and names the slices); reports donut legend was cut off by the split height (raised to 760);
the first orders screenshot showed no timeline items, which was the capture racing the patch (confirmed from the
DOM: 211 px tall), so the shot waits for the item text.

## Limitations (reference features not rebuilt)
Scope cap, not missing API unless said:
- orders: the Stepper wizard and the async Autocomplete customer search are replaced by one form with a Select
  (`ui.Stepper` and `ui.Autocomplete` exist; not needed for the acceptance), no Drawer (history is shown below
  the table), no refund action.
- dashboard: no `DatePickerInput` range, no per-card Sparkline (both exist in `neutralino.ui`); the live feed is
  an asyncio task, not a stream; no cross-section navigation (single-app example).
- reports: five chart types (line, bar, donut, radar, funnel) instead of 12; no Print button (interactive native
  dialog, already covered by `examples/native/print_snapshot.py`).
- settings: appearance is stored, not applied to the running theme; PasswordStrength meter is a Progress bar plus
  checklist (no dedicated component in `neutralino.ui`).
- system: no "registered backends" list and no 404/500 error-page blocks (a registry and shell navigation that a
  standalone example does not have); the live sampler starts from the page's first environment report
  (`Window.on_environment_change`) because there is no page-mounted hook.
- Not verified: Windows and macOS; layouts at other window sizes; a real desktop save dialog (the zenity stub plays
  the user, as in the native examples).

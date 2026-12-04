# P06.03 pattern examples and P06.02 call helpers: evidence

Environment: Linux, private Xvfb, pinned Neutralino runtime, Node 22.23, run serially under `nice -n 10`.

| Log | Command | Result |
| --- | --- | --- |
| `pytest.log` | `pytest -n 4 tests/ui/test_patterns_p06_native.py tests/frontend/test_react_calls.py` | 17 passed (16 native, 1 Node wrapper) |
| `node-calls.log` | `node --test src/calls.test.ts` (examples/react/frontend) | 11 passed |
| `react-typecheck.log` | `npm run typecheck` (examples/react/frontend) | exit 0 |
| `ruff-check.log`, `ruff-format.log`, `pyright.log` | ruff check, ruff format --check, pyright | clean, 0 errors |
| `close-coverage.log` | `tools/close_coverage.py --phases P06` (no `--write`) | no `GAP patterns` line |

Screens (`screens/`, read and checked): `sqlite.png` (table, form, count, no clutter), `settings_page.png`
(grouped switches, field error shown), `navigation.png` (icons, badge, active link, menu button).
An earlier colour-quantised capture hid the navigation icons; the DOM check and a full-colour capture show them.

Not verified: a real desktop file drop (`filesDropped` is emulated through `events.broadcast`);
updater installs only into an isolated copy; React example not rebuilt with `vite build` here.

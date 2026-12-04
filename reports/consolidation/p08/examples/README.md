# P08.04 example applications: evidence

Date 2026-12-04, Linux x86_64 (Debian 13), CPython 3.13 venv from the freshly built wheel,
pinned runtime on a private Xvfb; the updater target is CPython 3.12.

## Requirement map (spec 19)

| # | Requirement | Packaged as (`examples/packaged.txt`) | New or reused |
|---|---|---|---|
| 1 | settings with validation, theme, persistence | `workspace/settings` → `settings` | reused; `python app.py settings.json` persists to a file |
| 2 | multi-window file manager | `file_manager` → `file-manager` | extended: "Open folder in new window" (`app.windows.create`) |
| 3 | SQLite CRUD, editable/filterable/virtualized table | `crud` | new (ported from `examples/patterns/sqlite.py`) |
| 4 | system monitor: charts, progress, cancellation | `workspace/system` → `monitor` | reused |
| 5 | document, code and Markdown editor | `editor` | new |
| 6 | dashboard with shell and blocks | `workspace/dashboard` → `dashboard` | extended: `AppShell` + `blocks.Sidebar` |
| 7 | hybrid custom JS + compiled React adapter | `hybrid` | new (from the hybrid template) |
| 8 | independent React and vanilla frontends | `react` → `react`, `long_task` → `vanilla` | reused; React bridge script works from an export |
| 9 | auto-updater, public/private source, managed install with a compiled dependency, rollback | `updater` | new |

## Logs (one per command)

| Log | Command | Result |
|---|---|---|
| `pytest-examples.log` | `EXAMPLES_SCREENS_DIR=... nice -n 10 uv run pytest -v tests/integration/test_examples_installed.py` | 10 passed (lead re-run after the fixes below; React builds offline from the machine's npm cache) |
| `pytest-updater.log` | `nice -n 10 uv run pytest tests/integration/test_example_updater.py` | 4 passed (lead re-run after 538b4b8): GitHub public/private sources, wheel release licences, install/update/rollback from the wheel |
| `pytest-affected.log` | existing tests that use the changed examples (`tests/e2e/test_examples.py`, `test_example_react.py`, `tests/frontend/test_react_calls.py`, `test_types.py`, `tests/ui/test_workspace_b_native.py`, `test_p00_native.py`, `test_patterns_native.py`, `tests/unit/test_workspace_b.py`, `test_generate_docs.py`, `test_rpc.py`), `-n 4` | 170 passed |
| `lint.log` | `ruff format --check`, `ruff check`, `pyright` on the changed files | clean, 0 errors |
| `generate-docs-check.log` | `uv run python tools/generate_docs.py --check` | up to date |

## Screens (`screens/`, from the installed wheel, all read)

`settings`, `crud`, `monitor`, `editor`, `dashboard`, `hybrid`, `file-manager` (the
second window, `docs`), `vanilla`. Found and fixed during the check: the file
manager's new-window button was below the 600 px window (now 720), the hybrid reset
button stretched across the card (now beside the counter), early screenshots showed
the page before it painted (the harness waits 2 s before each evidence shot only).
`updater.png` (lead, read): after the broken 3.0.0 the app runs 2.0.0 again, NumPy answers, the notes file from 1.0.0 is unchanged; the long data path scrolls inside its code box.

## Framework gap (found here; fixed by the lead in 538b4b8)

From a wheel install, `neutralino.devtools._license_files("neutralino-python")` picks up
every file of the installed package whose name starts with LICENSE/LICENCE (the
bundled renderer notices under `_data/renderer/LICENSES/`), keyed by base name. A
managed release therefore holds `licenses/neutralino-python.LICENSE` (Babel's licence,
not the project's) and `licenses/neutralino-python.license`; the updater's archive
check compares names case-insensitively and refuses the release: `update check failed:
duplicate member 'licenses/neutralino-python.license'`. Any managed release built
with a pip-installed toolkit cannot be staged; editable checkouts are not affected,
which is why `tests/e2e/test_managed_updates_e2e.py` passes. Shown by
`test_wheel_release_licenses` (strict xfail) and the full updater flow
(`test_updater_example_install_update_rollback`, strict xfail). The full flow (install
1.0.0, stage and confirm 2.0.0, broken 3.0.0 exits 3, rollback to 2.0.0, 3.0.0
quarantined, `notes.txt` unchanged) was run by hand from the editable checkout only.
Fix: licence files are taken only from a distribution's `.dist-info`; the xfail markers
are removed and both tests pass from the installed wheel.

Tooling gap (fixed in 220006b): `tools/generate_docs.py` copied git-ignored files from an
example folder, so `tests/e2e/test_example_react.py` (which writes `src/bridge/` and
`public/neutralino.js`) made `--check` report drift. It now packages only files git
does not ignore.

Test gaps (fixed by the lead): the React wheel test ran npm with the private HOME's empty
cache (now `npm_config_cache` is the machine's cache, still offline), and the window
check passed titles to `xdotool search` as a regex, so "React + Python" never matched
(titles are now escaped, also in `tests/integration/test_explorer_install.py`).

## Wheel size

The examples add 78 wheel entries, 106,675 bytes compressed (about 556 KiB unpacked).
Measured from the entries under `neutralino/_data/examples/`. Comparing whole wheels
does not work here: the HEAD wheel built from `git archive` lacks the git-ignored
renderer build.

## Limitations

Linux x86_64 only. The updater targets CPython 3.12 and needs the network once, to
download NumPy. The React example and the hybrid widget source need Node to rebuild;
the hybrid example ships its compiled bundle. The React wheel test needs the pinned
npm packages in the machine's npm cache (`npm ci --offline`); it builds and runs the
exported React example from the wheel. CPU sampling in `monitor` reads `/proc`. Windows was
not checked.

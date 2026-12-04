# P06.01 / P06.05 Explorer: evidence

Date 2026-12-04, Linux x86_64 (Debian 13), Python 3.13, pinned runtime under the
harness's private Xvfb. Catalogue generated from commit ccb9879 inputs.

## What was built
- `tools/generate_catalogue.py` (write / `--check`): `contracts/ui/showcase-coverage.json`
  + `contracts/ui/blocks.json` + `src/neutralino/_data/ui/contracts.json` →
  `src/neutralino/_data/explorer/catalogue.json` (449 rows, statuses copied as recorded,
  components with props/events/slots/examples, block variant per row, related rows,
  limitations = exclusion reason + freeze notes) and `sources/` (only the example files
  rows reference, plus same-named companions such as `python_calls_page.mjs`). A
  referenced example that does not exist yet is marked `missing` (26 rows at ccb9879:
  workspace applications and a few patterns), never faked.
- `src/neutralino/_data/explorer/app.py` (+ `explorer_previews.py`, block samples):
  public `neutralino.ui` only, `profile="restricted"`. Routes `/`, `/group/<g>`,
  `/entry/<id>` (457). Pages are built on first visit; only the 6 most recent routes
  keep their content (the window limit is 20 000 components; visiting all routes without
  this exceeded it, found by the unit walk). Search = `ui.Spotlight(filter="python")`.
  "Run example" copies the packaged source to a temporary directory and starts
  `sys.executable <copy>` in its own session; Stop ends the process group and removes
  the copy; the Explorer stops all on exit.

## Commands and results (one log each)
| Log | Command | Result |
|---|---|---|
| generate-catalogue-check.log | `uv run python tools/generate_catalogue.py --check` | up to date |
| pytest-unit.log | `nice -n 10 uv run pytest -q -n 4 tests/unit/test_catalogue.py tests/unit/test_explorer_app.py` | 251 passed |
| pytest-native.log | `nice -n 10 uv run pytest -q tests/ui/test_explorer_native.py` | 6 passed (all-route smoke 457 routes, ~82 s) |
| pytest-native-n4.log | same with `-n 4` (load) | 6 passed |
| pytest-install.log | `nice -n 10 uv run pytest -q tests/integration/test_explorer_install.py` | 1 passed (wheel → offline venv, no Node, 457 routes, `neutralino explorer` window, ~82 s) |
| ruff.log | `uv run ruff check . && uv run ruff format --check .` | clean |
| pyright.log | `nice -n 10 uv run pyright` | 0 errors |
| wheel-size.log | wheel built with `uv build --wheel`, sizes read from the zip | `_data/explorer` 260 KB compressed (10.3 % of 2.53 MB), 1.55 MB installed |

## GUI check (screens/, read one by one)
home, component entry (`core.buttons.action-icon`), native-example entry
(`native.app.broadcast`), search (Spotlight, query "button"); also checked during work:
group page, block entry (`navbar-search`). Findings, each fixed with a test:
1. Component rows without an example file showed "No standalone example file" under
   Python source; they now show the Python that builds the preview from the contract
   examples (`test_component_and_block_previews_render_real_components`; unit test checks
   the generated code builds the same tree for every contract example).
2. A related link clicked at the bottom of a long entry opened the next entry scrolled to
   the old offset, title hidden; navigation now scrolls the new page to its top
   (`test_related_link_opens_the_entry_at_its_top`, failed before the fix).

## Not verified / limitations
- Windows and macOS not run; page-initiated back/forward keeps the browser's scroll.
- Native-example, pattern and workspace rows have no in-Explorer preview by design: they
  run as their own process ("Run example"); Run example was exercised with
  `native.app.broadcast` only.
- Copies under `sources/` are linted and type-checked as part of `src/` (they pass today).

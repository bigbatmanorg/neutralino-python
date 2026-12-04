# P05 assets evidence (P05.01, P05.02, P05.03, P05.05)

Branch `p05-assets` (worktree `wt/assets`), Linux, Python 3.13 (uv), Node 22.23.5 /
npm 10.9.9 (maintainer build only), pinned Neutralino runtime v6.11.0, WebKitGTK
under a private Xvfb (tests/support/native.py). One log per command below; each
log starts with the command, date and commit and ends with `# exit: N`.

| Log | Command | Exit | Result |
|---|---|---|---|
| 01-build-assets-check | `uv run python tools/build_assets.py --check` | 0 | 194 files, 140 bundled packages with allowed licences |
| 02-ruff-check | `uv run ruff check .` | 0 | clean |
| 03-ruff-format | `uv run ruff format --check .` | 0 | 340 files formatted |
| 04-pyright | `uv run pyright` | 0 | 0 errors |
| 05-pytest-unit | `nice -n 10 uv run pytest -q -p no:cacheprovider tests/unit` | 0 | 3239 passed, 1 skipped (Windows-only) |
| 06-native-p05 | adapters, hybrid, custom frontend, installed wheel+sdist, packaging, CLI wheel, blocks interactive | 0 | 13 passed |
| 07-frontend-p05 | typed consumer, reproducible build, bridge types, react template widget | 0 | 4 passed |
| 08-examples-unchanged | `tests/e2e/test_examples.py tests/e2e/test_example_react.py` (npm offline) | 0 | 14 passed, 1 skipped (react dist not yet built at that point) |
| 09-react-main-as-written | the skipped test after the React build | 0 | 1 passed |
| 10-adapters-native-rerun | second run of the adapters native test | 0 | 1 passed |
| 11-uv-build | `uv build` (wheel + sdist) | 0 | |
| 12-wheel-listing / 13-sdist-listing | renderer files in each artifact, sha256 | 0 | both carry `_data/renderer` incl. `LICENSES/` and `manifest.json` |
| 14-licence-summary | licence manifest summary | 0 | 140 entries: MIT 125, ISC 9, BSD-3-Clause 3, 0BSD 1, MIT AND ISC AND BSD-3-Clause 1, (MPL-2.0 OR Apache-2.0) 1 |

Tests and what they prove:

* `tests/unit/ui/test_ui_asset_paths.py` (15): relative paths from the app dir,
  not the cwd; `..`, absolute outside, symlink escape, package files, missing
  files and symlink loops refused; `asset_roots`; HtmlFile same rules.
* `tests/unit/ui/test_ui_custom_events.py`: custom event name/JSON/256 KiB
  bounds; `error` reports reach component `on_error` or app `on_error`
  (`ui.CustomComponentError`); malformed reports rejected.
* `tests/unit/test_licences.py`, `tests/unit/test_build_assets_check.py`: SPDX
  allow list, licence manifest complete and integrity-listed, failures on a
  disallowed licence / missing text / unattributed module; `--check` fails on
  modified, missing, unexpected files and stale sources.
* `tests/ui/test_custom_adapters_native.py`: app-owned plain JS adapters and a
  compiled React component (hooks, Mantine theme, onCommand) on the real
  runtime; mount/update/command/render/factory/unregistered errors contained
  and delivered to Python; bounded emit; dispose on route change and reload.
* `tests/e2e/test_custom_frontend_bridge.py`: a framework-shaped page using
  only `python-bridge.mjs` with the unchanged SDK: invoke, stream, error code,
  Python -> page call.
* `tests/frontend/test_bridge_consumer_types.py`: TS consumer type-checks
  with pinned tsc 7.0.2; a wrong type is rejected.
* `tests/integration/test_assets_install.py` [wheel, sdist]: install offline
  (`unshare -rn`, uv cache) with no Node on PATH, renderer files verified
  against manifest, licence texts present, app with its own CSS/JS/React/
  HtmlFile/asset works, unsafe paths refused, installed package unchanged.
* `tests/frontend/test_renderer_reproducible.py`: two fresh builds have
  identical manifests equal to the packaged one.

Accepted risk recorded: maintenance/issues.json LIC-002 (four MIT packages
without a shipped licence file; supplement texts to be compared with upstream
before a public release).

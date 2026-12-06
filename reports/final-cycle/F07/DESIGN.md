# F07 — distribution consolidation: design (Linux only)

Date: 2026-12-06. Spec: `final-cycle/specs/03-generator-packaging.md` ("Packaging
consolidation"). Owner decision 2026-12-06: Windows and macOS deferred; Windows-only items
(Windows terminal portable build, Windows portable updater) are recorded as deferred, not
implemented or tested here. F00 decision kept: the source-collecting portable and managed
builders stay; `vendor-abi/<tag>` exists (`tests/unit/test_vendor_abi.py`).

Measured before the design: `tools/build_dist.py --no-npm-ci` builds, verifies and sums the
wheel and sdist in about 5 s; two runs give identical `SHA256SUMS`.

## F07-01 Installed wheel metadata and resources (A-F07-01)

Exists:
- Package-local `_app_metadata.json` + `assets/`, version from the distribution
  (`tests/unit/test_installed_package.py`, simulated site-packages).
- Real `uv build` + fresh venv + console script, but only `init --uv` and with PyPI
  (`tests/e2e/test_uv_project_e2e.py`, marked `network`).
- SDK wheel offline CLI (`tests/unit/test_cli_wheel.py`), installed Explorer offline
  (`tests/integration/test_explorer_install.py`).

Gap (Linux): no offline run of a generated project's *own* wheel; nothing proves "one
version, one entry, no design runtime"; the Designer was never launched from an installed
wheel (F03 review item 5).

Change (tests only, `tests/ui/test_distribution_native.py`; SDK wheel from
`tools/build_dist.py` into a temp dir, installed with `unshare -rn` from the uv cache):
1. A `designer`-template project (it has `design/`) is built with `uv build` offline, its
   wheel installed with the SDK wheel in a fresh venv outside the checkout. The wheel holds
   the package only (no `design/`, no `.neutralino/`, no tests), exactly one console
   script, `importlib.metadata.version` equals `META.version`; importing the app loads no
   `neutralino.development`, `neutralino.designer` or `neutralino.mcp` module; the console
   script, started offline from an empty directory, opens the window and stops on SIGINT.
2. `neutralino designer` from the installed SDK wheel, private Xvfb, test HOME/XDG, no
   Node on PATH, offline: the window opens, SIGINT closes it, exit clean.
3. F03 deferral: the Designer's actual preview (`AppRun(interpreter="uv")`, a JobManager
   `run` job) starts `uv run --project ROOT app.py` for a generated project offline (SDK
   from this checkout through a test-only `[tool.uv.sources]` path, packages from the uv
   cache); the app window of the child's process group appears, a screenshot is taken, stop
   ends the whole group.

## F07-02 Portable target-wheel payload (A-F07-02)

Exists: `manifest.json` with distributions, licence files, versions, exclusions and
`checksums.txt` (`tests/unit/test_build_packaging.py::test_portable_build_of_each_template`,
`verify_checksums`); per-ABI payloads with RECORD/licence checks (`test_vendor_abi.py`);
compiled `--vendor` refused.

Gap (Linux): `_vendor_packages` copies the whole installed `neutralino` package into
`vendor/`, so every portable and managed build ships the development payload: Designer
(`_data/designer`, `designer/`), Explorer, docs, examples, skills, templates,
`development/`, `mcp/`, `cli.py` — about 12 of the 27 MB. The spec requires a runtime-only
payload with the actual exclusions recorded. A design project also ships its `design/`
folder although the generated code never reads it.

Change (`src/neutralino/development/packaging.py`):
- One list `_SDK_DEV_PAYLOAD` of paths below `neutralino/` left out of `vendor/`; the
  manifest gets `"sdk_excluded"` (path + reason "development"). The renderer, `frontend/`,
  `ui/`, `updates/` and the runtime modules stay.
- The import check refuses an app that imports an excluded module
  (`neutralino.development`, `.designer`, `.mcp`, `.devtools`, `.cli`) with an actionable
  message instead of a build that fails at start.
- A design project (`design/project.json` present) leaves `design/` out with reason
  "design source".
Tests first in `tests/unit/test_build_packaging.py`; the native portable tests
(`tests/integration/test_packaging_native.py`) rerun to prove the reduced payload runs.
Deferred: Windows terminal portable build (pywinpty ConPTY per ABI).

## F07-03 Linux managed and release/update (A-F07-03)

Exists: managed build from `uv.lock` export with target markers and hashed wheelhouse
(`test_managed_build_of_a_uv_project_reads_uv_lock`), offline install
(`test_offline_install_of_a_hashed_wheel`), launcher trial/rollback/uninstall (unit), real
runtime release update trial/confirm/rollback from a loopback server for the plain and
`init --uv` layouts (`tests/e2e/test_updates_e2e.py`), managed NumPy update e2e (needs
PyPI).

Gap (Linux): F00 "Managed update path (Not run) for the new layout": no update run uses
the generated (planner) layout with `app_metadata()` and version only in `pyproject.toml`;
no managed build of a generated project is installed offline and launched with a real
runtime.

Change (tests): a `generated` layout in `test_updates_e2e.py` — `neutralino init`
output, version only in `pyproject.toml`, `[updates]` pointing at the loopback server — run
through the existing release, installer, launcher, trial, confirm and rollback test; and a
native managed test: generated project, `build --mode managed` (its locked deps come from a
local wheelhouse, no network), `install.sh` into a private HOME, launcher starts the real
app window. Code changes only if these fail.
Deferred: Windows portable updater.

## F07-04 SDK assets and release pipeline (A-F07-04)

Exists: `tools/build_dist.py` requires both frontend groups (renderer and designer) plus
skills/examples/docs/explorer/templates byte for byte, builds the wheel from the sdist (no
Node in the wheel build), writes `SHA256SUMS` (`tests/unit/test_build_dist.py`); renderer
manifest check (`test_build_assets_check.py`); runtime imports load no development module
(`test_development_boundary.py`); installed wheels run with a Node-free PATH.

Gap: no test that the two builds are reproducible, that `import neutralino` / the runtime
does not import the optional extras (`mcp`, `httpx2`), or that the default desktop payload
holds no development files (F07-02 above).

Change (tests): `tests/unit/test_build_dist.py` gets a slow test running
`tools/build_dist.py --no-npm-ci` twice into temp dirs (identical `SHA256SUMS`, both
groups present); `test_development_boundary.py` checks that the runtime import set has no
`mcp`/`httpx2`; the default-payload check is F07-02's test.

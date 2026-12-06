# F07 — distribution consolidation (Linux)

Date: 2026-12-06. Linux x86_64, CPython 3.13, WebKitGTK on a private Xvfb, X11. Windows
and macOS deferred by the owner (2026-12-06). Design: `DESIGN.md`.

## Commits

| Commit | What |
|---|---|
| `b7cd28a` | Design |
| `b6f4565` | Runtime-only desktop payload: SDK development parts left out of `vendor/neutralino` and listed as `sdk_excluded`; a design project's `design/` left out; an app importing SDK development code is refused; docs |
| `bed833a` | Managed build of a uv project whose lock takes the SDK from a local path (`uv export --no-emit-package` for the vendored SDK); payload test covers `neutralino.mcp` |
| `d8c9bd0` | Native tests: installed app wheel, installed Designer, Designer preview through `uv run`; update e2e on the generated layout |
| `152ab85` | Reproducible release build test; runtime imports no Designer/MCP/CLI/`mcp`/`httpx2` |
| `6235c5b` | Native test: managed build of a generated project installed offline and started by its launcher |

## Acceptance (Linux)

| ID | Status | Evidence |
|---|---|---|
| A-F07-01 | Verified (Linux) | `tests/ui/test_distribution_native.py::test_generated_app_wheel_runs_installed_outside_the_checkout`: a designed project's wheel (`uv build`, offline) plus the SDK wheel from `tools/build_dist.py`, installed with `unshare -rn` into a fresh venv outside the checkout; wheel holds only the package and its dist-info (no `design/`), one console script, `META.version` = distribution version, no `neutralino.development/designer/mcp/cli` module loaded, window opens from an empty directory and SIGINT ends every process (`evidence/linux/f07-01-installed-app.png`). `test_designer_from_the_installed_wheel_opens_and_closes`: `neutralino designer PROJECT` from the installed wheel, no Node on PATH, network off: the project opens, WM_DELETE_WINDOW exits 0, no process left (`f07-01-installed-designer.png`). Both check that the installed SDK is the wheel built from this checkout (hashes of changed files + `direct_url.json`). |
| A-F07-02 | Verified (Linux part); Windows terminal build deferred | `tests/unit/test_build_packaging.py::test_desktop_payload_is_runtime_only_and_lists_its_exclusions[portable/managed]` (no Designer, Explorer, docs, examples, skills, templates, development, designer, mcp, CLI in `vendor/neutralino`; `sdk_excluded` lists them; `design/` excluded as "design source"; every distribution has non-empty licence files; `checksums.txt` complete and correct), `test_an_app_importing_development_code_is_refused` (4 cases + guarded import allowed). Existing native portable runs pass on the reduced payload (`tests/integration/test_packaging_native.py`, `test_tooling_native.py`, `test_resources_bundle_native.py`). Per-ABI payload unchanged (`test_vendor_abi.py`). |
| A-F07-03 | Verified (Linux part); Windows portable updater deferred | Release update trial/confirm/rollback with the real runtime from a loopback server for the layout `neutralino init` writes: `tests/e2e/test_updates_e2e.py::test_update_trial_confirm_and_rollback_with_real_runtime[generated]` (updater found as the generated `updates` feature finds it, version only in `pyproject.toml`). Linux managed: `test_managed_build_of_a_generated_project_locked_to_a_local_sdk` (real `uv lock` offline, uv export without the vendored SDK, empty hashed wheelhouse) and `tests/ui/test_distribution_native.py::test_managed_build_of_a_generated_project_installs_and_runs_offline` (`install.sh` offline into a private HOME, installed version has the runtime-only payload, the launcher starts the app: `f07-03-managed-installed.png`). Managed launcher trial/rollback: existing unit test. |
| A-F07-04 | Verified (Linux) | `tests/unit/test_build_dist.py::test_release_build_is_reproducible_and_complete` (two `tools/build_dist.py` runs: sdist first, wheel from the sdist, identical `SHA256SUMS`, renderer and Designer in the wheel); existing artifact verification tests; `test_development_boundary.py` (runtime imports no development module and no `mcp`/`httpx2`, though both are installed); no Node on target: installed-wheel tests run with a Node-free PATH; no development payload by default: A-F07-02 test. Wheel 5.2 MB, sdist 4.6 MB. |

F03 deferrals closed: review item 4 (`test_designer_preview_runs_a_generated_project_with_uv_offline`:
`AppRun()` with interpreter `uv`, argv `uv run --project ROOT app.py`, `UV_OFFLINE=1`, the
SDK wheel built here as a test-only `[tool.uv.sources]` path, the window of the child's
group captured by `AppRun.screenshot`, stop ends uv, Python and the runtime:
`f07-preview-uv.png`) and item 5 (installed Designer, above).

## Tests run (last run, HEAD `6235c5b` minus the README)

`tests/ui/test_distribution_native.py`, `tests/unit/test_build_packaging.py`,
`test_vendor_abi.py`, `test_devtools_security.py`, `test_build_dist.py`,
`test_development_boundary.py`, `test_installed_package.py`, `test_cli_wheel.py`,
`tests/integration/test_packaging_native.py`, `test_explorer_install.py`,
`test_example_updater.py`, `tests/e2e/test_updates_e2e.py`, `test_managed_updates_e2e.py`,
`tests/unit/designer`: **288 passed, 1 skipped** (NTFS junctions, Windows only), 0 failed,
`-n 3`, `PYTHONWARNDEFAULTENCODING=1`. Docs generator `--check` passes. ruff and pyright
clean on touched files. The full gate was not run (coordinator's step).

## Findings and deviations

1. **uv does not rebuild a path source that names the SDK checkout** when its sources
   change: the preview test got an older build of `managed.py` until it pointed the path
   source at the freshly built wheel. `tests/unit/test_apptemplates.py` and
   `tests/unit/test_jobs.py` still use the checkout path, so they may run a stale SDK build
   (they do not check which SDK ran). Not changed here (outside the F07 tests).
2. A managed build from `uv.lock` now prints "left out neutralino-python, websockets" for
   every uv project; with the stand-in uv of an older unit test the per-version note also
   appears.
3. `design/` is left out only for design projects (`design/project.json`); other projects
   keep a `design` folder.
4. Process incident (fixed): the first preview-test run copied the session's `DISPLAY`
   into the child's environment, so the `uv run` child connected to the owner's live X
   display for about 3.5 minutes (an unmapped 10x10 GTK leader window was seen, no visible
   toplevel). It was stopped by its process-group id. The test now replaces the whole
   environment and asserts `DISPLAY` is the private display and `WAYLAND_DISPLAY` is unset.
5. Window titles in the native tests are ASCII (`xwininfo` escapes non-ASCII names); the
   paths keep non-ASCII characters.
6. Three edits (`docs/packaging.md`, two test files) were made with a short Python or
   shell rewrite instead of the edit tool; the diffs were reviewed.

## Not verified

- Windows and macOS (deferred): Windows terminal portable build (pywinpty per ABI),
  Windows portable updater, Windows installed-wheel runs.
- The `uv run` preview child is offline through `UV_OFFLINE=1` only, not a network
  namespace.
- Managed (venv) update trial/rollback with the real runtime on the generated layout: only
  the launcher unit test (older layout) and the network NumPy e2e cover the managed update
  path; the generated layout's update e2e is the portable release.
- Full gate and GitHub CI for these commits.

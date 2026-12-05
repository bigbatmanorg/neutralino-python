# F02 — Unified native generator: evidence

Date: 2026-12-05. Design: `DESIGN.md` (modules, project files, old-to-new map).
Linux: Debian 13 x86_64, CPython 3.13, WebKitGTK on a private Xvfb. Windows: GitHub CI
only in this phase (lab runs later, see `../PROGRESS.md`).

## Commits

| Commit | Content |
|---|---|
| `f1bf2bd` | ApplicationSpec, `plan_package`, features, `generate`/`validate`, package metadata (PKG-INIT-UV-001 fix) |
| `e4436f9` | `design.py` (schema v1 validation, SDK build check, commands), `bindings.py` |
| `791ebbb` | `project.py`: lock, journal, commit point, recovery, tokens |
| `9e3a313` | Starter files in transactions |
| `064edf6` | Explorer export through the init planner |
| `28a3f85` | `emitter.py` (worker, reviewed by the coordinator) |
| `370ef91` | `design_project.py`, designer `generate`/`validate`, docs |
| `62e56f8` | `--template designer`, native designer test, strict pyright on a generated project |

## Acceptance

| ID | Evidence (all ran at or before `62e56f8`) |
|---|---|
| A-F02-01 | `tests/unit/test_generator.py` (names, reserved and invalid values, deterministic sorted plan, features, conflicts between contributions) |
| A-F02-02 | `tests/unit/test_design.py` (60: fixtures valid, structural, value and binding errors with JSON paths, every command, all or nothing, limits); `tests/unit/test_project_txn.py` (32: stale revision, token replay and misuse, external edit, force, detach, starters, path and link refusal, a crash at each of the 6 commit steps then recovery to one whole revision, recovery never overwrites a later edit, a concurrent change rolls back, lock exclusion, 6 racing threads, a killed process at 2 steps) |
| A-F02-03 | `tests/unit/test_emitter.py` (71: byte-for-byte snapshots in `tests/unit/snapshots/emitter/`, determinism, names stable under reordering, literals, injection, SDK build of the generated package, binding runs); native: `tests/integration/test_packaging_native.py::test_designer_project_portable_build_runs_its_binding` (portable build, run in `unshare -rn`, typed name, click, the user's function result shown); strict pyright 0 errors on a generated designer project (`test_design_project.py::test_init_designer_makes_a_valid_runnable_design_project`) |
| A-F02-04 | `tests/unit/test_design_project.py` (15, of which 12 service tests: hashes in the manifest, idempotent regeneration, every conflict listed before any write, force, detach kept for good, user file in the way never overwritten, starters kept, interrupted change recovered, hand-edited design reported, emitter paths confined) |
| A-F02-05 | CLI tests in `test_design_project.py` (designer `generate`/`validate`, flags refused on other projects), `test_generator.py`, `test_cli_templates.py`, `test_uv_init.py`; Explorer export: `tests/unit/test_explorer_app.py` (the export is the planner's project and its own tests pass), `tests/ui/test_explorer_native.py` (native); behaviour map: `DESIGN.md` "Old to new CLI behaviour" |
| A-F02-06 | `tests/unit/test_installed_package.py` (regression, failed before the fix); `tests/e2e/test_uv_project_e2e.py` (uv sync, generated tests, `uv build`, install both wheels in a fresh venv, run the console script elsewhere): `logs/uv-project-e2e.log` |

## Decisions and changes during F02

- The designer-project service is `design_project.py`, separate from the generic
  transaction engine in `project.py` (recorded in `DESIGN.md`).
- Designer entry point: the generated `<pkg>/ui/__init__.py` exposes `SETTINGS` and
  `register(app)`; the app starter creates `ui.Application`, because the SDK takes
  `app.toml` and the asset origin from the file that creates it.
- `design/manifest.json` also records `detached` paths, the generator version and the
  contract digest. The design document's `revision` equals the manifest revision after
  every commit (`validate` reports a mismatch).
- Migration: schema version 1 is the only version; any other is refused with
  `UNSUPPORTED` and a message (no silent upgrade). A real migration is written when
  version 2 exists.

## Known limitations (also in the module docstrings)

- Bindings: `single_flight` ignores a call while one runs; `latest_wins` lets every call
  finish and only the newest writes (no cancellation); no loading or progress state. F04
  (functions and bindings) owns the rest of spec 06.
- A reader that bypasses the service can see a half-applied commit while it runs.
- Not verified in F02: Windows lab, macOS, the designer GUI (F03).

## Gate

`nice -n 10 sh tools/check_all.sh` at `62e56f8`, Debian 13, no agents running:
**EXIT 0**; 4565 passed, 9 skipped (the platform skips listed in `../PROGRESS.md`);
serial pass 6 passed, 1 xpassed (UPS-THREAD-001: an upstream race that did not
trigger this time; the xfail stays); 390 s. Log: `logs/full-gate.log` (paths
sanitized). The first start of the gate did not run (`/usr/bin/time` missing); it
was restarted and is not counted.

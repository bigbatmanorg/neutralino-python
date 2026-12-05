# F01 — Internal consolidation: evidence

Date: 2026-12-05. Baseline `c6ae4bd` (0.3.0). Platform: Debian 13 x86_64, CPython 3.13.5.

## What changed

| Commit | Task | Change |
|---|---|---|
| `857069e` | (F00 finding) | Native test harness picks the host's pinned runtime (`tests/support/native.py`, `tests/conftest.py`); test first (`tests/unit/test_native_harness.py`). |
| `7eaf366` | F01-03 | `devtools.py`, `_scaffold.py`, `_catalog.py`, `_managed.py` split into `neutralino/development/` (`files`, `templates`, `doctor`, `packaging`, `processes`, `catalogue`, `managed`). `app.toml` reading and the build payload rules move to `neutralino/_appconfig.py` (used at run time, imports nothing from `development`). `neutralino.devtools` stays as the public import path (re-exports only). |
| `4238695` | F01-01 | `write_files` checks and compares every target before the first write; `strict=True` writes nothing when one file conflicts; `create_files` (create-only). The Explorer export uses it (it used to follow a link planted at `app.py`; regression test). |
| `f80e4aa` | F01-02 | Example-to-component, example-to-Python and editor value coercion move from the Explorer into `development/catalogue.py`; the Explorer and its parity test use them. |
| `a3052ce` | F01-03 | The Explorer `Runner` uses `processes.spawn` / `processes.stop_group` (its own copy deleted; the Windows path no longer references the missing `SIGKILL`). |
| `ad2967c` | F01-04 | `catalogue.knowledge_index()` / `read_resource()` / `knowledge_manifest()`: one URI and SHA-256 per packaged skill, doc and example file; only indexed URIs are served. |

## A-F01-01 — shared paths and writer

Caller inventory (writes into a user's project or chosen folder), after F01:

| Caller | Writer |
|---|---|
| `neutralino init` (both scaffolds) — `development/templates.py` | `files.write_files` |
| `neutralino frontend export` — `templates.export_frontend` | `files.write_files` |
| `neutralino examples/skills/docs export` — `development/catalogue.py` | `files.write_files` |
| Explorer "Export example" — `_data/explorer/app.py:export_example` | `files.create_files` (was its own `open("x")`) |

The build and managed build write only into their own fresh staging directory, which is then
swapped into place (`packaging._swap_into_place`); that is unchanged. No other module writes
into a project. Tests: `tests/unit/test_development_files.py` (lenient and strict modes,
link refusal before any write, create-only), `tests/unit/test_explorer_app.py::
test_export_never_follows_a_link_at_app_py` (fails on the old code, checked by stashing the
fix), and the existing scaffold/export tests unchanged.

## A-F01-02 — catalogue

`development/catalogue.py` holds the contract listing (`list_components`,
`describe_component`), example construction (`component_from_example`,
`python_from_example`) and editor coercion (`coerce`). Validation stays in the SDK
components and `ui/schema.py` (the coercion only converts editor text; the component's
`update()` validates). Parity fixture: `tests/unit/test_explorer_app.py::
test_preview_code_builds_the_preview_tree` runs for all 245 contracts (258 examples): the
emitted Python builds the same wire tree as the component built directly. Example copy
(`examples export`) and the JSX/neutralino.js source tabs are unchanged.

## A-F01-03 — development services split

- Import graph (static, `import_graph.py`): `import-graph-before.json` (89 modules) and
  `import-graph-after.json` (95). Module-level cycles: none before, none after.
- Runtime modules importing development code:
  - before: `_icon`, `application`, `updates.config` → `_scaffold`; `updates.release` →
    `devtools`, `_managed`;
  - after: only `updates.release` (the `neutralino release` builder) →
    `development.packaging`, `development.managed`.
- `tests/unit/test_development_boundary.py` imports the runtime modules and builds an
  `Application` in a fresh interpreter and asserts that no `neutralino.development` module is
  loaded.
- Deletion ledger: `src/neutralino/_scaffold.py` (deleted; split into `_appconfig.py` and
  `development/templates.py`), `src/neutralino/_catalog.py` → `development/catalogue.py`,
  `src/neutralino/_managed.py` → `development/managed.py`, `Explorer.Runner._signal` and the
  Explorer's own coercion/example builders (deleted, shared versions used), `devtools.file_digest`
  (unused, deleted). `neutralino.devtools` is now 27 lines of re-exports.
- Size: the affected handwritten modules were 5630 lines and are 5806 lines (moved code plus
  module headers, the strict writer and the knowledge index); no arbitrary line-count goal.

## A-F01-04 — knowledge sources

Canonical sources were already single: `skills/`, `docs/` and `examples/` are copied into
`_data/` by `tools/generate_docs.py` (`--check` in the gate fails on drift); templates live
once in `src/neutralino/templates/`. New: the knowledge index serves the same bytes;
`tests/unit/test_knowledge_index.py` checks that every skill resource equals the canonical
`skills/` file and the exported file, and that `..`, other schemes and unknown names are
refused.

## Gate

`nice -n 10 sh tools/check_all.sh` at `3404953`: EXIT 0, 4342 passed and 9 skipped in the
parallel pass, 6 passed and 1 xfailed (UPS-THREAD-001) in the serial pass (`logs/full-gate.log`).

## Not done or not verified in F01

- Windows: the split is not yet run on Windows (CI after the push, and the lab later).
- Process ownership is still process-group based; Windows process trees (Job objects) come
  with F02A-01.

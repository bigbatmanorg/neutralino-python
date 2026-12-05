# F02 — Unified native generator: implementation design

Date: 2026-12-05. Inputs: specs 03 and 04, `contracts/design.schema.json`,
`contracts/commands.schema.json`, the F00 prototypes `generator/gen.py`,
`mcp_project/txn.py` and `projlock.py`, and the approved decisions in
`F00/DECISION.md` (flat uv layout, package-local metadata, one design document, one
commit-point file written last, journal per transaction, OS advisory lock, Q2 split of
tracked and local state).

## Modules (`src/neutralino/development/`)

| Module | Responsibility |
|---|---|
| `appspec.py` | `ApplicationSpec`: identity (display name, distribution name, package, app id, version), template, features, window, updates, Python pin. Names normalized once; validation of reserved, Windows-reserved, keyword, stdlib-shadowing, control-character and length rules. |
| `emitter.py` | Small structured Python emitter: literal serialization (JSON values only, no eval), identifier allocation stable by node id, indentation, `compile()` check. No AST unparse. |
| `design.py` | Authoring model v1: load and strictly validate the design document against the canonical UI contracts (unknown keys, unique ids, slots, props, children, limits); pure command application (`insert_node`, `move_node`, `update_props`, `unset_props`, `remove_node`, `add_page`, `remove_page`, `set_binding`, `remove_binding`, `set_theme`, ...). |
| `project.py` | Project lock (`flock` / `msvcrt.locking`), journal, transactions, recovery, revision, idempotency tokens; `ProjectService` used by CLI, Designer RPC and MCP. |
| `generator.py` | `plan(spec or design project) -> GenerationPlan` (path, operation, bytes, sha256, prior sha256, owner); feature contributions; `apply`. |

## Files of a generated project

- Code-managed (`neutralino init`, templates `python-ui`, `hybrid`, `react`): ordinary uv
  package, flat layout. All Python files are starters (user-owned); nothing is tracked by the
  generator after creation.
- Designer-managed (`--template designer` and later templates): additionally
  - `design/project.json` — the one tracked authoring document (has `revision`);
  - `design/manifest.json` — tracked commit point, written last: revision, design digest,
    generator and contract versions, and the SHA-256 of every generated file;
  - `<pkg>/ui/*.py` — generated, owned by the generator; external edits are detected;
  - `<pkg>/functions/*.py` — starters, never overwritten;
  - `.neutralino/` — ignored local state: lock, `txn/<id>/journal.json` with staged and
    backup files, `local.json` (idempotency tokens, owner decision Q2).
- Both: `<pkg>/_app_metadata.json` (id, name, icon, distribution name; materialized from
  `app.toml` and `pyproject.toml`) and `<pkg>/assets/icon.png`, read with
  `importlib.resources` when no `app.toml` is next to the code (an installed wheel). The
  version always comes from `pyproject.toml` (source) or the installed distribution metadata
  (wheel), so it cannot go stale. A generated test checks that the package metadata matches
  `app.toml`. `.python-version` pins the tested CPython (3.13) so uv does not pick an untested
  interpreter (F00 finding: uv chose 3.14).

## Old to new CLI behaviour

| Before (0.3.0) | After |
|---|---|
| `neutralino init DIR` (vanilla HTML/JS frontend scaffold) | `neutralino init DIR` makes a uv package with the `python-ui` starter (approved default change); the old scaffold is `--template vanilla`. |
| `init --template python-ui|hybrid|react` (flat, `requirements.txt`) | Always the uv package layout; `--uv` is accepted and has no further effect. The non-package flat layout is retired (migration note). |
| `init --template ... --uv` (string-rewritten `app.run()`) | Same layout, templates now define `main()` themselves; no string rewriting. |
| — | `neutralino generate --project P [--dry-run]`, `neutralino validate --project P` (JSON with `--json`). |
| — | Designer projects (`design/project.json`): `generate` regenerates the UI in one transaction; `--force PATH`, `--detach PATH`, `--discard-interrupted`; `validate` adds design diagnostics and edited generated files. |
| Explorer "Export example": one `app.py` | A uv package from the same planner as `init`; the edited example is `<pkg>/app.py` (with `main()`), the root `app.py` shim still runs it. Same rules: absolute or `~` path, no overwrite, no links. |
| `examples export`, `skills export`, `docs export`, `frontend export` | Unchanged: they copy canonical files (spec 03: example export copies canonical files). |
| `neutralino.devtools.scaffold()` (Python API) | Unchanged, kept for compatibility; no CLI command uses it. |

Design change (recorded 2026-12-05): the transaction engine stays in `project.py`; the
designer-project service (plan, generate, apply commands, detach, validate) is a separate
module, `design_project.py`, so `project.py` holds only the generic engine.

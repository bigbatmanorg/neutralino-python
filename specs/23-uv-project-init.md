# 23 — uv-compatible project initialisation (proposal)

**Status:** Approved 2026-12-05 by the owner ("Approve, start M0"), together with
spec 24 as one packaging sweep (order: spec 24 section 8). D2 and D4: the
recommended options. M0 done 2026-12-05 (`reports/sweep/m0/uv.md`); M1–M5 done
2026-12-05 (evidence in the milestone table).

## 1. The workflow we want

One command gives a project that is both a normal uv package and a normal
neutralino app, updates included:

```sh
uvx --from neutralino-python neutralino init my-app --template python-ui --uv \
    --updates github --repo owner/my-app
cd my-app
uv sync                                   # venv + uv.lock; neutralino-python is a dependency
uv run neutralino runtime install         # once: the pinned runtime
uv run my-app                             # the console script; same main() as below
uv run neutralino run --watch             # dev loop
uv run neutralino build --mode managed    # installer; requirements come from uv.lock
uv run neutralino release ...             # update assets; version from pyproject.toml
```

No hand edits to `pyproject.toml`, `app.toml`, `.gitignore` or `requirements.txt`.

## 2. What goes wrong today (observed 2026-12-05, neutralino-python 0.1.0, uv 0.13.10)

A project made with `uv init --package`, then `neutralino init --template python-ui`
in the same folder:

| # | Problem | Cause |
| --- | --- | --- |
| P1 | `uv run <name>` does not start the app | uv's `[project.scripts]` points at `src/<pkg>/__init__.py:main` (prints "Hello"); the app is in a root `app.py` that has no `main()` and is not in the wheel |
| P2 | Moving the app into `src/<pkg>/` breaks `neutralino build` | the build puts only the entry script's folder on `sys.path` and `_check_app_imports` allows only modules next to the entry |
| P3 | Version and Python range drift | `[project].version` / `requires-python` (uv wrote `>=3.14`) vs `[app].version` / `[package].python` (`>=3.11`): two sources of truth |
| P4 | Managed build cannot use the uv lock | `uv export --format requirements-txt` emits `tzdata==… ; sys_platform == 'win32'` (a dependency of neutralino-python itself), which `parse_requirements` refuses ("environment markers are not supported"). `uv export` has no target-platform option. `uv pip compile pyproject.toml --generate-hashes --python-platform x86_64-unknown-linux-gnu --python-version 3.11 --no-emit-package neutralino-python` is accepted, but it resolves again instead of reading `uv.lock` |
| P5 | Template `.gitignore` is skipped | uv already wrote one; `_write_files` reports a conflict and keeps the old file, so `dist/` handling depends on luck |
| P6 | `app.toml` found by `Path(__file__).parent` | fine for a root `app.py`, breaks as soon as the code moves into a package |

The working layout found by hand (STT, 2026-12-05): flat package `<pkg>/` next to
the root `app.py`, `app.py` a two-line shim calling `<pkg>.app:main`, uv_build with
`module-root = ""`. `uv run <name>`, `python app.py`, `neutralino run` and
`neutralino build` then all start the same code (checked on a private Xvfb display;
the portable build passed its import check).

## 3. Scope

In: an `init --uv` option for the templates that have a `[package]` section
(`python-ui`, `hybrid`, `react`); reading uv metadata in build, release and updates;
a managed build that takes its requirements from `uv.lock`; doctor checks.

Out: `vanilla`/legacy default scaffold (unchanged); converting an arbitrary
existing project; any uv runtime dependency for apps that do not use `--uv`;
Poetry/Hatch/PDM layouts (backlog, only if asked for).

## 4. Design

### D1. Generated layout (`init --uv`)

```
my-app/
  pyproject.toml      # uv_build, module-root = "", script my-app = "my_app.app:main",
                      # dependency neutralino-python>=<running version>
  app.toml            # id, entry = "app.py", [updates] if asked; no version, no python
  app.py              # shim: from my_app.app import main; main()  (the neutralino entry)
  my_app/__init__.py
  my_app/app.py       # the template's app, wrapped in main()
  .gitignore          # template + uv entries merged (dist/, build/, .venv/, __pycache__/)
  README.md
```

Flat layout because the build ships only modules next to the entry (P2). Keeping
`app.py` as the entry means `app.toml`, `boot.py`, the managed installer and
`neutralino.updates` need no change.

### D2. One source of truth for metadata (owner decision)

Recommended: when `app.toml` sits next to a `pyproject.toml` with a `[project]`
table, `[app].version` and `[package].python` may be omitted and are read from
`[project].version` and `requires-python`. If both are set and differ, loading
fails with a validation error naming both files. Without `pyproject.toml` nothing
changes. Affects `_scaffold.load_app_toml_text`, `updates/config.py`, `release`,
`build` manifests and the app's own `META` lookup.

Alternative (smaller): keep both and add a `doctor` check that fails on a
mismatch. Leaves the drift possible between doctor runs.

### D3. App metadata at run time

The template stops reading `app.toml` through `__file__`. Proposed public helper:
`neutralino.app_metadata()` returns id, name and version, looked up from the entry
script's folder (portable/managed builds) or the project root (`uv run`, editable
install). Fails with a message that names the paths tried.

### D4. Managed build requirements from uv (owner decision)

Recommended: `parse_requirements` accepts environment markers and evaluates them for
the build target (the variable list from M0, below); a line whose
marker is false is dropped; an unknown marker variable is refused with a clear
error. Then the stock `uv export --format requirements-txt --no-dev
--no-emit-project` output works for every target, and the uv lock stays the only
pin source. With `--uv`, `[package].requirements` defaults to a file that
`neutralino build --mode managed` regenerates from that command when `uv.lock` is
newer, or the docs give the one command to run. As built (M3): with no requirements
file configured or present and a `uv.lock` next to `app.toml`, the managed build runs
`uv export --frozen --format requirements-txt --no-dev --no-emit-project` itself on
every build (no resolution, no network), so there is no generated file to go stale.

Needs a marker evaluator: either `packaging` as a new runtime dependency or a small
evaluator for the listed variables only. Recommended: the small evaluator (no new
dependency; tests cover every variable and operator used in real lock exports).

Alternatives: (a) read `uv.lock` directly (largest change; ties neutralino to the
uv lock format); (b) document only the per-platform `uv pip compile` command
(works today, verified for Linux x86_64 / 3.11, but re-resolves and can drift from
`uv.lock`).

M0 results (2026-12-05, `reports/sweep/m0/uv.md`, fixtures `tests/fixtures/uv_export/`):

- Every template export has one marker line, `tzdata==… ; sys_platform == 'win32'`
  (a dependency of neutralino-python), and `parse_requirements` refuses it today.
  `uv export` has no target option. Stripping the markers is not enough either:
  forked resolutions list one package twice with opposite markers.
- The evaluator's variables are the ones seen in six real exports:
  `sys_platform`, `python_full_version`, `platform_machine`,
  `implementation_name`, `platform_python_implementation`. It also supports
  `python_version`, `platform_system` and `os_name`. Operators: `==`, `!=`,
  `<`, `<=`, `>`, `>=`, `and`, `or` and parentheses, with either quote style.
  `extra` and any other variable are refused with an error naming it.
- **Vendored copies conflict.** A managed build from an export installs a second
  copy of `neutralino` and `websockets` in the venv (about 20 MB). The vendored copy
  wins on `sys.path`, while `importlib.metadata` reports the venv copy, and nothing
  checks that the two match. Decision: the managed build drops
  `neutralino-python` and `websockets` from the requirements itself (they are
  vendored) and says so in its output. Users need no `--no-emit-package` flag.
- `requires-python` limits the hashes in the lock: uv's default `>=3.14` left only
  3.14+ and pure-Python websockets wheels. `init --uv` therefore writes
  `requires-python` from the template's `[package].python` (`>=3.11`), which D2 then
  reads as the one source.

### D5. `.gitignore`

With `--uv`, `init` merges missing template lines into an existing `.gitignore`
instead of reporting a conflict. Only for `.gitignore`; every other file keeps the
no-overwrite rule.

### D6. Existing uv project

`init --uv` in a folder that already has a `pyproject.toml` refuses (exit 3) and
prints the exact edits (script entry, `[tool.uv.build-backend]`, dependency), so
nothing in a user's `pyproject.toml` is rewritten silently. The recommended path is
`init --uv` into an empty folder.

## 5. Milestones

| M | Work | Done when |
| --- | --- | --- |
| M0 | Phase Zero: marker list from real `uv export` output of the templates on Linux, Windows, macOS targets; vendored-copy conflict check (D4) | **Done 2026-12-05.** Fixtures saved; decisions on D2 and D4 recorded (Status). Windows/macOS managed builds not run (out of scope, spec 18) |
| M1 | `init --uv` layout (D1, D5, D6) | Fresh `init --uv` in a temp dir: `uv sync`, `uv run <name>`, `neutralino run`, `neutralino build` start the same app on a private display; conflict and refusal paths tested. **Done 2026-12-05**: `tests/e2e/test_uv_project_e2e.py` (real uv 0.13.10, editable checkout as path source; `uv run my-app`, `uv run neutralino run`, `uv run python app.py` and the portable build each show the window with WM_CLASS = app id and the 256 px icon; a mutated expectation fails it), `tests/unit/test_uv_init.py` |
| M2 | Metadata from `pyproject.toml` (D2, D3) | Version change in one file shows in `build` manifest, `release` assets and `app_metadata()`; mismatch error tested; projects without `pyproject.toml` unchanged (existing tests green). **Done 2026-12-05**: `tests/unit/test_uv_init.py` (merge, both mismatches, dynamic version, bad pyproject, no `[project]` table, `app_metadata()` lookup), manifest version in `tests/unit/test_build_packaging.py`, release versions in the M4 test; all earlier tests green |
| M3 | Managed build from the uv lock (D4) | `uv export` output of a template builds and installs managed on Linux; Windows target build from Linux passes; unknown-marker refusal tested. **Done 2026-12-05** for Linux: `tests/unit/test_markers.py` (every marker of the M0 exports, all operators, refusals), `tests/unit/test_build_packaging.py` (a stand-in uv writes the real M0 export plus forked lines; the target's line kept, SDK left out with a note, stale lock and missing uv reported). The Windows-target line is not applicable: managed builds target Linux only (spec 18) |
| M4 | Updates end to end | `init --uv --updates github`: release 0.1.0 and 0.2.0 from a loopback test server; installed app updates and rolls back; versions come from `pyproject.toml`. **Done 2026-12-05**: `tests/e2e/test_updates_e2e.py::test_update_trial_confirm_and_rollback_with_real_runtime[uv]`: the uv layout (version only in `pyproject.toml`, code in a package behind the shim) installs 1.0.0, updates to 1.1.0, confirms, rolls back a broken 1.2.0 on the real runtime (url provider on a loopback server; the github provider is covered by the existing tests) |
| M5 | Docs and skills | `docs/packaging.md`, `docs/cli.md`, templates' README and the `neutralino-packaging`/`neutralino-python` skills describe the uv workflow; generated `_data` copies pass `--check` **Done 2026-12-05** (generators' `--check` in the release gate) |

## 6. Compatibility

Without `--uv` and without `pyproject.toml` next to `app.toml`, every command,
file and exit code behaves as in 0.1.0 (spec 18). D2 changes `app.toml` validation
only when the keys are omitted, so existing files stay valid.

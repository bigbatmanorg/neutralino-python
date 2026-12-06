# F06 — productivity and diagnostics: frozen design (Linux first)

Date: 2026-12-06. Spec: `final-cycle/specs/10-productivity.md`, `03-generator-packaging.md`
(lines 5, 9). One generator (`generator.plan_package`) makes every template and feature;
the Designer, `neutralino init`, the Explorer export and (F08) MCP `create_project` call
the same planner. Release and publishing stay in F07.

## Templates (F06-01)

Registry `development/apptemplates.py`: `TEMPLATES: dict[id, Template(id, version, title,
description, base, features, capabilities, sample_data)]`. Thirteen working templates,
each ported from an existing example with a deterministic local backend or sample data
and its own `tests/test_app.py`:

| id | from |
|---|---|
| `blank` | python-ui skeleton |
| `script-gui` | a function + form + output (F05 quick GUI) |
| `dashboard` | `examples/workspace/dashboard` |
| `crud-sqlite` | `examples/crud` + `patterns/sqlite.py` |
| `file-processor` | F05 file processor fixture |
| `sysadmin` | `examples/monitor` (read-only system view) |
| `api-client` | `examples/api_explorer` with a local mock server |
| `monitoring` | `examples/monitor` + LogViewer |
| `document-editor` | `examples/editor` |
| `settings-editor` | `patterns/settings_page.py` |
| `multi-window` | `examples/multi_window` |
| `ai-chat` | `patterns/streaming_chat.py` (local deterministic SSE stub; a real endpoint only through `CHAT_URL`/`CHAT_TOKEN` set by the user) |
| `terminal-console` | `ui.Terminal`, the shell starts only on a user click |

The existing ids `python-ui, hybrid, react, designer, vanilla` stay valid (compatibility).
CLI: `neutralino init NAME --template ID`, `neutralino templates list [--json]`.

## Features (F06-02)

`development/features.py`: `FEATURES: dict[name, Feature(requires, conflicts, contribute)]`
for `settings, theme, logging, tray, multi_window, updates, skills, ci, icons, tests,
agents`. Rules: `tray` requires `icons`; `updates` requires `updates_repo` and never writes
a token; `ci` writes a GitHub workflow that tests and builds, never publishes. Each file is
owned by one feature; generated `app.py` calls one generated `<pkg>/features.py`
`setup(app)` that calls SDK APIs only (no SDK code copied). Unknown or conflicting features
are refused before writing anything.

## Jobs and diagnostics (F06-03)

`development/jobs.py` `JobManager`: `start(kind: run|watch|test|build, root, argv=None) ->
job`, `list()`, `log(id, since) -> {lines: [{seq, stream, text}], next}` (bounded, secrets
redacted), `cancel(id)` (SIGINT, then SIGTERM, then SIGKILL of the job's own group; never
a reaped pid), `status`, `exit_code`, `duration`. Commands use `uv run --project ROOT`
(`--interpreter current` keeps the Designer's option) with no install step. `AppRun`
becomes a thin wrapper over a `run` job (its RPCs unchanged). `doctor` gains a uv check
(found, version, project lock, Python pin). `development/editor.py` `open_in_editor(path,
line=None)`: `$VISUAL`, `$EDITOR`, else `xdg-open`, only on request, path inside the
project.

## Designer RPC additions

| Method | Params | Result |
|---|---|---|
| `designer_jobs` | — | `{jobs: [job]}` |
| `designer_job_start` | `{kind, approved}` | job (`approved` literal true) |
| `designer_job_log` | `{id, since}` | `{lines, next, status, exit_code}` |
| `designer_job_cancel` | `{id}` | job |
| `designer_open_editor` | `{path, line?}` | `{opened: true}` |
| `designer_recent` / `designer_forget` | — / `{path}` | `{projects: [{path, name, sdk_version, exists}]}` (only paths the user opened; stored in the Designer's own settings) |
| `designer_project_settings` | `{changes?}` | `{identity, icon, updates, dependencies}` (`app.toml` through the planner) |
| `designer_plan_diff` | — | `{files: [{path, action, owner, expected_sha256, actual_sha256}]}` |
| `designer_templates` | — | `{templates: [...], features: [...]}` |
| `designer_create` | `{path, name, template, features, updates_repo?, dry_run}` | plan or state |
| `designer_build` | `{approved}` | job; when done `{artifacts: [{path, sha256}]}` (portable build; never publishes) |
| `designer_inspect_data` | `{value}` or `{job, path}` | bounded preview `{kind, rows?, columns?, json?}` |
| `designer_library` / `designer_library_save` / `designer_library_fragment` | `{path}` chosen by the user | user fragment library (`schema_version: 1`), insert as copies |

## Explorer (F06-05)

`development/catalogue.py` gains `CatalogueService` (search, groups, entries, examples,
copyable source) used by the Explorer and `designer_catalogue`; the Explorer's runner uses
`JobManager`. `_data/explorer/app.py` keeps presentation and JSX/JS export only. A parity
test: Explorer export equals `init` plus the app module.

## Page (designer/src)

Launcher (recent projects, New wizard: identity → template → features → plan diff →
approve), project settings, generation diff view, Jobs/Log panel (start, cancel, save log,
open in editor), distribution wizard (build-only, artifacts with sha256), data inspector,
user library and favourites in the palette, docs with examples and copyable source. Test
ids: `launcher`, `recent-<n>`, `wizard-new`, `settings-panel`, `diff-panel`,
`jobs-panel`, `job-<id>`, `btn-job-cancel`, `distribute-wizard`, `data-inspector`,
`library-panel`, `fav-<Type>`.

## Tests

Every template generated fresh, its own tests run with `uv run pytest` (offline, the SDK
from this checkout), and one real interaction in a window (native); a feature combination
matrix with refusals and a no-SDK-copy check; jobs with real processes (run, test, build,
cancel, log bounds, redaction); doctor uv check; Explorer regression tests and export
parity; Designer native workflow (launcher → new from template → edit → test job → build).

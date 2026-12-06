# `neutralino` command line

Installed with the `neutralino-python` package (`neutralino = neutralino.cli:main`;
also `python -m neutralino.cli`). Every command works offline except
`runtime install` without `--archive`, `build --bundle` without `--offline`,
`build`/`release --mode managed` without `--wheelhouse` (they download pinned or
hash-locked artefacts), and `updates check`, which asks the release source
configured in `app.toml`. Nothing is downloaded on import, and nothing is ever
published or uploaded.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | operation failed (a command it ran failed, an app run by `neutralino run`/`explorer` exited non-zero, I/O error, Ctrl-C) |
| 2 | usage error (unknown command/option, missing argument, options that need each other) |
| 3 | validation error (project, config, `app.toml`, requirements, wheelhouse, archive, name or path input; a file that would be overwritten without `--force`) |
| 4 | environment error (runtime missing or not the pinned build, unsupported platform, missing tool such as pip, no network for a download, missing UI assets or Explorer) |

`--help` on any command prints its exact options; `neutralino --version` prints
the SDK and pinned runtime versions.

## `neutralino init`

```
neutralino init [PATH] [--name NAME] [--force] [--template ID]
                [--feature NAME]...
                [--app-id APP_ID] [--updates github --repo OWNER/NAME] [--uv]
neutralino templates list [--json]
```

Example: a working SQLite app with a settings page and CI, then its tests:

```sh
neutralino init contacts --template crud-sqlite --feature tests --feature settings --feature ci
cd contacts && uv run pytest
```

Creates an app in `PATH` (default `.`; created if missing). `python-ui` (the
default), `hybrid` and `react` are uv packages with a flat layout (`<pkg>` is
the name as a Python identifier, `my_app` for "My App"):

```
my-app/
  pyproject.toml        version, requires-python, dependency, console script, uv_build
  .python-version       the Python uv uses (3.13, tested)
  app.toml              application id, name, icon, optional [updates]
  app.py                entry of `neutralino run` and `neutralino build`; calls main()
  my_app/__init__.py
  my_app/__main__.py    python -m my_app
  my_app/app.py         the app and main() (console script `my-app`)
  my_app/_app_metadata.json   generated from app.toml; read by the installed wheel
  my_app/assets/icon.png      512 x 512, generated from the name and id
  tests/test_app.py     starter tests (feature `tests`, the default)
  README.md, .gitignore
```

* `--template python-ui` (default): a pure Python `neutralino.ui` app. No Node
  files.
* `--template hybrid`: `python-ui` plus `<pkg>/components/counter.mjs` (a
  custom component in plain JavaScript, loaded with `app.add_js_module`) and
  `<pkg>/styles.css` (`app.add_css_file`). No Node files, no build step.
* `--template react`: `python-ui` plus a React custom component:
  `widget/src/Widget.jsx`, `widget/vite.config.mjs`, `widget/package.json`
  (exact React/Mantine/Vite versions from the repository lock) and the
  compiled `<pkg>/components/widget.mjs`, which is committed in the template,
  so running and building need no Node. Node is needed only to change the
  widget (`cd widget && npm install && npm run build`).
* `--template designer`: `python-ui` whose pages are generated from
  `design/project.json` (see "Designer projects" below): `<pkg>/ui/` is
  generated and owned by neutralino, `<pkg>/functions/` holds your functions
  (written once), `<pkg>/app.py` creates the application and calls the
  generated `register(app)`. The design starts with one empty page.
* `--template vanilla`: the HTML/JS frontend scaffold (`app.py` with
  `neutralino.Application`, `neutralino.config.json`, `frontend/` with
  `index.html`, `app.js`, `styles.css`, `icon.png`, the pinned `neutralino.js`,
  `python-bridge.mjs` and its `.d.ts`) plus `app.toml`. Not a package.

### App templates

The app templates are uv packages laid out like `python-ui` that already do
something. Each has its own `tests/test_app.py` (run offline by `uv run
pytest`), and the README of the generated project names its sample data and
capabilities. `neutralino templates list` prints them; `--json` prints
`{"templates": [{id, kind, version, title, description, base, features,
capabilities, sample_data}], "features": [{name, title, description,
requires, conflicts}]}`.

| id | what the app does |
| --- | --- |
| `blank` | an empty window with a title and one button |
| `script-gui` | a Python function with a form for its arguments and an output panel |
| `dashboard` | KPI cards, a chart and a table from local sample data, with a period filter |
| `crud-sqlite` | create, edit, search and delete records in a local SQLite file |
| `file-processor` | pick text files, transform them, write the results next to them |
| `sysadmin` | a read-only view of this machine: CPU, memory, disks, processes |
| `api-client` | send HTTP requests and inspect the JSON; a local mock server answers |
| `monitoring` | live metrics with thresholds, alerts and a log viewer |
| `document-editor` | Markdown documents with preview, word count and save |
| `settings-editor` | a validated settings form stored atomically as JSON |
| `multi-window` | a main window that opens note windows sharing one Python model |
| `ai-chat` | a streaming chat; a local stub answers unless `CHAT_URL` (and `CHAT_TOKEN`) name an OpenAI-compatible endpoint |
| `terminal-console` | a terminal panel; the shell starts only when the user clicks Start |

An app template's `<pkg>/app.py` uses the generated `<pkg>/features.py`:
`features.app_options(profile)` for the application, `features.setup(app)`
after creating it, `features.nav()` in a page and `features.started(app)`
after `app.start()`. The module calls public SDK APIs only; it is regenerated
by `init`, so put your code in `app.py` and the template's own modules.

`app.toml` is the source of the desktop identity; `<pkg>/_app_metadata.json` is
a generated copy (id, name, distribution name, icon path) so that an app
installed from its wheel, which has no `app.toml`, knows who it is. The
version comes from `pyproject.toml`, or from the installed distribution.
`neutralino.app_metadata()` refuses a copy that disagrees with `app.toml`;
after editing `app.toml`, run `neutralino generate --project PATH`.

Replace the generated `<pkg>/assets/icon.png` with your own artwork (square
PNG, 256 to 1024 pixels; [packaging.md](packaging.md#application-icon)).

In 0.3.0 and earlier, `init` without `--template` wrote the frontend scaffold without
`app.toml`, and `--template python-ui|hybrid|react` without `--uv` wrote a flat
non-package project (`app.py`, `requirements.txt`). Both layouts are retired
for new projects; existing projects keep building and running as before.
`neutralino.devtools.scaffold()` still writes the original scaffold.

Options:

* `--name NAME` — display name (1-200 characters, no control characters;
  default: the folder name in title case). It is escaped for each file type
  it lands in (TOML/JSON/Python/JS string, HTML text).
* `--app-id APP_ID` — application id written to `app.toml` (letters, digits,
  `_`, `.`; starts with a letter or digit; at most 128 characters; no `..`;
  not a reserved Windows device name). Default `org.example.<name>`.
* `--updates github --repo OWNER/NAME` — also write an `[updates]` section
  (provider `github`, the repository, and the documented defaults). Without
  `--updates` no update section is written and no update code runs.
* `--feature NAME` (repeatable; package templates only, exit 2 with
  `vanilla`; `none` selects no feature; default `tests`):
  * `tests`: starter tests run by `uv run pytest`, with `pytest` in the `dev`
    dependency group.
  * `agents`: `AGENTS.md` for coding agents.
  * `skills`: the SDK's portable agent skills in `.agents/skills/`.
  * `ci`: a workflow that runs the tests, installs the pinned runtime and
    makes a portable build on push; it never publishes. Requires `tests`.
  * App templates only (they change the running app):
    * `icons`: a generated tray icon in the package.
    * `tray`: a tray icon with a Quit item. Requires `icons`.
    * `logging`: a rotating log file in the app's log folder.
    * `settings`: a settings page stored with `app.settings`.
    * `theme`: an application theme set at start.
    * `multi_window`: a second page that opens in its own window.
    * `updates`: background update checks. Needs `--repo OWNER/NAME` (exit 2
      without it); the repository goes to `app.toml`. No token is ever written.

  An unknown feature is exit 2. A missing requirement (`--feature tray`
  without `--feature icons`), a conflict or an app-only feature on another
  template is refused before any file is written (exit 3).
* `--uv` — accepted for compatibility (exit 2 with `vanilla`); package
  templates are always uv packages.

* `--force` — replace files that exist and differ.

An existing `.gitignore` gets the missing lines merged in; an existing
`pyproject.toml` is refused (exit 3) with the edits to make by hand. Workflow:
[packaging.md](packaging.md#uv-projects). `--updates` needs `--repo` and
`--repo` needs `--updates` (exit 2). An invalid id, name or repository is
exit 3.

Safety (all templates): an existing file with different content is a
*conflict* — reported with a unified diff and left untouched (exit 3) unless
`--force`; identical files are reported `unchanged`. A symlink or junction
among the targets or their parent folders, or a non-regular file, is refused
even with `--force` (exit 3). Writes are atomic (temp file + rename).

## `neutralino generate` and `neutralino validate`

```
neutralino generate [--project DIR] [--dry-run] [--json]
                    [--force PATH]... [--detach PATH]... [--discard-interrupted]
neutralino validate [--project DIR] [--json]
```

`generate` refreshes the generated files of the project in `DIR` (default
`.`); for a uv package made by `neutralino init` that is
`<pkg>/_app_metadata.json`, the copy of `app.toml`'s id, name and icon (and
`pyproject.toml`'s distribution name) that an installed wheel reads. Planning
reads only the project; nothing is imported or run, and there is no network.
Every entry has an operation (`create`, `update`, `unchanged`) and an owner
(`generated`); only generated files are written, links and non-regular files
are refused before any write. `--dry-run` shows the plan and writes nothing.
An `[app].icon` outside the package is a warning: the wheel does not ship it.

`validate` reports the problems `generate` would find (a missing or invalid
`app.toml` or `pyproject.toml`, a missing package) and generated files that
are out of date. Exit 0 when valid, 3 otherwise. `--json` prints
`{"project", "ok", "diagnostics": [{"severity", "path", "message"}]}`;
`generate --json` prints `{"project", "ok", "entries": [{"path", "owner",
"sha256", "operation"}], "diagnostics", "written"}`.

### Designer projects

A project with `design/project.json` is designer-managed. `generate` then also
regenerates the UI modules from the design, as one transaction: either every
file of the new revision is written, or none (an interrupted run is finished
or undone by the next `generate`). `design/manifest.json` records the revision
and the SHA-256 of every generated file; `.neutralino/` holds local state
(lock, journals) and is ignored by git.

- Nothing changed: nothing is written (`"written": []`).
- A generated file edited or deleted outside neutralino is a conflict.
  Every conflict is listed and nothing is written. `--force PATH` replaces
  that file; `--detach PATH` keeps it as your own file, and it is never
  generated again.
- A file in the way that neutralino did not generate is never overwritten.
- Starter files (`<pkg>/functions/`) are written once and are yours.
- `--discard-interrupted` drops an interrupted change that could not be
  finished because its files changed meanwhile; the files on disk are kept.

`validate` adds the design's own problems (with the JSON path into the
document), edited generated files and a pending interrupted change. With
`--json`, `generate` adds `"design": {"revision", "ok", "files": [{"path",
"operation", "owner", "message"}], "written"}`, or `"design": {"ok": false,
"error": {"code", "message", "details"}}`.

## `neutralino components`

```
neutralino components list [--json]
neutralino components describe NAME [--json]
```

Reads the UI component contracts bundled in the package
(`neutralino/_data/ui/contracts.json`). `list` prints name, family and
description (`--json`: a sorted array of `{name, family, base, description}`).
`describe` prints props (kind, allowed values), events, slots and examples
(`--json`: the full contract object). An unknown name is exit 3 (with a
case-insensitive suggestion); a missing or unreadable registry is exit 4.

## `neutralino examples`

```
neutralino examples list [--json]
neutralino examples export NAME DEST [--force]
```

Examples are the subfolders of the installed `neutralino/_data/examples/`
(each folder's `README.md` first line is its description). `export` copies one
to `DEST` with the `init` no-overwrite rules; an unknown name (including any
path such as `../x`) is exit 3. Hidden files and `__pycache__` are skipped; a
symlink or special file in the installed data fails the export (exit 3).
`--json`: `[{"name": ..., "description": ...}]`.

## `neutralino skills`

```
neutralino skills list [--json]
neutralino skills export DEST [--skill NAME]... [--force]
```

Skills are the subfolders of `neutralino/_data/skills/` holding a `SKILL.md`
(description from its front matter). `export` writes `DEST/<skill>/...` for
every skill, or only the `--skill` ones; same safety rules as `examples export`.

## `neutralino docs`

```
neutralino docs export DEST [--force]
```

Copies the offline docs shipped in `neutralino/_data/docs/`: `llms.txt` (index),
`llms-full.txt` (all docs in one file), the guides, `reference/` and `manifests/`
(JSON component, native, example and schema manifests). Same safety rules as
`examples export`; exit 4 when the package carries no docs.

## `neutralino explorer`

```
neutralino explorer
```

Runs the installed Explorer (`neutralino/_data/explorer/app.py`) with the
current Python, like `neutralino run`. If the package was built without the
Explorer, exit 4 with a message saying so; if the Explorer exits non-zero,
exit 1.

Each entry page shows the row's status, a live preview built with the real
component or block, its source, props/events/slots, tests and evidence. On an
entry with a component preview:

* **Edit properties** has one control per contract prop of the first preview
  (switch for booleans, select for enums and sizes, number, text, or a JSON
  field for the other kinds). A change is set on the real component; an
  invalid value shows its error under the control and the preview keeps its
  last valid value. **Reset** restores the example's props.
* **Source** has tabs: the example file (when the row has one), `preview.py`
  (the preview's Python with the current props) and `Example.jsx`, the
  equivalent React + Mantine code (component and prop names as the renderer
  passes them). Native-API rows get `frontend.js` with the equivalent
  `neutralino.js` calls and the routes their `native_allow_list` needs; rows
  where a frontend equivalent is not meaningful say so instead.
* **Standalone example**: "Export example" writes a runnable `app.py` with the
  current props into the directory typed above it (default
  `~/neutralino-examples/<entry id>/`); it never overwrites an existing
  `app.py` and refuses relative paths and paths that are not directories it
  can create. "Run" then starts that file as its own process.

**RPC log** (header) opens a drawer with the last 200 calls between the
Explorer's window and Python: time, direction, method, status, duration and a
payload preview cut to 200 characters, with the values of keys such as token,
password, secret, authorization, api_key and cookie shown as `[redacted]`.
"Clear" empties it. The Explorer reads calls through the opt-in
`RpcEndpoint.observer` hook (`neutralino.rpc`), which costs nothing when unset.

## `neutralino runtime`

```
neutralino runtime install [--version VERSION] [--archive ZIP] [--offline]
neutralino runtime path [--version VERSION]
```

`install` downloads (or takes `--archive`, a local copy of the official
release zip), verifies the SHA-256 from the pinned lock and caches the binary;
`--offline` never uses the network. A bad `--archive` is exit 3; a download
that fails its integrity check, size limit or deadline is exit 4; another
network error (no route, DNS) is exit 1. `path` prints the binary
the SDK will use (exit 4 if none; a warning on stderr for an override that is
not the pinned build).

The SDK looks for the runtime in this order: an explicit `runtime=` argument,
the `NEUTRALINO_RUNTIME` environment variable (a path to the binary, used as
given and reported with its real hash), then the per-user cache
(`$XDG_CACHE_HOME/neutralino-python/...`, where `install` puts it). Tests
that use a private `XDG_CACHE_HOME` either run `install --archive ZIP
--offline` there or set `NEUTRALINO_RUNTIME` to an installed binary
(`neutralino runtime path` prints it).

## `neutralino doctor`

```
neutralino doctor [--json] [--config CONFIG] [--smoke] [--project DIR]
```

Read-only checks: `python` (3.11+), `platform`, `runtime` (pinned hash),
`webview` (WebKitGTK on Linux, WebView2 note on Windows), `display`,
`libayatana-appindicator3`, `dialog-helper`, `ui-renderer` (every file listed
in the packaged renderer `manifest.json` present and matching its SHA-256),
`venv` (ensurepip available, needed by managed installs), `uv` (found and
its version, plus whether the project has `uv.lock` and `.python-version`;
missing uv is a warning, a uv that does not run is a failure), `node`/`npm`
(optional), `cache`, `icon` (the icon the app in `--project`, default `.`,
starts with: the config's `modes.window.icon`, `[app].icon` of `app.toml`
with its size, or the generated default; no line when the folder has
neither file), and with `--config` the given `neutralino.config.json`;
`--smoke` starts the runtime with a hidden window bound to 127.0.0.1 and makes
one call. `--json` prints `{"sdk", "platform", "ok", "checks": [{check,
status ok|warn|fail, detail, fix}], "error"?}`. Exit 0 when nothing failed,
3 for an invalid `--config` or an unusable icon (missing, not a PNG, not
square, too small or too large), 4 when another check failed. No secrets are
printed.

## `neutralino run`

```
neutralino run [--project DIR] [--app ENTRY] [--frontend DIR] [--watch] [--debounce MS]
```

Runs `ENTRY` (default `app.py`) of the project with the current Python
(missing entry: exit 3; the app exiting non-zero: exit 1). `--watch` restarts
the backend on Python/config changes and reloads the page on `--frontend`
changes (debounce in milliseconds, default 250, must be >= 0).

## `neutralino build`

```
neutralino build [--project DIR] [--app ENTRY] [--out DIR] [--frontend DIR]
                 [--frontend-cmd CMD ...] [--bundle [--offline]] [--vendor NAME]...
                 [--mode {portable,managed}]
                 [--requirements FILE] [--wheelhouse DIR]
                 [--python-version X.Y] [--platform TAG]...
```

* `--mode portable` (default; the original behaviour): a self-contained
  directory (default `DIR/dist/<slug>`) run with the target machine's Python
  3.11+, no Node, no network. `--app` defaults to `app.py`.
* `--mode managed`: the portable layout plus a wheelhouse, installer and
  uninstaller (default output `DIR/dist/<slug>-managed`). Needs `app.toml`;
  `--app` defaults to its `[app].entry`.
* `--frontend-cmd`, `--bundle`, `--offline`, `--vendor`: unchanged (see
  `--help`). `--bundle` needs Node at build time and is refused with
  `--mode managed` (exit 2).
* Managed only (exit 2 with `--mode portable`): `--requirements FILE`
  (default `[package].requirements` of `app.toml`, else `requirements.txt` if
  present, else the output of `uv export --frozen` when a `uv.lock` and a
  `pyproject.toml` sit next to `app.toml`; every line `name==version --hash=sha256:...`, environment
  markers evaluated for the target), `--wheelhouse DIR`
  (use these wheels, no network; default: `pip download` for the target),
  `--python-version X.Y` (target CPython, >= 3.11; default: the running
  interpreter), `--platform TAG` (repeatable; default: this machine's
  manylinux tags).

Exit 3: invalid project input (entry outside the project, unsafe files such as
links leaving the project, invalid `app.toml`, unpinned/unhashed requirement,
wrong-ABI/platform or hash-mismatched wheel, building the home directory or
`/`). Exit 4: no pinned runtime, missing pip for a download, no network for a
download, modified UI renderer assets. Details, layouts and installed paths:
[packaging.md](packaging.md).

## `neutralino release`

```
neutralino release --out DIR [--project DIR] [--version X.Y.Z] [--platform KEY]
                   [--base-url URL] [--frontend DIR] [--vendor NAME]...
                   [--mode {portable,managed}] [--requirements FILE]
                   [--wheelhouse DIR] [--python-version X.Y] [--wheel-platform TAG]...
```

Builds the release assets of a project with `app.toml` for
`neutralino.updates` into `DIR` (outside the project, or under its `dist/`):
`<app id>-<version>-<platform>.tar.gz`, `manifest.json`, `install.sh` and
`SHA256SUMS` ([updates.md](updates.md#releases)). Local files only: nothing
is uploaded, tagged or published (that is the owner's step, e.g.
`gh release create`).

* `--version` defaults to `[app] version` (portable mode writes another one
  into the built copy only; managed mode refuses a different one, exit 3).
* `--platform` is the release platform key; only this machine's is accepted
  (the archive ships its pinned runtime).
* `--base-url` makes the manifest's asset URLs absolute (https, or http for
  loopback hosts).
* `--mode managed` builds with `build --mode managed`: wheelhouse, lock and
  offline installer inside the archive; updates then build each version's
  venv offline from it (compiled dependencies survive updates). The
  managed-only options are those of `build` (`--wheel-platform` is `build`'s
  `--platform`); with `--mode portable` they are a usage error (exit 2).

Exit 3 for invalid input (unknown platform, non-https `--base-url`, output
inside the project, invalid `app.toml`, wheelhouse problems), 4 for a missing
pinned runtime or (managed, without `--wheelhouse`) no network/pip.

## `neutralino updates check`

```
neutralino updates check (--config APP_TOML | --app-id APP_ID) [--stage] [--json]
```

A manual update check. `--config` checks the project whose `app.toml` is
given (running version: its `[app] version`; install root: the app's data
directory). `--app-id` checks an installed application: the version named by
`<data>/<app id>/current.json` and that version's `app/app.toml`. `--stage`
also downloads, verifies and stages a newer version (activated at the next
launch, or after the app's consent with `activation = "prompt"`); the running
app is never restarted.

Prints one line (`version 1.3.0 is available (running 1.2.0)`, `1.2.0 is up
to date`, `... is ready and starts at the next launch`, `... failed to start
before and is skipped`, `updates are disabled in app.toml`); `--json` prints
`{"status", "current", "latest", "message", "root"}`. Exit 0 for every such
outcome. A failed check prints `error: update check failed: <reason>
(<what to do>)` on stderr (`--json`: `{"status": "error", "error": <type>,
"message", "hint"}` on stdout) and exits 1 (network, not found, refused
credentials, rate limit, checksum, unsafe archive, staging failure), 4 when
credentials are needed but neither a token nor `gh` is available, 3 for a
missing or invalid `app.toml` or an app id that is not installed.

## `neutralino frontend export`

```
neutralino frontend export [DEST] [--with-client] [--force]
```

Copies `python-bridge.mjs`, `python-bridge.d.ts` and `python-bridge.d.mts`
(and with `--with-client` the pinned `neutralino.js`) to `DEST` (default
`frontend`), with the `init` no-overwrite rules.

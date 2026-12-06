# Templates and configuration

```text
neutralino init [PATH] [--name NAME] [--force] [--template ID] [--feature NAME]... [--app-id ID] [--updates github --repo OWNER/NAME] [--uv]
```

`neutralino templates list [--json]` prints every template and feature with its description.

Working app templates (uv packages with `<pkg>/app.py`, `<pkg>/features.py`, sample data and
their own `tests/test_app.py`): `blank`, `script-gui`, `dashboard`, `crud-sqlite`,
`file-processor`, `sysadmin`, `api-client` (with a local mock server), `monitoring`,
`document-editor`, `settings-editor`, `multi-window`, `ai-chat` (local deterministic stub;
`CHAT_URL`/`CHAT_TOKEN` for a real endpoint) and `terminal-console` (the shell starts only on a
click). `designer` writes `design/project.json` and the generated `<pkg>/ui/` (see
neutralino-python `references/projects-designer-testing.md`). The original ids below keep
their meaning.

| Template | Writes | Node |
|---|---|---|
| `python-ui` (default) | uv package, flat layout: `pyproject.toml` (uv_build, console script, `neutralino-python>=` dependency, version, `requires-python`), `.python-version` (3.13), `app.toml` (id, name, `entry = "app.py"`, `icon = "<pkg>/assets/icon.png"`), `app.py` (shim calling `<pkg>.app.main()`), `<pkg>/app.py` (`profile="restricted"`, `main()`), `<pkg>/__main__.py`, `<pkg>/_app_metadata.json` (generated from `app.toml`), `<pkg>/assets/icon.png` (generated 512 px), `README.md`, `.gitignore` | no |
| `hybrid` | `python-ui` plus `<pkg>/components/counter.mjs` (plain JS custom component via `add_js_module`) and `<pkg>/styles.css` (`add_css_file`) | no |
| `react` | `python-ui` plus `widget/` (React/Mantine/Vite source, versions pinned from the repository lock) and the compiled `<pkg>/components/widget.mjs`, committed | only to change the widget (Node 20.19+ or 22.12+, as Vite 8 requires: `cd widget && npm install && npm run build`) |
| `vanilla` | the HTML/JS frontend scaffold: `app.py` (`neutralino.Application`), `neutralino.config.json`, `frontend/` (`index.html`, `app.js`, `styles.css`, `icon.png` named by `modes.window.icon`, pinned `neutralino.js`, `python-bridge.mjs` + `.d.ts`), plus `app.toml` | no |

Features (package templates, `--feature` repeatable): `tests` (default; `tests/test_app.py`,
`pytest` in the `dev` group), `agents` (`AGENTS.md`), `ci` (a workflow that tests and builds,
never publishes; needs `tests`), `icons` (a generated tray icon), `logging` (a rotating log
file), `multi_window` (a second page in its own window), `settings` (a settings page stored
atomically), `skills` (these skills in `.agents/skills/`), `theme`, `tray` (needs `icons`),
`updates` (needs `--updates github --repo`); `none` for none. Each file belongs to one
feature; a conflict is refused before anything is written. `--uv` is accepted and changes nothing. An existing `pyproject.toml` is
refused (exit 3) with the edits to make. An installed wheel has no `app.toml`: `app_metadata()` and the
window icon read `<pkg>/_app_metadata.json` and the version from the installed distribution.

- `--name`: 1-200 characters, no control characters; default is the folder name in title case; escaped for
  each file type (TOML, JSON, Python, JS string, HTML text).
- `--updates` and `--repo` need each other (exit 2). An
  invalid id, name or repository is exit 3. Without `--updates` no update section is written and no update
  code runs.
- Safety: an existing file with different content is a conflict (unified diff, exit 3) unless `--force`;
  identical files are `unchanged`; a symlink or junction among targets or parents, or a non-regular file, is
  refused even with `--force`. Writes are atomic.

## `app.toml`

```toml
[app]
id = "org.example.inventory"   # [A-Za-z0-9][A-Za-z0-9_.]{0,127}, same rule as ui.Application(app_id=)
name = "Inventory"
version = "1.2.0"               # SemVer 2.0.0
entry = "app.py"                # relative to the project

[updates]                       # optional; see the neutralino-updates skill
enabled = true
provider = "github"
repository = "owner/name"

[package]                       # managed mode; optional
requirements = "requirements.txt"
python = ">=3.11"
```

Unknown sections or keys are errors. The structure is parsed by one shared loader used by `init`, the
managed packager and `neutralino.updates`; every failure is a `ConfigError` naming the problem.

## Build options

```text
neutralino build [--project DIR] [--app ENTRY] [--out DIR] [--frontend DIR] [--frontend-cmd CMD ...] [--bundle [--offline]] [--vendor NAME]... [--mode {portable,managed}] [--requirements FILE] [--wheelhouse DIR] [--python-version X.Y] [--platform TAG]...
```

- `--mode portable` (default): directory `DIR/dist/<slug>`; `--app` defaults to `app.py`; run with the
  target's Python 3.11+, no Node, no network.
- `--mode managed`: the portable layout plus wheelhouse, installer, uninstaller (default output
  `DIR/dist/<slug>-managed`); needs `app.toml`; `--app` defaults to its `[app].entry`.
- Managed-only options (exit 2 with `--mode portable`): `--requirements`, `--wheelhouse`, `--python-version`
  (target CPython, 3.11 or newer; default: the running interpreter), `--platform` (repeatable; default: this
  machine's manylinux tags; Linux tags only).
- `--frontend`, `--frontend-cmd`, `--bundle`, `--offline`, `--vendor`: see `neutralino build --help`.
  `--vendor NAME` copies a pure-Python package from the build environment.
- Exit 3: entry outside the project, unsafe files, invalid `app.toml`, unpinned or unhashed requirement,
  wrong-ABI/platform or hash-mismatched wheel. Exit 4: no pinned runtime, missing pip for a download, no
  network for a download, modified UI renderer assets.

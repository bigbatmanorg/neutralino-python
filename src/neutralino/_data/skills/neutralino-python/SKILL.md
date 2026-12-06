---
name: neutralino-python
description: Entry point for neutralino-python, a Python SDK that drives the stock Neutralinojs runtime (pinned 6.11.0) and builds desktop apps with a Python UI or any web frontend. Use it first to install the package, choose a mode (Python UI, hybrid, own frontend, extension) and run the right CLI command; then move to the focused neutralino-* skills.
---

# neutralino-python

One package (`neutralino-python`, import name `neutralino`) with a CLI (`neutralino`).
Python launches the pinned official Neutralinojs runtime in a private instance
directory, connects to it as an extension and serves a window. Nothing is downloaded
on import and nothing is ever published by the CLI. Linux x86_64 and Windows x64
are supported and tested (on Windows the managed install is not available); macOS is
not verified (see `references/platforms-security.md`).

## 1. Install and check

```bash
neutralino --version
neutralino runtime install          # downloads and hash-checks the pinned runtime once
neutralino doctor                   # read-only checks: python, runtime, webview, display, renderer
```

`neutralino runtime install --archive ZIP` or `--offline` never uses the network.
Without network, or in tests with a private cache, set `NEUTRALINO_RUNTIME` to a runtime
binary you already have (`neutralino runtime path` prints the installed one): it is used as
given, before the per-user cache, and `doctor` reports its hash.
Linux needs the WebView libraries (`libwebkit2gtk-4.1-0`, a desktop session). Python 3.11+.

On Linux, when the app sets an id (`ui.Application(app_id=...)`, which the templates pass
from `app.toml` `[app] id`, or config `applicationId`), the runtime starts through a
symlink named after it, so its process name, WM_CLASS and Wayland
app id are the app id (e.g. `org.example.myapp` in `ps`, `xdotool search --class`), not
the runtime binary's name.

## 2. Choose a mode (decision rules)

| You want | Use | Skill |
|---|---|---|
| A desktop UI written only in Python, no Node | `neutralino.ui` (`--template python-ui`) | neutralino-ui |
| Python UI plus one custom control in JS or React | `--template hybrid` or `react` | neutralino-ui, neutralino-frontend |
| Your own HTML/JS/React/Vue/Svelte frontend calling Python | `neutralino.Application(resources=...)` + `python-bridge.mjs` | neutralino-frontend, neutralino-rpc |
| Python calling the native API (files, window, clipboard, ...) | `app.native.<namespace>` | neutralino-native |
| The runtime starts your Python program | `neutralino.Extension` | neutralino-rpc |
| A working app to adapt (dashboard, CRUD, chat, console, ...) | `neutralino templates list`, then `init --template ID` | `references/projects-designer-testing.md` |
| Pages edited visually, code generated | `--template designer`, `neutralino designer PATH` | `references/projects-designer-testing.md` |
| A terminal, a child process or a live log | `ui.Terminal`, `neutralino.process` | neutralino-app-patterns `references/terminal-and-processes.md` |
| Streamed HTTP (SSE, NDJSON) or a growing answer | `neutralino.streaming`, `ui.StreamingMarkdown` | neutralino-app-patterns `references/streaming-and-logs.md` |
| A coding agent that edits, tests and builds projects | `neutralino mcp --workspace DIR` (extra `[mcp]`) | `docs/mcp.md` |

Default to `python-ui` (or the closest app template): it needs no Node, no build step and
has a permission profile. Use an own frontend only when the UI already exists as web code.
Code-managed (you write `ui.*` calls) and designer-managed (`design/project.json`
generates `<pkg>/ui/`) projects are both normal uv packages.

## 3. Scaffold, run, build

```bash
neutralino init myapp --name "My App"   # uv package: myapp/app.py with main(), app.toml, tests
cd myapp && uv sync
uv run neutralino run --watch       # restarts on Python/config change (or: uv run myapp)
neutralino build                    # portable directory in dist/
neutralino build --mode managed     # installer with its own venv (see neutralino-packaging)
```

`init` never overwrites a differing file without `--force` (exit 3, unified diff shown).
Templates: `python-ui` (default), `hybrid`, `react`, `designer` (uv packages), `vanilla`
(HTML/JS frontend + `app.toml`) and the working app templates of `neutralino templates list`;
`--feature NAME` (repeatable) adds optional parts. `app.toml` is the source of id/name/icon; `<pkg>/_app_metadata.json` is
its generated copy for the installed wheel (`neutralino generate --project .` refreshes it).

Discover what ships with the package, offline:

```bash
neutralino components list           # UI component contracts; `components describe NAME`
neutralino examples list             # runnable examples; `examples export NAME DEST`
neutralino skills list               # these skills; `skills export DEST`
neutralino docs export DEST          # offline docs: llms.txt index, guides, reference, manifests
```

## 4. Minimal working app

```python
from neutralino import ui

app = ui.Application(title="Hello", width=480, height=240, profile="restricted")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        name = ui.TextInput(label="Your name", value="")
        out = ui.Text("Type a name and press Greet.")

        def greet() -> None:
            out.text = f"Hello, {name.value or 'world'}!"

        ui.Button("Greet", on_click=greet)


if __name__ == "__main__":
    app.run()
```

Source: the `neutralino init` python-ui template (its `<pkg>/app.py`). `app.run()` blocks until the window closes or Ctrl-C.

## 5. Rules that avoid the common failures

- Exit codes: 0 ok, 1 operation failed, 2 usage, 3 validation (project, config, name, would-overwrite),
  4 environment (runtime missing, no display, missing tool). `--help` on any command is exact.
- Permissions are one list for the page and for Python (`native_allow_list`, or `profile=`). Without it
  Python's own native calls (`app.native.os...`) fail with `NE_RT_NATPRME`. See neutralino-native.
- Never call a blocking method from the event-loop thread: sync callbacks run on worker threads,
  async callbacks on the loop. The blocking facades raise `RuntimeError` instead of deadlocking.
- Shutdown stops runtimes the SDK launched, not processes your app spawned through them.
- The runtime's local HTTP server is an upstream limitation (traversal, token exposure, ADR-016):
  keep window mode, do not run on shared multi-user machines with private data.
- Do not invent API: check `neutralino components describe NAME`, the signature in the installed
  package, or the generated reference before using a name.

## References

- [references/cli.md](references/cli.md): every command with options and exit codes.
- [references/architecture.md](references/architecture.md): the objects (Application, Extension, Client), lifecycle, config rules, limits.
- [references/platforms-security.md](references/platforms-security.md): platform status, security model, what a profile is and is not.
- [references/projects-designer-testing.md](references/projects-designer-testing.md): templates and features, code- vs designer-managed projects, testing, run/test/build jobs, MCP.

Next skills: neutralino-ui, neutralino-native, neutralino-frontend, neutralino-rpc,
neutralino-app-patterns, neutralino-packaging, neutralino-updates, neutralino-maintenance.

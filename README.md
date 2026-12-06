# Neutralino Python

A Python toolkit for desktop apps on the stock [Neutralinojs](https://neutralino.js.org)
runtime (pinned 6.11.0, unmodified). One package, `neutralino-python` (import name
`neutralino`), gives you:

- a typed native SDK for the whole runtime API (window, filesystem, OS, clipboard, ...);
- `neutralino.ui`, desktop UIs written only in Python, rendered by prebuilt React/Mantine
  assets that ship in the wheel (no Node or npm needed);
- hybrid apps (Python UI plus your own JS/React control) and your own web frontend calling
  Python over a small RPC bridge (calls, streams, cancellation);
- templates, portable and managed builds (compiled wheel dependencies included), local
  release assets, and an updater with public/private GitHub or URL sources and rollback;
- a component Explorer, nine agent skills and offline docs (`llms.txt`).

Status: `0.4.0`. Supported platforms: Linux x86_64 and Windows x64 (WebView2).
On Windows the managed install (`--mode managed` and the generated installer) is
not available yet; portable builds and the update flow work (details and limits in
the platform table). macOS and ARM are not
verified (see [docs/platforms.md](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/platforms.md)).

Requirements: Python 3.11 or later. On Linux the runtime needs WebKitGTK
(Debian/Ubuntu: `sudo apt install libwebkit2gtk-4.1-0 libgtk-3-0`, plus `zenity` for
file dialogs); `neutralino doctor` tells you what is missing.

## Quick start

```sh
pip install neutralino-python          # or: uv add neutralino-python
neutralino runtime install             # downloads and hash-checks the pinned runtime once
neutralino doctor                      # checks runtime, webview, display, renderer
neutralino init my-app --name "My App"  # a uv package with main(), app.toml and tests
cd my-app && uv sync && uv run my-app
```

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

Templates: `python-ui` (default choice), `hybrid`, `react`, `vanilla`, and the original
`default` scaffold (`neutralino.Application` with your own `frontend/`).

## Discover what ships (offline)

```sh
neutralino components list            # UI component contracts; `components describe Button`
neutralino examples list              # runnable example apps; `examples export NAME DEST`
neutralino explorer                   # browse every component and native API entry
neutralino skills export ./agent-skills
neutralino docs export ./neutralino-docs
```

## Documentation

[Guide](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/guide.md) · [Python UI](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/ui.md) · [Custom frontends](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/custom-frontends.md) ·
[Custom components](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/custom-components.md) · [CLI](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/cli.md) ·
[Packaging](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/packaging.md) · [Updates](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/updates.md) · [Security](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/security.md) ·
[Platforms](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/platforms.md) · [Performance](https://github.com/bigbatmanorg/neutralino-python/blob/main/docs/performance.md)

## Development

From a fresh clone or source archive (needs `uv` and the Node version in `.nvmrc`):

```sh
uv run --no-project python tools/build_dist.py --prepare-only  # npm ci, bridge copies, emoji data, renderer
uv sync --locked                        # fails until the renderer is prepared (see pyproject license-files)
uv run python tools/fetch_upstream.py   # pinned runtime binaries and sources (hash-checked)
./tools/check_all.sh                    # the gate: lint, types, generator checks, all tests
uv run --no-project python tools/build_dist.py  # release artifacts in dist/ (verified, with SHA256SUMS)
```

`tools/build_dist.py` is the only supported way to build the wheel and sdist; CI runs the same
script. Installing the sdist needs no Node: it carries the prebuilt renderer.

The tests start the real runtime on a private Xvfb display. Project rules for contributors and
agents: [AGENTS.md](https://github.com/bigbatmanorg/neutralino-python/blob/main/AGENTS.md). Specifications: [specs/](https://github.com/bigbatmanorg/neutralino-python/blob/main/specs/README.md). Task state:
`tasks.json`; progress and evidence: [reports/PROGRESS.md](https://github.com/bigbatmanorg/neutralino-python/blob/main/reports/PROGRESS.md). Maintenance:
[maintenance/README.md](https://github.com/bigbatmanorg/neutralino-python/blob/main/maintenance/README.md).

MIT licence; bundled third-party notices in [THIRD_PARTY_NOTICES.md](https://github.com/bigbatmanorg/neutralino-python/blob/main/THIRD_PARTY_NOTICES.md).

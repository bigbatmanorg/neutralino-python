# `neutralino` command line

Installed with the package (`neutralino`, or `python -m neutralino.cli`). Offline except:
`runtime install` without `--archive`, `build --bundle` without `--offline`, `build`/`release
--mode managed` without `--wheelhouse`, and `updates check`. `--help` on any command is exact.

| Exit | Meaning |
|---|---|
| 0 | success |
| 1 | operation failed (a command it ran failed, the app exited non-zero, I/O error, Ctrl-C) |
| 2 | usage error (unknown option, options that need each other) |
| 3 | validation (project, `app.toml`, requirements, wheelhouse, archive, name/path; file that would be overwritten without `--force`) |
| 4 | environment (runtime missing or not the pinned build, unsupported platform, missing tool, no network for a download, missing UI assets) |

## Scaffold and discover

```text
neutralino init [PATH] [--name NAME] [--force] [--template ID] [--feature NAME]... [--app-id ID] [--updates github --repo OWNER/NAME] [--uv]
```

```bash
neutralino templates list                    # template ids and features (--json)
neutralino init myapp --name "My App"        # a uv package; --template vanilla for an HTML/JS frontend
neutralino init board --template dashboard --feature settings --feature ci
neutralino components list --json
neutralino components describe Button
neutralino examples list --json
neutralino examples export NAME DEST
neutralino skills list --json
neutralino skills export DEST --skill neutralino-ui
neutralino docs export DEST
neutralino frontend export src/bridge --with-client
```

- `--app-id`, `--updates`, `--repo` need `--template`; `--updates` and `--repo` need each other (exit 2).
- Writes are atomic. A symlink among the targets is refused even with `--force`.
- `examples export`, `skills export` and `docs export` use the same no-overwrite rules; an unknown name is exit 3.
- `components describe` prints props, events, slots and examples of one component contract.

```bash
neutralino generate --project . --dry-run --json   # the plan; without --dry-run it refreshes <pkg>/_app_metadata.json
neutralino validate --project . --json             # exit 3 with diagnostics when app.toml and the copy differ
```

## Designer projects

```bash
neutralino init board --template designer    # design/project.json + generated <pkg>/ui/
neutralino designer board                    # the visual Designer
neutralino generate --project board          # regenerate ui/; --force FILE / --detach FILE for hand edits
neutralino adopt --project myapp --dry-run   # read static UI code into a design (never runs it)
neutralino quickgui tools.py --out filetool  # a designer project with a page per function
neutralino discover tools.py --json          # function signatures, parsed only
```

## Agents (MCP)

```bash
neutralino mcp --workspace ~/projects                               # read-only tools, skills, docs
neutralino mcp --workspace ~/projects --allow-write --allow-exec    # plus edits and run/test/build jobs
```

Needs `neutralino-python[mcp]` (exit 4 without it). STDIO only; `--allow-network` lets jobs'
uv download dependencies, `--skills-extension` adds the beta skills extension. See `docs/mcp.md`.

## Run and diagnose

```bash
neutralino run --project . --app app.py --watch --debounce 250
neutralino explorer                  # the installed API/component explorer
neutralino doctor --json --smoke     # --smoke starts a hidden window and makes one call
neutralino runtime path
```

`run` uses the current Python; a missing entry is exit 3. `--watch` restarts the backend on
Python/config changes and reloads the page on `--frontend` changes. `doctor` exits 4 when a
check failed and prints no secrets.

## Build and release (see neutralino-packaging, neutralino-updates)

```bash
neutralino build                                   # portable, dist/<slug>/
neutralino build --mode managed --python-version 3.12 --wheelhouse ./wheels
neutralino release --out ../release --mode managed # local files only, never uploads
neutralino updates check --config app.toml --json
```

`--bundle` (resources.neu) needs Node at build time and is refused with `--mode managed`.

`neutralino release --out DIR` (needs `app.toml`; `DIR` outside the project) builds the shippable
assets: `<app id>-<version>-<platform>.tar.gz` of the build, `manifest.json`, `install.sh` and
`SHA256SUMS`. It never uploads. Details: neutralino-packaging and neutralino-updates.

Runtime lookup: an explicit `runtime=` argument, then `NEUTRALINO_RUNTIME` (a binary path, used as
given), then the per-user cache that `runtime install` fills. Offline: `runtime install --archive ZIP
--offline` or `NEUTRALINO_RUNTIME`.

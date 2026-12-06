---
name: neutralino-packaging
description: Scaffold templates, write app.toml, and build neutralino-python apps as a portable directory or a managed installer with an app-specific venv, hashed wheelhouse, offline install and clean uninstall. Use it when you must ship, install, or uninstall an app, add compiled dependencies, or diagnose a build or doctor failure.
---

# neutralino-packaging

Two build modes, both from `neutralino build`. Neither needs Node or the network at install or run time;
neither is a single executable or a signed installer. Tested end to end on Linux x86_64 only.

| | portable (default) | managed (`--mode managed`) |
|---|---|---|
| Output | `dist/<slug>/` | `dist/<slug>-managed/` with `install.sh` |
| Python at run time | target machine's Python 3.11+ (`$PYTHON`, else `python3`) | app-specific venv built at install from that machine's CPython X.Y |
| Third-party packages | pure-Python only, copied with `--vendor NAME` | any wheels (compiled too), pinned with hashes, for the target ABI/platform |
| Install step | none: copy and run `run.sh` | `install.sh`: versioned install, launcher, menu entry |
| Needs `app.toml` | no | yes (`id`, `name`, `version`, `entry`) |

Decision: pure Python or only stdlib plus a few pure packages, run from a folder -> portable.
NumPy, DuckDB or any compiled wheel, a menu entry, updates -> managed.

## Commands

```bash
neutralino init myapp --name "My App" --app-id org.example.myapp   # uv package (python-ui)
cd myapp && uv sync && uv run myapp                      # console script; uv run pytest; uv build
neutralino generate --project .                          # after editing app.toml: refresh the package copy
neutralino doctor                                        # before building: runtime, webview, renderer, icon
neutralino build                                         # portable -> dist/<slug>/
dist/myapp/run.sh                                        # PYTHON=python3.12 to choose the interpreter
neutralino build --mode managed                          # pip download for this machine (network)
neutralino build --mode managed --python-version 3.12 --wheelhouse ./wheels   # offline, your wheels
dist/myapp-managed/install.sh                            # on the target; --reinstall, --no-desktop
python3 ~/.local/share/org.example.myapp/uninstall.py --purge
neutralino release --out ../release                      # archive + SHA256SUMS (+ update inventory)
```

`neutralino release` (needs `app.toml`) builds the distributable assets from the same build into a
folder outside the project: `<app id>-<version>-<platform>.tar.gz`, `manifest.json`, `install.sh` and
`SHA256SUMS`; local files only, it never uploads. Options and the update flow: the
`neutralino-updates` skill.

Offline or in tests, point the SDK at a runtime binary with `NEUTRALINO_RUNTIME=/path/to/binary`
(used as given, before the per-user cache; `neutralino runtime path` prints the installed one)
instead of `neutralino runtime install`, which downloads it (`--archive ZIP --offline` installs
from a local copy of the release zip).

`--app-id` must match `[A-Za-z0-9][A-Za-z0-9_.]{0,127}`, no `..`, not a Windows device name.

## `app.toml` (read by `build` and `neutralino.updates`; unknown keys are errors)

```toml
[app]
id = "org.example.inventory"
name = "Inventory"
version = "1.2.0"          # SemVer 2.0.0; omit it when pyproject.toml [project].version has it
entry = "app.py"
icon = "myapp/assets/icon.png"  # square PNG, 256-1024 px; init writes a generated one

[package]
requirements = "requirements.txt"  # managed mode
python = ">=3.11"          # managed mode; omit it when pyproject.toml has requires-python
exclude = ["tests", "docs/*.png"]  # every build kind and release: left out (globs, relative)
```

`exclude` patterns must not match `app.toml`, the entry or the frontend folder; what they left out
is listed in `manifest.json` under `excluded`.

Both files setting different values is an error naming both. In app code, `neutralino.app_metadata()`
gives the id, name and version.

## Icon

Every window starts with the app icon (config `modes.window.icon`, else `icon=` of the Application,
else `[app].icon`, else a generated tile; `icon=False` for none). The managed install adds it to the menu
entry (`Icon=`, `StartupWMClass=<app-id>`). Native Wayland shows only the menu entry's icon (GTK 3 cannot
set a window icon there); X11/XWayland show the window's. `neutralino doctor --project DIR` reports it.

Check it with the shared loader:

```python
from neutralino.updates import load_config

config = load_config("app.toml")  # raises ConfigError with a clear message on any problem
print(config.app.id, config.app.version)
```

## Managed requirements

`requirements.txt` lists every package, transitive ones included, as `name==version --hash=sha256:...`
(`uv pip compile --generate-hashes`, `pip-compile --generate-hashes`, or `uv export --format
requirements-txt`). Environment markers are evaluated for the Linux target; `extra` and unknown variables are
refused. `-r`, `-e`, index options, URLs, paths and ranges are refused. With a `uv.lock` next to `app.toml`
and no requirements file, the build runs `uv export --frozen` itself without `neutralino-python` (vendored).
The vendored `neutralino-python` and `websockets` go into the venv only when a packaged wheel requires them
(say a library needing `websockets`); a wheel requiring one the requirements do not pin is refused. Without `--wheelhouse` the build runs `pip download --only-binary=:all:` for the target (the only
network step); no sdist is ever built. Every wheel is checked: name and version, tags compatible with
the target, SHA-256 among the hashes. Failure is exit 3 (wrong ABI or platform, hash mismatch, no wheel).

## Rules

- Shipped: the entry and the project's other files (CSS/JS/assets, `app.toml`). Left out and recorded in
  `manifest.json`: hidden files and folders (`.git`, `.env`, `.venv`), `venv`, `node_modules`, `__pycache__`,
  `dist`/`build`, `*.pyc`, key files (`*.pem`, `*.key`, `id_rsa`, ...). Refused (exit 3): links leaving the project,
  symlinked directories, FIFOs/devices, building the home directory or `/`.
- Portable imports are checked statically, starting at the entry and following only your own modules
  that it imports (next to the entry): an import there of anything outside the standard library, your
  modules, `neutralino`/`websockets` or a `--vendor`ed package fails the build. Third-party imports are
  checked this way; imports guarded by `try/except ImportError` or `if TYPE_CHECKING` and dynamic
  imports (`importlib`) are not. Files the entry never reaches, such as `tests/` importing `pytest`, are
  not checked and are shipped: leave them out with `[package] exclude = ["tests"]`.
- `--vendor NAME` also ships NAME's installed required dependencies (not its extras) and its
  `dist-info/METADATA`; inside a vendored package only the modules that get imported are checked. An app
  that imports `neutralino.streaming` gets httpx2 and its dependencies automatically (install
  `neutralino-python[streaming]` where you build).
- The build is staged in a sibling folder and swapped in only when complete; an existing `--out` is
  replaced only if it is recognisably a build (manifest + checksums).
- At run time the UI renderer is staged into `$XDG_CACHE_HOME/neutralino-python/ui-stage/` and every file
  is re-verified; the build directory is never written. Modified renderer assets: exit 4.
- The managed installer: refuses another Python version, another machine, a wheel the glibc cannot run, a
  file not in `checksums.txt` (exit 3); non-Linux (exit 4). It installs into `<data>/versions/<version>/`,
  never touches app data/config/cache/state, writes `current.json`, `launcher.py` and `~/.local/bin/<app-id>`.
- Uninstall keeps data, config, cache and state unless `--purge`; it refuses while the app runs.

## Pitfalls

- No interpreter is bundled: the target CPython must equal the build's `--python-version` and have
  `venv`/`ensurepip` (Debian/Ubuntu: `python3-venv`).
- Integrity is SHA-256, not authenticity: distribute over a channel you trust.
- Windows: portable builds run through `run.bat` (`%PYTHON%`, else `py -3`, else `python`); managed installs
  refuse non-Linux systems and `--platform` accepts Linux tags only. macOS is not verified.
- `--bundle` (resources.neu) needs Node at build time and is refused with `--mode managed`.

## References

- [references/templates-and-config.md](references/templates-and-config.md): what each `init` template writes, `app.toml`, build options.
- [references/build-layout.md](references/build-layout.md): the build layout, manifest, checksums, what is verified, doctor checks.
- [references/managed-install.md](references/managed-install.md): wheelhouse rules, installer steps, installed paths, uninstall, limits.

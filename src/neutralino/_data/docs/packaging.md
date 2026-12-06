# Packaging and installing apps

Two build modes, both from `neutralino build` (exact syntax: [cli.md](cli.md)).
Neither needs Node or network at install or run time; neither is a single
executable or a signed installer.

| | portable (default) | managed (`--mode managed`) |
|---|---|---|
| Output | directory `dist/<slug>/` | directory `dist/<slug>-managed/` with `install.sh` |
| Python at run time | the target machine's Python 3.11+ (`$PYTHON`, else `python3`) | an app-specific venv created at install time from that machine's CPython X.Y |
| Third-party packages | pure-Python only, copied with `--vendor NAME` from this environment | any wheels (compiled too) pinned with hashes, for the target ABI/platform |
| Install step | none: unpack/copy and run `run.sh` | `install.sh` → versioned install, launcher, menu entry |
| Needs `app.toml` | no (recorded when present) | yes (`id`, `name`, `version`, `entry`) |

## `app.toml`

Written by `neutralino init`; read by `neutralino build` and by
`neutralino.updates`. Unknown sections or keys are errors.

```toml
[app]
id = "org.example.inventory"   # [A-Za-z0-9][A-Za-z0-9_.]{0,127}, same rule as ui.Application(app_id=)
name = "Inventory"
version = "1.2.0"               # SemVer 2.0.0; may be left out next to a pyproject.toml
entry = "app.py"                # relative to the project
icon = "my_app/assets/icon.png" # optional; square PNG, 256-1024 px, relative to app.toml

[updates]                       # optional; only with init --updates github --repo owner/name
enabled = true
provider = "github"
repository = "owner/name"
auth = "auto"
channel = "stable"
check_on_startup = true
check_interval_hours = 24
silent_on_failure = true
activation = "next-start"
keep_versions = 2

[package]                       # optional
requirements = "requirements.txt"   # --mode managed
python = ">=3.11"                   # --mode managed; may be left out next to a pyproject.toml
exclude = ["tests", "docs/*.png"]   # every build kind and release: left out
```

When a `pyproject.toml` with a `[project]` table sits next to `app.toml`,
`[app].version` and `[package].python` may be left out: they are read from
`[project].version` and `requires-python`. If both files set a value and the
values differ, loading fails with an error that names both files. In code,
`neutralino.app_metadata()` returns the id, name and version of the app
(looked up next to the calling code, or above it when the code is in a
package). An app installed from its wheel has no `app.toml`: its package
carries `_app_metadata.json` (id, name, distribution name, icon path relative
to the package), generated from `app.toml` by `neutralino init` and refreshed
by `neutralino generate --project DIR`, and the version is the installed
distribution's. When both are present they must agree, or `app_metadata()`
fails with the command that fixes it.

## Application icon

Every window starts with the app's icon, with no native permission needed:

1. `modes.window.icon` of the app's own `neutralino.config.json` (the stock
   Neutralino way; the original scaffold uses it);
2. else `ui.Application(icon=...)` / `neutralino.Application(icon=...)`: a
   path;
3. else `[app].icon` of `app.toml`;
4. else a generated icon (a coloured tile with the name's first letter, from
   the app id and name; cached under `$XDG_CACHE_HOME/neutralino-python/icons`).

`icon=False` turns all of this off (the 0.1.0 behaviour).
`neutralino init` writes the generated icon as `<pkg>/assets/icon.png` (inside
the package, so the wheel ships it) so it can be replaced. Declared icons are PNG only, square, 256 to 1024 pixels, at most
4 MiB, in a folder that builds ship (not hidden, `dist/`, `build/`, `venv/`
...); `neutralino doctor --project DIR` shows which icon an app uses and why
one is refused. The window gets at most 256 pixels (larger files are scaled
down once and cached); menu entries and packages keep the full file.

With an app id (`app_id=`, or `applicationId` in the config), the window also reports the app id as its X11 `WM_CLASS`
and Wayland app id, so the desktop can match it to the app's menu entry.

| Where | Icon shown |
|---|---|
| Linux X11 or XWayland (`GDK_BACKEND=x11`) | title bar and taskbar, from the window |
| Linux native Wayland | only from a menu entry `<app-id>.desktop`: the managed install writes one (`Icon=`, `StartupWMClass=`); a source or portable run shows the desktop's generic icon (GTK 3 has no Wayland window-icon protocol) |
| Windows | title bar and taskbar, from the window (Windows 11 desktop, `reports/windows-desktop/`) |
| `--bundle` | packed into `resources.neu` as `app-icon.png` unless the config names one |
| managed install | `icon.png` in the package, installed as `<data>/menu-icon.png` |

## uv projects

`neutralino init my-app` (templates `python-ui`, `hybrid`, `react`) writes one
project that is both a uv package and a neutralino app: the code is in
`my_app/app.py` (`main()`), `app.py` is a two-line shim and stays the entry,
`pyproject.toml` holds the version and Python range, and `.python-version`
pins the CPython that uv uses (3.13, a tested version; without it uv picks the
newest Python it finds). `UV_NO_CONFIG=1` also makes uv ignore
`.python-version` (observed with uv 0.13.10).

```sh
cd my-app
uv sync                                   # venv + uv.lock
uv run neutralino runtime install         # once
uv run my-app                             # the console script; same app as below
uv run neutralino run --watch             # dev loop
uv run neutralino build                   # portable
uv run neutralino build --mode managed    # requirements from uv.lock
uv run neutralino release ...             # version from pyproject.toml
uv run pytest                             # the starter tests
uv build                                  # the app's wheel: installs and runs anywhere
```

The wheel carries the package with `_app_metadata.json` and `assets/`; installed
next to `neutralino-python` in any environment, its console script starts the
app from any working directory (`tests/e2e/test_uv_project_e2e.py`).

With `uv.lock` and `pyproject.toml` next to `app.toml` and no requirements
file configured, the
managed build runs `uv export --frozen --format requirements-txt --no-dev
--no-emit-project` itself on every build (no resolution, no network for that
step). `neutralino-python` is not exported, since the build vendors it (the lock may
take it from a local path), and the build says so.

The app imports the vendored `neutralino` and `websockets`, but the install's
`pip install --require-hashes` resolves dependencies in the venv. So a managed build
(any requirements source) ships `neutralino-python` or `websockets` in the venv only
when a packaged wheel requires it, directly or through another kept one, for example a
library that needs `websockets` or the app's own wheel that depends on
`neutralino-python`; otherwise it is left out. The build names what it kept and what it
left out. A wheel that requires one of them while the requirements do not pin it is
refused (exit 3) with the name of that wheel.

## What a build ships (both modes)

Sources are walked from the project folder without following links:

* shipped: the entry and the project's other files, including the app's own
  CSS/JS/asset files (`components/*.mjs`, `styles.css`, `driver.mjs` ...) and
  `app.toml`;
* left out (recorded in `manifest.json` under `excluded`): hidden files and
  folders (`.git`, `.env`, `.venv`, `.pytest_cache`, `.npmrc` ...), any folder
  holding `pyvenv.cfg`, `venv`, `node_modules`, `__pycache__`, `dist`/`build`
  outside the frontend folder, `*.pyc`, key files (`*.pem`, `*.key`, `*.p12`,
  `*.pfx`, `*.jks`, `*.keystore`, `id_rsa` ...), and whatever the project's
  `[package].exclude` patterns name (reason `app.toml exclude`), and a designer
  project's `design/` folder, recognised by `design/project.json` together with
  `design/manifest.json` (reason `design source`: the generated code never reads
  it; a code-managed app's own `design/` folder is shipped);
* refused (exit 3): a link leaving the project, a symlinked directory, a
  dangling link, FIFOs/sockets/devices, `--app` outside the project, building
  the home directory or `/` itself.

`[package].exclude` in `app.toml` is the project's own exclude list. It
applies to the portable build, `--mode managed` and `neutralino release`
alike (the same file walk decides for all three). Each entry is a relative
POSIX glob (`fnmatch`: `*`, `?`, `[...]`; `*` also matches `/`; case-sensitive)
matched against the path from the project folder; a matching folder is left
out with everything in it. `"tests"` drops the top-level `tests/` folder,
`"*.psd"` every `.psd` file at any depth, `"docs/*.png"` the PNGs under
`docs/`. Patterns starting with `/`, containing `\`, or with empty, `.` or
`..` parts are errors, and so is a pattern that would exclude `app.toml`, the
entry point (`[app].entry`, or `--app`) or the `--frontend` folder. The
default exclusions above always apply.

Layout:

```
runtime/neutralino-<platform>   pinned official binary (hash checked after copy)
app/                            the project files above (resources.neu with --bundle)
vendor/neutralino, websockets   the SDK runtime, pure Python; includes the prebuilt UI
                                renderer (vendor/neutralino/_data/renderer, every file
                                checked against its manifest.json digests while building)
vendor/<--vendor packages>
boot.py, run.sh, run.bat        fixed bootstrap and launchers (read manifest.json)
licenses/                       runtime, client, SDK, websockets and vendored licences
manifest.json                   sdk/runtime/client versions, platform, entry, mode,
                                app (from app.toml), ui (renderer build and digest),
                                distributions and licences, excluded paths,
                                sdk_excluded (the SDK parts left out)
checksums.txt                   SHA-256 of every other file
```

The desktop payload is runtime-only. The SDK's development parts are left out
of `vendor/neutralino` and listed in `manifest.json` under `sdk_excluded`
(reason `development`): the Designer, the Explorer, docs, examples, skills,
the `init` templates, `neutralino.development`, `neutralino.designer`,
`neutralino.mcp`, `neutralino.devtools`, `neutralino.updates.release` (release
builds) and the CLI (`cli.py`, `__main__.py`).
The ordinary SDK wheel still ships all of them. A build whose app imports one
of those modules (unguarded) is refused (exit 3) with the file and line.

At run time `ui.Application` stages the renderer plus the app's CSS/JS into a
content-addressed folder in the per-user cache
(`$XDG_CACHE_HOME/neutralino-python/ui-stage/`), verifying every renderer file
again; the build directory itself is never written. A cached stage is reused
only if every file still has its expected SHA-256; a missing or damaged file
makes the app rebuild the stage and swap it in atomically. Each running app
holds an in-use lock on its stage (`ui-stage/.inuse/`), and cache pruning
(stages unused for 7 days beyond the newest 8) skips locked stages.

The build is staged in a temporary sibling folder and swapped into place only
when complete; a previous build at `--out` is replaced only if it is
recognisably one (manifest + checksums), otherwise the build refuses.

## Portable mode

```sh
neutralino build                  # -> dist/<slug>/
dist/<slug>/run.sh                # or run.bat on Windows; PYTHON=python3.12 to choose
```

Imports are checked statically: anything that is not the standard library,
the app's own modules, `neutralino`/`websockets` or a `--vendor`ed package
fails the build. Compiled extensions cannot be vendored; use managed mode, or
ship them as compiled payloads per Python ABI (next section).

`--vendor NAME` also ships the distribution's required dependencies
(`Requires-Dist` without an extra) that are installed in the build
environment, and its `dist-info/METADATA` (for `importlib.metadata.version`).
Inside a vendored package only the modules that are imported are checked, so
an optional part (a CLI, a WebSocket subpackage) that needs an extra does not
fail the build. An app that imports `neutralino.streaming` gets httpx2 and its
dependencies without `--vendor` (about 1.9 MB); install
`neutralino-python[streaming]` in the build environment.

### Compiled payloads per Python ABI (vendor-abi)

A portable build runs on the target's own Python, so a compiled extension
must match that interpreter's version and platform. `--abi-payload` ships a
compiled distribution once per interpreter you name. For example, the
`[terminal]` extra needs pywinpty on Windows, which has no `abi3` wheel:

```sh
neutralino build --abi-payload pywinpty==3.1.2 --abi-tag cp311-win_amd64 --abi-tag cp313-win_amd64
neutralino build --abi-payload pywinpty==3.1.2 --abi-tag cp313-win_amd64 --wheelhouse ./wheels
```

* `--abi-payload NAME==VERSION` (repeatable) must be an exact pin. Ranges,
  extras, markers, URLs and paths are refused. Dependencies are not resolved:
  name each compiled distribution the app needs.
* `--abi-tag cp3Y-<platform>` (repeatable) names a target interpreter. The
  default is the interpreter that runs the build, for example
  `cp313-win_amd64` or `cp313-linux_x86_64`. A tag is `cp` plus the version
  without the dot, then `sysconfig.get_platform()` with `-` and `.` replaced
  by `_`.
* Wheels come from `pip download --no-deps --only-binary=:all:` for each tag,
  or from `--wheelhouse DIR` without network. A build never compiles an sdist.
* For each tag and each pin, the build takes one wheel: the `cp3Y` ABI first,
  then `abi3`, then `none`, for the tag's platform or `any`. For a
  `linux_<arch>` tag, `manylinux` wheels of the same architecture also fit.
  A tag without a fitting wheel fails the build and names the tag and the pin.
* Before it unpacks anything, the build checks each wheel. Every file must
  match its sha256 in `RECORD`, and no path may be unsafe or a link.
  `METADATA` must name the pinned version, and the `.dist-info` must hold a
  licence file. Only `purelib`/`platlib` content is accepted. The wheel is
  then unpacked (nothing in it runs) into `vendor-abi/<tag>/`, and each written
  file is checked against `RECORD` again.
* `manifest.json` records `abi_payloads`: for each tag, the `name`, `version`,
  `wheel` file name and the wheel's `sha256`. `checksums.txt` covers the
  unpacked files.
* The import check counts the payload's top-level modules as provided.
  They come from `top_level.txt`, or else from the wheel's file list.

At start, `boot.py` computes the running interpreter's tag. It then puts
`vendor-abi/<tag>/` on `sys.path` right after `vendor/`. If the build has no
folder for that tag, the app does not start and exits with status 1:

```
neutralino build: this build has no compiled payload for cp312-win_amd64; it carries: cp311-win_amd64, cp313-win_amd64; rebuild with --abi-tag cp312-win_amd64
```

A build without `--abi-payload` has no `vendor-abi/`, and `boot.py` behaves
as before. `--abi-payload` is for portable builds only. A managed build lists
compiled dependencies in its hashed requirements instead. Each tag adds a full
copy of the payload: pywinpty 3.1.2 is about 6.8 MiB per tag. A downloaded
payload is checked against `RECORD` and recorded by hash, but it has no pinned
`--hash`. Use `--wheelhouse` with wheels you checked yourself if you need that.

## Managed mode

```sh
neutralino build --mode managed                          # pip download for this machine
neutralino build --mode managed --python-version 3.12    # another CPython on the target
neutralino build --mode managed --wheelhouse ./wheels    # offline, wheels you provide
dist/<slug>-managed/install.sh                           # on the target machine
```

### Requirements and wheels

* `requirements.txt` (or `[package].requirements`, or `--requirements`) lists
  every package, transitive ones included, as `name==version` with one or
  more `--hash=sha256:...` (for example `uv pip compile --generate-hashes`,
  `pip-compile --generate-hashes`, or `uv export --format requirements-txt`).
  Environment markers are evaluated for the target (Linux, the target
  CPython and machine; `sys_platform`, `platform_system`, `os_name`,
  `platform_machine`, `implementation_name`, `platform_python_implementation`,
  `python_version`, `python_full_version`) and a line whose marker is false is
  dropped; `extra`, other variables, `in`/`~=`/`===`, and a
  `python_full_version` comparison that depends on the unknown patch version
  are refused. Options (`-r`, `-e`, `--index-url`), URLs, paths and ranges are
  refused.
* Without `--wheelhouse`, the build runs `pip download --only-binary=:all:
  --implementation cp --python-version X.Y --abi cpXY --abi abi3 --abi none
  --platform <tags> --require-hashes` (the only network step; the pip found is
  this Python's, `pythonX.Y`'s or `python3`'s, else one bootstrapped offline
  with `ensurepip` into a throw-away venv). No sdist is ever built.
* Every wheel (downloaded or from `--wheelhouse`) is then checked: one wheel
  per requirement with the same name and version, tags compatible with the
  target (`cpXY-cpXY`, `cp3Y-abi3` for Y <= X.Y, `py3-none`, platform in the
  target tags or `any`), and its SHA-256 among the requirement's hashes.
  Otherwise exit 3: *wrong ABI or platform* (naming the wheel and the
  target), *hash mismatch*, or *no wheel for name==version*. Unrelated wheels
  in a `--wheelhouse` are ignored.
* The bundle holds `wheelhouse/` (the chosen wheels only),
  `requirements.lock.txt` (each requirement with the hash of its chosen
  wheel), and `manifest.json` `target` (python, abi, machine, platform tags)
  and `wheels` (file, name, version, sha256, import names).

### Installing

`install.sh [--reinstall] [--no-desktop]` runs `install.py` (fixed text, same
in every bundle) with `$PYTHON`, else `python3`; if that is not CPython X.Y of
the target and `pythonX.Y` is on `PATH`, it re-executes with that. It:

1. refuses (exit 3) another interpreter version, another machine, a wheel
   whose platform this glibc cannot run, a file that does not match
   `checksums.txt`, or a launcher or menu entry name already used by a file
   it did not write; refuses (exit 4) a non-Linux system;
2. takes `<data>/install.lock` without waiting (exit 1 if another install or
   update holds it), copies the bundle to
   `<data>/versions/.staging-*`, creates `venv/` there with
   `python -m venv` and runs
   `venv/bin/python -m pip install --no-index --find-links <bundle>/wheelhouse
   --require-hashes --only-binary=:all: -r requirements.lock.txt` with
   `PIP_CONFIG_FILE=/dev/null` and every other `PIP_*`/`PYTHON*` variable
   removed (no index, no network); a venv without wheels is created
   `--without-pip`;
3. renames the staging folder to `<data>/versions/<version>/` (an existing
   one only with `--reinstall`, by renaming it aside and the new one in, and
   never while the app runs: exit 1 if `<data>/.launch.lock` is held;
   otherwise the version is left as it is);
4. writes `<data>/current.json` atomically, in the updater's pointer format
   (schema 1): `{"schema": 1, "current": "<version>", "previous": "<previous
   current or null>", "pending": null, "staged": null, "trial": null,
   "quarantined": [...]}` (an explicit install is trusted: no trial; a pending
   update is dropped; the installed version leaves the quarantine list; the
   old pointer is kept as `current.json.bak`);
5. copies the update launcher (`vendor/neutralino/updates/_layout.py`) to
   `<data>/launcher.py` and writes the command `~/.local/bin/<app-id>`, which
   runs `python -I <data>/launcher.py --app-dir <data> -- ARGS`: the launcher
   applies pending/trial/rollback (see [updates.md](updates.md)) and execs
   `versions/<current>/venv/bin/python -I versions/<current>/boot.py`; then
   the menu entry `<data_home>/applications/<app-id>.desktop` (unless
   `--no-desktop`), `<data>/install.json` and a copy of `uninstall.py`.

Exit codes: 0 ok, 1 venv/pip failed, 2 usage, 3 wrong package or interpreter,
4 environment (not Linux, no `ensurepip`: Debian/Ubuntu `python3-venv`).

### Installed paths (Linux)

| What | Path |
|---|---|
| install root, `<data>` | `$XDG_DATA_HOME/<app-id>` (default `~/.local/share/<app-id>`) |
| versions | `<data>/versions/<semver>/` (`app/`, `runtime/`, `vendor/`, `venv/`, `boot.py`, `manifest.json`, `checksums.txt`, `licenses/`) |
| pointer | `<data>/current.json` |
| command | `~/.local/bin/<app-id>` (starts `<data>/launcher.py`) |
| launcher | `<data>/launcher.py` (+ `launcher.log`, `.launch.lock` while running) |
| menu entry | `$XDG_DATA_HOME/applications/<app-id>.desktop` |
| uninstaller | `<data>/uninstall.py` |
| app data | `ui.Application(...).paths`: data `<data>` (beside `versions/`), config `$XDG_CONFIG_HOME/<app-id>`, cache `$XDG_CACHE_HOME/<app-id>`, state/logs `$XDG_STATE_HOME/<app-id>` |

The app's own files never live inside `versions/`, so installing, upgrading or
removing a version does not touch them. Older versions are kept (the updater,
`neutralino.updates`, prunes per `keep_versions`); a new install records the
old one as `previous`. Rolling back application data is not automatic: an app
that migrates its data must declare compatibility and keep its own backups.

### Uninstalling

```sh
python3 ~/.local/share/<app-id>/uninstall.py          # or <bundle>/uninstall.sh
python3 ~/.local/share/<app-id>/uninstall.py --purge
```

Refuses (exit 1) while the application runs (it holds `<data>/.launch.lock`)
or another install or update holds `<data>/install.lock`, before removing
anything. Removes the command and menu entry (only if they carry this installer's
marker) and, in `<data>`, exactly the managed names shared with the updater
and the release installer (`versions/`, `staging/`, `quarantine/`, `current.json`, `current.json.bak`,
`launcher.py`, `launcher.log`, `launcher.log.1`, `.launch.lock`,
`install.json`, `uninstall.py`, `install.lock`). The app's data, config,
cache and state stay (and are listed as kept); `--purge` removes `<data>`, `$XDG_CONFIG_HOME/<app-id>`,
`$XDG_CACHE_HOME/<app-id>` and `$XDG_STATE_HOME/<app-id>` too. Links are
removed, never followed.

## Dependencies on the target machine

* Portable: Python 3.11+ (`python3` or `$PYTHON`), the WebView libraries
  (Debian/Ubuntu: `libwebkit2gtk-4.1-0`; Fedora: `webkit2gtk4.1`), a desktop
  session (X11 or XWayland). `neutralino doctor` checks them.
* Managed: CPython of exactly the target version (`--python-version`) with
  `venv`/`ensurepip` (Debian/Ubuntu: `python3-venv`), glibc new enough for the
  bundled wheels' manylinux tags, the same WebView libraries.

## Limitations

* Tested end to end on Linux x86_64 only (Debian 13, glibc 2.41, CPython 3.12
  and 3.13): template builds started Node-free in a network namespace, managed
  install of a real NumPy wheel offline, then the app launched on the pinned
  runtime under Xvfb. On Windows 11 a portable build from `neutralino init`
  ran through `run.bat` (`%PYTHON%`, else the `py` launcher, else `python`);
  managed installs refuse non-Linux systems, and
  `--platform` accepts Linux tags only (manylinux/musllinux/linux_<arch>;
  musl systems are refused by the installer's glibc check).
* No interpreter is bundled; the target's CPython must match the build's
  `--python-version`.
* No signature: integrity is SHA-256 (`checksums.txt`, wheel hashes), not
  authenticity. Distribute bundles over a channel you trust.
* Environment markers in requirements are not evaluated; export the lock for
  the target.
* Updates of a managed install need managed releases (`neutralino release
  --mode managed`): the updater builds each new version's venv from the
  release's wheelhouse offline and refuses a release without one.

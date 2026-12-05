# Managed install, paths and uninstall

## Wheels

- One wheel per requirement with the same name and version; tags compatible with the target (`cpXY-cpXY`,
  `cp3Y-abi3` for Y <= X.Y, `py3-none`, platform in the target tags or `any`); SHA-256 among the
  requirement's hashes. Otherwise exit 3 naming the wheel and the target. Unrelated wheels in a
  `--wheelhouse` are ignored.
- Environment markers are not evaluated: export the lock for the target.
- The only network step is `pip download` (this Python's pip, `pythonX.Y`'s, `python3`'s, or one bootstrapped
  with `ensurepip` into a throw-away venv). Offline: supply `--wheelhouse`.

## `install.sh [--reinstall] [--no-desktop]`

Runs `install.py` with `$PYTHON`, else `python3` (re-executes with `pythonX.Y` when needed). It checks the
interpreter, machine, glibc and `checksums.txt`, takes `<data>/install.lock`, copies the bundle to
`<data>/versions/.staging-*`, creates `venv/` and runs `pip install --no-index --find-links wheelhouse
--require-hashes --only-binary=:all: -r requirements.lock.txt` with `PIP_*`/`PYTHON*` cleared, renames the
staging folder to `<data>/versions/<version>/`, writes `<data>/current.json` atomically (schema 1: `current`,
`previous`, `pending`, `staged`, `trial`, `quarantined`; the old pointer is kept as `current.json.bak`),
copies the launcher to `<data>/launcher.py` and writes `~/.local/bin/<app-id>` (runs `python -I launcher.py
--app-dir <data> -- ARGS`) and the menu entry. Exit codes: 0 ok, 1 venv or pip failed, 2 usage, 3 wrong
package or interpreter, 4 environment (not Linux, no `ensurepip`).

## Installed paths (Linux)

| What | Path |
|---|---|
| install root `<data>` | `$XDG_DATA_HOME/<app-id>` (default `~/.local/share/<app-id>`) |
| versions | `<data>/versions/<semver>/` (`app/`, `runtime/`, `vendor/`, `venv/`, `boot.py`, `manifest.json`, `checksums.txt`, `licenses/`) |
| pointer | `<data>/current.json` |
| command | `~/.local/bin/<app-id>` |
| launcher | `<data>/launcher.py`, `launcher.log`, `.launch.lock` while running |
| menu entry | `$XDG_DATA_HOME/applications/<app-id>.desktop` |
| uninstaller | `<data>/uninstall.py` |
| app config / cache / state | `$XDG_CONFIG_HOME/<app-id>`, `$XDG_CACHE_HOME/<app-id>`, `$XDG_STATE_HOME/<app-id>` |

The app's own files never live inside `versions/`, so installing, upgrading or removing a version does not
touch them. Older versions are kept (pruned per `keep_versions` by `neutralino.updates`). Rolling back
application data is not automatic: an app that migrates data must declare compatibility and keep backups.

## Uninstall

```bash
python3 ~/.local/share/org.example.myapp/uninstall.py           # keeps data, config, cache, state
python3 ~/.local/share/org.example.myapp/uninstall.py --purge   # removes those too
```

Refuses (exit 1) while the app runs. Removes the command and menu entry (only if they carry this installer's
marker) and exactly the managed names in `<data>`: `versions/`, `staging/`, `quarantine/`, `current.json`,
`current.json.bak`, `launcher.py`, `launcher.log`, `launcher.log.1`, `.launch.lock`, `install.json`,
`uninstall.py`, `install.lock`. Links are removed, never followed.

## Limits

Tested on Debian 13 (glibc 2.41), CPython 3.12 and 3.13: template builds started Node-free in a network
namespace, managed install of a real NumPy wheel offline, then the app launched on the pinned runtime under
Xvfb. Managed installs are Linux only (Windows and macOS are refused). No interpreter bundled. No signature (integrity only). Updates of a managed
install need managed releases (`neutralino release --mode managed`).

# Build layout and verification

```
runtime/neutralino-<platform>   pinned official binary (hash checked after copy)
app/                            the project files (resources.neu with --bundle)
vendor/neutralino, websockets   the SDK, pure Python; includes the prebuilt UI renderer
                                (vendor/neutralino/_data/renderer, every file checked against manifest.json digests)
vendor/<--vendor packages>
boot.py, run.sh, run.bat        fixed bootstrap and launchers (read manifest.json)
licenses/                       runtime, client, SDK, websockets and vendored licences
manifest.json                   sdk/runtime/client versions, platform, entry, mode, app, ui (renderer digest),
                                distributions and licences, excluded paths
checksums.txt                   SHA-256 of every other file
```

Managed builds add `wheelhouse/` (the chosen wheels only), `requirements.lock.txt` (each requirement
with the hash of its chosen wheel), `install.sh`, `install.py`, `uninstall.py`, and `manifest.json`
`target` (python, abi, machine, platform tags) and `wheels` (file, name, version, sha256, import names).

## What the build refuses or leaves out

- Sources are walked without following links. Left out (listed under `excluded` in `manifest.json`):
  hidden files and folders, folders holding `pyvenv.cfg`, `venv`, `node_modules`, `__pycache__`, `dist` and
  `build` outside the frontend folder, `*.pyc`, key files (`*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`,
  `*.keystore`, `id_rsa` ...), and the project's `app.toml` `[package] exclude = ["tests", ...]` globs
  (portable, managed and release alike; must not match `app.toml`, the entry or the frontend folder).
- Refused (exit 3): a link leaving the project, a symlinked directory, a dangling link, FIFOs, sockets,
  devices, `--app` outside the project, building the home directory or `/`.
- Imports are checked statically in portable mode (stdlib, the app's modules, `neutralino`, `websockets`,
  `--vendor`ed packages). Compiled extensions cannot be vendored: use managed mode.

## Verify a build

```bash
neutralino doctor --json                # python, platform, runtime hash, webview, display, ui-renderer, venv
dist/myapp/run.sh                       # portable: run it
```

Check `checksums.txt` with `sha256sum -c checksums.txt` from inside the build directory. `doctor` checks:
`python` (3.11+), `platform`, `runtime` (pinned hash), `webview` (WebKitGTK on Linux), `display`,
`libayatana-appindicator3`, `dialog-helper`, `ui-renderer` (every file in the packaged renderer manifest
present and matching its SHA-256), `venv` (ensurepip, needed by managed installs), optional `node`/`npm`,
`cache`, and with `--config` a given `neutralino.config.json`. `--smoke` starts a hidden window bound to
127.0.0.1 and makes one call. Exit 4 when a check failed.

## Dependencies on the target

- Portable: Python 3.11+, the WebView libraries (Debian/Ubuntu `libwebkit2gtk-4.1-0`; Fedora
  `webkit2gtk4.1`), a desktop session (X11 or XWayland).
- Managed: CPython of exactly the target version with `venv`/`ensurepip`, glibc new enough for the wheels'
  manylinux tags, the same WebView libraries.

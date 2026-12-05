# Changelog

## 0.3.0 (2026-12-05)

Windows x64 is a supported platform, next to Linux x86_64. Verified against Neutralinojs
6.11.0 on GitHub CI (Linux, Windows Server 2022) and on a Windows 11 desktop.

- **Windows supported.** The package declares `Operating System :: Microsoft :: Windows`;
  the Windows CI jobs now fail the workflow. On a Windows 11 desktop, real windows, the
  clipboard, message boxes and file dialogs, notifications, the tray, window and taskbar
  icons, the desktop helpers, portable builds and the update flow (install, trial, confirm,
  rollback) were checked with the real runtime (`reports/windows-desktop/`). Not available on
  Windows: the managed install (`--mode managed`, the generated `install.sh`); a first install
  of an update-enabled app uses the release's launcher (`docs/updates.md`).
- **Hidden windows stop at once on Windows.** `shutdown()` of an app whose window was hidden
  took 10 s and ended with the runtime killed (exit code 1); the runtime drops
  `app.exit` while WebView2 is still being set up. The stop now waits for the window first.
- **`run.bat` without the `py` launcher.** Portable builds start with `%PYTHON%`, else
  `py -3`, else `python` on PATH, and return the app's exit status. Before, Python installed by
  uv, winget or the Microsoft Store could not start them.
- Known upstream limit on Windows: `os.set_tray` attaches the icon to the first Neutralino
  window it finds, which can belong to another Neutralino app (`WIN-TRAY-001`).

## 0.2.1 (2026-12-05)

Fixes. Verified on Linux x86_64 (GitHub CI) and Windows 11 against Neutralinojs 6.11.0.

- **`computer.get_disks` on LVM or zram hosts.** The pinned runtime fails `computer.getDisks`
  with `NE_RT_NATRTER` on every call on a Linux host that has a whole block device without a
  `device` link in `/sys/class/block` (LVM `dm-*`, zram swap). The docstring and API docs say
  so; the `system_info` example still shows the other facts and names the failed route.
- **Generators on Windows.** The tools in `tools/` wrote CRLF files on Windows; every text
  write now uses LF.
- **Tests.** Both CI failures of 0.2.0 are explained and fixed: the system-info test now
  predicts the runtime's `getDisks` failure from `/sys/class/block`; the users-table test waits
  for the add form before typing.

## 0.2.0 (2026-12-05)

Packaging sweep (specs 23 and 24). Verified on Linux x86_64 against Neutralinojs 6.11.0.

- **App icon by default.** Every window starts with the app's icon: the config's
  `modes.window.icon`, `icon=` of `ui.Application`/`neutralino.Application`, `[app].icon` of
  `app.toml`, or a generated tile (name initial, colour from the app id). `icon=False` keeps
  the 0.1.0 behaviour. Windows report the app id as X11 `WM_CLASS` and Wayland app id.
  `init` writes `icon.png` for every template; `--bundle` and managed builds ship it; the
  managed install adds `Icon=` and `StartupWMClass=` to the menu entry. Native Wayland shows
  only the menu entry's icon (GTK 3 limit).
- **`set_icon` fixes.** Small PNGs (under 4096 bytes) now set the icon on Linux; small
  JPEG/ICO/BMP/GIF files are refused with a message instead of silently ignored.
- **uv projects.** `neutralino init --template python-ui --uv` (also `hybrid`, `react`) writes
  one project that is a uv package and a neutralino app (`uv run <name>`). Version and Python
  range may live only in `pyproject.toml`; `neutralino.app_metadata()` reads them.
- **Managed builds from `uv.lock`.** Environment markers in requirements are evaluated for the
  target; with a `uv.lock` and no requirements file the build runs `uv export --frozen` itself.
- `neutralino doctor --project DIR` reports the app's icon.

## 0.1.0 (2026-12-04)

First stable release on PyPI: `pip install neutralino-python`. Verified on Linux x86_64
against the stock Neutralinojs runtime 6.11.0.

- `neutralino.ui`: desktop UIs written only in Python, rendered by prebuilt React/Mantine
  assets shipped in the wheel (no Node at runtime); hybrid apps; custom React or vanilla
  frontends over the RPC bridge.
- CLI: `init` (templates `python-ui`, `hybrid`, `react`, `vanilla`, `default`), `run`,
  portable and managed `build` (compiled wheel dependencies included), `release`,
  `components`, `examples`, `explorer`, `skills`, `docs`, `runtime`, `doctor`.
- `neutralino.updates`: updater with public or private GitHub and URL sources, SHA-256
  checks, trial start and rollback.
- Offline component Explorer, agent skills and docs (`llms.txt`).
- Known limits: Windows is secondary and macOS/ARM are not verified (`docs/platforms.md`);
  upstream runtime security limits are listed in `docs/security.md`; update manifests are
  not signed.

Changes since 0.1.0rc1: licence texts of two bundled npm packages are exact upstream copies;
`install.sh` passes `OWNER/REPO` to `gh` for github.com; the repository no longer carries the
archived PMO sources.

## 0.1.0rc1 (2026-12-03)

First release candidate, verified on Linux x86_64 against Neutralinojs core/client v6.11.0.

- Typed async and blocking wrappers for every native route, generated from a reviewed inventory of all 127 routes and 143 client exports.
- Authenticated extension transport with strict correlation, bounded queues and explicit lifecycle; raw `invoke_native` escape hatch.
- Event subscriptions with ordered per-subscription dispatch and explicit overflow.
- RPC v1 between pages and Python in both directions, with streaming, progress and cancellation; dependency-free JS companion with TypeScript declarations.
- Backend-owned (`Application`) and extension-hosted (`Extension`) launch modes; managed multi-window sessions.
- CLI: runtime install/cache, doctor, init, run --watch, build, frontend export.
- Workarounds for upstream behaviour found while verifying (ADR-005, ADR-011, ADR-012, ADR-013).
- Known upstream limitations, documented in `docs/security.md`: the runtime's HTTP server has no Host check, allows `..%2f` path traversal and serves the one-time token to its first requester (ADR-016); `commandAllowList` matches only the first token and is not a shell filter (ADR-006); `os.spawn_process` children outlive `Application.shutdown()`. Without a config the SDK sets no `nativeAllowList` (ADR-017); the scaffold template and every example page ship a restrictive CSP.

### Final audit fixes

- Lifecycle: a managed window closed from its own handler stops its runtime; `shutdown()`/`restart()` work from inside an exposed handler; the blocking `Application.restart()` rebinds `app.window`, `app.computer`, ...; on Linux a SIGKILLed Python process takes its runtimes down and stale instance directories are swept on the next start; a forked child no longer stops the parent's runtimes; exiting without `shutdown()` no longer hangs.
- Config: any `tokenSecurity` other than `"one-time"` is refused; runtime arguments that bypass the instance config (`--path`, `--config-file`, `--mode`, ...) are refused; mode-level `extensions`/`globalVariables` get the SDK's entries; managed windows always use port 0; explicit cloud mode logs a warning.
- Transport and events: an extension connects even when `app.getConfig` is blocked (warning; window calls wait for a window event); closing the session yourself ends event streams cleanly; `off()`/`unsubscribe()` work from any thread; plain event handlers run on daemon threads and stuck ones are reported at close; `from_auth_file` refuses unsafe files (symlinks, other owners, writable by others); tokens are kept out of traceback locals.
- Companion: calls settle at their deadline, on abort and on `dispose()` even when `extensions.dispatch()` never settles; `emit()` rejects with `TIMEOUT`/`DISCONNECTED`; strings with lone surrogates are rejected before sending; integral floats are accepted as integers (both languages).
- Updater: incomplete or malformed downloads are rejected before anything is written; downloads refuse redirects away from https.
- `run --watch` never leaves the app running (a second Ctrl-C escalates); the watcher prunes excluded trees, ignores virtualenvs and survives directories vanishing mid-scan.
- `build`: a failed build keeps the previous build; `--frontend-cmd` no longer swallows later options; missing build tools (`npx`, the frontend command) exit 4.
- `frontend export` also writes `python-bridge.d.mts`; `doctor --json` prints JSON on unsupported platforms too.
- Packaging: `websockets>=15.0`; classifiers list Linux and Python 3.11/3.13 only.
- Docs: corrected security claims (ADR-006 amendment, ADR-016, ADR-017); example pages ship a CSP; the API Explorer runs fixtures by absolute path with a fixed environment and gates `os.setEnv` and other state-changing routes.

# P09.02 platform matrix: evidence

Date 2026-12-04. Summary in `maintenance/compatibility.json` and `docs/platforms.md`.
Lab machines are named generically here; their addresses stay out of the repository.

## Logs (one per command)

| Log | Platform | Command | Result |
|---|---|---|---|
| `windows-tests.log` | Windows Server 2022 lab, CPython 3.13.18 | `uv run python -m pytest -p no:cacheprovider -q -n 4 -rs --tb=short tests` in a git clone of this revision plus the working-tree diff (`core.autocrlf=false`), renderer build copied in, `tools/sync_bridge.py` run | 3499 passed, 0 failed, 498 skipped (reasons in the log: 287 "native: Xvfb not installed", the rest POSIX-only behaviour such as modes, signals, FIFOs, `/proc`, the POSIX stand-in runtime) |
| `windows-smoke.json` | same, interactive session | the `tests/e2e/test_wayland_smoke.py` scenario on `neutralino-win_x64.exe` 6.11.0 (installed with `neutralino runtime install`, sha256 matches the lock) and WebView2 158 | page RPC `{"echo": "ž"}` in both windows, title `smoke ✓` round trip, second window closed, exit code 0 |
| `linux-lab-wayland.log` | Debian 13 lab, KDE `kwin_wayland --virtual` 6.3.6, WebKitGTK 2.54.3 | `NEUTRALINO_TEST_WAYLAND=1 uv run pytest -q -rs tests/e2e/test_wayland_smoke.py` inside `dbus-run-session -- kwin_wayland --virtual --exit-with-session` | 2 passed (live-Wayland and Xvfb variants), no skips |
| `python311-unit.log` | Linux, CPython 3.11.18 | `UV_PROJECT_ENVIRONMENT=<scratch> uv sync --locked --python 3.11`, then `PYTHONWARNDEFAULTENCODING=1 uv run --python 3.11 pytest -q -n auto tests/unit tests/protocol` | 3686 passed, 1 skipped (NTFS junctions, Windows only) |
| `encoding-guard-unit.log` | Linux, CPython 3.13 | `PYTHONWARNDEFAULTENCODING=1 uv run pytest -q -n auto tests/unit tests/protocol` with the new `error::EncodingWarning:neutralino` filter | 3685 passed, 1 skipped |

The full gate (`tools/check_all.sh`) for this phase is recorded in `reports/consolidation/p09/`.

## Screens (`screens/`, Windows, read)

- `windows-settings.png`: `examples/workspace/settings`. Tabs, avatar, inputs and button render.
- `windows-crud.png`: `examples/crud`. 100,000 SQLite rows, filters and the virtualized table render.
- `windows-built-app.png`: `neutralino init "app é" --template python-ui --name "Win App é"`, then `neutralino build`, started from the build with `python -I boot.py` (what `run.bat` runs). The non-ASCII title and path survive.

The capture covers the window rectangle only. The strip on the right edge is the window's invisible DWM border showing the desktop behind it.

## Windows defects found and fixed (each failed on the lab before the fix)

1. Text I/O used the locale encoding (cp1252 on Windows) in 32 package lines and 71 tool lines: build manifests, licences, supervisor files, npm and pip output. Now every one names UTF-8. Guard: `PYTHONWARNDEFAULTENCODING=1` in `tools/check_all.sh` plus `filterwarnings = ["error::EncodingWarning:neutralino"]`. Verified by reverting one call: the run then fails.
2. `ui.DateTimePicker` time zones: Windows has no IANA database. Added `tzdata; sys_platform == 'win32'` (locked).
3. `updates.archive`: zip member names with `\` were refused on Linux but accepted on Windows, because zipfile rewrites them there. Names are now checked as stored (`orig_filename`).
4. `AsyncClient.from_auth_file` on a directory raised a raw `PermissionError` on Windows. It now raises `CredentialsError("... not a regular file")`.
5. `tools/build_assets.py` and `tools/generate_catalogue.py` sorted paths with WindowsPath's case-insensitive order, so their digests and catalogue differed per OS. They now sort by path parts (Linux output unchanged).

Test-side portability: path expectations use the native separator, and the RPC progress bound follows the measured time (Windows sleeps in 15.6 ms steps). The snapshot race test no longer recurses through Windows' `os.walk`-based rmtree. Tests read UTF-8 explicitly. The update CLI check publishes the host's platform key. Tests of Linux-only behaviour carry a `skipif(win32)` with the reason: XDG and Wayland rules, POSIX modes, the fake `gh` script, the gate recorder, coreutils fixtures, and `resource`.

## Not verified

- **Windows:** `run.bat` itself (the lab has no `py` launcher), the native UI suite (its harness is Linux/Xvfb), tray, dialogs, notifications and clipboard. Managed install and update apply are Linux-only by design; check, stage, locks and zip archives run in the unit suite on Windows.
- **Owner's desktop:** the live KDE session was not used. The manual checklist (`reports/manual-checklist.json`, 20 items) is not run.
- **Other platforms:** Linux ARM and macOS were not run (no access).

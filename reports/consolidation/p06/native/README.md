# P06.03 native examples (39 rows)

Branch `p06-native`. Sources: `examples/native/<name>.py` (39 files). Tests: `tests/ui/test_native_examples_native.py`
(19 tests, real Neutralino runtime under the private Xvfb) with the page helper `tests/ui/native_examples_driver.mjs`.
`uv run python tools/close_coverage.py --phases P06` lists no `native.` gap (log: `close_coverage.log`). Coverage JSON
was not written.

Every example: module docstring with `Run:`, `ROUTES` (the exact native allow list; the app is built with
`profile="custom", native_allow_list=ROUTES`), `build(app, root=None, route="/")` returning its components by name,
`main()`. Nothing runs on import. Native calls go through `app.native.<namespace>` from async handlers (the examples
need `ui.AsyncApplication`). Filesystem work stays in a temporary sandbox directory the example creates; anything that
removes, trashes, runs a command, spawns a process, prints or touches the clipboard needs a confirmation or an explicit
switch. Tests build several examples on one application per group (each on its own route; the allow list is the union
of their `ROUTES`; exact-list checks use their own application: `test_app_config_exact_allow_list`).

## Evidence (commit and environment in each log)

| Log | Command |
|---|---|
| `pytest.log` | `nice -n 10 uv run pytest -q -p no:cacheprovider tests/ui/test_native_examples_native.py` (19 passed; a second run also 19 passed) |
| `ruff-check.log` | `uv run ruff check .` |
| `ruff-format.log` | `uv run ruff format --check .` |
| `pyright.log` | `uv run pyright` (strict, examples and tests included) |
| `close_coverage.log` | `tools/close_coverage.py --phases P06` filtered for `native.` rows |

Environment: Linux 6.12 (Debian 13), Python 3.13, pinned runtime from `.upstream`, private Xvfb (no window manager),
sandbox HOME, PATH stubs for zenity/notify-send/xdg-open/gio.

## Tests by group

| Test | Rows |
|---|---|
| `test_filesystem_read_write`, `_binary`, `_directory`, `_stats_permissions`, `_trash`, `_watcher` | native.filesystem.* (6) |
| `test_app_broadcast_config_storage_resources_mount`, `test_app_config_exact_allow_list`, `test_app_lifecycle_pids_and_guarded_exit`, `test_app_lifecycle_restart_starts_the_runtime_again` | native.app.* (6) |
| `test_clipboard_text_and_image` | native.clipboard.* (2) |
| `test_computer_displays_mouse_system_info` | native.computer.* (3) |
| `test_dialogs_open_save_folder_message_box` | native.dialogs.* (4) |
| `test_os_env_exec_locale_paths`, `test_os_notification_open_external_sound`, `test_os_spawn_process_and_tray` | native.os.* (9) |
| `test_window_controls_always_on_top_borderless`, `test_window_events_icon_menu_snapshot_states`, `test_window_multi_window` | native.window.* (9) |

## What the tests prove, and what they do not

Observed for real: files and modes on disk, stored/read values, runtime pids and exit (also `app.exit` ending the
runtime and `restart_process` starting a second one, which the test kills), clipboard text/HTML/image round trips,
`xdotool` pointer position, window title/size/position through the API, X11 `_MOTIF_WM_HINTS` for borderless, managed
child windows (open, rename, focus, relay, close), `spawnedProcess` and `watchFile` events from the runtime, `server.mount`
served over HTTP with the image decoded, the generated WAV fetched and valid, the snapshot PNG, dialog and notification
arguments in the stub log.

Manual-only (entries added to `reports/manual-checklist.json`, covers `[]` so no API verdict changes; the generated
`docs/manual-checklist.md` was not regenerated): `MC-NATIVE-WINDOW-EVENTS`, `MC-NATIVE-TRAY-CLICK`,
`MC-NATIVE-MENU-CLICK`, `MC-NATIVE-PRINT-SNAPSHOT`, `MC-NATIVE-RESOURCES-BUNDLE`, `MC-NATIVE-DESKTOP-EFFECTS`.

## Limitations and deviations (all deliberate, none hidden)

- Window events: under Xvfb only `windowHide`/`windowShow` are emitted (measured). The other eight events are proven
  only as subscriptions plus the handler (events delivered locally with `events.dispatch`). `trayMenuItemClicked`
  and `mainMenuItemClicked` likewise (the latter is macOS-only in the pinned runtime).
- Print: calling `window.print` under Xvfb blocks the runtime on the modal dialog and the connection is lost, so the test
  covers Snapshot and the cancelled confirmation, never the print call itself (MC-PRINT stays unverified).
- Resources: from a directory (not a packed `resources.neu`) `resources.getFiles` lists the staged files with odd paths and
  read/stats/extract fail with a native error; the page shows the code and a hint. The positive path is the existing bundle
  integration test plus `MC-NATIVE-RESOURCES-BUNDLE`.
- `app.broadcast` reaches the pages only, `events.broadcast` also the Python connection (measured; the page side is
  checked with a test-only listener). The example's page cannot show the page-side receipt without a JS module.
- `window.create` (unmanaged copy of the process) is not called: `multi_window` uses the managed `app.window(...)`
  (`windows.create`). The row also lists `app.window.create`; it is covered by name only through that managed path.
- `borderless`: `window.beginDrag` is accepted but a click is not a pointer press, so nothing moves from the example
  (MC-DRAG covers the real drag). The Web Audio beep of the `sound` row and the AreaChart of `system_info` (a ring
  progress shows live memory) are not implemented; `sound` plays Python-generated WAV through `<audio>`.
- `trash` needs the freedesktop trash; the test keeps the sandbox inside the sandbox HOME so nothing reaches the real
  trash. `lifecycle` Restart/Exit are disabled unless started with `--allow-exit`.
- `locale.py` removes its own directory from `sys.path` first because its name shadows the standard library `locale`.
- Select components deselect when the shown option is chosen again: tests never re-choose the current option.
- The worktree needed `src/neutralino/_data/renderer` (git-ignored build output) copied from the main checkout to run
  UI tests; it is not committed.

No SDK bug was found; no `src/` file was changed.

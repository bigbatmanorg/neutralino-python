# ADR-014 Development reload and portable build layout

Status: accepted (2026-12-03)

## Reload
- Evidence: the official client (`src/api/init.ts`) reloads the page on the event `neuDev_reloadApp` when `NL_ARGS` contains `--neu-dev-auto-reload`.
- Decision: `neutralino run --watch` runs the explicit entry script as a child with `NEUTRALINO_DEV_RELOAD=1`; the application then adds `--neu-dev-auto-reload` to its runtime arguments. Frontend changes -> the watcher sends SIGUSR1 to the app process -> the app broadcasts `neuDev_reloadApp` (native `app.broadcast`) to every page it owns. Backend (`*.py`) or `neutralino.config.json` changes -> controlled restart of the app process (SIGINT, bounded wait, terminate, kill): new runtime, new RPC session and generation, pending calls fail, registrations come from the restarted code, no state migration. Polling (200 ms) with 250 ms debounce, no dependency; `dist`, `.venv`, `venv`, any directory containing `pyvenv.cfg`, `node_modules`, `.git`, caches excluded and not walked. A second Ctrl-C/SIGTERM during shutdown escalates (terminate, then kill), so the watcher never exits leaving the app running. On Windows (no SIGUSR1) frontend changes restart the app.
- `AsyncApplication.restart()` is the in-process supervised restart used by applications themselves (tested during an active stream).

## Build
- `neutralino build` stages a directory, not an installer or single executable: `runtime/` (pinned binary verified against the lock + upstream licences), `app/` (entry, Python sources, config, static frontend or `resources.neu`), `vendor/` (the installed `neutralino` and `websockets` packages, pure Python), `run.sh`/`run.bat` (run the entry with `python -I`, `NEUTRALINO_RUNTIME` and `vendor/` on `sys.path`), `licenses/`, `manifest.json`, `checksums.txt`.
- The target machine needs Python >= 3.11 and the platform webview; no Node, no network. Verified on this machine: the built app runs with `/usr/bin/python3` (no websockets installed system-wide) inside `unshare -rn` (no network), with a PATH that has no node/npm.
- The build is staged in a sibling temp dir and swapped in only on success, so a failed build keeps the previous one; preconditions (pinned runtime, `npx`, the frontend command) are checked first.
- `--bundle` packs `resources.neu` with the pinned official `@neutralinojs/neu@11.8.0` through `npx` at build time only; the SDK never implements the archive format.

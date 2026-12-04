# API Explorer

An interactive tour of the SDK: every native route from the reviewed inventory
(`contracts/api-inventory.json`) with its Python name, parameters, safety class,
platforms and modes, and a form to call it **for real** through the SDK's typed
wrappers. It also shows an event monitor, an RPC demo, a stream with cancel and
a managed-window demo.

```sh
uv run python examples/api_explorer/app.py
```

Plain HTML/CSS/JS, no framework and no build step beyond the generator below.

## Files

| Path | What it is |
| --- | --- |
| `app.py` | Python backend: `create_app(**overrides)` builds the application; exposes the functions the page may call. |
| `frontend/index.html`, `app.js`, `styles.css` | The explorer page. |
| `frontend/window.html`, `window.js` | Page of the managed window opened by the window demo. |
| `frontend/catalog.json` | **Generated** inventory subset (do not edit). |
| `frontend/neutralino.js`, `python-bridge.mjs` | **Generated** copies of the pinned official client and the SDK RPC companion. |

Regenerate the static assets after the inventory or the companion changes, and
check them in CI:

```sh
uv run python tools/generate_explorer.py          # write
uv run python tools/generate_explorer.py --check  # exit 1 if they drifted
```

## Safety model

The page gets **no generic native-call proxy**. It can call only these exposed
functions: `explorer_info`, `explorer_catalog`, `explorer_events`,
`explorer_call`, `rpc_demo`, `stream_demo`, `window_open`, `window_close`,
`window_list`. `explorer_call(entry_id, args, confirm=False)` is a narrow,
example-only dispatcher:

1. **Only wrapped entries.** The entry must be in the inventory with
   `status == "wrapped"`. It runs the generated wrapper named by the inventory
   (`python.namespace` / `python.name`) on the session's client.
   `window.create` is refused; use the window demo (`app.windows.create`).
2. **Arguments.** Names must be the inventory's `python_name`s; required ones
   must be present; `str`/`int`/`float`/`bool` values are type-checked.
3. **Paths.** Every `path`-typed argument is resolved (relative to the session
   temp root, following symlinks) and refused unless it lies inside the
   per-session temp root. The app creates that root at start and deletes it at
   shutdown.
4. **Processes.** `process-spawn` entries never take a typed command. The page
   picks a fixture by name (`echo-hello`, `printf-lines`, `ls-temp-root`).
   Each fixture runs its program by absolute path (`/usr/bin/echo`,
   `/usr/bin/printf`, `/usr/bin/ls`, resolved on the fixed path `/usr/bin:/bin`
   when the module is imported, before any page call) and with a fixed
   environment (`PATH=/usr/bin:/bin`, `LC_ALL=C`) that replaces the runtime's.
   So a file named `ls` written into the temp root, or a `PATH`/`LD_PRELOAD`
   set through `os.setEnv`, cannot change what runs. `envs` is not accepted
   from the page; `os.updateSpawnedProcess` only targets processes the
   explorer spawned. The runtime config also sets `commandAllowList` to those
   absolute paths. That list is not a shell filter: upstream checks only the
   first token, and `$(...)` or backticks inside double quotes still reach
   `/bin/sh` (ADR-006). It only stops other programs.
5. **Desktop classes are off by default.** `input-simulation`, `process-exit`,
   `blocks-runtime`, `clipboard-write`, `gui-dialog`, `window-gui`, every
   `desktop-*` class, `updater.install` and `os.setEnv` are refused unless the
   app was started with `EXPLORER_ALLOW_DESKTOP=1` **and** the call has
   `confirm=True`. `os.setEnv` is here because every later child process of
   the runtime inherits the variable.
6. **Confirmation.** Every entry that is not read-only needs `confirm=True`.
   The page shows a checkbox for these entries. Read-only means the `safe`,
   `fs-read` and `display` classes, plus the `get_*`/`is_*` getters of the
   `window` and `storage` classes, except these entries, which need
   confirmation because they create or close runtime resources or send events
   to other connections (the backend included): `filesystem.createWatcher`,
   `filesystem.removeWatcher`, `filesystem.openFile`,
   `filesystem.updateOpenedFile`, `app.broadcast`, `events.broadcast`,
   `extensions.broadcast`, `extensions.dispatch` and `debug.log`.

Results come back as `{"ok": true, "value": ...}` or
`{"ok": false, "code": ..., "message": ...}`. Native failures keep the
upstream `NativeError.code` (for example `NE_FS_FILRDER`) and set
`"native": true`. Refusals use `EXPLORER_*` codes and set `"refused": true`.
Bytes results are returned as `{"$bytes": "<base64>", "length": n}`.

Desktop opt-in:

```sh
EXPLORER_ALLOW_DESKTOP=1 uv run python examples/api_explorer/app.py
```

Even then, each desktop call still needs its confirmation box ticked.

The menu badge shows each entry's gate (`read-only`, `confirm`, `fixture`,
`desktop`, `unsupported`, `not-wrapped`). `explorer_catalog()` computes it
with the same `classify()` function the dispatcher enforces.

> **Note:** this protects the explorer's RPC surface only. At Neutralinojs
> v6.11.0 the page and the Python backend have the same native privileges
> (ADR-006), so the page could call `Neutralino.*` routes directly. The
> explorer cannot set a `nativeAllowList`: the same list would stop its backend
> from calling the routes it demonstrates. The page has a restrictive CSP
> instead (scripts from the app only). In your own application, keep
> `nativeAllowList` minimal, add a CSP, and expose narrow Python functions
> rather than a generic proxy (ADR-017).

## Panels

- **Native namespaces:** a menu generated from the catalog, with a filter and
  an "only callable" switch. Arrow keys, Home and End move between entries.
- **Entry:** the Python signature, safety class and gate, return type,
  platforms, modes, native error codes, events and notes. It also has parameter
  editors (paths are pre-filled inside the temp root) and the result or error
  in an `aria-live` region.
- **RPC demo:** a plain function running on a worker thread, plus an
  application error (`RpcError("DEMO_FAILURE")`).
- **Stream and cancel:** an async generator with `ctx.progress()`. Cancel
  aborts the stream; the generator sees `ctx.cancelled` and emits an SDK event.
- **Window demo:** `app.windows.create("/window.html")` opens a second runtime
  session that calls the same Python functions. Close stops only that session.
- **Event monitor:**
  - `native`: events Python receives on `app.events.on("*")`.
  - `sdk`: local `EventBus.dispatch` events.
  - `page`: events the page itself receives through `Neutralino.events.on`.

  Python forwards the first two to the page with `app.frontend.notify`. The RPC
  channel's own event is filtered out.

## Tests

`tests/e2e/test_example_explorer.py` checks the following:

- The generated assets are current.
- The catalog covers every wrapped entry.
- Real calls work: `computer.getArch`, `os.getEnv`, and write/read inside the
  temp root.
- The refusals fire, the gate of every state-changing entry, and that the
  fixture programs cannot be swapped through `filesystem.writeFile` +
  `filesystem.chmod` + `os.setEnv` (with and without the opt-in).
- The real page runs one entry through its own form (`create_app(selftest=...)`
  sets the `NL_EXPLORER_SELFTEST` global) and broadcasts what it showed.
- The window demo opens and closes a window.

The policy tests run without the runtime; all native tests run under a private
Xvfb with an isolated HOME.

# Architecture and configuration rules

| Object | Role |
|---|---|
| `neutralino.Application` / `neutralino.AsyncApplication` | Python launches the pinned runtime in a private instance directory, connects as an extension, serves exposed functions, stops everything it owns. |
| `neutralino.Extension` / `neutralino.AsyncExtension` | The runtime started this Python program (`extensions[].command`); adopt the stdin bootstrap, serve, exit when the runtime closes the connection. |
| `neutralino.AsyncClient` / `neutralino.Client` | One authenticated connection with typed namespaces (`client.filesystem`, `client.window`, ...), `events`, `invoke_native`. |
| `ui.Application` / `ui.AsyncApplication` | Python-defined UI on top of the core application (`app.native` is the core application). |
| `app.windows` | Managed windows: one extra owned runtime per window. |
| `app.frontend` | Call functions that pages registered with `backend.register(name, fn)`. |
| `python-bridge.mjs` | Page side: `PythonBackend(NL_PYTHON_EXTENSION_ID)` with `invoke`, `stream`, `emit`, `discover`, `register`. |

## Lifecycle

`run()` blocks until the window closes or Ctrl-C, then shuts down: RPC peers get `bye`, the socket
closes, the runtime gets SIGTERM (then terminate/kill after `Limits.shutdown_grace`), the private
directory is removed. `start()` returns once the session is READY; `shutdown()` is idempotent;
`request_stop()` is safe from any thread; `restart()` starts a fresh runtime (pending calls fail with
`DISCONNECTED`). Constructing an application creates no process.

Children started through the runtime (`os.spawn_process`, background `exec_command`) outlive
`shutdown()`. Stop them first:

```python
async def stop_children(app) -> None:  # `app`: a running neutralino.AsyncApplication
    for proc in await app.client.os.get_spawned_processes():
        await app.client.os.update_spawned_process(proc["id"], "exit")
```

Use `spawn_process` for anything long-running; background `exec_command` children are not listed.

## Configuration the SDK enforces

- `Application(config=...)` takes a dict or a `neutralino.config.json` path. Without a config the
  `nativeAllowList` is the SDK minimum (`app.broadcast`, `app.exit`, `extensions.dispatch`,
  `extensions.getStats`); `native_allow_list=[...]` adds routes, `"*"` allows all.
- `nativeAllowList`/`nativeBlockList` must allow `extensions.getStats` and `app.broadcast`
  (start-up fails otherwise) and should allow `extensions.dispatch` (page to Python calls).
- Forced: `enableServer`, `enableNativeAPI`, `enableExtensions`, `exportAuthInfo`. Defaults when
  unset: `port: 0`, `storageLocation: "system"`, `tokenSecurity: "one-time"`.
- Refused with `ValidationError`: any `tokenSecurity` other than `"one-time"`; runtime arguments that
  undo the instance config (`--path`, `--config-file`, `--mode`, `--enable-server`, ...);
  `dataLocation` other than `"app"`; `storageLocation: "app"`. `mode="cloud"` works but logs a
  warning because the runtime then binds every network interface.
- Window calls wait until the runtime's window exists; outside window mode the getters raise
  `UnsupportedError`.

## Limits

Native messages 8 MiB (`neutralino.Limits.max_message_bytes`), RPC messages 4 MiB, stream items
256 KiB (`neutralino.RpcLimits`). Native calls take `timeout=`; a timeout raises
`CallTimeoutError` with `outcome_unknown = True` and nothing is retried. For large files use
`filesystem.open_file` plus `update_opened_file` events.

# neutralino-python guide

## Pieces

| Object | Role |
|---|---|
| `Application` / `AsyncApplication` | Python launches the pinned runtime in a private instance directory, connects as an extension, serves exposed functions, and stops everything it owns. |
| `Extension` / `AsyncExtension` | The runtime started this Python program (`extensions[].command`); adopt the stdin bootstrap, serve, exit when the runtime closes the connection. |
| `AsyncClient` / `Client` | One authenticated connection to a runtime with typed namespaces (`client.filesystem`, `client.window`, ...), `events`, and `invoke_native` for anything else. |
| `app.windows` | Managed windows: one extra owned runtime per window. |
| `app.frontend` | Call functions that pages registered (`backend.register(name, fn)`). |
| `python-bridge.mjs` | Page side: `PythonBackend(NL_PYTHON_EXTENSION_ID)` with `invoke`, `stream`, `emit`, `discover`, `register`. |

## Native API

Every route of `contracts/api-inventory.json` with status `wrapped` is a method named in snake case on the namespace of the same name: `filesystem.readBinaryFile` -> `await client.filesystem.read_binary_file(path, pos=..., size=...)`.

- Required arguments are positional; options the official client takes from an object are keyword-only; optional arguments the client takes positionally (`broadcast(event, data)`) stay positional.
- `UNSET` (the default) omits a field from the wire payload; `None` sends JSON `null` (the runtime treats null as absent, except `storage.set_data(key, None)` which removes the key).
- Paths accept `os.PathLike` and are passed with `os.fspath`, never normalised. Bytes arguments accept bytes-like objects; binary results are `bytes`.
- Returns are typed with TypedDicts using the upstream key names (`neutralino.api.types`).
- Native errors raise `NativeError` with the upstream `code` and `message` (`NE_FS_FILRDER`, ...). Every call takes `timeout=` (seconds); a timeout raises `CallTimeoutError` with `outcome_unknown = True`, and nothing is retried.
- Client helpers are reproduced exactly: `window.set_size` merges `window.getSize` first; `window.create` builds the same command line as the JS client; `extensions.dispatch` waits for the target to connect; `clipboard.read_image(format)` converts pixels like the client; `net.get/post/...`; `updater.*` (ADR-009).
- `app.exit()` and `app.kill_process()` get no reply: they return when the connection closes. In window mode on Linux the pinned runtime crashes on `app.exit` (ADR-005); `Application.shutdown()` uses SIGTERM instead.
- `window.*` calls wait until the runtime's window exists (ADR-011/012); calling them earlier crashes the pinned runtime. The wait counts against the call's `timeout`, and ends with `ConnectionLostError` if the session closes first. Outside window mode the runtime discards window calls: getters (`get_title`, `is_maximized`, ...) then raise `UnsupportedError` instead of returning `None`.
- Raw `app.restart_process()` and `window.create()` start runtimes the SDK does not own, pointing at the Application's private instance directory (deleted when it stops). Use `Application.restart()` and `app.windows.create()` instead.

## Events

```python
sub = client.events.on("watchFile", handler)  # handler(Event); coroutine or plain function


@client.events.on("spawnedProcess")
def on_proc(ev): ...


client.events.once("windowFocus", handler)
async for ev in client.events.stream("openedFile"):
    ...
await client.events.broadcast("myEvent", {"x": 1})  # native events.broadcast
client.events.dispatch("local", data)  # local Python subscribers only
```

Each subscription has its own bounded queue (default 512) and runs one event at a time in order. Plain-function handlers run on a daemon worker thread; coroutine handlers on the loop. An exception is logged and reported to `events.on_error`; the subscription keeps running. If a subscription falls behind past its queue size it is stopped and reports `QueueFullError` - events are never dropped silently.

## Exposing functions

```python
@app.expose()  # name = function name
def get_users(department: str): ...


@app.expose("users.count", schema={"type": "object", "properties": {"min": {"type": "integer"}}})
async def count_users(ctx: RpcContext, min: int = 0) -> int: ...


@app.expose(stream=True)  # generators and async generators stream
def lines(path: str, ctx: RpcContext):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if ctx.cancelled:
                return
            yield line
```

- Only registered functions are callable; names are case-sensitive; no module scanning or eval. Discovery lists names, parameters, schema and stream mode, plus `description` only when you pass one (docstrings are never published).
- Parameters are named (a JSON object). Unknown or missing parameters, and values that do not match simple annotations (`str`, `int`, `float`, `bool`, `list`, `dict`, unions) or the optional JSON-schema subset, fail with `INVALID_PARAMS`.
- A parameter named `ctx` receives `RpcContext`: `ctx.cancelled`, `await ctx.wait_cancelled()`, `ctx.progress(current=..., total=..., message=...)` (thread-safe, coalesced to 10/s), `ctx.client` (native API of the calling window), `ctx.window`, `ctx.peer`, and `ctx.run(coro)` to call async SDK code from a plain function.
- Return values must be JSON with integers within +-(2**53-1). In RPC messages, integral floats (`1.0`) count as integers, as in JavaScript. Raise `RpcError(code, message, details)` for an application error; any other exception becomes `INTERNAL_ERROR` without details.

## Threads, loops and cancellation

- `AsyncApplication`, `AsyncClient` and `AsyncExtension` run on your asyncio loop. Nothing user-defined runs on the socket reader.
- Plain-function handlers run on a bounded pool (default 4 workers); at most 32 calls per page are active, further calls get `BUSY`. Sync generators are advanced one item at a time on the pool. A sync generator abandoned while `next()` runs (cancel, timeout) is closed on that same worker as soon as `next()` returns, so its `finally`/`with` blocks run; the CANCELLED/TIMEOUT reply is sent at once and never waits for a free worker.
- The blocking `Application` and `Client` run a private loop thread. Calling a blocking method from that loop's thread, or from a thread that runs another asyncio loop, raises `RuntimeError` instead of deadlocking. Plain handlers run on worker threads and may use the blocking API.
- Cancellation is cooperative. Async handlers are cancelled; plain functions see `ctx.cancelled` and their late result is discarded. Threads are never killed; `shutdown()` waits `Limits.shutdown_grace` and logs what is still running.
- Streams use credit: the producer pauses when the consumer has not granted credit (default window 16, max 64). Producing each item is bounded by the method's `timeout` (or `RpcLimits.stream_idle_timeout`, 30 s); waiting for credit by `stream_idle_timeout`.
- Stream terminal metadata (the final `result` value, `null` by default) comes from a sync generator's `return value` or `ctx.set_result(value)` (async generators cannot return a value). The page reads it from `await iterable.result` after consuming the stream to the end; leaving the loop early rejects `result` with `CANCELLED`.
- Cancelling a stream: the page leaves its `for await` loop. Python uses `async with app.frontend.stream(...) as s:` (or `await s.aclose()`), which sends `cancel` even when the loop is left early.
- A handler deadline produces `TIMEOUT`; a `TimeoutError` the handler raises itself is reported like any other exception (`INTERNAL_ERROR`).
- Progress (both directions) is rate-limited to 10/s with only the latest value kept, and that latest value is always delivered before the terminal message. Progress is advisory: both consumers tolerate a gap (a lost update) and drop stale or duplicate updates.
- RPC handlers and plain-function event handlers run on daemon threads: a handler that never returns cannot keep the interpreter from exiting after shutdown. It is reported, not killed.
- Shutdown is bounded: event handlers (plain functions and coroutines) and RPC tasks still running after `Limits.shutdown_grace` are logged as a warning (`EventBus.aclose()` also returns the names of the event subscriptions whose handlers did not stop) and left behind instead of blocking `close()` forever. `close()` reports event handlers still running after `Limits.shutdown_grace`, plain functions included.
- When the runtime connection ends on its own, `events.stream()` iterators and pending `events.wait_for()` raise `ConnectionLostError`, and handler subscriptions stop after the events they already accepted.
- When you close the session yourself, streams simply end (`StopAsyncIteration`) and pending or new `wait_for()` calls raise `NotReadyError`.
- `events.wait_for("*")` matches any event.
- `off()`/`unsubscribe()` may be called from any thread, including a plain handler; once they return, no queued event is delivered.

## Lifecycle

`Application.run()` blocks until the window closes (the runtime exits) or Ctrl-C, then shuts down: RPC peers get `bye`, the socket closes, the runtime gets SIGTERM, then terminate/kill after the grace period, the private directory is removed. `start()` returns once the session is READY; `shutdown()` is idempotent. `restart()` starts a fresh runtime and session; pending calls fail with `DISCONNECTED`.

With `AsyncApplication` (core or `ui`) under `asyncio.run(main())`, Ctrl-C cancels `await app.run()`, which still shuts down as above, and then `asyncio.run` raises `KeyboardInterrupt` (exit status -2 / 130). For a quiet exit 0, catch it at the top: `try: asyncio.run(main()) except KeyboardInterrupt: pass`.

Shutdown stops the runtimes the SDK launched, not processes your app started through them. Upstream gives every `os.spawn_process` and `os.exec_command(background=True)` child its own process group and does not stop it when the runtime exits, so such a child keeps running after `shutdown()`. Stop your children before calling `shutdown()` (shown with `AsyncApplication`):

```python
for proc in await app.client.os.get_spawned_processes():
    await app.client.os.update_spawned_process(proc["id"], "exit")  # SIGINT to its process group
```

Background `exec_command` children are not in that list; use `spawn_process` for anything long-running.

SDK-launched runtimes (the application and its managed windows) run with umask 077. Files and directories the app creates through native APIs (`filesystem.write_file`, `create_directory`, `window.snapshot`, programs started by `exec_command`) are therefore 0600 and 0700. Set the mode explicitly (`filesystem.set_permissions`) when other users or groups must read them. A runtime that starts Python as an extension keeps the umask it was started with.

## Configuration

`Application(config=...)` takes a dict or a path to `neutralino.config.json`. Without a config the SDK sets `nativeAllowList` to its own minimum (`app.broadcast`, `app.exit`, `extensions.dispatch`, `extensions.getStats`); `native_allow_list=[...]` adds routes and `"*"` allows every route. The same list applies to Python's own native calls (docs/security.md, ADR-006/017). `ui.Application(profile="restricted" | "trusted" | "custom")` picks a list for UI apps. `neutralino init` scaffolds both. The SDK writes a copy into the private instance directory: every key you set is kept, unknown keys included; it forces `enableServer`, `enableNativeAPI`, `enableExtensions`, `exportAuthInfo` (also inside `modes.*`), adds its extension id, mounts your resources at `/app/`, and defaults `port: 0`, `storageLocation: "system"`, `tokenSecurity: "one-time"` when unset. `nativeAllowList`/`nativeBlockList` must allow `extensions.getStats` and `app.broadcast` (startup fails otherwise) and should allow `extensions.dispatch` (page -> Python calls; a warning is logged if it is blocked). Extensions (`Extension`, `from_stdin`, `from_auth_file`) also use `app.getConfig` for the automatic window gate. If it is blocked, connect still succeeds, a warning is logged, and `window.*` calls wait for a window event (pass `window_ready=True` outside window mode).

Any `tokenSecurity` other than `"one-time"` is refused (upstream treats every other value as `"none"`, and the runtime's HTTP server would then hand the token to any local process, ADR-016). Cloud mode is never chosen by the SDK; `mode="cloud"` or `defaultMode: "cloud"` works but logs a warning, because the runtime then binds every network interface. Runtime arguments that would undo the instance config (`--path`, `--config-file`, `--res-mode`, `--document-root`, `--enable-server`, `--enable-native-api`, `--enable-extensions`, `--export-auth-info`, `--mode`) are refused. Settings that would break the private instance directory are refused with `ValidationError` as well: `dataLocation` other than `"app"` (the auth token would be exported to a shared per-user directory) and `storageLocation: "app"` (storage would live in the instance directory, which is deleted at shutdown), at top level, under `modes.*` or as `--data-location`/`--storage-location` arguments. `null` for `modes`, `cli`, `logging` or `globalVariables` is refused as well.

`app.windows.create()` works only while the application is running; windows still being created when it stops are stopped too. `restart()` may be called while `run()` waits; `run()` then keeps waiting on the new runtime. `request_stop()` is safe from any thread. The blocking `Application` refuses `start()`/`shutdown()`/`restart()` from its own loop thread (an async handler) with `RuntimeError` instead of deadlocking, and Ctrl-C during `start()` stops what was launched.

## Data limits

Native messages are limited to 8 MiB (`Limits.max_message_bytes`), RPC messages to 4 MiB, stream items to 256 KiB. For large files use `filesystem.open_file` + `update_opened_file` streaming events, or raise the limit explicitly.

## Loading the page side

`python-bridge.mjs` is an ES module and does not bundle the official client. Load the official `neutralino.js` once, call `Neutralino.init()` exactly once, then create one `PythonBackend` per page:

- **Script tag (plain HTML).** `<script src="neutralino.js"></script>` defines `window.Neutralino`; `import { PythonBackend } from './python-bridge.mjs'` in a `<script type="module">`, and `new PythonBackend(NL_PYTHON_EXTENSION_ID)` picks up `globalThis.Neutralino`.
- **ESM / bundler (React, Vue, Svelte).** Copy the files with `neutralino frontend export src/bridge`. It writes `python-bridge.d.mts` next to the `.mjs` so TypeScript resolves the types. The React example does the same copy with its own `npm run prepare-bridge` script. Keep `neutralino.js` as a static asset loaded by a script tag, and import the companion from your sources.
- **Injection.** Pass the client explicitly: `new PythonBackend(id, { neutralino: myClient })`, for example when the official client is imported as a module (`import * as Neutralino from '@neutralinojs/lib'`) or in tests. The object needs `events.on/off` and `extensions.dispatch/getStats`.

Every call's `timeoutMs` and `signal` apply from the moment of the call, including while the handshake is still in progress; a handshake that timed out is retried by the next call. Calls also settle at their deadline, on abort and on `dispose()` when the official `extensions.dispatch()` never settles (it queues messages while the extension is disconnected). `emit()` rejects `TIMEOUT` when the notification is not handed to the runtime within `timeoutMs`, and `DISCONNECTED` on dispose. Strings or keys containing a lone UTF-16 surrogate are rejected with `PROTOCOL_ERROR` before sending, because the runtime cannot parse them. `dispose()` is automatic on `pagehide` and `serverOffline`, safe right after construction (React StrictMode mounts and unmounts at once), and removes every listener the bridge added, including those registered with `backend.on(...)` and those still being registered.

## Packed bundles (resources.neu)

`Application(resources="app.neu")` runs the runtime in bundle mode. The runtime then reads `neutralino.config.json` from inside the bundle, not the copy the SDK stages (ADR-015), so the bundle must be built for the SDK: `neutralino build --bundle` packs your config with the required flags and the fixed backend id `org.neutralinopython.backend`, which the SDK uses by default for `.neu` resources. A bundle built otherwise fails at startup with an error naming what its config lacks. The built app's `run.sh`/`run.bat` set `NEUTRALINO_RESOURCES` so the same `app.py` loads `app/resources.neu`. `updater.install()` replaces the bundle the application was started from.

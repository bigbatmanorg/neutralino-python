# Native API conventions

Source of truth: `contracts/api-inventory.json` of this version (144 entries: 138 `wrapped`,
4 `sdk-equivalent`, 2 `js-only`). The installed offline reference `reference/native.md` and the
manifest `manifests/native.json` list every route, its Python method, arguments and return type.

## Naming

| Upstream route | Python |
|---|---|
| `filesystem.readBinaryFile` | `client.filesystem.read_binary_file(path, pos=..., size=...)` |
| `os.showOpenDialog` | `client.os.show_open_dialog(...)` |
| `window.setTitle` | `client.window.set_title(title)` |
| `storage.setData` | `client.storage.set_data(key, data)` |

Methods are snake_case; allow-list entries keep the upstream route name (`filesystem.readBinaryFile`).
Each method has an async form (`AsyncClient`, UI async app) and a blocking form (`Client`, blocking apps).
The blocking form raises `RuntimeError` on the event-loop thread instead of deadlocking.

## Arguments and results

- Required arguments are positional. Options the official client takes from an object are
  keyword-only. Optional arguments the client takes positionally (`events.broadcast(event, data)`)
  stay positional.
- `UNSET` (default) omits a field from the wire payload; `None` sends `null` (the runtime treats
  null as absent, except `storage.set_data(key, None)` which removes the key).
- Paths accept `os.PathLike`, passed with `os.fspath`, never normalised. Bytes arguments accept
  bytes-like objects; binary results are `bytes`.
- Returns are TypedDicts with the upstream key names (`neutralino.api.types`).
- Native messages are limited to 8 MiB.

## Errors

- `NativeError(code, message)`: upstream codes (`NE_FS_FILRDER`, `NE_RT_NATPRME`, ...). Each wrapper's
  docstring lists its codes.
- `CallTimeoutError`: `outcome_unknown = True`; nothing is retried.
- `UnsupportedError`: window getters outside window mode.
- `ConnectionLostError`, `NotReadyError`, `ValidationError` (local argument checks before any call).

## Helpers reproduced from the official client

`window.set_size` merges `window.getSize` first; `window.create` builds the same command line as the JS
client; `extensions.dispatch` waits for the target to connect; `clipboard.read_image(format)` converts
pixels like the client; `net.get/post/...`; `updater.*` (the runtime's own updater, ADR-009; not
`neutralino.updates`).

## Events

```python
async def watch(client, handler) -> None:  # `client`: an AsyncClient (or app.native in a UI app)
    sub = client.events.on("watchFile", handler)  # handler(Event); coroutine or plain function
    client.events.once("windowFocus", handler)
    await client.events.broadcast(
        "myEvent", {"x": 1}
    )  # delivered to pages; extensions do not receive it
    client.events.dispatch("local", {"x": 1})  # local Python subscribers only
    async for ev in client.events.stream("openedFile"):
        print(ev.name)
        break
    sub.unsubscribe()
```

Plain handlers run on a daemon worker thread, coroutines on the loop; one event at a time per
subscription, in order; queue 512. `off()`/`unsubscribe()` work from any thread. When the runtime
connection ends on its own, `events.stream()` and pending `wait_for()` raise `ConnectionLostError`;
when you close the session, streams end and `wait_for()` raises `NotReadyError`.
`events.wait_for("*")` matches any event.

## Inventory by namespace

window 31, filesystem 30, os 17, computer 15, app 9, clipboard 8, net 8, resources 6, storage 5,
events 4, extensions 3, server 3, updater 2, custom 1, debug 1, init 1.

---
name: neutralino-native
description: Call the Neutralino native API (filesystem, window, os, storage, clipboard, computer, net, events, updater) from Python with typed, snake_case wrappers, and set the allow list, permission profile and window/desktop rules they need. Use it when Python must touch files, windows, dialogs, clipboard, processes or system information.
---

# neutralino-native

Every upstream route with status `wrapped` in the API inventory is a method on a namespace of the
same name: `filesystem.readBinaryFile` becomes `await client.filesystem.read_binary_file(path, pos=..., size=...)`.
Namespaces: `app`, `clipboard`, `computer`, `custom`, `debug`, `events`, `extensions`,
`filesystem`, `net`, `os`, `resources`, `server`, `storage`, `updater`, `window`.

Where you get a client:

| Context | Object |
|---|---|
| `ui.AsyncApplication` / core `neutralino.AsyncApplication` | `app.native.<ns>` (UI) or `app.<ns>` (core), awaited |
| `ui.Application` / core `neutralino.Application` | the same attributes, blocking (never on the loop thread) |
| Inside an exposed function | `ctx.client.<ns>` (the calling window's connection) |

`app.native` exists only once the app runs (`start()`/`run()`); a `ui` page builder runs on the loop thread,
so blocking calls belong in a sync callback, a thread or an async builder.
| `neutralino.AsyncExtension` (after `start()`) | `ext.client.<ns>` |

## Minimal working example (storage, least privilege)

```python
import asyncio

from neutralino import NativeError, ui

ROUTES = ["storage.setData", "storage.getData"]  # route names are the upstream camelCase names


def build(app: ui.AsyncApplication) -> None:
    with app.page("/"), ui.Stack(gap="xs"):
        key = ui.TextInput(label="Key", value="greeting")
        status = ui.Text("ready")

        async def put(ev: ui.Event) -> None:
            try:
                await app.native.storage.set_data(str(key.value), "hello")
                status.update(text="stored")
            except NativeError as err:  # err.code is the upstream code, e.g. NE_ST_INVSTKY
                status.update(text=f"failed: {err.code}")

        ui.Button("Store", on_click=put)


async def main() -> None:
    app = ui.AsyncApplication(title="Storage", profile="custom", native_allow_list=ROUTES)
    build(app)
    await app.run()


if __name__ == "__main__":
    asyncio.run(main())
```

Source: `examples/native/storage.py` (one tested example per native area under `examples/native/`;
`neutralino examples list` shows which are packaged). Every such example defines `ROUTES`, the exact
allow list it needs.

## Rules

- **Allow list first.** One list for the page and Python (ADR-006). A route not on it fails with
  `NativeError` code `NE_RT_NATPRME`. Use `profile="trusted"` for the typed helpers, otherwise
  `profile="custom"` + `native_allow_list=[...]`. Never default to `"*"`.
- **Argument mapping.** Required arguments are positional; options the official client takes from an
  object are keyword-only (`read_binary_file(path, pos=, size=)`); `UNSET` omits a field, `None`
  sends JSON `null` (except `storage.set_data(key, None)`, which removes the key). Paths accept
  `os.PathLike`; bytes arguments accept bytes-like; binary results are `bytes`.
- **Errors.** `NativeError` carries upstream `code` and `message`. Every call takes `timeout=` seconds;
  a timeout raises `CallTimeoutError` with `outcome_unknown = True` and is never retried: the operation
  may have happened.
- **Window calls** wait until the runtime's window exists (counted against `timeout`; ends with
  `ConnectionLostError` if the session closes first). Outside window mode getters raise `UnsupportedError`.
  Do not call raw `app.restart_process()` or `window.create()`: use `Application.restart()` and
  `app.windows.create()`.
- **Exit.** `app.exit()` gets no reply; in window mode on Linux the pinned runtime crashes on it
  (ADR-005), so use `Application.shutdown()` or `request_stop()`.
- **Processes.** Children from `os.spawn_process` / background `exec_command` outlive `shutdown()`;
  stop them first (see neutralino-python references). `exec_command` runs through `/bin/sh -c`:
  never build the string from untrusted input; `commandAllowList` is not a shell filter.
- **Files.** Created files are 0600/0700 (umask 077); use `filesystem.set_permissions` to widen.
  Add `filesystemScopes` in config when touching files. Large files: `open_file` + `update_opened_file`.
- **Events.** `client.events.on("watchFile", handler)`, `once`, `stream`, `broadcast`, `dispatch`
  (local subscribers only). Per-subscription bounded queue (512), one event at a time in order; a
  subscription that falls behind stops with `QueueFullError`: events are never dropped silently.

## Pitfalls

- Using the camelCase upstream name as a Python method (`readFile`) or the snake_case name in the
  allow list (`read_file`): methods are snake_case, routes are camelCase.
- Forgetting that the same list governs Python itself: `app.native.os.get_env(...)` fails under `"restricted"`.
- `window.set_badge` is accepted but does nothing on Linux; `window.set_main_menu` adds a GTK bar.
- `net.*` helpers are the official client's; this is not an HTTP stack for bulk downloads.
- Dialogs need a dialog helper on Linux (`zenity`, `kdialog`, `qarma` or `matedialog`); `neutralino doctor` checks.

## References

Paths written `examples/...` in this skill are in the framework's source repository only; the wheel ships the
apps that `neutralino examples list` shows (`neutralino examples export NAME DIR`).

- [references/api-conventions.md](references/api-conventions.md): namespaces, naming, argument and return rules, helpers reproduced from the client.
- [references/permissions-windows.md](references/permissions-windows.md): allow lists, profiles, windows, readiness, modes, process rules.
- [references/desktop-helpers.md](references/desktop-helpers.md): dialogs, clipboard, notifications, app paths, settings, geometry.

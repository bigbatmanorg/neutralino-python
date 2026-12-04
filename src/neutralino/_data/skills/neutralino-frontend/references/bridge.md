# The page API (`python-bridge.mjs`)

Canonical module in the package: `neutralino/frontend/python-bridge.mjs` with types in
`python-bridge.d.ts` and `python-bridge.d.mts`. Export it into your project:

```bash
neutralino frontend export src/bridge              # the module and its types
neutralino frontend export src/bridge --with-client   # also the pinned official neutralino.js
```

## Loading

`python-bridge.mjs` is an ES module and does not bundle the official client. Load the official
`neutralino.js` once, call `Neutralino.init()` exactly once, then create one `PythonBackend` per page.

- **Script tag (plain HTML).** `<script src="neutralino.js"></script>` defines `window.Neutralino`;
  `import { PythonBackend } from './python-bridge.mjs'` in `<script type="module">`;
  `new PythonBackend(NL_PYTHON_EXTENSION_ID)` uses `globalThis.Neutralino`.
- **ESM / bundler.** Copy the files with `neutralino frontend export`; the `.d.mts` next to the `.mjs`
  lets TypeScript resolve types. Keep `neutralino.js` as a static asset, import only the bridge:
  `--with-client` writes it next to the bridge, so move it to the static folder (`public/` in Vite).
  Vite's "can't be bundled
  without type=module" warning for that script is expected.
- **Injection.** `new PythonBackend(id, { neutralino: myClient })`; the object needs
  `events.on/off` and `extensions.dispatch/getStats`.

## Calls

| Method | Meaning |
|---|---|
| `invoke(name, params?, {timeoutMs, signal, onProgress})` | one request, one result |
| `stream(name, params?, {credit, timeoutMs, signal, onProgress})` | async iterable; `await it.result` after the loop gives the terminal value |
| `emit(name, params?)` | notification, no reply (rejects `TIMEOUT` or `DISCONNECTED`) |
| `discover()` | exposed methods: names, parameters, schema, stream mode, `description` only if given |
| `register(name, handler, {stream})` | the page exposes a function; Python calls it with `await app.frontend.invoke(...)`; returns an unregister function |
| `on(event, fn)` / `off` | native events through the backend's client |
| `ready()` / `dispose()` | handshake / cleanup (automatic on `pagehide` and `serverOffline`) |

- Progress: `ctx.progress(...)` on the Python side reaches `onProgress`; it is rate-limited to 10 per
  second with the latest value kept; a gap is tolerated.
- Streams use credit: the producer pauses without credit (default window 16, max 64). Leaving the
  `for await` loop cancels the Python generator; `result` then rejects `CANCELLED`.
- Default `timeoutMs` 30000, validated (> 0, <= 2147483647); a handshake that timed out is retried by the
  next call.
- Messages: RPC 4 MiB, stream items 256 KiB; return values must be JSON with integers within
  +-(2**53-1); strings with a lone UTF-16 surrogate are `PROTOCOL_ERROR`.
- `RpcError.code`: `METHOD_NOT_FOUND`, `INVALID_PARAMS`, `BUSY`, `TIMEOUT`, `CANCELLED`,
  `PROTOCOL_ERROR`, `INTERNAL_ERROR`, `DISCONNECTED`, `UNSUPPORTED`, `STREAM_OVERFLOW`. At most 32 calls
  per page are active; more get `BUSY`.

## Python calls the page

```python
async def ask_page(app) -> None:  # `app`: a running neutralino.AsyncApplication
    result = await app.frontend.invoke("page.add", {"a": 1, "b": 2})  # the page registered it
    async with app.frontend.stream("page.lines", {"n": 5}) as s:  # cancel is sent on early exit
        async for item in s:
            print(result, item)
```

In a Python UI the equivalent is `ui.CustomComponent.request(...)` (see `custom-components.md`).
The framework's source repository tests this flow end to end (framework-free page, real runtime); a
runnable copy for you: `neutralino examples export vanilla DEST`.

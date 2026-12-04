---
name: neutralino-frontend
description: Connect HTML/CSS/JS, React, Vue or Svelte frontends to Python through the canonical python-bridge.mjs, or add custom JavaScript/React components to a Python UI with ui.CustomComponent. Use it when the interface is web code, a control is missing from neutralino.ui, or a page must call Python.
---

# neutralino-frontend

Two independent ways to use web code. Pick one per window.

| Situation | Use |
|---|---|
| The UI exists (or must be written) as HTML/JS/React/Vue/Svelte | `neutralino.Application(resources="frontend/dist")` and `python-bridge.mjs` |
| The UI is Python and one control is missing | `ui.CustomComponent` + `app.add_js_module(...)` (plain JS or compiled React) |

No framework is required or excluded: the bridge needs only the official `neutralino.js` loaded by a script tag.

## Own frontend, Python backend

```python
from neutralino import Application

app = Application(resources="./frontend/dist", title="Hello", width=1000, height=700)


@app.expose()
def get_users(department: str):
    return [{"department": department, "name": "Alice"}]


@app.expose(stream=True)
async def count(n: int):
    for i in range(n):
        yield i


if __name__ == "__main__":
    app.run()
```

Runnable copies: `neutralino examples export vanilla DEST` and `neutralino examples export react DEST`
(Vite + React + TypeScript).
Scaffold with `neutralino init myapp --template vanilla` (original frontend scaffold plus `app.toml`).

```bash
neutralino frontend export src/bridge --with-client   # python-bridge.mjs + .d.mts (+ pinned neutralino.js)
```

Page side (same in every framework):

```js
import { PythonBackend, RpcError } from './bridge/python-bridge.mjs';
Neutralino.init();                                   // exactly once
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
const users = await backend.invoke('get_users', { department: 'IT' });
for await (const n of backend.stream('count', { n: 10 })) { /* ... break cancels the generator */ }
backend.register('page.add', ({ a, b }) => a + b);   // Python: await app.frontend.invoke("page.add", {...})
```

## Rules

- Load `neutralino.js` once with a script tag (`<script src="neutralino.js"></script>`), call
  `Neutralino.init()` once, create one `PythonBackend` per page. ESM/bundler apps keep `neutralino.js`
  as a static asset and import only the bridge; for an imported client pass it explicitly:
  `new PythonBackend(id, { neutralino: client })`.
- The page can call only functions Python exposed. List the native routes the page itself uses in
  `native_allow_list` (profile rules: neutralino-native).
- Bundler settings: relative asset URLs (`base: './'` in Vite), no CDN imports, a CSP such as
  `script-src 'self'` with `connect-src ws://127.0.0.1:*`.
- Every call's `timeoutMs` and `signal` apply from the moment of the call, including during the
  handshake. `dispose()` is automatic on `pagehide`/`serverOffline` and safe right after construction
  (React StrictMode).
- Errors arrive as `RpcError` with `code` (`INVALID_PARAMS`, `TIMEOUT`, `CANCELLED`, `BUSY`, ...).
  Strings with a lone UTF-16 surrogate are rejected with `PROTOCOL_ERROR` before sending.

## Custom component inside a Python UI

```python
from neutralino import ui

stars = ui.CustomComponent(
    "star-rating",
    props={"max": 5},
    on_event=lambda ev: print(ev.payload),  # {"name": "rate", "data": {"stars": 3}}
    on_error=lambda ev: print(ev.payload),  # {"phase": ..., "message": ...}
)
stars.update(props={"max": 10})  # -> adapter.update(props)
stars.send("reset")  # fire and forget -> adapter.command("reset", null)
# in async code: value = await stars.request("reset")   (bounded by UiLimits.patch_timeout)
```

```js
// components.mjs, loaded with app.add_js_module("components.mjs")
window.NeutralinoUI.registerComponent('star-rating', () => ({
  mount(el, props, emit) { el.onclick = () => emit('rate', { stars: 3 }); },
  update(props) {}, command(name, data) { return 0; }, dispose() {},
}));
```

Scaffolds: `neutralino init --template hybrid` (plain JS component, no Node) and `--template react`
(compiled `components/widget.mjs` committed; Node only to change the widget). Examples:
`examples/patterns/python_calls_page.py` + `.mjs` (Python asks the page, with a deadline).

## Pitfalls

- Component names: lowercase letters, digits, `-`; event names lowercase identifiers.
- `emit()` data must be JSON and at most 256 KiB UTF-8, else it throws in the page and nothing is sent.
- A throwing adapter or a component name not registered within 10 s is contained: an error notice
  replaces that component; Python gets the `error` event (`on_error`), else `app.on_error`.
- Custom modules are trusted code with the page's privileges and the allowed native routes: load only
  your own files. They must live in the app directory or `asset_roots`.
- React components must use the React/Mantine versions the renderer ships (the template pins them) and
  Vite `external` for the shared modules, or hooks and the theme will not be shared.

## References

Paths written `examples/...` in this skill are in the framework's source repository only; the wheel ships the
apps that `neutralino examples list` shows (`neutralino examples export NAME DIR`).

- [references/bridge.md](references/bridge.md): the page API, loading modes, types, error codes, calling the page from Python.
- [references/frameworks.md](references/frameworks.md): Vue 3, Svelte, React/Vite settings and the repository examples.
- [references/custom-components.md](references/custom-components.md): JS and React adapters, lifecycle, limits, local file rules.

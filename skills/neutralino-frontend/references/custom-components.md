# Custom components and local files (`neutralino.ui`)

Trusted, application-owned CSS, HTML and JavaScript next to the built-in components. Everything is
local: files are copied into a per-user staging directory at start, served with relative URLs, never
fetched from a CDN, and the installed package is never written to.

## Local files

```python
from neutralino import ui

app = ui.Application(title="Demo")  # the app directory is this file's directory
app.add_css_file("web/app.css")  # loaded in every window
app.add_js_module("web/components.mjs")  # ES module, runs before the page renders custom components
url = app.add_asset("web/logo.png")  # -> "custom/files/logo.png" for img src
app.add_asset_dir("web/img", prefix="img")
with app.page("/"):
    ui.HtmlFile("web/about.html")  # trusted markup (no scripts or inline handlers under the CSP)
```

All violations raise `ValidationError`: relative paths start at the directory of the file that created
the application (not the working directory) and may not contain `..`; the real path must lie in the
application directory or in `asset_roots=[...]`; files inside the installed `neutralino` package are
refused; `.css` for stylesheets, `.js`/`.mjs` for modules, regular files only, at most 64 MiB. Use
`ui.Html(text)` (sanitised) for markup you did not write.

## Plain JavaScript adapter

```js
window.NeutralinoUI.registerComponent('star-rating', () => {
  let root;
  return {
    mount(el, props, emit) { root = el; el.onclick = () => emit('rate', { stars: 3 }); },
    update(props) { /* new props from Python */ },
    command(name, data) { if (name === 'reset') return 0; },   // send()/request() from Python
    dispose() { /* remove listeners, timers */ },
  };
});
```

Python side: `ui.CustomComponent("star-rating", props={...}, on_event=..., on_error=...)`,
`.update(props=...)`, `.send(name, data)`, `await .request(name, data)`. Names are lowercase letters,
digits and `-`; event names lowercase identifiers. `emit(name, data)` takes JSON only, at most 256 KiB
UTF-8 (`NeutralinoUI.limits.maxEventBytes`); larger or non-JSON data throws in the caller and nothing
is sent; Python validates the same bounds again.

## Compiled React component

Build with Vite as an ES library whose shared modules are external; the page's import map resolves
them to the renderer's instances, so hooks, context and the Mantine theme are shared:

```js
const shared = ['react', 'react/jsx-runtime', 'react-dom', 'react-dom/client', '@mantine/core', '@mantine/hooks'];
export default defineConfig({ plugins: [react()], build: {
  lib: { entry: 'src/Widget.jsx', formats: ['es'], fileName: () => 'widget.mjs' },
  rollupOptions: { external: shared } } });
```

```jsx
function Widget({ props, emit, onCommand }) {
  const [n, setN] = useState(0);
  useEffect(() => { onCommand((name) => name === 'get' ? n : null); return () => onCommand(null); }, [n]);
  return <Button onClick={() => emit('inc', { n: n + 1 })}>{n}</Button>;
}
window.NeutralinoUI.registerReactComponent('my-widget', Widget);
```

Use the React and Mantine versions the renderer ships (the `react` template's `widget/package.json`
pins them). `neutralino init --template react` creates a working setup; the committed
`components/widget.mjs` needs no Node at run time.

## Lifecycle and errors

- `mount` runs once per instance; `update` on every Python props change; `dispose` when the
  component is removed, its page route changes, or the window reloads or closes.
- A throwing `mount`/`update`/`command`/`dispose`, a React render error, a factory that returns no
  adapter, or a name never registered within 10 s is contained: an error notice replaces that component;
  Python receives it as the component's `error` event (`on_error`); without one, `app.on_error(fn)` gets
  a `ui.CustomComponentError` (`component`, `phase`, `message`); else it is logged. A failing
  `request()` also raises `RpcError` in the caller.
- Python calls to the page are bounded by `UiLimits.patch_timeout`, fail with `DISCONNECTED` when no
  page is mounted, and stop waiting when the awaiting task is cancelled
  (`examples/patterns/python_calls_page.py`).
- Custom modules are trusted code with the page's privileges and the native routes your app allows.

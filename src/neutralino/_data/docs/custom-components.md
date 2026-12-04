# Custom components and local assets (`neutralino.ui`)

Trusted, application-owned CSS, HTML and JavaScript next to the built-in
components. Everything is local: files are copied into a per-user staging
directory at start, served with relative URLs, never fetched from a CDN, and
the installed package is never written to.

## Local files

```python
app = ui.Application(title="Demo")  # app dir = directory of this file
app.add_css_file("web/app.css")  # loaded in every window
app.add_js_module("web/components.mjs")  # ES module, runs before the page renders custom components
url = app.add_asset("web/logo.png")  # -> "custom/files/logo.png" for img src etc.
app.add_asset_dir("web/img", prefix="img")
with app.page("/"):
    ui.HtmlFile("web/about.html")  # trusted markup (no scripts/inline handlers under the CSP)
```

Path rules (all of them raise `ValidationError`):

* relative paths start at the directory of the file that created the
  application, never the working directory, and may not contain `..`;
* the real path, symlinks followed, must lie in the application directory or
  in a directory listed in `asset_roots=[...]` (`ui.Application(...,
  asset_roots=[shared_dir])`);
* files inside the installed `neutralino` package are refused: copy what you
  need into the application;
* `.css` for stylesheets, `.js`/`.mjs` for modules, regular files only, at most
  64 MiB; `add_asset_dir` skips hidden files and symlinks.

Use `ui.Html(text)` (sanitized) for markup you did not write.

## Plain JavaScript adapter

```js
// web/components.mjs
window.NeutralinoUI.registerComponent('star-rating', () => {
  let root;
  return {
    mount(el, props, emit) { root = el; /* build DOM */ el.onclick = () => emit('rate', { stars: 3 }); },
    update(props) { /* new props from Python */ },
    command(name, data) { if (name === 'reset') return 0; },   // send()/request() from Python
    dispose() { /* remove listeners, timers */ },
  };
});
```

```python
stars = ui.CustomComponent(
    "star-rating",
    props={"max": 5},
    on_event=lambda ev: print(ev.payload),  # {"name": "rate", "data": {"stars": 3}}
    on_error=lambda ev: print(ev.payload),
)  # {"phase": ..., "message": ...}
stars.update(props={"max": 10})  # -> update(props)
stars.send("reset")  # fire and forget -> command("reset", None)
value = await stars.request("reset")
```

Names are lowercase letters, digits and `-`; event names lowercase
identifiers. `emit(name, data)` accepts JSON only, at most 256 KiB UTF-8
(`NeutralinoUI.limits.maxEventBytes`); larger or non-JSON data throws in the
caller and nothing is sent. Python validates the same bounds again.

## Compiled React component

Build the component with Vite as an ES library whose shared modules are
external; the page's import map resolves them to the renderer's own instances,
so hooks, context and the Mantine theme/provider are shared:

```js
// vite.config.mjs
const shared = ['react', 'react/jsx-runtime', 'react-dom', 'react-dom/client', '@mantine/core', '@mantine/hooks'];
export default defineConfig({ plugins: [react()], build: {
  lib: { entry: 'src/Widget.jsx', formats: ['es'], fileName: () => 'widget.mjs' },
  rollupOptions: { external: shared } } });
```

```jsx
function Widget({ props, emit, onCommand }) {
  const theme = useMantineTheme();
  const [n, setN] = useState(0);
  useEffect(() => { onCommand((name, data) => name === 'get' ? n : null); return () => onCommand(null); }, [n]);
  return <Button onClick={() => emit('inc', { n: n + 1 })}>{n}</Button>;
}
window.NeutralinoUI.registerReactComponent('my-widget', Widget);
```

Use the React and Mantine versions the renderer ships (the `react` template's
`widget/package.json` pins them). `neutralino init --template react` creates a
working setup; the committed `components/widget.mjs` needs no Node at run time.

## Lifecycle and errors

* `mount` runs once per instance; `update` on every Python props change;
  `dispose` when the component is removed, its page route changes, or the
  window reloads or closes (the page unmounts on `pagehide`).
* A throwing `mount`, `update`, `command` or `dispose`, a React render error,
  a factory that returns no adapter, or a name that is never registered within
  10 s, is contained: an error notice replaces that component and the rest of
  the page keeps working. Python receives it as the component's `error` event
  (`on_error`); without one, the application's `app.on_error(fn)` gets a
  `ui.CustomComponentError` (`component`, `phase`, `message`), else it is
  logged. A failing `request()` also raises `RpcError` in the caller.
* Custom modules are trusted code with the page's privileges (and the
  native API routes your app allows): load only your own files.

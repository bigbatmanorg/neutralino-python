# React frontend: a compiled Vite + React + TypeScript page whose logic lives in Python

An independent custom frontend: the page is a Vite project of its own and talks to Python
only through the SDK companion (`python-bridge.mjs`).

- **Greeting**: `backend.invoke('greet', {name})` calls a plain Python function.
- **Stream**: `backend.stream('count', {n: 50})` yields numbers from an async
  generator; the page fills a progress bar and can cancel by breaking out of
  its `for await` loop (Python then sees `ctx.cancelled`).
- **System memory**: an async Python function reads
  `ctx.client.computer.get_memory_info()` through the native API and returns
  the physical totals.

Node, npm and Vite are needed **only to build** the page. At run time Python
serves the built `frontend/dist/` and nothing else.

## Run

```sh
neutralino runtime install   # once: the pinned Neutralino runtime
cd frontend
npm ci                       # exact versions from package-lock.json (Node.js 20+)
npm run build                # -> frontend/dist/ (copies the SDK files first, see below)
cd ..
python app.py
```

In the neutralino-python repository the same steps run in `examples/react/`
(`uv run python examples/react/app.py`). Without `frontend/dist/`, `python app.py` stops
with `Build the frontend first: ...`.

## Build

```sh
neutralino build --frontend frontend/dist    # portable app in dist/<folder name>/ (run.sh)
```

## Expected output

A window titled `React + Python` with the heading `React + Python` and the sections
`Greeting`, `Stream` and `System memory`; the memory totals appear on load (Python reads
them through the native API). "Greet" shows `Hello, <name>! (from Python)`.

`npm run dev` starts the Vite dev server for editing the UI, but the page needs
the runtime's `neutralino.js` globals and the Python backend, so test it with
`npm run build` plus `app.py`.

## Layout

| Path | Purpose |
| --- | --- |
| `app.py` | Backend. `register(app)` exposes `greet`, `count`, `memory` on any application; `main()` builds `Application(resources=frontend/dist)` and runs it. |
| `frontend/index.html` | Loads `neutralino.js` with a classic `<script>` (the runtime prepends its `NL_*` globals to any file ending in `neutralino.js`), then the React entry module. |
| `frontend/src/main.tsx` | Calls `Neutralino.init()` once and mounts `<App>`. |
| `frontend/src/backend.ts` | The shared `PythonBackend(NL_PYTHON_EXTENSION_ID)`; the SDK injects that global. |
| `frontend/src/App.tsx` | The three features above. |
| `frontend/src/globals.d.ts` | Types for the runtime/SDK globals. |
| `frontend/vite.config.ts` | `base: './'` so asset URLs work from the document root the SDK serves. |
| `frontend/scripts/prepare-bridge.mjs` | Run by `npm run prepare-bridge` (and automatically before `dev`/`build`). |

## How the SDK's frontend files get in

The companion and the official client are not npm packages; they ship inside
the Python SDK. `npm run prepare-bridge` copies them: inside the
neutralino-python repository from its sources, anywhere else from the installed
package through `neutralino frontend export` (the `neutralino` command must be on
`PATH`, e.g. an activated virtual environment):

| From (`src/neutralino/`) | To (`frontend/`) | Why |
| --- | --- | --- |
| `frontend/python-bridge.mjs` | `src/bridge/python-bridge.mjs` | Imported and bundled by Vite. |
| `frontend/python-bridge.d.ts` | `src/bridge/python-bridge.d.mts` | TypeScript looks for `.d.mts` beside an `.mjs` import. |
| `templates/default/frontend/neutralino.js` | `public/neutralino.js` | Copied unchanged into `dist/`; must not be bundled. |

The copies are generated and git-ignored.

## Test

`tests/e2e/test_example_react.py` runs `npm ci` and `npm run build`, starts the
backend with `AsyncApplication(resources=dist)` on a private Xvfb display and
sets the global `NL_REACT_SELFTEST`. With that flag the page greets, streams 50
items and reads memory on load, then broadcasts `reactResult` for the test to
check.

`tests/integration/test_examples_installed.py` exports this example from a freshly
installed wheel, builds the exported copy with `npm ci --offline` and `npm run build`
(the SDK files come from the installed package), then runs `python app.py` without Node on
`PATH` and checks that the page's memory call is answered by Python. Without an offline
npm cache that build step is reported as skipped; the Python side is still checked
(`python app.py` refuses to start without `frontend/dist/`).

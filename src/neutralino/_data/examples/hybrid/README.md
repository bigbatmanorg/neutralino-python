# Hybrid components: a Python UI page with a plain-JavaScript component and a compiled React component

The page is built in Python with `neutralino.ui`. Next to the built-in components it uses
two custom components that send events to Python:

* `components/counter.mjs`, plain JavaScript (no framework, no build step). Python resets it
  with a command and receives the new count.
* `components/widget.mjs`, a React component compiled from `widget/src/Widget.jsx` against
  the React and Mantine the renderer already ships (they are external to the bundle and
  come from the page's import map). The compiled file is part of the example.

Running and building need no Node.js. Paths are relative to `app.py`.

## Run

```sh
neutralino runtime install        # once: the pinned Neutralino runtime
python app.py
```

## Build

```sh
neutralino build                  # portable app in dist/<folder name>/, start it with run.sh
```

Changing the React component (development only, Node.js 20+; versions pinned in
`widget/package.json` must match the renderer's React and Mantine):

```sh
cd widget
npm install
npm run build                     # rewrites ../components/widget.mjs
```

## Expected output

A window titled `Hybrid components` with two cards: `Plain JavaScript component` (label
`Clicks` and a `0` button) and `Compiled React component` (an `Increment` button and `0`).
Clicking them updates the line below:
`Python saw 2 plain click(s) and React value 1.`; `Reset from Python` sets the plain
counter back to 0.

## Test

From the installed wheel: `tests/integration/test_examples_installed.py` (window, both
components mounted, the Python summary line, no console errors). The adapters themselves:
`docs/custom-components.md` and the template tests of the repository.

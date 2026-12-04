# __NAME__

A desktop app written in Python with `neutralino.ui`, plus one React custom
component. `components/widget.mjs` is the compiled component and is
committed: running and building the app needs no Node.js.

```sh
neutralino runtime install          # once: the pinned Neutralino runtime
python app.py                       # or: neutralino run [--watch]
neutralino build                    # portable directory in dist/
neutralino build --mode managed     # installer with its own virtual environment
```

Changing the widget (development only, needs Node.js 20+):

```sh
cd widget
npm install                         # exact versions pinned in package.json
npm run build                       # writes ../components/widget.mjs
```

The widget must use the React and Mantine versions the renderer ships
(pinned in `widget/package.json`); they are not bundled into `widget.mjs`.

`app.toml` holds the application id (`__APP_ID__`), name and version.

Native permissions: `app.py` uses `profile="restricted"` (only the routes the UI engine needs).
See "Native permission profiles" in the neutralino-python security documentation before widening it.

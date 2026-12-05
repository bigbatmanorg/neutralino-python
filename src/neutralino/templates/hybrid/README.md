# __NAME__

A desktop app written in Python with `neutralino.ui`, plus one custom
component in plain JavaScript (`components/counter.mjs`) and a stylesheet
(`styles.css`). No Node.js and no build step.

```sh
neutralino runtime install          # once: the pinned Neutralino runtime
python app.py                       # or: neutralino run [--watch]
neutralino build                    # portable directory in dist/
neutralino build --mode managed     # installer with its own virtual environment
```

`app.toml` holds the application id (`__APP_ID__`), name, version and icon. `icon.png` is a
generated placeholder: replace it with your own square PNG (256 to 1024 pixels).

Native permissions: `app.py` uses `profile="restricted"` (only the routes the UI engine needs).
See "Native permission profiles" in the neutralino-python security documentation before widening it.

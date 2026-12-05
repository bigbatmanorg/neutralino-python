"""__NAME__: a neutralino-python UI app with a compiled React custom component.

The page is built in Python. ``components/widget.mjs`` is a React component
compiled from ``widget/src/Widget.jsx`` against the React and Mantine the
renderer already ships (shared through the page's import map). The compiled
file is committed, so running and building the app needs no Node.js; only
changing the widget does (``cd widget && npm install && npm run build``).

Run:     uv run __SLUG__              (or: uv run neutralino run --watch)
Build:   uv run neutralino build                  portable directory (needs Python 3.11+)
         uv run neutralino build --mode managed   installer with an app-specific venv
"""

from __future__ import annotations

from pathlib import Path

from neutralino import app_metadata, ui

HERE = Path(__file__).resolve().parent
META = app_metadata()  # id, name and version from app.toml (and pyproject.toml)

# profile="restricted": the page and Python may call only the native routes the
# UI engine needs (see docs/security.md). Use profile="trusted" for the typed
# desktop helpers (dialogs, clipboard, notifications, ...), or profile="custom"
# with native_allow_list=[*ui.profile_routes("restricted"), ...]. The same list
# applies to Python's own native calls; Python itself is not sandboxed.
app = ui.Application(title=META.name, app_id=META.id, width=900, height=640, profile="restricted")
app.add_js_module(HERE / "components" / "widget.mjs")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        ui.Title(META.name, order=2)
        status = ui.Text("The React widget has not been clicked yet.")

        def changed(event: ui.Event) -> None:
            data: dict[str, int] = event.payload.get("data") or {}
            status.text = f"React widget value: {data.get('value', 0)}"

        ui.CustomComponent(
            "react-counter", props={"label": "Increment", "start": 0}, on_event=changed
        )


def main() -> None:
    """Start the app: the console script, python -m and the root app.py call this."""
    app.run()


if __name__ == "__main__":
    main()

"""__NAME__: a neutralino-python UI app with a plain-JavaScript custom component.

The page is built in Python; ``components/counter.mjs`` adds one widget
written in plain JavaScript (no framework, no build step, no Node) and
``styles.css`` styles both.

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
app.add_js_module(HERE / "components" / "counter.mjs")
app.add_css_file(HERE / "styles.css")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        ui.Title(META.name, order=2)
        status = ui.Text("The counter has not been clicked yet.", classes="app-status")

        def clicked(event: ui.Event) -> None:
            data: dict[str, int] = event.payload.get("data") or {}
            status.text = f"Counter clicked {data.get('count', 0)} time(s)."

        ui.CustomComponent("plain-counter", props={"label": "Clicks"}, on_event=clicked)


def main() -> None:
    """Start the app: the console script, python -m and the root app.py call this."""
    app.run()


if __name__ == "__main__":
    main()

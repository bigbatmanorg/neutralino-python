"""__NAME__: a neutralino-python UI application (pure Python, no Node).

Run:     uv run __SLUG__              (or: uv run neutralino run --watch)
Build:   uv run neutralino build                  portable directory (needs Python 3.11+)
         uv run neutralino build --mode managed   installer with an app-specific venv
Config:  app.toml (application id, name, icon, optional updates); pyproject.toml (version)
"""

from __future__ import annotations

from neutralino import app_metadata, ui

META = app_metadata()  # id, name and version from app.toml (and pyproject.toml)

# profile="restricted": the page and Python may call only the native routes the
# UI engine needs (see docs/security.md). Use profile="trusted" for the typed
# desktop helpers (dialogs, clipboard, notifications, ...), or profile="custom"
# with native_allow_list=[*ui.profile_routes("restricted"), ...]. The same list
# applies to Python's own native calls; Python itself is not sandboxed.
app = ui.Application(title=META.name, app_id=META.id, width=900, height=640, profile="restricted")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        ui.Title(META.name, order=2)
        name = ui.TextInput(label="Your name", value="")
        greeting = ui.Text("Type a name and press Greet.")

        def greet() -> None:
            greeting.text = f"Hello, {name.value or 'world'}!"

        ui.Button("Greet", on_click=greet)


def main() -> None:
    """Start the app: the console script, python -m and the root app.py call this."""
    app.run()


if __name__ == "__main__":
    main()

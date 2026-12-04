"""__NAME__: a neutralino-python UI application (pure Python, no Node).

Run:     python app.py               (or: neutralino run)
Build:   neutralino build                  portable directory (needs Python 3.11+)
         neutralino build --mode managed   installer with an app-specific venv
Config:  app.toml (application id, name, version, optional updates/package)
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from neutralino import ui

HERE = Path(__file__).resolve().parent
with (HERE / "app.toml").open("rb") as f:
    META = tomllib.load(f)["app"]

# profile="restricted": the page and Python may call only the native routes the
# UI engine needs (see docs/security.md). Use profile="trusted" for the typed
# desktop helpers (dialogs, clipboard, notifications, ...), or profile="custom"
# with native_allow_list=[*ui.profile_routes("restricted"), ...]. The same list
# applies to Python's own native calls; Python itself is not sandboxed.
app = ui.Application(
    title=META["name"], app_id=META["id"], width=900, height=640, profile="restricted"
)


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        ui.Title(META["name"], order=2)
        name = ui.TextInput(label="Your name", value="")
        greeting = ui.Text("Type a name and press Greet.")

        def greet() -> None:
            greeting.text = f"Hello, {name.value or 'world'}!"

        ui.Button("Greet", on_click=greet)


if __name__ == "__main__":
    app.run()

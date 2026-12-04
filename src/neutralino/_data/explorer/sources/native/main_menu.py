"""A native menu bar built from Python data (``window.setMainMenu``).

Run: uv run python examples/native/main_menu.py

"Set menu" installs the File / Edit / View menus described by ``MENU`` (a
list of dictionaries) with ``window.setMainMenu``; "Remove menu" installs an
empty one. When an item is chosen the runtime sends ``mainMenuItemClicked``
with the item's id, text and state and the page logs it. The pinned runtime
sends that event on macOS menus only (``contracts/events.json``); on Linux the
menu is shown but clicks do not reach the event, and on Windows there is no
menu support in this version. ``Window.set_main_menu`` of the runtime's client
is the same call.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.api.types import WindowMenuItem
from neutralino.events import Event

ROUTES = ["window.setMainMenu"]
MENU: list[WindowMenuItem] = [
    {
        "id": "file",
        "text": "File",
        "menuItems": [
            {"id": "new", "text": "New", "shortcut": "n"},
            {"id": "open", "text": "Open", "shortcut": "o"},
            {"text": "-"},
            {"id": "quit", "text": "Quit", "shortcut": "q"},
        ],
    },
    {
        "id": "edit",
        "text": "Edit",
        "menuItems": [
            {"id": "undo", "text": "Undo", "shortcut": "z"},
            {"id": "redo", "text": "Redo", "isDisabled": True},
        ],
    },
    {
        "id": "view",
        "text": "View",
        "menuItems": [{"id": "wrap", "text": "Word wrap", "isChecked": True}],
    },
]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    lines: list[str] = []
    subscribed: list[bool] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Main menu", order=3)
        status = ui.Text("no menu set")
        log = ui.Code("", block=True)

        def on_click(event: Event) -> None:
            d = event.data
            if isinstance(d, dict):
                lines.append(f"clicked {d['id']} ({d['text']})")
                log.update(text="\n".join(lines[-20:]))

        async def install(items: list[WindowMenuItem]) -> None:
            if not subscribed:
                app.native.events.on("mainMenuItemClicked", on_click)
                subscribed.append(True)
            try:
                await app.native.window.set_main_menu(items)
            except NativeError as err:
                status.update(text=f"menu failed: {err.code}")
                return
            status.update(text=f"menu set with {len(items)} top-level entries")

        async def set_menu(ev: ui.Event) -> None:
            await install(MENU)

        async def remove_menu(ev: ui.Event) -> None:
            await install([])

        with ui.Group(gap="xs"):
            set_b = ui.Button("Set menu", on_click=set_menu)
            remove_b = ui.Button("Remove menu", on_click=remove_menu, variant="light")
    return {"status": status, "log": log, "set": set_b, "remove": remove_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Main menu", width=460, height=340, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

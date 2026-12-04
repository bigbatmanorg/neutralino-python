"""Several windows from Python: open, list, focus, rename, close, and talk back.

Run: uv run python examples/native/multi_window.py

"Open window" starts another native window on the ``/child`` route
(``app.window``, which is a managed window of the SDK: its own runtime process
that the application stops with it). The main window lists the open windows,
focuses (``window.focus``), renames (``window.setTitle``) or closes the last
one, and every child has a "Send" button that relays a line to the main
window's log through a shared ``ui.State``. Closing a child (from here or with
its own close button) removes it from the list. The runtime's own client has a
``window.create`` that starts an unmanaged copy of the process; this example
uses the managed ``app.window`` instead because the SDK can stop it.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["window.focus", "window.setTitle"]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    child_route = f"{route.rstrip('/')}/child"
    messages: ui.State[str] = ui.State("")
    opened: list[ui.Window] = []

    def children() -> list[ui.Window]:
        """The open child windows, oldest first."""
        return [w for w in opened if not w.closed and not (w.native and w.native.closed)]

    @app.page(child_route)
    def child() -> None:  # a builder: runs for every window that shows the route
        with ui.Stack(gap="xs", p="sm"):
            ui.Title("Child window", order=4)
            line = ui.TextInput(label="Line for the main window", value="hello")

            async def send(ev: ui.Event) -> None:
                text = line.value if isinstance(line.value, str) else ""
                messages.set(f"{messages.value}{ev.window.id if ev.window else '?'}: {text}\n")

            ui.Button("Send", on_click=send)

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Windows", order=3)
        new_title = ui.TextInput(label="New title for the last child", value="Renamed")
        status = ui.Text("main window only")
        listing = ui.Code("", block=True)
        log = ui.Code("", block=True)
        messages.bind(log, "text")

        async def refresh(note: str) -> None:
            kids = children()
            listing.update(text="\n".join(f"{w.id} {w.route}" for w in kids))
            status.update(text=f"{note}: {len(kids)} child windows")

        async def open_window(ev: ui.Event) -> None:
            try:
                opened.append(
                    await app.window(
                        child_route, title=f"Child {len(opened) + 1}", width=360, height=240
                    )
                )
            except NativeError as err:
                status.update(text=f"open failed: {err.code}")
                return
            await refresh("opened")

        async def last() -> ui.Window | None:
            kids = children()
            if not kids:
                status.update(text="no child window")
                return None
            return kids[-1]

        async def focus(ev: ui.Event) -> None:
            if (w := await last()) is None or w.native is None:
                return
            try:
                await w.native.focus()
            except NativeError as err:
                status.update(text=f"focus failed: {err.code}")
                return
            status.update(text=f"focused {w.id}")

        async def rename(ev: ui.Event) -> None:
            if (w := await last()) is None:
                return
            text = new_title.value if isinstance(new_title.value, str) and new_title.value else "-"
            try:
                await w.set_title(text)
            except NativeError as err:
                status.update(text=f"rename failed: {err.code}")
                return
            status.update(text=f"renamed {w.id} to {text}")

        async def close(ev: ui.Event) -> None:
            if (w := await last()) is None or w.native is None:
                return
            await w.native.close()
            await refresh("closed")

        async def list_windows(ev: ui.Event) -> None:
            await refresh("listed")

        with ui.Group(gap="xs"):
            open_b = ui.Button("Open window", on_click=open_window)
            list_b = ui.Button("List", on_click=list_windows, variant="light")
            focus_b = ui.Button("Focus last", on_click=focus, variant="light")
            rename_b = ui.Button("Rename last", on_click=rename, variant="light")
            close_b = ui.Button("Close last", on_click=close, color="red", variant="outline")
    return {
        "new_title": new_title, "status": status, "listing": listing, "log": log, "open": open_b,
        "list": list_b, "focus": focus_b, "rename": rename_b, "close": close_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Windows", width=480, height=520, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

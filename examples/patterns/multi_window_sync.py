"""Multi-window sync: Python owns the state and pushes it to every window.

Run: uv run python examples/patterns/multi_window_sync.py

Each window runs its own page builder, so each gets its own components. They
all bind to the one ``ui.State`` (``State.bind``): a change is sent to every
window that is currently showing it. Closing a window disposes its components
and with them their bindings, so nothing keeps updating a window that is gone.
"Open viewer" opens a second native window from Python; ``close_viewer``
closes it.
"""

from __future__ import annotations

import asyncio

from neutralino import ui


async def open_window(app: ui.Application | ui.AsyncApplication, route: str) -> ui.Window | None:
    if isinstance(app, ui.AsyncApplication):
        return await app.window(route, title="Viewer", width=360, height=240)
    return await asyncio.to_thread(app.window, route, title="Viewer", width=360, height=240)


async def close_window(window: ui.Window) -> None:
    native = window.native  # the core ManagedWindow (secondary windows)
    if native is not None:
        await native.close()


def build(app: ui.Application | ui.AsyncApplication) -> ui.State[int]:
    count: ui.State[int] = ui.State(0)

    def counter(label: str) -> None:
        ui.Title(label, order=4)
        shown = ui.Text()
        count.bind(shown, "text", lambda n: f"count = {n}")

    with app.page("/"), ui.Stack(gap="sm"):
        counter("Main window")

        def bump(ev: ui.Event) -> None:
            count.set(count.value + 1)

        async def open_viewer(ev: ui.Event) -> None:
            await open_window(app, "/viewer")

        with ui.Group():
            ui.Button("Increment", on_click=bump)
            ui.Button("Open viewer", on_click=open_viewer, variant="light")

    @app.page("/viewer")
    def viewer() -> None:  # a builder: runs for every window that shows the route
        with ui.Stack(gap="sm"):
            counter("Viewer")

    return count


def main() -> None:
    app = ui.Application(title="Multi-window sync", width=420, height=300)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

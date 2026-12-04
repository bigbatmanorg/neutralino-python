"""The screen position of the mouse pointer (``computer.getMousePosition``).

Run: uv run python examples/native/mouse.py

While "Track the pointer" is on, the example asks the runtime for the pointer
position every 250 ms and shows it (screen coordinates, not window
coordinates). It never moves or grabs the pointer: ``computer.setMousePosition``
and ``computer.setMouseGrabbing`` are deliberately not in ``ROUTES``.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["computer.getMousePosition"]
INTERVAL = 0.25


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    task: list[asyncio.Task[None]] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Mouse position", order=3)
        track = ui.Switch(label="Track the pointer", checked=False)
        status = ui.Text("not tracking")
        position = ui.Text("x: -, y: -", size="xl")

        async def poll() -> None:
            try:
                while True:
                    try:
                        p = await app.native.computer.get_mouse_position()
                    except NativeError as err:
                        status.update(text=f"failed: {err.code}")
                        return
                    position.update(text=f"x: {p['x']}, y: {p['y']}")
                    await asyncio.sleep(INTERVAL)
            finally:
                status.update(text="not tracking")

        async def toggle(ev: ui.ChangeEvent[bool]) -> None:
            if ev.value:
                if not task or task[0].done():
                    task[:] = [asyncio.ensure_future(poll())]
                    status.update(text="tracking")
            elif task and not task[0].done():
                task[0].cancel()
                await asyncio.gather(task[0], return_exceptions=True)

        track.on("change", toggle)
    return {"track": track, "status": status, "position": position}


def main() -> None:
    app = ui.AsyncApplication(
        title="Mouse position", width=420, height=280, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

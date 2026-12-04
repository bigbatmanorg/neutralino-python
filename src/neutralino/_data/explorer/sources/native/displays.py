"""The connected displays and centring the window (``computer.getDisplays``).

Run: uv run python examples/native/displays.py

"Refresh" lists every display the runtime reports (resolution, DPI, colour
depth and refresh rate) and "Center window" centres the window on the screen
(``window.center``) and reports its new position (``window.getPosition``). Read
only, apart from moving the window.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["computer.getDisplays", "window.center", "window.getPosition", "window.getSize"]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Displays", order=3)
        status = ui.Text("ready")
        cards = ui.Stack(gap="xs")

        async def refresh(ev: ui.Event) -> None:
            try:
                displays = await app.native.computer.get_displays()
            except NativeError as err:
                status.update(text=f"displays failed: {err.code}")
                return
            cards.clear()
            with cards:
                for d in displays:
                    with ui.Card(with_border=True, padding="xs"):
                        ui.Text(
                            f"Display {d['id']}: {d['resolution']['width']}x"
                            f"{d['resolution']['height']}, {d['dpi']:g} dpi, "
                            f"{d['bpp']} bit, {d['refreshRate']:g} Hz"
                        )
            status.update(text=f"{len(displays)} displays")

        async def center(ev: ui.Event) -> None:
            try:
                await app.native.window.center()
                pos = await app.native.window.get_position()
                size = await app.native.window.get_size()
            except NativeError as err:
                status.update(text=f"center failed: {err.code}")
                return
            status.update(
                text=f"centered at {pos['x']},{pos['y']} ({size['width']}x{size['height']})"
            )

        with ui.Group(gap="xs"):
            refresh_b = ui.Button("Refresh", on_click=refresh)
            center_b = ui.Button("Center window", on_click=center, variant="light")
    return {"status": status, "cards": cards, "refresh": refresh_b, "center": center_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Displays", width=520, height=360, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

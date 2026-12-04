"""Keep the window above other windows (``window.setAlwaysOnTop``).

Run: uv run python examples/native/always_on_top.py

The switch pins the window (``window.setAlwaysOnTop(true)``) or releases it. The
runtime has no call that reads the state back, so the page shows what was last
requested. Whether a window manager honours the request is up to it (a bare X
server without one ignores it). The pin is released when you switch it off
and when the page is closed with the switch on (the runtime ends with the
window, so nothing stays pinned).

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["window.setAlwaysOnTop"]


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Always on top", order=3)
        pin = ui.Switch(label="Keep this window on top", checked=False)
        status = ui.Text("not requested")

        async def toggle(ev: ui.ChangeEvent[bool]) -> None:
            wanted = bool(ev.value)
            try:
                await app.native.window.set_always_on_top(wanted)
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            status.update(text="requested: on top" if wanted else "requested: normal")

        pin.on("change", toggle)
    return {"pin": pin, "status": status}


def main() -> None:
    app = ui.AsyncApplication(
        title="Always on top", width=420, height=240, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

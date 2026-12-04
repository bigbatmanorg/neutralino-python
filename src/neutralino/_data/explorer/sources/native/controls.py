"""Read and change the window's title, size and position.

Run: uv run python examples/native/controls.py

"Read" shows the title (``window.getTitle``), the size with its limits
(``window.getSize``) and the position (``window.getPosition``). "Apply title",
"Apply size" (``window.setSize``, with a minimum of 300 x 200 enforced by the
runtime's own min-size fields), "Move" (``window.move``) and "Center"
(``window.center``) change them, and "Restore" puts back what the window had
when the page was first read. Moving is not available on Wayland, where the
compositor owns window positions.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from neutralino import NativeError, ui
from neutralino.api.types import WindowPosition, WindowSize

ROUTES = [
    "window.getTitle",
    "window.setTitle",
    "window.getSize",
    "window.setSize",
    "window.getPosition",
    "window.move",
    "window.center",
]
MIN_WIDTH, MIN_HEIGHT = 300, 200


def number(comp: ui.NumberInput, default: int) -> int:
    """The committed value of a number input as an int."""
    value: Any = comp.value
    return (
        int(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else default
    )


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    original: dict[str, Any] = {}

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Window controls", order=3)
        title = ui.TextInput(label="Title", value="")
        width = ui.NumberInput(label="Width", value=640)
        height = ui.NumberInput(label="Height", value=480)
        x = ui.NumberInput(label="X", value=100)
        y = ui.NumberInput(label="Y", value=100)
        status = ui.Text("ready")
        out = ui.Code("", block=True)

        async def read(ev: ui.Event) -> None:
            try:
                t = await app.native.window.get_title()
                s: WindowSize = await app.native.window.get_size()
                p: WindowPosition = await app.native.window.get_position()
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")
                return
            original.setdefault("all", (t, s, p))
            out.update(
                text=f"title: {t}\nsize: {s['width']}x{s['height']}\nposition: {p['x']},{p['y']}"
            )
            status.update(text="read")

        async def run(action: str, job: Any) -> None:
            try:
                await job
            except NativeError as err:
                status.update(text=f"{action} failed: {err.code}")
                return
            status.update(text=f"{action} done")

        async def apply_title(ev: ui.Event) -> None:
            new = title.value if isinstance(title.value, str) and title.value else "Controls"
            await run("title", app.native.window.set_title(new))

        async def apply_size(ev: ui.Event) -> None:
            await run(
                "size",
                app.native.window.set_size(
                    width=max(MIN_WIDTH, number(width, 640)),
                    height=max(MIN_HEIGHT, number(height, 480)),
                    min_width=MIN_WIDTH,
                    min_height=MIN_HEIGHT,
                ),
            )

        async def move(ev: ui.Event) -> None:
            await run("move", app.native.window.move(number(x, 0), number(y, 0)))

        async def center(ev: ui.Event) -> None:
            await run("center", app.native.window.center())

        async def restore(ev: ui.Event) -> None:
            if "all" not in original:
                status.update(text="nothing to restore: press Read first")
                return
            t, s, p = original["all"]
            try:
                await app.native.window.set_title(t)
                await app.native.window.set_size(width=s["width"], height=s["height"])
                await app.native.window.move(p["x"], p["y"])
            except NativeError as err:
                status.update(text=f"restore failed: {err.code}")
                return
            status.update(text="restored")

        with ui.Group(gap="xs"):
            read_b = ui.Button("Read", on_click=read)
            title_b = ui.Button("Apply title", on_click=apply_title, variant="light")
            size_b = ui.Button("Apply size", on_click=apply_size, variant="light")
            move_b = ui.Button("Move", on_click=move, variant="light")
            center_b = ui.Button("Center", on_click=center, variant="light")
            restore_b = ui.Button("Restore", on_click=restore, variant="default")
    return {
        "title": title, "width": width, "height": height, "x": x, "y": y, "status": status,
        "out": out, "read": read_b, "apply_title": title_b, "apply_size": size_b, "move": move_b,
        "center": center_b, "restore": restore_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Window controls", width=520, height=560, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

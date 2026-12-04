"""A window without its native frame (``window.setBorderless``, ``window.beginDrag``).

Run: uv run python examples/native/borderless.py

The switch removes the native title bar (``window.setBorderless``); the page
then shows its own title bar made of ui components. A frameless window cannot
be moved or closed by the user, so it is never left that way: the frame comes
back by itself after ``REVERT_AFTER`` seconds, when you press "Restore frame" or
switch off. The title bar's "Drag" button calls ``window.beginDrag``: the runtime
starts a native move only while a pointer button is held down, and the page
reports a click to Python after the button is released, so the call is
accepted but moves nothing when it comes from a click. A real drag needs a pointer-down
handler in the page (a custom component); that is outside this example.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["window.setBorderless", "window.beginDrag"]
REVERT_AFTER = 10.0


def build(
    app: ui.AsyncApplication,
    root: Path | None = None,
    route: str = "/",
    revert_after: float = REVERT_AFTER,
) -> dict[str, ui.Component]:
    timer: list[asyncio.Task[None]] = []

    with app.page(route), ui.Stack(gap="xs"):
        with ui.Group(justify="space-between", p="xs", styles={"background": "#e9ecef"}):
            ui.Text("Custom title bar", fw=600)
            drag_b = ui.Button("Drag", variant="subtle", size="xs")
        frame = ui.Switch(label="No native frame", checked=False)
        status = ui.Text("native frame on")
        restore_b = ui.Button("Restore frame", variant="light")

        async def set_frame(borderless: bool, why: str) -> None:
            try:
                await app.native.window.set_borderless(borderless)
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            status.update(text="native frame off" if borderless else f"native frame on ({why})")

        async def revert() -> None:
            await asyncio.sleep(revert_after)
            await set_frame(False, "automatic")
            frame.update(checked=False)

        async def cancel_timer() -> None:
            if timer and not timer[0].done() and timer[0] is not asyncio.current_task():
                timer[0].cancel()
                await asyncio.gather(timer[0], return_exceptions=True)

        async def toggle(ev: ui.ChangeEvent[bool]) -> None:
            await cancel_timer()
            if ev.value:
                await set_frame(True, "")
                timer[:] = [asyncio.ensure_future(revert())]
            else:
                await set_frame(False, "switched off")

        async def restore(ev: ui.Event) -> None:
            await cancel_timer()
            await set_frame(False, "restored")
            frame.update(checked=False)

        async def drag(ev: ui.Event) -> None:
            try:
                await app.native.window.begin_drag()
            except NativeError as err:
                status.update(text=f"drag failed: {err.code}")
                return
            status.update(text="beginDrag sent (moves only while a pointer button is held)")

        frame.on("change", toggle)
        restore_b.on("click", restore)
        drag_b.on("click", drag)
    return {"frame": frame, "status": status, "restore": restore_b, "drag": drag_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Borderless", width=460, height=260, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

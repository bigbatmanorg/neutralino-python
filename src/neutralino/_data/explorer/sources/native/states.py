"""Window states: maximize, minimize, full screen, hide, show, focus.

Run: uv run python examples/native/states.py

Each button calls one window route and "Refresh" reads the four state
getters (``window.isMaximized``, ``isMinimized``, ``isFullScreen``,
``isVisible``). Hiding or minimizing would lose the window, so both start a
timer that shows or restores it again after ``RESTORE_AFTER`` seconds. Without
a window manager (a bare X server) maximize, minimize and full screen cannot
take effect: the calls are accepted and the getters answer ``False``.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = [
    "window.maximize",
    "window.unmaximize",
    "window.minimize",
    "window.unminimize",
    "window.setFullScreen",
    "window.exitFullScreen",
    "window.hide",
    "window.show",
    "window.focus",
    "window.isMaximized",
    "window.isMinimized",
    "window.isFullScreen",
    "window.isVisible",
]
RESTORE_AFTER = 3.0


def build(
    app: ui.AsyncApplication,
    root: Path | None = None,
    route: str = "/",
    restore_after: float = RESTORE_AFTER,
) -> dict[str, ui.Component]:
    timers: list[asyncio.Task[None]] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Window states", order=3)
        status = ui.Text("ready")
        readout = ui.Code("", block=True)

        async def refresh(ev: ui.Event | None = None) -> None:
            w = app.native.window
            try:
                readout.update(
                    text=f"maximized: {await w.is_maximized()}\n"
                    f"minimized: {await w.is_minimized()}\n"
                    f"full screen: {await w.is_full_screen()}\n"
                    f"visible: {await w.is_visible()}"
                )
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")

        def act(
            name: str,
            call: Callable[[], Awaitable[None]],
            undo: Callable[[], Awaitable[None]] | None = None,
        ) -> Callable[[ui.Event], Awaitable[None]]:
            async def restore() -> None:
                await asyncio.sleep(restore_after)
                assert undo is not None
                await undo()
                await refresh()
                status.update(text=f"{name}: restored after {restore_after:g} s")

            async def handler(ev: ui.Event) -> None:
                try:
                    await call()
                except NativeError as err:
                    status.update(text=f"{name} failed: {err.code}")
                    return
                if undo is not None:
                    timers.append(asyncio.ensure_future(restore()))
                    status.update(text=f"{name}: restoring in {restore_after:g} s")
                else:
                    status.update(text=f"{name} done")
                await refresh()

            return handler

        w = lambda: app.native.window  # noqa: E731  (the API exists once the app runs)
        buttons: dict[str, ui.Button] = {}
        specs: dict[str, Callable[[ui.Event], Awaitable[None]]] = {
            "maximize": act("maximize", lambda: w().maximize()),
            "unmaximize": act("unmaximize", lambda: w().unmaximize()),
            "minimize": act("minimize", lambda: w().minimize(), lambda: w().unminimize()),
            "unminimize": act("unminimize", lambda: w().unminimize()),
            "full_screen": act("full screen", lambda: w().set_full_screen()),
            "exit_full_screen": act("exit full screen", lambda: w().exit_full_screen()),
            "hide": act("hide", lambda: w().hide(), lambda: w().show()),
            "show": act("show", lambda: w().show()),
            "focus": act("focus", lambda: w().focus()),
        }
        with ui.Group(gap="xs"):
            for key, handler in specs.items():
                buttons[key] = ui.Button(key.replace("_", " "), on_click=handler, variant="light")
            buttons["refresh"] = ui.Button("Refresh", on_click=refresh)
    return {"status": status, "readout": readout, **buttons}


def main() -> None:
    app = ui.AsyncApplication(
        title="Window states", width=520, height=420, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

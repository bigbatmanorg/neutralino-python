"""Window events as Python sees them (``windowFocus``, ``windowBlur``, ...).

Run: uv run python examples/native/events.py

"Start listening" subscribes to the ten window events of the runtime
(``EVENTS``) with ``app.native.events.on`` and the page logs each one as it
arrives. The "Cause" menu runs a short sequence that makes the window emit some
of them (hide and show, maximize and restore, minimize and restore, full screen
on and off, focus). A window manager is needed for the maximize, minimize and
full screen events, and for blur and focus changes between programs: on a bare
X server only what the runtime itself reports (show and hide) appears. In a
page of your own the same events are ``Neutralino.events.on("windowFocus", ...)``.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.events import Event

ROUTES = [
    "window.hide",
    "window.show",
    "window.maximize",
    "window.unmaximize",
    "window.minimize",
    "window.unminimize",
    "window.setFullScreen",
    "window.exitFullScreen",
    "window.focus",
]
EVENTS = (
    "windowFocus",
    "windowBlur",
    "windowClose",
    "windowMaximize",
    "windowMinimize",
    "windowRestore",
    "windowHide",
    "windowShow",
    "windowFullScreenEnter",
    "windowFullScreenExit",
)
PAUSE = 0.3


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    lines: list[str] = []
    listening: list[bool] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Window events", order=3)
        status = ui.Text("not listening")
        log = ui.Code("", block=True)

        def on_event(event: Event) -> None:
            lines.append(event.name)
            log.update(text="\n".join(lines[-30:]))

        async def pair(
            first: Callable[[], Awaitable[None]], second: Callable[[], Awaitable[None]]
        ) -> None:
            await first()
            await asyncio.sleep(PAUSE)
            await second()

        causes: dict[str, Callable[[], Awaitable[None]]] = {
            "Hide and show": lambda: pair(app.native.window.hide, app.native.window.show),
            "Maximize and restore": lambda: pair(
                app.native.window.maximize, app.native.window.unmaximize
            ),
            "Minimize and restore": lambda: pair(
                app.native.window.minimize, app.native.window.unminimize
            ),
            "Full screen on and off": lambda: pair(
                app.native.window.set_full_screen, app.native.window.exit_full_screen
            ),
            "Focus": lambda: app.native.window.focus(),
        }
        cause = ui.Select(label="Cause", data=list(causes), value="Hide and show")

        async def listen(ev: ui.Event) -> None:
            if listening:
                status.update(text="already listening")
                return
            for name in EVENTS:
                app.native.events.on(name, on_event)
            listening.append(True)
            status.update(text=f"listening to {len(EVENTS)} events")

        async def run(ev: ui.Event) -> None:
            label = cause.value if isinstance(cause.value, str) and cause.value in causes else ""
            if not label:
                return
            try:
                await causes[label]()
            except NativeError as err:
                status.update(text=f"failed: {err.code}")
                return
            status.update(text=f"ran: {label}")

        with ui.Group(gap="xs"):
            listen_b = ui.Button("Start listening", on_click=listen)
            run_b = ui.Button("Run", on_click=run, variant="light")
    return {"status": status, "log": log, "cause": cause, "listen": listen_b, "run": run_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Window events", width=460, height=460, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

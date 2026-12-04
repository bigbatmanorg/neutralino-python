"""Broadcast an event to every connection (``app.broadcast`` and ``events.broadcast``).

Run: uv run python examples/native/broadcast.py

The two native routes reach different connections. ``app.broadcast`` goes to
the application's windows (the pages) only; ``events.broadcast`` also reaches
the extension connections, which includes this Python process. The example
subscribes to its own event name in Python and logs what arrives: only the
"events.broadcast" presses show up in the log, and the status line says so
(measured on the pinned runtime; the pages receive both). Each press carries a
counter so repeated deliveries stay distinguishable. The routing of the
runtime's own events is listed in ``contracts/events.json``.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.events import Event

ROUTES = ["app.broadcast", "events.broadcast"]
EVENT = "nativeExampleBroadcast"


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    lines: list[str] = []
    sent = {"count": 0}

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Broadcast", order=3)
        status = ui.Text("ready")
        log = ui.Code("", block=True)

        def on_event(event: Event) -> None:
            d = event.data
            if isinstance(d, dict):
                lines.append(f"received {event.name} via {d['via']} #{d['n']}")
                log.update(text="\n".join(lines[-20:]))

        subscribed: list[bool] = []

        async def send(via: str) -> None:
            if not subscribed:
                app.native.events.on(EVENT, on_event)
                subscribed.append(True)
            sent["count"] += 1
            data = {"via": via, "n": sent["count"]}
            try:
                if via == "app.broadcast":
                    await app.native.app.broadcast(EVENT, data)
                else:
                    await app.native.events.broadcast(EVENT, data)
            except NativeError as err:
                status.update(text=f"{via} failed: {err.code}")
                return
            heard = (
                "this Python connection and the pages"
                if via == "events.broadcast"
                else "the pages only"
            )
            status.update(text=f"{via} sent #{sent['count']}, reaches {heard}")

        async def via_app(ev: ui.Event) -> None:
            await send("app.broadcast")

        async def via_events(ev: ui.Event) -> None:
            await send("events.broadcast")

        with ui.Group(gap="xs"):
            app_b = ui.Button("app.broadcast", on_click=via_app)
            events_b = ui.Button("events.broadcast", on_click=via_events, variant="light")
    return {"status": status, "log": log, "app": app_b, "events": events_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Broadcast", width=520, height=360, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

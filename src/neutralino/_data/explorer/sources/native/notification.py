"""Desktop notifications (``os.showNotification``).

Run: uv run python examples/native/notification.py

"Notify" shows a native notification with the chosen icon type (``INFO``,
``WARNING``, ``ERROR`` or ``QUESTION``); "Notify in 2 seconds" does the same
from a background task after a delay, to show that Python can notify without a
click. The notification is shown by the desktop (``notify-send`` on Linux); if
the system has none the page shows the runtime's error.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = ["os.showNotification"]
ICONS = ["INFO", "WARNING", "ERROR", "QUESTION"]
DELAY = 2.0


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    later: list[asyncio.Task[None]] = []

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Notifications", order=3)
        icon = ui.Select(label="Icon", data=ICONS, value="INFO")
        status = ui.Text("ready")

        def chosen() -> str:
            return icon.value if isinstance(icon.value, str) else "INFO"

        async def notify(title: str) -> None:
            try:
                await app.native.os.show_notification(title, f"icon type {chosen()}", chosen())
            except NativeError as err:
                status.update(text=f"notify failed: {err.code}")
                return
            status.update(text=f"shown: {title}")

        async def now(ev: ui.Event) -> None:
            await notify("Hello from Python")

        async def delayed_job() -> None:
            await asyncio.sleep(DELAY)
            await notify("Hello from a background task")

        async def delayed(ev: ui.Event) -> None:
            if not later or later[0].done():
                later[:] = [asyncio.ensure_future(delayed_job())]
                status.update(text=f"notifying in {DELAY:g} seconds")

        with ui.Group(gap="xs"):
            now_b = ui.Button("Notify", on_click=now)
            later_b = ui.Button("Notify in 2 seconds", on_click=delayed, variant="light")
    return {"icon": icon, "status": status, "now": now_b, "later": later_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Notifications", width=420, height=300, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

"""Python pushes: tree updates and native broadcast events, no page request.

Run: uv run python examples/patterns/python_push.py

A background task owned by Python publishes a reading every ``interval``
seconds on two channels, in this order for each reading:

1. a ``ui.State`` bound to a ``ui.Text``: the component tree changes and the
   renderer is patched (``State.bind``);
2. a native event, ``app.events.broadcast("reading", {...})``: every page
   listening with ``Neutralino.events.on('reading', ...)`` receives it, even
   without any UI component.

The window's native allow list must include ``events.broadcast`` (see ``main``).
``Pusher.dispose()`` stops the task (also when the window goes away); nothing is
sent afterwards. ``Window.notify`` raises a toast when the run ends.
"""

from __future__ import annotations

import asyncio

from neutralino import ui

EVENT = "reading"


class Pusher:
    def __init__(self, app: ui.AsyncApplication, reading: ui.State[int]) -> None:
        self.app = app
        self.reading = reading
        self.task: asyncio.Task[None] | None = None
        self.sent = 0

    def start(self, count: int, interval: float = 0.05) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self._run(count, interval))

    async def _run(self, count: int, interval: float) -> None:
        for n in range(1, count + 1):
            self.reading.set(n)  # 1. tree update
            await self.app.events.broadcast(EVENT, {"n": n})  # 2. native event
            self.sent = n
            await asyncio.sleep(interval)
        self.app.main_window.notify(f"{count} readings sent", color="green")

    async def dispose(self) -> None:
        task, self.task = self.task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def build(app: ui.AsyncApplication) -> tuple[Pusher, ui.Text]:
    reading: ui.State[int] = ui.State(0)
    pusher = Pusher(app, reading)
    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Python push", order=3)
        shown = ui.Text()
        reading.bind(shown, "text", lambda n: f"reading {n}")

        async def start(ev: ui.Event) -> None:  # async: the task needs the running loop
            pusher.start(20)

        async def stop(ev: ui.Event) -> None:
            await pusher.dispose()

        with ui.Group():
            ui.Button("Start", on_click=start)
            ui.Button("Stop", on_click=stop, variant="light")
    return pusher, shown


async def main() -> None:
    # ui apps allow only the native methods they need; broadcasting must be listed.
    app = ui.AsyncApplication(
        title="Python push", width=420, height=240, native_allow_list=["events.broadcast"]
    )
    build(app)
    await app.run()


if __name__ == "__main__":
    asyncio.run(main())

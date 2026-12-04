"""Long tasks: progress, cooperative cancel and a completion notice.

Run: uv run python examples/patterns/long_tasks.py

Blocking work runs on the SDK's worker pool, never on the event loop, so the
UI and other calls stay responsive. The call reports with ``ctx.progress`` and
stops when ``ctx.cancelled`` turns true (threads are never killed: the work
checks the flag between steps). The page calls it with
``backend.invoke('crunch', {steps}, {onProgress, signal})`` and cancels with the
``AbortSignal``.

The window shows the same work in a ``ui.Progress`` with Start/Cancel buttons
and a ``Window.notify`` toast when it ends.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from neutralino import RpcContext, RpcError, ui

STEP_SECONDS = 0.02


@dataclass
class Stats:
    started: int = 0
    finished: int = 0
    cancelled: int = 0
    running: int = 0  # worker threads inside work() right now


def work(
    steps: int,
    report: Callable[[int], None],
    cancelled: Callable[[], bool],
    stats: Stats,
) -> int:
    """The blocking job. Returns the steps done; raises ``RpcError("CANCELLED")``."""
    stats.started += 1
    stats.running += 1
    try:
        for i in range(steps):
            if cancelled():
                stats.cancelled += 1
                raise RpcError("CANCELLED", f"stopped after {i} of {steps} steps")
            time.sleep(STEP_SECONDS)
            report(i + 1)
        stats.finished += 1
        return steps
    finally:
        stats.running -= 1


def build(app: ui.Application | ui.AsyncApplication) -> tuple[Stats, ui.Text]:
    stats = Stats()

    @app.expose(timeout=600)
    def crunch(steps: int, ctx: RpcContext) -> dict[str, int]:
        if not 0 < steps <= 100_000:
            raise RpcError("INVALID_PARAMS", "steps must be in (0, 100000]")
        done = work(
            steps,
            lambda n: ctx.progress(current=n, total=steps, message="crunching"),
            lambda: ctx.cancelled,
            stats,
        )
        return {"steps": done}

    jobs: list[asyncio.Task[None]] = []
    stop_flag = threading.Event()
    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Long task", order=3)
        bar = ui.Progress(value=0, aria_label="progress")
        status = ui.Text("idle")

        async def run() -> None:
            stop_flag.clear()
            status.update(text="working")
            bar.update(value=0)
            total = 100
            try:
                await asyncio.to_thread(
                    work,
                    total,
                    lambda n: bar.update(value=n * 100 / total),
                    stop_flag.is_set,
                    stats,
                )
            except RpcError:
                status.update(text="cancelled")
                app.main_window.notify("Task cancelled", color="yellow")
                return
            status.update(text="done")
            app.main_window.notify("Task finished", color="green")

        async def start(ev: ui.Event) -> None:
            if not jobs or jobs[0].done():
                jobs[:] = [asyncio.ensure_future(run())]

        def cancel(ev: ui.Event) -> None:
            stop_flag.set()

        with ui.Group():
            ui.Button("Start", on_click=start)
            ui.Button("Cancel", on_click=cancel, variant="light")
    return stats, status


def main() -> None:
    app = ui.Application(title="Long tasks", width=480, height=320)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

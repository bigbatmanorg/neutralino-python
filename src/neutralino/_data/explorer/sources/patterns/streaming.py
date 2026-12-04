"""Streaming: one call, many items, backpressure and cancel.

Run: uv run python examples/patterns/streaming.py

A generator (sync or async) exposed with ``stream=True`` sends each ``yield`` as
a chunk over the same call. The page consumes it with ``backend.stream(...)``
and grants credit as it reads (a window of at most 64 items), so a slow page
holds the producer back instead of growing a queue. Cancelling (the page's
``AbortSignal``, a timeout, a disconnect) stops the generator at its next
``yield``; its ``finally`` block runs. ``ctx.progress`` can report where the
producer is along the way (coalesced and rate limited).

The same generator also feeds a ``ui.Text`` from Python: "Stream here" iterates
it and updates the text for every item, "Stop" cancels that task.

Page side::

    for await (const item of backend.stream('numbers', {count: 100})) { ... }
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass

from neutralino import RpcContext, RpcError, ui


@dataclass
class Stats:
    """What the producers did, for tests and for the page's curiosity."""

    produced: int = 0
    closed: int = 0
    cancelled_seen: int = 0


async def counter(count: int, delay: float, stats: Stats) -> AsyncIterator[dict[str, int]]:
    """The producer: ``count`` items, ``delay`` seconds apart (``count=0``: endless)."""
    i = 0
    try:
        while count == 0 or i < count:
            yield {"n": i}
            i += 1
            stats.produced += 1
            if delay:
                await asyncio.sleep(delay)
    finally:
        stats.closed += 1  # runs on completion and on cancel


def build(app: ui.Application | ui.AsyncApplication) -> tuple[Stats, ui.Text]:
    stats = Stats()

    @app.expose(stream=True)
    async def numbers(
        count: int, ctx: RpcContext, delay: float = 0.0
    ) -> AsyncIterator[dict[str, int]]:
        """Page-callable stream: ``backend.stream('numbers', {count, delay})``."""
        if not (0 <= count <= 1_000_000) or not (0 <= delay <= 10):
            raise RpcError("INVALID_PARAMS", "count in [0, 1e6], delay in [0, 10]")
        async for item in counter(count, delay, stats):
            if ctx.cancelled:  # also observable here, e.g. to skip cleanup work
                stats.cancelled_seen += 1
            ctx.progress(current=item["n"], total=count or None, message="producing")
            yield item

    job: list[asyncio.Task[None]] = []
    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Streaming", order=3)
        latest = ui.Text("idle")

        async def run_here(ev: ui.Event) -> None:
            async def consume() -> None:
                async for item in counter(30, 0.05, stats):
                    latest.update(text=f"item {item['n']}")
                latest.update(text="finished")

            if not job or job[0].done():
                job[:] = [asyncio.ensure_future(consume())]

        async def stop(ev: ui.Event) -> None:
            if job and not job[0].done():
                job[0].cancel()
                await asyncio.gather(job[0], return_exceptions=True)
                latest.update(text="stopped")

        with ui.Group():
            ui.Button("Stream here", on_click=run_here)
            ui.Button("Stop", on_click=stop, variant="light")
    return stats, latest


def main() -> None:
    app = ui.Application(title="Streaming", width=480, height=320)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

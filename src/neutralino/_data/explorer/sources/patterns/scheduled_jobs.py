"""Recurring jobs on one asyncio scheduler: no drift, per-job outcome, clean shutdown.

Run: uv run python examples/patterns/scheduled_jobs.py

``Scheduler`` decides what is due from a single task and runs each job as its own task
(a slow job never delays the others, and never overlaps itself). The next due time of a
job is computed *before* it runs, from the previous due time and not from "now",
so a slow run or a late wake-up never shifts the schedule (``due`` times are
exactly ``first + n * interval``); if a run overruns whole intervals the missed
ones are skipped and counted, never queued up. An action that raises is recorded
as that job's outcome and the others keep running. Disabling a job stops it;
enabling re-anchors it one interval from now. ``stop()`` cancels the loop and a
job that is running right now, and returns only when both are gone.

The page shows a ``ui.Table`` of the jobs and a ``ui.Switch`` for each one.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from neutralino import ui


@dataclass
class Job:
    name: str
    interval: float
    action: Callable[[], Awaitable[object]]
    enabled: bool = True
    next_due: float = 0.0
    runs: int = 0
    skipped: int = 0
    last: str = "not run yet"
    due_log: list[float] = field(default_factory=list[float])
    started_log: list[float] = field(default_factory=list[float])
    task: asyncio.Task[None] | None = None


class Scheduler:
    def __init__(
        self, on_change: Callable[[], None] | None = None, clock: Callable[[], float] | None = None
    ) -> None:
        self.jobs: dict[str, Job] = {}
        self.on_change = on_change
        self._clock = clock
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()

    def now(self) -> float:
        return self._clock() if self._clock else time.monotonic()  # the loop's own clock

    def add(self, job: Job) -> Job:
        job.next_due = self.now() + job.interval
        self.jobs[job.name] = job
        self._wake.set()
        return job

    def set_enabled(self, name: str, enabled: bool) -> None:
        job = self.jobs[name]
        if enabled and not job.enabled:
            job.next_due = self.now() + job.interval  # re-anchor, no burst of missed runs
        job.enabled = enabled
        self._wake.set()
        self._changed()

    def _changed(self) -> None:
        if self.on_change is not None:
            self.on_change()

    async def start(self) -> None:
        if self._task is None or self._task.done():
            for job in self.jobs.values():  # the schedule starts now, not when the job was added
                job.next_due = self.now() + job.interval
            self._task = asyncio.ensure_future(self._loop())

    async def stop(self) -> None:
        """Cancel the loop and every running job; returns when all of them are gone."""
        task, self._task = self._task, None
        running = [j.task for j in self.jobs.values() if j.task is not None]
        for t in [*([task] if task else []), *running]:
            t.cancel()
        await asyncio.gather(
            *(t for t in [task, *running] if t is not None), return_exceptions=True
        )

    async def _loop(self) -> None:
        while True:
            self._wake.clear()
            now = self.now()
            due = sorted((j for j in self.jobs.values() if j.enabled and j.next_due <= now),
                         key=lambda j: j.next_due)  # fmt: skip
            for job in due:
                self._run(job)
            enabled = [j.next_due for j in self.jobs.values() if j.enabled]
            wait = max(0.0, min(enabled) - self.now()) if enabled else None
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), wait)

    def _run(self, job: Job) -> None:
        scheduled = job.next_due
        job.next_due = scheduled + job.interval  # computed before the run: no drift
        while job.next_due <= self.now():  # overran whole intervals: skip, do not catch up
            job.next_due += job.interval
            job.skipped += 1
        if job.task is not None and not job.task.done():
            job.skipped += 1  # still running from the last time: never two at once
            return
        job.due_log.append(scheduled)
        job.started_log.append(self.now())
        job.task = asyncio.ensure_future(self._execute(job))

    async def _execute(self, job: Job) -> None:
        try:
            result = await job.action()
            job.last = f"ok: {result}" if result is not None else "ok"
        except Exception as err:  # one failing job never stops the scheduler
            job.last = f"failed: {type(err).__name__}"
        job.runs += 1
        self._changed()


def demo_jobs() -> list[Job]:
    counter = {"n": 0}

    async def heartbeat() -> str:
        return "alive"

    async def cleanup() -> None:
        counter["n"] += 1
        if counter["n"] % 3 == 0:
            raise RuntimeError("disk is busy")

    return [Job("heartbeat", 2.0, heartbeat), Job("cleanup", 5.0, cleanup)]


def build(
    app: ui.Application | ui.AsyncApplication, jobs: list[Job] | None = None
) -> dict[str, Any]:
    sched = Scheduler()
    for job in jobs if jobs is not None else demo_jobs():
        sched.add(job)
    switches: dict[str, ui.Switch] = {}

    def rows() -> dict[str, Any]:
        now = sched.now()
        return {
            "head": ["Job", "Every", "Next in", "Runs", "Last result"],
            "body": [
                [
                    j.name, f"{j.interval:g} s",
                    f"{max(0.0, j.next_due - now):.1f} s" if j.enabled else "off",
                    j.runs, j.last,
                ]
                for j in sched.jobs.values()
            ],
        }  # fmt: skip

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Scheduled jobs", order=3)
        table = ui.Table(data=rows(), striped=True, with_table_border=True)

        def toggler(name: str) -> Callable[[ui.ChangeEvent[bool]], Awaitable[None]]:
            async def toggle(ev: ui.ChangeEvent[bool]) -> None:  # async: runs on the event loop
                sched.set_enabled(name, bool(ev.value))

            return toggle

        for job in sched.jobs.values():
            switches[job.name] = ui.Switch(
                label=f"{job.name} enabled", checked=job.enabled, on_change=toggler(job.name)
            )
        sched.on_change = lambda: table.update(data=rows())
    return {"scheduler": sched, "table": table, "switches": switches}


async def main() -> None:
    app = ui.AsyncApplication(title="Scheduled jobs", width=560, height=400)
    c = build(app)
    await app.start()
    await c["scheduler"].start()
    try:
        await app.run()
    finally:
        await c["scheduler"].stop()


if __name__ == "__main__":
    asyncio.run(main())

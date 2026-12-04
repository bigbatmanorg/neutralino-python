"""Workspace / System: live CPU and memory, runtime facts, a job runner and the Python log.

Run: uv run python examples/workspace/system/app.py

Everything shown comes from Python. Live: one sample per second (CPU from the deltas of
``/proc/stat`` where there is a ``/proc``, physical memory from the native
``computer.getMemoryInfo`` call) in two rings and an area chart that keeps the last 60
samples; "Pause"/"Resume" stops and restarts the sampler. Runtime: Python version and pid,
platform, and the runtime's process id and application id through ``app.getProcessId`` and
``app.getConfig`` (the host name and network facts are never read). Jobs: N jobs run side by
side as asyncio work; "Cancel" stops all of them, and a finished run is saved to
``last-run.json`` in the sandbox folder. Log: a ``logging`` handler keeps the last 300 records
of this application's logger; the level filter and "Write" (validated) use it.

``ROUTES`` is the exact native allow list the example needs (``profile="custom"``).

The sandbox folder is a temporary directory unless ``root`` is given.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import sys
import tempfile
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import Any

from neutralino import NativeError, NotReadyError, ui

ROUTES = ["app.getProcessId", "app.getConfig", "computer.getMemoryInfo"]
LEVELS = ["DEBUG", "INFO", "WARNING", "ERROR"]
HISTORY = 60
MAX_RECORDS = 300


# ------------------------------------------------------------------ pure logic
def parse_cpu_times(text: str) -> tuple[int, int] | None:
    """(busy, total) jiffies from the first line of ``/proc/stat`` text, ``None`` if unreadable."""
    for line in text.splitlines():
        if line.startswith("cpu "):
            try:
                fields = [int(x) for x in line.split()[1:]]
            except ValueError:
                return None
            if len(fields) < 4:
                return None
            idle = fields[3] + (fields[4] if len(fields) > 4 else 0)
            return sum(fields) - idle, sum(fields)
    return None


def read_cpu_times() -> tuple[int, int] | None:
    try:
        return parse_cpu_times(Path("/proc/stat").read_text(encoding="ascii"))
    except OSError:
        return None


def cpu_percent(prev: tuple[int, int] | None, cur: tuple[int, int] | None) -> float | None:
    if prev is None or cur is None or cur[1] <= prev[1]:
        return None
    return round(100 * (cur[0] - prev[0]) / (cur[1] - prev[1]), 1)


def memory_percent(total: int, available: int) -> float | None:
    if total <= 0:
        return None
    return round(100 * (total - available) / total, 1)


def validate_jobs(jobs: int, steps: int, delay_ms: int) -> dict[str, str]:
    errors: dict[str, str] = {}
    if not 1 <= jobs <= 8:
        errors["jobs"] = "1 to 8"
    if not 1 <= steps <= 100:
        errors["steps"] = "1 to 100"
    if not 5 <= delay_ms <= 1000:
        errors["delay_ms"] = "5 to 1000"
    return errors


def new_jobs(jobs: int, steps: int) -> list[dict[str, Any]]:
    return [
        {"id": i + 1, "step": 0, "total": steps + 2 * i, "state": "running"} for i in range(jobs)
    ]


def advance(jobs: list[dict[str, Any]]) -> None:
    """One tick: every running job takes a step; a job at its total is done."""
    for j in jobs:
        if j["state"] == "running":
            j["step"] += 1
            if j["step"] >= j["total"]:
                j["state"] = "done"


def validate_log(level: str, message: str, count: int) -> dict[str, str]:
    errors: dict[str, str] = {}
    if level not in LEVELS:
        errors["level"] = "One of " + ", ".join(LEVELS)
    if len(message) > 200:
        errors["message"] = "At most 200 characters"
    if not 1 <= count <= 50:
        errors["count"] = "1 to 50"
    return errors


class Feed(logging.Handler):
    """Keeps the last records of one logger and tells the page when one arrives."""

    def __init__(self, on_record: Callable[[], None]) -> None:
        super().__init__()
        self.records: deque[logging.LogRecord] = deque(maxlen=MAX_RECORDS)
        self._on_record = on_record

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)
        self._on_record()


def build(
    app: ui.AsyncApplication,
    root: Path | None = None,
    interval: float = 1.0,
    job_delay_ms: int = 150,
) -> dict[str, Any]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-system-"))
    root.mkdir(parents=True, exist_ok=True)
    state: dict[str, Any] = {
        "samples": 0, "history": [], "paused": False, "jobs": [], "level": "all", "run": "idle",
    }  # fmt: skip
    tasks: dict[str, asyncio.Task[None]] = {}
    logger = logging.Logger(f"workspace.system.{id(state)}", logging.DEBUG)

    # --------------------------------------------------------------- log
    def render_log() -> None:
        floor = 0 if state["level"] == "all" else LEVELS.index(state["level"])
        lines = [
            f"{time.strftime('%H:%M:%S', time.localtime(r.created))} "
            f"{r.levelname:<7} {r.getMessage()}"
            for r in feed.records
            if LEVELS.index(r.levelname) >= floor
        ]
        log_view.update(text="\n".join(lines[-12:]) or "no records")

    feed = Feed(render_log)
    logger.addHandler(feed)

    def set_level(ev: ui.ChangeEvent[str]) -> None:
        state["level"] = ev.value or "all"
        render_log()

    def write_log(ev: ui.Event) -> None:
        level, message = str(level_input.value or "INFO"), str(message_input.value or "")
        count = int(count_input.value) if isinstance(count_input.value, (int, float)) else 0
        errors = validate_log(level, message, count)
        message_input.update(error=errors.get("message", ""))
        count_input.update(error=errors.get("count", ""))
        if errors:
            log_status.update(text="not written: " + "; ".join(errors.values()))
            return
        for i in range(count):
            logger.log(getattr(logging, level), "%s", message or f"Sample record {i + 1}/{count}")
        log_status.update(text=f"wrote {count} {level} record(s)")

    # -------------------------------------------------------------- live
    async def sample() -> None:
        prev = read_cpu_times()
        while True:
            await asyncio.sleep(interval)
            cur = read_cpu_times()
            cpu, prev = cpu_percent(prev, cur), cur
            try:
                physical = (await app.native.computer.get_memory_info())["physical"]
                memory = memory_percent(physical["total"], physical["available"])
            except NotReadyError:
                return  # the window is closing
            except NativeError as err:
                live_text.update(text=f"memory unavailable: {err.code}")
                memory = None
            state["samples"] += 1
            state["history"] = [
                *state["history"][-(HISTORY - 1) :],
                {"t": state["samples"], "cpu": cpu or 0.0, "memory": memory or 0.0},
            ]
            cpu_ring.update(
                sections=[{"value": cpu or 0, "color": "blue"}],
                label="n/a" if cpu is None else f"{cpu:.0f}%",
            )
            mem_ring.update(
                sections=[{"value": memory or 0, "color": "teal"}],
                label="n/a" if memory is None else f"{memory:.0f}%",
            )
            chart.update(data=state["history"])
            live_text.update(text=f"sample {state['samples']}")

    def start_sampling() -> None:
        if "live" not in tasks or tasks["live"].done():
            tasks["live"] = asyncio.ensure_future(sample())
        state["paused"] = False
        pause_button.update(label="Pause")

    async def toggle_live(ev: ui.Event) -> None:
        if "live" in tasks and not tasks["live"].done():
            tasks["live"].cancel()
            state["paused"] = True
            pause_button.update(label="Resume")
            live_text.update(text=f"paused after {state['samples']} samples")
        else:
            start_sampling()

    async def mounted(ev: ui.EnvironmentEvent) -> None:
        if not state["paused"]:
            start_sampling()  # starts when the page is up; a reload does not start a second one

    app.main_window.on_environment_change(mounted)

    # -------------------------------------------------------------- jobs
    def render_jobs() -> None:
        jobs_table.update(
            data={
                "head": ["Job", "Progress", "State"],
                "body": [
                    [str(j["id"]), f"{j['step']} / {j['total']}", j["state"]] for j in state["jobs"]
                ],
            }
        )

    async def run_jobs(count: int, steps: int, delay_ms: int) -> None:
        jobs = state["jobs"] = new_jobs(count, steps)
        logger.info("started %d job(s)", count)
        started = time.monotonic()
        render_jobs()
        try:
            while any(j["state"] == "running" for j in jobs):
                await asyncio.sleep(delay_ms / 1000)
                advance(jobs)
                render_jobs()
        except asyncio.CancelledError:
            for j in jobs:
                if j["state"] == "running":
                    j["state"] = "cancelled"
            render_jobs()
            state["run"] = "cancelled"
            logger.warning("job run cancelled after %.1f s", time.monotonic() - started)
            jobs_status.update(text="run cancelled, nothing saved")
            raise
        seconds = round(time.monotonic() - started, 2)
        (root / "last-run.json").write_text(json.dumps({"jobs": jobs, "seconds": seconds}))
        state["run"] = "done"
        logger.info("all jobs done in %.2f s", seconds)
        jobs_status.update(text=f"all jobs done in {seconds:.2f} s, saved to last-run.json")

    async def start_jobs(ev: ui.Event) -> None:
        if "jobs" in tasks and not tasks["jobs"].done():
            jobs_status.update(text="a run is already in progress")
            return
        values = [jobs_input.value, steps_input.value]
        n, steps = (int(v) if isinstance(v, (int, float)) else 0 for v in values)
        errors = validate_jobs(n, steps, job_delay_ms)
        jobs_input.update(error=errors.get("jobs", ""))
        steps_input.update(error=errors.get("steps", ""))
        if errors:
            jobs_status.update(text="not started: fix the marked fields")
            return
        state["run"] = "running"
        jobs_status.update(text=f"running {n} job(s)")
        tasks["jobs"] = asyncio.ensure_future(run_jobs(n, steps, job_delay_ms))

    async def cancel_jobs(ev: ui.Event) -> None:
        if "jobs" in tasks and not tasks["jobs"].done():
            tasks["jobs"].cancel()
        else:
            jobs_status.update(text="no run in progress")

    def stop() -> None:
        for t in tasks.values():
            t.cancel()

    # ------------------------------------------------------------ runtime
    async def runtime_facts() -> str:
        lines = [
            f"python: {sys.version.split()[0]} (pid {os.getpid()})",
            f"platform: {platform.platform()}",
        ]
        try:
            pid = await app.native.app.get_process_id()
            config = await app.native.app.get_config()
            lines.append(f"runtime pid: {pid}")
            lines.append(f"application id: {config.get('applicationId')}")
        except NativeError as err:
            lines.append(f"runtime facts unavailable: {err.code}")
        return "\n".join(lines)

    async def show_runtime(ev: ui.Event | ui.EnvironmentEvent) -> None:
        info.update(text=await runtime_facts())

    app.main_window.on_environment_change(show_runtime)

    with app.page("/"), ui.Stack(gap="md", p="md"):
        ui.Title("System", order=3)
        with ui.Paper(with_border=True, p="md"), ui.Stack(gap="xs"):
            with ui.Group(justify="space-between"):
                ui.Title("Live", order=5)
                pause_button = ui.Button("Pause", variant="light", on_click=toggle_live)
            with ui.Group(gap="xl"):
                cpu_ring = ui.RingProgress(
                    sections=[{"value": 0, "color": "blue"}], label="CPU", size=90, thickness=10
                )
                mem_ring = ui.RingProgress(
                    sections=[{"value": 0, "color": "teal"}], label="MEM", size=90, thickness=10
                )
                live_text = ui.Text("waiting for the first sample", size="sm", dimmed=True)
            chart = ui.AreaChart(
                data=[{"t": 0, "cpu": 0.0, "memory": 0.0}], data_key="t", h=160,
                series=[{"name": "cpu", "color": "blue.6"}, {"name": "memory", "color": "teal.6"}],
                with_legend=True, unit="%",
            )  # fmt: skip
        with ui.Paper(with_border=True, p="md"), ui.Stack(gap="xs"):
            ui.Title("Runtime", order=5)
            info = ui.Code("reading ...", block=True)
        with ui.Paper(with_border=True, p="md"), ui.Stack(gap="xs"):
            ui.Title("Jobs", order=5)
            with ui.Group(align="flex-end"):
                jobs_input = ui.NumberInput(label="Jobs", value=3)
                steps_input = ui.NumberInput(label="Steps", value=20)
                start_button = ui.Button("Start", on_click=start_jobs)
                cancel_button = ui.Button(
                    "Cancel", variant="light", color="red", on_click=cancel_jobs
                )
            jobs_table = ui.Table(
                data={"head": ["Job", "Progress", "State"], "body": []}, striped=True
            )
            jobs_status = ui.Text("idle", size="sm", dimmed=True)
        with ui.Paper(with_border=True, p="md"), ui.Stack(gap="xs"):
            ui.Title("Python log", order=5)
            level_filter = ui.SegmentedControl(
                value="all", data=["all", *LEVELS], on_change=set_level
            )
            log_view = ui.Code("no records", block=True)
            with ui.Group(align="flex-end"):
                level_input = ui.Select(label="Level", value="INFO", data=LEVELS)
                message_input = ui.TextInput(label="Message", placeholder="optional")
                count_input = ui.NumberInput(label="Count", value=1)
                write_button = ui.Button("Write", on_click=write_log)
            log_status = ui.Text("", size="xs", dimmed=True)
    return {
        "state": state, "stop": stop, "logger": logger, "feed": feed, "root": root, "info": info,
        "pause": pause_button, "cpu_ring": cpu_ring, "mem_ring": mem_ring, "chart": chart,
        "live_text": live_text, "jobs": jobs_input, "steps": steps_input, "start": start_button,
        "cancel": cancel_button, "jobs_table": jobs_table, "jobs_status": jobs_status,
        "level_filter": level_filter, "log": log_view, "level": level_input,
        "message": message_input, "count": count_input, "write": write_button,
        "log_status": log_status,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="System", width=900, height=1000, app_id="neutralino_workspace_system",
        profile="custom", native_allow_list=ROUTES,
    )  # fmt: skip
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

"""Live monitor: a background job samples the machine and feeds a chart and a progress bar; Cancel stops it.

MONITOR_STEPS / MONITOR_INTERVAL (env) override the job length and the sampling period.
Every start/tick/end is also appended to monitor-events.jsonl in the data directory.
"""

from __future__ import annotations

import json
import os
import threading
import time

from neutralino import ui

APP_ID = "cleanroom.monitor"
STEPS = int(os.environ.get("MONITOR_STEPS", "100"))
INTERVAL = float(os.environ.get("MONITOR_INTERVAL", "0.1"))

app = ui.Application(title="Live monitor", width=900, height=640, profile="restricted", app_id=APP_ID)
EVENTS = app.paths.data_dir / "monitor-events.jsonl"
cancel = threading.Event()
running = threading.Lock()


def record(**ev) -> None:
    with EVENTS.open("a", encoding="utf-8") as f:
        f.write(json.dumps(ev) + "\n")


def sample() -> tuple[float, float]:
    mem = {}
    with open("/proc/meminfo", encoding="ascii") as f:
        for line in f:
            k, _, rest = line.partition(":")
            mem[k] = int(rest.split()[0])
    used = 100.0 * (1 - mem["MemAvailable"] / mem["MemTotal"])
    return round(used, 2), round(os.getloadavg()[0], 2)


@app.page("/")
def home() -> None:
    def set_running(is_running: bool) -> None:
        start.update(disabled=is_running, loading=is_running)
        stop.update(disabled=not is_running)

    def on_start() -> None:  # sync handler: runs on a worker thread, so it may block for the whole job
        if not running.acquire(blocking=False):
            return
        try:
            cancel.clear()
            chart.update(data=[])
            set_running(True)
            record(ev="start", steps=STEPS)
            status.update(text="Running", c="blue")
            for i in range(1, STEPS + 1):
                if cancel.is_set():
                    break
                mem, load = sample()
                chart.append({"t": i, "mem": mem, "load": load})
                progress.update(value=round(100 * i / STEPS, 1))
                mem_text.update(text=f"Memory used: {mem}%   Load: {load}")
                record(ev="tick", i=i, mem=mem)
                if cancel.wait(INTERVAL):  # sleeps, but wakes at once on Cancel
                    break
            done = not cancel.is_set()
            record(ev="done" if done else "cancelled", last=i if STEPS else 0)
            status.update(text="Finished" if done else "Cancelled", c="green" if done else "orange")
        finally:
            set_running(False)
            running.release()

    def on_cancel() -> None:
        cancel.set()
        status.update(text="Cancelling...", c="orange")

    # the page reports its environment once it has loaded: a page-originated "ready" signal
    ui.current_window().on_environment_change(lambda ev: record(ev="page_ready"))

    with ui.Stack(gap="md", p="lg"):
        ui.Title("Live monitor", order=3)
        with ui.Group(gap="sm"):
            start = ui.Button("Start", on_click=on_start)
            stop = ui.Button("Cancel", color="red", variant="light", disabled=True, on_click=on_cancel)
            status = ui.Text("Idle", fw=600)
        progress = ui.Progress(value=0, size="lg", animated=True)
        mem_text = ui.Text("No samples yet", size="sm", dimmed=True)
        chart = ui.LineChart(
            data=[], data_key="t", h=320, max_points=300, with_legend=True, with_dots=False,
            series=[{"name": "mem", "label": "Memory used %", "color": "blue.6"},
                    {"name": "load", "label": "Load (1 min)", "color": "orange.6"}],
        )


@app.on_error
def _err(window, exc: Exception) -> None:
    record(ev="handler_error", error=repr(exc))


if __name__ == "__main__":
    app.run()

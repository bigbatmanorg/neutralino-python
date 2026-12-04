"""Hybrid Chart: a Python UI page with a hand-written SVG bar chart component.

Python owns the data; ``components/barchart.mjs`` draws it and reports clicks
back. A click selects a bar: Python records the event, pushes the new
selection back into the component's props and asks the page (a command) what
it now shows.

Set ``HYBRIDCHART_EVENTS=/path/file.jsonl`` to append every event Python
receives to a file (used by the tests).
"""

from __future__ import annotations

import json
import os
import threading
import tomllib
from pathlib import Path

from neutralino import ui

HERE = Path(__file__).resolve().parent
with (HERE / "app.toml").open("rb") as f:
    META = tomllib.load(f)["app"]

SERIES = [
    {"label": "Mon", "value": 12},
    {"label": "Tue", "value": 30},
    {"label": "Wed", "value": 21},
    {"label": "Thu", "value": 7},
    {"label": "Fri", "value": 26},
]

_log_lock = threading.Lock()


def record(kind: str, data: object) -> None:
    path = os.environ.get("HYBRIDCHART_EVENTS")
    if not path:
        return
    with _log_lock, open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({"kind": kind, "data": data}) + "\n")


app = ui.Application(
    title=META["name"], app_id=META["id"], width=900, height=640, profile="restricted"
)
app.add_js_module(HERE / "components" / "barchart.mjs")
app.add_css_file(HERE / "styles.css")


@app.page("/")
def home() -> None:
    with ui.Stack(gap="md", p="lg"):
        ui.Title(META["name"], order=2)
        status = ui.Text("Click a bar to select a day.")

        async def on_chart(event: ui.Event) -> None:
            name = event.payload.get("name")
            data = event.payload.get("data") or {}
            record(name, data)
            if name == "select":
                status.text = f"Selected {data['label']}: {data['value']}"
                chart.update(props={"title": "Visits per day", "series": SERIES, "selected": data["index"]})
                shown = await chart.request("selection")
                record("selection-reply", shown)

        def on_error(event: ui.Event) -> None:
            record("component-error", event.payload)

        chart = ui.CustomComponent(
            "bar-chart",
            props={"title": "Visits per day", "series": SERIES, "selected": None},
            on_event=on_chart,
            on_error=on_error,
        )


if __name__ == "__main__":
    app.run()

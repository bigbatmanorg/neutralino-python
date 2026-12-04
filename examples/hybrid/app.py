"""Hybrid: a Python UI page with a plain-JavaScript component and a compiled React component.

Run: python app.py

The page is built in Python with ``neutralino.ui``. Two custom components sit next to the
built-in ones and talk to Python through events:

* ``components/counter.mjs``: plain JavaScript (no framework, no build step). Python resets
  it with a command (``request("reset", 0)``) and gets the new count back.
* ``components/widget.mjs``: a React component compiled from ``widget/src/Widget.jsx``
  against the React and Mantine the renderer already ships. The compiled file is part of
  the example, so running it needs no Node.js; only changing the widget does
  (``cd widget && npm install && npm run build``).

Both files and ``styles.css`` are loaded from this folder (paths relative to this file).
"""

from __future__ import annotations

import asyncio
from typing import Any

from neutralino import ui


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    app.add_js_module("components/counter.mjs")
    app.add_js_module("components/widget.mjs")
    app.add_css_file("styles.css")
    totals = {"plain": 0, "react": 0}

    def show() -> None:
        summary.update(
            text=f"Python saw {totals['plain']} plain click(s) and React value {totals['react']}."
        )

    def plain_clicked(ev: ui.Event) -> None:
        data: dict[str, Any] = ev.payload.get("data") or {}
        totals["plain"] = int(data.get("count", 0))
        show()

    def react_changed(ev: ui.Event) -> None:
        data: dict[str, Any] = ev.payload.get("data") or {}
        totals["react"] = int(data.get("value", 0))
        show()

    async def reset(ev: ui.Event) -> None:
        totals["plain"] = int(await plain.request("reset", 0))
        show()

    with app.page("/"), ui.Stack(gap="md", p="lg"):
        ui.Title("Hybrid components", order=2)
        with ui.Paper(with_border=True, p="md"), ui.Stack(gap="xs"):
            ui.Text("Plain JavaScript component", fw=600)
            with ui.Group(gap="lg"):
                plain = ui.CustomComponent(
                    "plain-counter", props={"label": "Clicks"}, on_event=plain_clicked
                )
                reset_button = ui.Button("Reset from Python", variant="light", on_click=reset)
        with ui.Paper(with_border=True, p="md"), ui.Stack(gap="xs"):
            ui.Text("Compiled React component", fw=600)
            react = ui.CustomComponent(
                "react-counter", props={"label": "Increment", "start": 0}, on_event=react_changed
            )
        summary = ui.Text("", classes="app-status")
        show()
    return {"plain": plain, "react": react, "reset": reset_button, "summary": summary}


def main() -> None:
    app = ui.AsyncApplication(
        title="Hybrid components", width=900, height=640, app_id="neutralino_example_hybrid",
        profile="restricted",
    )  # fmt: skip
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

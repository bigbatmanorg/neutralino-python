"""One static page and pages that stay code-managed (loops, conditionals,
callbacks, computed values, several roots)."""

from __future__ import annotations

from pathlib import Path

from neutralino import ui

Path(__file__).with_name("IMPORTED").write_text("imported\n", encoding="utf-8")

app = ui.Application(title="Mixed")
LABELS = ["one", "two"]


@app.page("/")
def static() -> None:
    with ui.Stack(gap="sm"):
        ui.Title("Static", order=3)
        ui.Text("adoptable")


@app.page("/loop")
def loop() -> None:
    with ui.Stack():
        for label in LABELS:
            ui.Button(label)
        if LABELS:
            ui.Text("conditional")


@app.page("/callback")
def callback() -> None:
    with ui.Stack():
        out = ui.Text("")

        def clicked() -> None:
            out.text = "clicked"

        ui.Button("Click", on_click=clicked)
        ui.Text(LABELS[0], bogus_keyword=1)


@app.page("/roots")
def roots() -> None:
    ui.Text("first root")
    ui.Text("second root")

"""Hand-written pages that use only the static subset neutralino adopt reads."""

from __future__ import annotations

from neutralino import ui

app = ui.Application(title="Hand App", width=900, height=640)


@app.page("/")
def home() -> None:
    """The start page."""
    with ui.AppShell(header_height=56):
        with ui.Stack(gap="md", p="lg"):
            ui.Title("Welcome", order=2)
            name = ui.TextInput(label="Your name", value="")
            name.add(ui.Badge(text="?"), slot="right_section")
            ui.Button("Go", left_section=ui.Badge(text="*"), variant="filled")
            with ui.Grid():
                with ui.GridColumn(span=6):
                    ui.Text("left")
                with ui.GridColumn(span=6):
                    ui.Text("right")


@app.page("/settings")
def settings() -> None:
    with ui.Tabs(value="a"):
        with ui.TabsList():
            ui.TabsTab(label="A", value="a")
            ui.TabsTab(label="B", value="b")
        with ui.TabsPanel(value="a"):
            ui.Switch(label="Dark mode", checked=False)
        with ui.TabsPanel(value="b"):
            pass

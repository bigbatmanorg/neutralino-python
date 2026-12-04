"""P03 navigation / overlay / feedback components on the real runtime
(WebKitGTK under private Xvfb): value commits from the page, Python updates,
typed events, keyboard (real X key events for Menu), overlays closing and
returning focus."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1000, height=800, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


def xdo(sandbox: native.Sandbox, *args: str) -> None:
    """A real key event through XTEST (private display; not a synthetic DOM event)."""
    subprocess.run(["xdotool", *args], env=sandbox.env(), check=True, timeout=10)


async def test_navigation_value_components(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "navigation values")
    log: list[Any] = []

    with app.page("/"), ui.Stack(gap="md"):
        with ui.Tabs(value="a", on_change=lambda ev: log.append(("tabs", ev.value))) as tabs:
            with ui.TabsList():
                tab_a = ui.TabsTab(value="a", label="A")
                tab_b = ui.TabsTab(value="b", label="B")
            with ui.TabsPanel(value="a"):
                panel_a = ui.Text("Panel A")
            with ui.TabsPanel(value="b"):
                panel_b = ui.Text("Panel B")
        pag = ui.Pagination(total=5, value=1, on_change=lambda ev: log.append(("page", ev.value)))
        with ui.Stepper(
            active=0,
            allow_next_steps_select=True,
            on_step_click=lambda ev: log.append(("step", ev.payload["value"])),
        ) as stepper:
            with ui.StepperStep(label="One"):
                ui.Text("Body one")
            with ui.StepperStep(label="Two") as step_two:
                body_two = ui.Text("Body two")
            with ui.StepperStep(label="Three"):
                ui.Text("Body three")
        with ui.NavLink(label="Reports", on_click=lambda: log.append("reports")) as reports:
            leaf = ui.NavLink(label="Monthly", on_click=lambda: log.append("monthly"))
        with ui.Breadcrumbs():
            ui.Text("Home")
            crumb = ui.Text("Library")
        alert = ui.Alert(
            title="Heads up",
            text="Disk almost full",
            with_close_button=True,
            on_close=lambda: log.append("alert-closed"),
        )
        tree = ui.Tree(
            data=[
                {"value": "src", "label": "src", "children": [{"value": "a", "label": "a.py"}]},
                {"value": "lazy", "label": "lazy", "has_children": True},
            ],
            on_select=lambda ev: log.append(("select", list(ev.value or []))),
            on_expand=lambda ev: log.append(("expand", ev.payload["value"])),
        )

    def load(ev: ui.Event) -> None:
        log.append(("load", ev.payload["value"]))
        tree.data = [
            {"value": "src", "label": "src", "children": [{"value": "a", "label": "a.py"}]},
            {
                "value": "lazy",
                "label": "lazy",
                "children": [{"value": "lazy/x", "label": "loaded.txt"}],
            },
        ]

    tree.on("load_children", load)

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await s.drain()

        # Tabs: page -> Python, Python -> page
        await drive(s, "waitExists", id=panel_a.id)
        assert await drive(s, "exists", id=panel_b.id) is False
        await drive(s, "click", id=tab_b.id)
        await until(lambda: ("tabs", "b") in log)
        assert tabs.value == "b"
        await drive(s, "waitExists", id=panel_b.id)
        tabs.value = "a"
        await s.drain()
        await drive(s, "waitExists", id=panel_a.id)
        assert await drive(s, "attr", id=tab_a.id, name="aria-selected") == "true"
        assert await drive(s, "attr", id=tab_b.id, name="aria-selected") == "false"

        # Pagination
        await drive(s, "clickPage", id=pag.id, page=3)
        await until(lambda: ("page", 3) in log)
        assert pag.value == 3
        pag.value = 5
        await s.drain()
        assert await drive(s, "selector", selector="[data-active].mantine-Pagination-control") == [
            "5"
        ]

        # Stepper: click is an event; Python decides the active step
        await drive(s, "click", id=step_two.id)
        await until(lambda: ("step", 1) in log)
        assert stepper.active == 0
        stepper.active = 1
        await s.drain()
        await drive(s, "waitExists", id=body_two.id)

        # NavLink: click event, nested group opens (committed to Python)
        await drive(s, "click", id=reports.id)
        await until(lambda: "reports" in log)
        await until(lambda: reports.opened is True)
        await drive(s, "waitExists", id=leaf.id)
        await drive(s, "click", id=leaf.id)
        await until(lambda: "monthly" in log)
        assert await drive(s, "exists", id=crumb.id)

        # Alert: close icon -> close event
        await drive(s, "clickSelector", selector=".mantine-Alert-closeButton")
        await until(lambda: "alert-closed" in log)
        alert.visible = False
        await s.drain()
        await drive(s, "waitExists", id=alert.id, present=False)

        # Tree: expanding a lazy node asks Python for children (load_children), select commits
        await drive(s, "clickText", selector=".mantine-Tree-label[data-value='lazy']", text="lazy")
        await until(lambda: ("load", "lazy") in log)
        await drive(s, "waitSelector", selector="[data-value='lazy/x']", text="loaded.txt")
        await drive(s, "clickText", selector=".mantine-Tree-label[data-value='lazy']", text="lazy")
        assert any(e[0] == "expand" for e in log if isinstance(e, tuple))
        await drive(s, "clickText", selector=".mantine-Tree-label[data-value='src']", text="src")
        tree.selected = ["src"]
        await s.drain()
        assert tree.selected == ["src"]
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_overlays_menu_tooltip_tour(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "navigation overlays")
    log: list[Any] = []

    with app.page("/"), ui.Stack(gap="md"):
        open_btn = ui.Button("Open drawer")
        with ui.Drawer(
            title="Edit",
            opened=False,
            position="right",
            on_close=lambda: log.append("drawer-closed"),
        ) as drawer:
            drawer_text = ui.Text("Drawer body")
            drawer_input = ui.TextInput(label="Name")
        filters_btn = ui.Button("Filters")
        with ui.Popover(
            opened=False,
            target=filters_btn,
            on_close=lambda: log.append("popover-closed"),
            on_open=lambda: log.append("popover-opened"),
        ) as popover:
            pop_text = ui.Text("Popover body")
        actions_btn = ui.Button("Actions")
        with ui.Menu(
            target=actions_btn,
            on_open=lambda: log.append("menu-open"),
            on_close=lambda: log.append("menu-close"),
        ) as menu:
            ui.MenuItem(label="Row", item_type="label")
            edit = ui.MenuItem(label="Edit", on_click=lambda: log.append("edit"))
            ui.MenuItem(item_type="divider")
            ui.MenuItem(label="Delete", color="red", on_click=lambda: log.append("delete"))
            hidden = ui.MenuCheckboxItem(label="Hidden", checked=False)
            with ui.MenuRadioGroup(value="a") as radio:
                ui.MenuRadioItem(value="a", label="Mode A")
                ui.MenuRadioItem(value="b", label="Mode B")
            with ui.MenuSub(label="More"):
                ui.MenuItem(label="Sub item")
        with ui.Tooltip(label="Saves the file") as tooltip:
            save = ui.Button("Save")
        anchor = ui.Button("Tour target")
        with ui.Tour(
            opened=False,
            step=0,
            on_close=lambda: log.append("tour-closed"),
            on_change=lambda ev: log.append(("tour", ev.value)),
        ) as tour:
            with ui.TourStep(
                target=f'[data-ui-id="{anchor.id}"]', title="First", position="bottom"
            ):
                ui.Text("Step one text")
            with ui.TourStep(title="Second", position="center"):
                ui.Text("Step two text")
        ui.Progress(sections=[{"value": 30, "color": "blue", "label": "A"}, {"value": 20}])

    open_btn.on("click", drawer.open)

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await s.drain()

        # Drawer: Python opens, focus moves inside, Escape closes -> opened False + on_close,
        # focus returns to the element that had it.
        await drive(s, "focusId", id=open_btn.id)
        drawer.open()
        await s.drain()
        await drive(s, "waitExists", id=drawer_text.id)
        await until_true(s, lambda: drive(s, "activeIn", id=drawer.id))
        await drive(s, "pressEscape")
        await until(lambda: "drawer-closed" in log)
        assert drawer.opened is False
        await drive(s, "waitExists", id=drawer_text.id, present=False)
        await until_true(s, lambda: drive(s, "activeIs", id=open_btn.id))
        assert drawer_input.visible

        # Popover: Python opens, Escape closes (+ on_close), user click opens (+ on_open).
        popover.open()
        await s.drain()
        await drive(s, "waitExists", id=pop_text.id)
        await drive(s, "pressEscape")
        await until(lambda: "popover-closed" in log)
        assert popover.opened is False
        await drive(s, "click", id=filters_btn.id)
        await until(lambda: "popover-opened" in log)
        assert popover.opened is True
        await drive(s, "waitExists", id=pop_text.id)
        popover.close()
        await s.drain()
        await drive(s, "waitExists", id=pop_text.id, present=False)

        # Menu: open from the page, item click via real Enter key, Escape closes.
        await drive(s, "click", id=actions_btn.id)
        await until(lambda: menu.opened is True)
        await drive(s, "waitExists", id=edit.id)
        assert await drive(s, "focusId", id=edit.id)
        xdo(sandbox, "key", "--clearmodifiers", "Return")
        await until(lambda: "edit" in log, timeout=5)
        await drive(s, "waitExists", id=edit.id, present=False)  # item click closes the menu
        await until(lambda: menu.opened is False)
        menu.open()
        await s.drain()
        await drive(s, "waitExists", id=edit.id)
        await drive(s, "click", id=hidden.id)
        await until(lambda: hidden.checked is True)
        await drive(s, "clickSelector", selector="[role=menuitemradio]", index=1)
        await until(lambda: radio.value == "b")
        xdo(sandbox, "key", "--clearmodifiers", "Escape")
        await until(lambda: menu.opened is False)
        # on_close is a sync handler on a worker thread, called after `opened`
        # changes: wait for it (failed under the full gate's load, 2026-12-04).
        await until(lambda: log.count("menu-close") == 2)
        assert log.count("menu-close") == 2

        # Tooltip: shown when the target is focused/hovered, with the label text.
        await drive(s, "hover", id=tooltip.id)
        await drive(s, "focusId", id=save.id)
        await drive(s, "waitSelector", selector="[role=tooltip]", text="Saves the file")
        tooltip.label = "Updated label"
        await s.drain()
        await drive(s, "waitSelector", selector="[role=tooltip]", text="Updated label")

        # Tour: Python opens, keyboard goes to step 2 (change event commits step), Escape closes.
        tour.opened = True
        await s.drain()
        await drive(s, "waitSelector", selector=".mantine-Tour-tooltip", text=None)
        await drive(s, "waitSelector", selector=".mantine-Tour-body", text="Step one text")
        await drive(s, "pressKey", key="ArrowRight", selector="body")
        await until(lambda: ("tour", 1) in log)
        assert tour.step == 1
        await drive(s, "waitSelector", selector=".mantine-Tour-body", text="Step two text")
        tour.step = 0
        await s.drain()
        await drive(s, "waitSelector", selector=".mantine-Tour-body", text="Step one text")
        await drive(s, "pressEscape")
        await until(lambda: "tour-closed" in log)
        assert tour.opened is False

        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def until_true(s: Any, probe: Any, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        if await probe():
            return
        if asyncio.get_running_loop().time() > deadline:
            info = await drive(s, "activeInfo")
            raise TimeoutError(f"condition not met (active element: {info})")
        await asyncio.sleep(0.05)

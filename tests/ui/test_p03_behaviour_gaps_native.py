"""P03 behaviour gaps on the real runtime (WebKitGTK under private Xvfb): events and prop
updates for ColorSwatch, Notification, Dialog, ActionBar, FloatingWindow, HoverCard, Menubar,
plus the props Box(component), Popover(close_on_click_outside), Modal(trap_focus, return_focus)
and ColorInput(with_eye_dropper)."""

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


async def until_true(s: Any, probe: Any, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        if await probe():
            return
        if asyncio.get_running_loop().time() > deadline:
            info = await drive(s, "activeInfo")
            raise TimeoutError(f"condition not met (active element: {info})")
        await asyncio.sleep(0.05)


async def test_display_feedback_and_props(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "gaps feedback")
    log: list[Any] = []

    with app.page("/"), ui.Stack(gap="md"):
        swatch = ui.ColorSwatch(color="#ff0000", size=30, on_click=lambda: log.append("swatch"))
        note = ui.Notification(
            title="Saved",
            text="All good",
            with_close_button=True,
            on_close=lambda: log.append("note-closed"),
        )
        with ui.Box(component="section") as box:
            ui.Text("in box")
        eye_on = ui.ColorInput(label="Eye on", value="#00ff00", with_eye_dropper=True)
        eye_off = ui.ColorInput(label="Eye off", value="#00ff00", with_eye_dropper=False)
        with ui.Dialog(
            opened=False,
            with_close_button=True,
            on_close=lambda: log.append("dialog-closed"),
        ) as dialog:
            dialog_text = ui.Text("Dialog body")
        with ui.ActionBar(
            opened=False, close_on_escape=True, on_close=lambda: log.append("bar-closed")
        ) as bar:
            bar_text = ui.Text("2 selected")
            bar_close = ui.ActionBarCloseButton()

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await s.drain()

        # ColorSwatch: click event; Python color update reaches the page.
        async def swatch_style() -> str:
            return str(await drive(s, "innerHTML", id=swatch.id))

        assert "rgb(255, 0, 0)" in await swatch_style()
        await drive(s, "click", id=swatch.id)
        await until(lambda: "swatch" in log)
        swatch.color = "#0000ff"
        await s.drain()
        await until_true(s, lambda: _contains(swatch_style(), "rgb(0, 0, 255)"))

        # Notification: close button -> close event; Python text update; Python hides it.
        assert "All good" in await drive(s, "text", id=note.id)
        note.text = "Changed"
        await s.drain()
        await drive(s, "waitSelector", selector=".mantine-Notification-description", text="Changed")
        await drive(s, "clickSelector", selector=".mantine-Notification-closeButton")
        await until(lambda: "note-closed" in log)
        note.visible = False
        await s.drain()
        await drive(s, "waitExists", id=note.id, present=False)

        # Box(component=...): the chosen HTML tag is rendered, and updates.
        assert await drive(s, "disp_tag", id=box.id) == "section"
        box.component = "article"
        await s.drain()
        await until_true(s, lambda: _eq(drive(s, "disp_tag", id=box.id), "article"))

        # ColorInput(with_eye_dropper): Mantine renders the control only where the platform
        # has the EyeDropper API. Native WebKitGTK has none, so first assert it stays hidden,
        # then declare the API in the page (stub of the browser API only, not of the renderer),
        # remount the inputs and assert the prop decides whether the button is rendered.
        btn = ".mantine-ColorInput-eyeDropperButton"
        if not await drive(s, "hasEyeDropper"):
            assert await drive(s, "count", selector=btn) == 0
            await drive(s, "stubEyeDropper")
            for c in (eye_on, eye_off):
                c.visible = False
            await s.drain()
            for c in (eye_on, eye_off):
                c.visible = True
            await s.drain()
        await until_true(s, lambda: _eq(drive(s, "count", selector=btn), 1))
        assert await drive(s, "exists", id=eye_on.id)
        eye_on.with_eye_dropper = False
        await s.drain()
        await until_true(s, lambda: _eq(drive(s, "count", selector=btn), 0))
        eye_off.with_eye_dropper = True
        await s.drain()
        await until_true(s, lambda: _eq(drive(s, "count", selector=btn), 1))

        # Dialog: Python opens, close button -> close event + opened False, Python reopens/hides.
        assert await drive(s, "exists", id=dialog_text.id) is False
        dialog.opened = True
        await s.drain()
        await drive(s, "waitExists", id=dialog_text.id)
        await drive(s, "clickSelector", selector=".mantine-Dialog-closeButton")
        await until(lambda: "dialog-closed" in log)
        assert dialog.opened is False
        await drive(s, "waitExists", id=dialog_text.id, present=False)
        dialog.opened = True
        await s.drain()
        await drive(s, "waitExists", id=dialog_text.id)
        dialog.opened = False
        await s.drain()
        await drive(s, "waitExists", id=dialog_text.id, present=False)

        # ActionBar: Python opens; Escape (real key) closes with close event; close button too.
        bar.opened = True
        await s.drain()
        await drive(s, "waitExists", id=bar_text.id)
        xdo(sandbox, "key", "--clearmodifiers", "Escape")
        await until(lambda: log.count("bar-closed") == 1)
        assert bar.opened is False
        await drive(s, "waitExists", id=bar_text.id, present=False)
        bar.opened = True
        await s.drain()
        await drive(s, "waitExists", id=bar_text.id)
        await drive(s, "click", id=bar_close.id)
        await until(lambda: log.count("bar-closed") == 2)
        assert bar.opened is False

        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def _contains(coro: Any, needle: str) -> bool:
    return needle in await coro


async def _eq(coro: Any, value: Any) -> bool:
    return bool(await coro == value)


async def test_popover_hovercard_menubar_floating(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "gaps floating")
    log: list[Any] = []

    with app.page("/"), ui.Stack(gap="md"):
        btn_close = ui.Button("Closes outside")
        with ui.Popover(
            opened=False,
            target=btn_close,
            close_on_click_outside=True,
            on_close=lambda: log.append("pop-close"),
        ) as pop_close:
            pop_close_text = ui.Text("closing popover")
        btn_stay = ui.Button("Stays")
        with ui.Popover(
            opened=False,
            target=btn_stay,
            close_on_click_outside=False,
            on_close=lambda: log.append("pop-stay-close"),
        ) as pop_stay:
            pop_stay_text = ui.Text("sticky popover")
        card_target = ui.Button("Hover me")
        with ui.HoverCard(
            target=card_target,
            open_delay=0,
            close_delay=0,
            on_open=lambda: log.append("card-open"),
            on_close=lambda: log.append("card-close"),
        ) as card:
            card_text = ui.Text("card v1")
        with ui.Menubar() as menubar:
            with ui.MenubarMenu(label="File") as file_menu:
                new_item = ui.MenuItem(label="New", on_click=lambda: log.append("new"))
            with ui.MenubarMenu(label="Edit") as edit_menu:
                ui.MenuItem(label="Undo")
        with ui.FloatingWindow(
            initial_position={"top": 300, "left": 400},
            resizable=True,
            dimensions={
                "initialWidth": 240,
                "minWidth": 150,
                "maxWidth": 600,
                "initialHeight": 120,
            },
            with_border=False,
            on_size_change=lambda ev: log.append(("size", ev.payload["value"])),
        ) as window:
            win_text = ui.Text("window v1")

    menubar.on("open_change", lambda ev: log.append(("menu", ev.payload["value"])))

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await s.drain()

        # Popover(close_on_click_outside=True): an outside press closes it; Python sees opened.
        pop_close.open()
        await s.drain()
        await drive(s, "waitExists", id=pop_close_text.id)
        await drive(s, "outsideClick")
        await until(lambda: "pop-close" in log)
        assert pop_close.opened is False
        await drive(s, "waitExists", id=pop_close_text.id, present=False)

        # Popover(close_on_click_outside=False): the same press leaves it open (Python agrees),
        # while Escape (close_on_escape default) and Python still close it.
        pop_stay.open()
        await s.drain()
        await drive(s, "waitExists", id=pop_stay_text.id)
        await drive(s, "outsideClick")
        await asyncio.sleep(0.5)
        assert pop_stay.opened is True
        assert "pop-stay-close" not in log
        assert await drive(s, "exists", id=pop_stay_text.id)
        pop_stay.close()
        await s.drain()
        await drive(s, "waitExists", id=pop_stay_text.id, present=False)

        # HoverCard: hovering the target opens (event), leaving closes (event);
        # a Python update of the card content reaches the page.
        await drive(s, "hover", id=card.id)
        await until(lambda: "card-open" in log)
        await drive(s, "waitExists", id=card_text.id)
        card_text.text = "card v2"
        await s.drain()
        await drive(s, "waitText", id=card_text.id, text="card v2")
        await drive(s, "unhover", id=card.id)
        await until(lambda: "card-close" in log)
        await drive(s, "waitExists", id=card_text.id, present=False)

        # Menubar: clicking a menu reports its index; real Escape reports None;
        # a Python label update reaches the page.
        await drive(s, "click", id=file_menu.id)
        await until(lambda: ("menu", 0) in log)
        await drive(s, "waitExists", id=new_item.id)
        xdo(sandbox, "key", "--clearmodifiers", "Escape")
        await until(lambda: ("menu", None) in log)
        await drive(s, "waitExists", id=new_item.id, present=False)
        await drive(s, "click", id=edit_menu.id)
        await until(lambda: ("menu", 1) in log)
        xdo(sandbox, "key", "--clearmodifiers", "Escape")
        await until(lambda: log.count(("menu", None)) == 2)
        file_menu.label = "Archive"
        await s.drain()
        await drive(s, "waitText", id=file_menu.id, text="Archive")

        # FloatingWindow: dragging the resize handle reports size_change to Python;
        # ArrowRight on the handle grows it by 10px; Python updates reach the page.
        await drive(s, "waitSelector", selector=".mantine-FloatingWindow-root")
        before = await drive(s, "bounds", selector=".mantine-FloatingWindow-root")
        assert round(before["w"]) == 240
        handle = ".mantine-FloatingWindow-root [role=separator]"
        assert await drive(s, "count", selector=handle) >= 1
        await drive(s, "dragMouse", selector=handle, dx=60, dy=0)

        def sizes() -> list[Any]:
            return [e[1] for e in log if isinstance(e, tuple) and e[0] == "size"]

        try:
            await until(lambda: sizes() and round(sizes()[-1]["width"]) == 300)
        except TimeoutError:
            bounds = await drive(s, "bounds", selector=".mantine-FloatingWindow-root")
            raise AssertionError(f"reported sizes {sizes()}, page bounds {bounds}") from None
        assert isinstance(sizes()[-1]["height"], (int, float))
        after = await drive(s, "bounds", selector=".mantine-FloatingWindow-root")
        assert round(after["w"]) == 300
        await drive(s, "pressKey", key="ArrowRight", selector=handle)
        await until(lambda: round(sizes()[-1]["width"]) == 310)
        assert (
            round((await drive(s, "bounds", selector=".mantine-FloatingWindow-root"))["w"]) == 310
        )
        win_text.text = "window v2"
        window.with_border = True
        await s.drain()
        await drive(s, "waitText", id=win_text.id, text="window v2")
        assert await drive(s, "attr", id=window.id, name="data-with-border") is not None

        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_modal_trap_focus_and_return_focus(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "gaps modal focus")
    log: list[Any] = []

    with app.page("/"), ui.Stack(gap="md"):
        trigger_on = ui.Button("Open trapped")
        trigger_off = ui.Button("Open free")
        with ui.Modal(
            title="Trapped",
            opened=False,
            trap_focus=True,
            return_focus=True,
            on_close=lambda: log.append("on-closed"),
        ) as modal_on:
            ui.TextInput(label="First")
            ui.TextInput(label="Second")
            on_text = ui.Text("trapped body")
        with ui.Modal(
            title="Free",
            opened=False,
            trap_focus=False,
            return_focus=False,
            on_close=lambda: log.append("off-closed"),
        ) as modal_off:
            ui.TextInput(label="Only")
            off_text = ui.Text("free body")

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await s.drain()

        # trap_focus=True + return_focus=True
        await drive(s, "focusId", id=trigger_on.id)
        modal_on.opened = True
        await s.drain()
        await drive(s, "waitExists", id=on_text.id)
        await until_true(s, lambda: drive(s, "activeIn", id=modal_on.id))
        # Real Tab presses: well past the 3 focusable controls (2 inputs + close button),
        # focus must never leave the modal.
        for _ in range(8):
            xdo(sandbox, "key", "--clearmodifiers", "Tab")
            await asyncio.sleep(0.05)
            assert await drive(s, "activeIn", id=modal_on.id), await drive(s, "activeInfo")
        xdo(sandbox, "key", "--clearmodifiers", "Escape")
        await until(lambda: "on-closed" in log)
        assert modal_on.opened is False
        await drive(s, "waitExists", id=on_text.id, present=False)
        await until_true(s, lambda: drive(s, "activeIs", id=trigger_on.id))

        # trap_focus=False + return_focus=False: focus is not pulled into the modal on open,
        # Tab is not confined to it, and closing does not return focus to the opener.
        await drive(s, "focusId", id=trigger_off.id)
        modal_off.opened = True
        await s.drain()
        await drive(s, "waitExists", id=off_text.id)
        await asyncio.sleep(0.3)
        assert not await drive(s, "activeIn", id=modal_off.id)
        assert await drive(s, "focusIn", id=modal_off.id, selector="input")
        left_modal = False
        for _ in range(8):
            xdo(sandbox, "key", "--clearmodifiers", "Tab")
            await asyncio.sleep(0.05)
            if not await drive(s, "activeIn", id=modal_off.id):
                left_modal = True
        assert left_modal
        assert await drive(s, "focusIn", id=modal_off.id, selector="input")
        modal_off.opened = False
        await s.drain()
        await drive(s, "waitExists", id=off_text.id, present=False)
        await asyncio.sleep(0.3)
        assert not await drive(s, "activeIs", id=trigger_off.id)

        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()

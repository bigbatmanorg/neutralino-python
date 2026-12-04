"""P00 vertical slice on the real runtime (WebKitGTK under private Xvfb)."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def make_app(sandbox: native.Sandbox, runtime_bin: Path, **kw: Any) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title="UI slice", width=900, height=700, runtime=runtime_bin, env=sandbox.env(), **kw
    )
    app.add_js_module(DRIVER)
    return app


async def test_slice_components_render_and_interact(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin)
    log: list[Any] = []
    worker_done = threading.Event()

    with app.page("/"):
        with ui.Stack(gap="md"):
            title = ui.Title("Inventory", order=2)
            name = ui.TextInput(label="Name", value="", name="name", required=True)
            status = ui.Text("Ready")
            kind = ui.Select(
                label="Kind", data=["Tool", "Part", {"value": "x", "label": "Other"}], value=None
            )
            prog = ui.Progress(value=0)

            def save() -> None:  # sync callback: worker thread
                status.text = f"Saved {name.value}"
                log.append(("save", name.value, threading.current_thread().name))

            async def async_click(ev: ui.Event) -> None:  # async callback: loop
                await asyncio.sleep(0.01)
                status.text = "async ok"
                log.append(("async", ev.name))

            save_btn = ui.Button("Save", on_click=save)
            async_btn = ui.Button("Async", on_click=async_click)
            kind.on("change", lambda ev: log.append(("kind", ev.value)))
            with ui.Modal(
                title="Confirm", opened=False, on_close=lambda: log.append("closed")
            ) as modal:
                ui.Text("Really?")
            open_btn = ui.Button("Open", on_click=modal.open)

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        st = await drive(s, "state")
        assert st["status"] == "ready" and st["errors"] == [], st
        assert await drive(s, "text", id=title.id) == "Inventory"

        # Rapid typing then an immediate click: the click sees the latest text.
        r = await drive(s, "type", id=name.id, text="Hammer")
        assert r["value"] == "Hammer"
        await drive(s, "click", id=save_btn.id)
        await drive(s, "waitText", id=status.id, text="Saved Hammer")
        assert log[-1][:2] == ("save", "Hammer") and log[-1][2] != "MainThread"

        await drive(s, "click", id=async_btn.id)
        await drive(s, "waitText", id=status.id, text="async ok")

        # Python value update wins and does not echo back as a change event.
        name.value = "Saw"
        await s.drain()
        assert await drive(s, "value", id=name.id) == "Saw"
        assert await name.fetch_value() == "Saw"

        await drive(s, "chooseOption", id=kind.id, label="Part")
        await until(lambda: ("kind", "Part") in log)
        assert kind.value == "Part"

        # Progress updated from a background thread.
        def worker() -> None:
            for i in range(1, 11):
                prog.value = i * 10
            worker_done.set()

        threading.Thread(target=worker).start()
        await until(worker_done.is_set)
        await s.drain()
        assert await drive(s, "propOf", id=prog.id, prop="value") == 100

        # Modal: Python opens, the page closes (Escape) -> opened False + on_close.
        await drive(s, "click", id=open_btn.id)
        await until(lambda: modal.opened is True)
        await s.drain()
        await drive(s, "waitExists", id=modal.id)
        await drive(s, "pressEscape")
        await until(lambda: "closed" in log)
        assert modal.opened is False
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()

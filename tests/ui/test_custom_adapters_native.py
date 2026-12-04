"""P05.02 on the real runtime (private Xvfb): application-owned custom
components loaded from the test's own directory.

* plain JS adapters: lifecycle (mount, update, dispose on route change and on
  window reload/unload), commands, bounded emit;
* a compiled React component (tests/ui/fixtures/adapters/react-probe, built
  with the shared modules external) using hooks, the renderer's Mantine theme
  and Python commands through ``onCommand``;
* error containment: a throwing mount/update/command/render or a broken
  factory shows an error notice in place of the component, the rest of the
  page keeps working, and the error reaches Python (component ``on_error``,
  else the application's ``on_error`` as ``ui.CustomComponentError``).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]
FIX = Path(__file__).with_name("fixtures") / "adapters"


async def test_custom_adapters_lifecycle_errors_and_bounds(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(
        title="Adapters",
        runtime=runtime_bin,
        env=sandbox.env(),
        theme={"colorScheme": "light", "primaryColor": "teal"},
    )
    app.add_js_module(DRIVER)
    app.add_js_module(FIX / "probes.mjs")
    app.add_js_module(FIX / "react-probe" / "dist" / "probe.mjs")
    app_errors: list[BaseException] = []
    app.on_error(lambda _w, err: app_errors.append(err))
    comp_errors: list[dict[str, Any]] = []
    events: list[tuple[str, Any]] = []

    with app.page("/"):
        with ui.Stack():
            probe = ui.CustomComponent("lifecycle-probe", props={"label": "a"})
            ui.CustomComponent("throws-on-mount")
            on_update = ui.CustomComponent(
                "throws-on-update", on_error=lambda ev: comp_errors.append(ev.payload)
            )
            on_command = ui.CustomComponent("throws-on-command")
            emitter = ui.CustomComponent(
                "emitter", on_event=lambda ev: events.append(("emitter", ev.payload))
            )
            ui.CustomComponent("bad-factory")
            react = ui.CustomComponent(
                "react-probe",
                props={"label": "R", "start": 2},
                on_event=lambda ev: events.append(("react", ev.payload)),
            )
            unknown = ui.CustomComponent("never-registered")
            ok_text = ui.Text("still alive")
    with app.page("/other"):
        ui.Text("other page")

    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await until(lambda: drive(s, "selector", selector=".lifecycle-probe"), timeout=10)
        await probe.request("clear")
        # (the clear wiped the first mount: the log starts here)

        # ---- error containment: mount, broken factory ----------------------
        await until(lambda: len(app_errors) >= 2, timeout=10)
        by_comp = {(e.component, e.phase): e for e in app_errors}  # type: ignore[attr-defined]
        assert all(isinstance(e, ui.CustomComponentError) for e in app_errors)
        assert by_comp[("throws-on-mount", "mount")].message == "Error: mount boom"
        assert "mount()" in by_comp[("bad-factory", "mount")].message
        failed = await drive(s, "selector", selector="[data-ui-custom-failed]")
        assert len(failed) == 2 and any("mount boom" in t for t in failed)
        assert await drive(s, "text", id=ok_text.id) == "still alive"

        # ---- update error goes to the component's own on_error -------------
        on_update.update(props={"x": 1})
        await until(lambda: comp_errors, timeout=10)
        assert comp_errors == [{"phase": "update", "message": "RangeError: update boom"}]
        assert not any(e.component == "throws-on-update" for e in app_errors)  # type: ignore[attr-defined]

        # ---- command error: request() raises, on_error gets it too ---------
        with pytest.raises(RpcError):
            await on_command.request("anything")
        await until(
            lambda: any(e.phase == "command" for e in app_errors),  # type: ignore[attr-defined]
            timeout=10,
        )

        # ---- bounded, JSON-only emit ---------------------------------------
        limit = 256 * 1024
        assert await emitter.request("bytes", 1000) == "sent"
        assert await emitter.request("bytes", limit + 10) == "RangeError"
        assert await emitter.request("bigint") == "TypeError"
        assert await emitter.request("badname") == "TypeError"
        assert await emitter.request("json", {"nested": [1, "two", None, True]}) == "sent"
        await until(lambda: len(events) >= 2, timeout=10)
        assert events == [
            ("emitter", {"name": "blob", "data": "x" * 1000}),
            ("emitter", {"name": "blob", "data": {"nested": [1, "two", None, True]}}),
        ]
        assert await emitter.request("function") == "TypeError"  # not JSON
        await s.drain()
        assert len(events) == 2
        events.clear()

        # ---- compiled React component: hooks, theme, commands --------------
        await until(lambda: drive(s, "selector", selector=".react-probe-btn"), timeout=10)
        assert await drive(s, "selAttr", selector=".react-probe", name="data-primary") == "teal"
        got = await react.request("get")
        assert got == {"count": 2, "open": False, "primary": "teal", "label": "R"}
        await drive(s, "clickSelector", selector=".react-probe-btn")
        await until(lambda: events, timeout=10)
        assert events == [("react", {"name": "inc", "data": {"count": 3}})]
        assert await drive(s, "selAttr", selector=".react-probe", name="data-open") == "true"
        await react.request("add", 10)

        async def btn_text() -> bool:
            return await drive(s, "selector", selector=".react-probe-btn") == ["13"]

        await until(btn_text)
        react.update(props={"label": "R2", "start": 0})
        await s.drain()

        async def label_text() -> bool:
            return await drive(s, "selector", selector=".react-probe-label") == ["R2"]

        await until(label_text)
        assert (await react.request("get"))["count"] == 13  # state survives a props update

        # ---- probe: update and dispose on route change ---------------------
        probe.update(props={"label": "b"})
        await s.drain()
        app.main_window.navigate("/other")
        await s.drain()
        app.main_window.navigate("/")
        await s.drain()
        await until(lambda: drive(s, "selector", selector=".lifecycle-probe"), timeout=10)
        assert await probe.request("log") == ["update:a->b", "dispose:b", "mount:b"]

        # ---- render error in React: contained, reported --------------------
        await react.request("break")
        await until(
            lambda: any(e.phase == "render" for e in app_errors),  # type: ignore[attr-defined]
            timeout=10,
        )
        render = next(e for e in app_errors if e.phase == "render")  # type: ignore[attr-defined]
        assert render.component == "react-probe" and "render boom" in render.message  # type: ignore[attr-defined]
        assert await drive(s, "text", id=ok_text.id) == "still alive"
        assert await probe.request("log") == ["update:a->b", "dispose:b", "mount:b"]

        # ---- dispose on unload (reload of the window) ----------------------
        gen = s.generation
        await drive(s, "reload")
        await until(lambda: s.generation > gen, timeout=20)
        await wait_driver(s)
        await until(lambda: drive(s, "selector", selector=".lifecycle-probe"), timeout=10)
        log = await probe.request("log")
        assert log[:5] == ["update:a->b", "dispose:b", "mount:b", "dispose:b", "mount:b"], log

        # ---- a name that is never registered ------------------------------
        await until(
            lambda: any(e.phase == "register" for e in app_errors),  # type: ignore[attr-defined]
            timeout=15,
        )
        reg = next(e for e in app_errors if e.phase == "register")  # type: ignore[attr-defined]
        assert reg.component == "never-registered"
        assert unknown.id
        state = await drive(s, "state")
        assert state["status"] == "ready"
        assert [e for e in state["errors"] if "Invalid hook" in e] == []
    finally:
        await app.shutdown()

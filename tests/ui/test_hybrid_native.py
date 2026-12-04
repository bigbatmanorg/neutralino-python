"""P00.05 hybrid feasibility on the real runtime: plain JS adapter, compiled
React component sharing the renderer's React/Mantine, custom CSS, HTML."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]
FIX = Path(__file__).with_name("fixtures") / "hybrid"


async def test_js_and_react_adapters_css_and_html(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(
        title="Hybrid",
        runtime=runtime_bin,
        env=sandbox.env(),
        theme={"colorScheme": "light", "primaryColor": "grape"},
    )
    app.add_js_module(DRIVER)
    app.add_js_module(FIX / "counter.mjs")
    app.add_js_module(FIX / "react-widget" / "dist" / "widget.mjs")
    app.add_css_file(FIX / "styles.css")
    events: list[Any] = []
    with app.page("/"):
        with ui.Stack() as box:
            js = ui.CustomComponent(
                "js-counter",
                props={"label": "clicks"},
                on_event=lambda ev: events.append(("js", ev.payload)),
            )
            ui.CustomComponent(
                "react-widget",
                props={"label": "R", "start": 1},
                on_event=lambda ev: events.append(("react", ev.payload)),
            )
            red = ui.Text("red text", classes="my-red")
            unsafe = ui.Html(
                '<b id="ok">bold</b><img src="x" onerror="window.__xss=1"><script>window.__xss=2</script>'
            )
            local = ui.HtmlFile(FIX / "snippet.html")
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await drive(s, "waitExists", id=js.id)
        await until(lambda: drive(s, "jsCounter"), timeout=10)
        # plain JS: mount, event, update, command, dispose
        await drive(s, "clickSelector", selector=".js-counter-btn")
        await until(lambda: any(e[0] == "js" for e in events))
        assert events[0] == ("js", {"name": "clicked", "data": {"count": 1}})
        js.update(props={"label": "renamed"})
        await s.drain()
        assert (await drive(s, "selector", selector=".js-counter-label")) == ["renamed"]
        assert await js.request("set", 41) == 41
        # compiled React component: shared React (hooks work) and Mantine provider
        await until(
            lambda: drive(s, "selAttr", selector=".react-widget", name="data-primary"), timeout=10
        )
        assert await drive(s, "selAttr", selector=".react-widget", name="data-primary") == "grape"
        await drive(s, "clickSelector", selector=".react-widget-btn")
        await until(lambda: any(e[0] == "react" for e in events))
        assert ("react", {"name": "inc", "data": {"n": 2}}) in events
        assert await drive(s, "selAttr", selector=".react-widget", name="data-hook") == "1"
        # custom CSS and HTML
        assert await drive(s, "computedColor", id=red.id) == "rgb(255, 0, 0)"
        html = await drive(s, "innerHTML", id=unsafe.id)
        assert '<b id="ok">bold</b>' in html and "onerror" not in html and "<script" not in html
        assert "from a file" in await drive(s, "innerHTML", id=local.id)
        # dispose on removal
        box.clear()
        await s.drain()
        st = await drive(s, "jsCounter")
        assert st["disposed"] == 1 and st["mounted"] == 1
        state = await drive(s, "state")
        assert [e for e in state["errors"] if "Invalid hook" in e or "xss" in e] == []
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()

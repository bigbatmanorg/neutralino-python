"""Real-runtime behaviour of the layout / typography / data-display family."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def _app(title: str, runtime_bin: Path, sandbox: native.Sandbox) -> ui.AsyncApplication:
    app = ui.AsyncApplication(title=title, runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    return app


async def _ready(app: ui.AsyncApplication) -> Any:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    return s


async def becomes(fn: Any, want: Any, timeout: float = 10.0) -> None:
    """Wait until ``await fn() == want`` (fn returns an awaitable)."""

    async def check() -> bool:
        return (await fn()) == want

    await until(check, timeout=timeout)


def sel(c: ui.Component, extra: str = "") -> str:
    return f'[data-ui-id="{c.id}"]{extra}'


async def test_disclosure_components_and_events(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = _app("disclosure", runtime_bin, sandbox)
    acc_events: list[Any] = []
    spoiler_events: list[Any] = []
    with app.page("/"), ui.Stack():
        with ui.Accordion(value="a", on_change=lambda e: acc_events.append(e.value)) as acc:
            with ui.AccordionItem(value="a", label="First", icon="star"):
                ui.Text("panel a")
            with ui.AccordionItem(value="b", label="Second"):
                ui.Text("panel b")
        with ui.Accordion(multiple=True, value=["x"]) as multi:
            with ui.AccordionItem(value="x", label="X"):
                ui.Text("panel x")
            with ui.AccordionItem(value="y", label="Y"):
                ui.Text("panel y")
        with ui.Spoiler(
            max_height=20,
            show_label="More",
            hide_label="Less",
            on_change=lambda e: spoiler_events.append(e.value),
        ) as spoiler:
            for i in range(6):
                ui.Text(f"line {i}")
        with ui.Collapse(expanded=False, transition_duration=0) as collapse:
            ui.Text("revealed")
    s = await _ready(app)
    try:
        controls = f"{sel(acc)} .mantine-Accordion-control"

        def expanded(i: int) -> Any:
            return drive(s, "disp_attr", selector=controls, name="aria-expanded", index=i)

        assert await expanded(0) == "true" and await expanded(1) == "false"
        # the icon prop resolves through the bundled registry
        await until(lambda: drive(s, "disp_count", selector=f"{sel(acc)} svg[data-icon='star']"))
        # user opens the second item -> typed change event, Python value follows
        await drive(s, "clickSelector", selector=controls, index=1)
        await until(lambda: acc_events == ["b"])
        assert acc.value == "b"
        await becomes(lambda: expanded(1), "true")
        assert await expanded(0) == "false"
        # user closes it -> None
        await drive(s, "clickSelector", selector=controls, index=1)
        await until(lambda: acc_events == ["b", None])
        assert acc.value is None
        # Python wins: setting the value opens the item without echoing an event
        acc.value = "a"
        await s.drain()
        await becomes(lambda: expanded(0), "true")
        assert acc_events == ["b", None]
        # multiple mode keeps a list
        mc = f"{sel(multi)} .mantine-Accordion-control"
        await drive(s, "clickSelector", selector=mc, index=1)
        await until(lambda: multi.value == ["x", "y"])

        # Spoiler: user toggle -> event + Python value; Python reset wins
        ctl = f"{sel(spoiler)} .mantine-Spoiler-control"
        assert await drive(s, "disp_text", selector=ctl) == "More"
        await drive(s, "clickSelector", selector=ctl)
        await until(lambda: spoiler_events == [True])
        assert spoiler.expanded is True
        await becomes(lambda: drive(s, "disp_text", selector=ctl), "Less")
        spoiler.expanded = False
        await s.drain()
        await becomes(lambda: drive(s, "disp_text", selector=ctl), "More")
        assert spoiler_events == [True]

        # Collapse is driven from Python only
        async def collapsed() -> bool:
            h = await drive(s, "disp_style", selector=sel(collapse), prop="height")
            d = await drive(s, "disp_style", selector=sel(collapse), prop="display")
            return d == "none" or h in ("0px", "0")

        async def _not_collapsed() -> bool:
            return not await collapsed()

        await until(collapsed)
        collapse.expanded = True
        await s.drain()
        await until(_not_collapsed)
        collapse.expanded = False
        await s.drain()
        await until(collapsed)
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()


async def test_split_pane_sizes_and_keyboard(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = _app("splitter", runtime_bin, sandbox)
    events: list[Any] = []
    with app.page("/"):
        with ui.SplitPane(
            h=120, sizes=[40, 60], on_sizes_change=lambda e: events.append(e.value)
        ) as split:
            with ui.SplitterPane(size=40, min=10) as p1:
                ui.Text("one")
            with ui.SplitterPane(size=60) as p2:
                ui.Text("two")
    s = await _ready(app)
    try:
        await until(lambda: drive(s, "disp_count", selector=sel(split, ' [role="separator"]')))

        def basis(p: ui.Component) -> Any:
            return drive(s, "disp_style", selector=sel(p), prop="flexBasis")

        assert await basis(p1) == "40%" and await basis(p2) == "60%"
        # keyboard on the handle resizes the panes and reports the new sizes
        await drive(s, "disp_key", selector=sel(split, ' [role="separator"]'), key="ArrowRight")
        await until(lambda: events)
        got = events[-1]
        assert isinstance(got, list) and len(got) == 2
        assert got[0] > 40 and abs(sum(got) - 100) < 0.01
        assert split.sizes == got
        # Python sets sizes -> the page follows, no echo event
        n = len(events)
        split.sizes = [25, 75]
        await s.drain()
        await becomes(lambda: basis(p1), "25%")
        assert len(events) == n
        # double-click reset is a Mantine feature: not asserted here
    finally:
        await app.shutdown()


async def test_anchor_safe_href_and_icons(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = _app("anchor", runtime_bin, sandbox)
    clicks: list[Any] = []
    hrefs = {
        "https": "https://example.com/a",
        "http": "HTTP://example.com",
        "mail": "mailto:a@example.com",
        "hash": "#section",
    }
    unsafe = [
        "javascript:alert(1)",
        "data:text/html,<script>1</script>",
        " vbscript:x",
        "file:///etc/passwd",
    ]
    anchors: dict[str, ui.Anchor] = {}
    with app.page("/"), ui.Stack():
        for k, h in hrefs.items():
            anchors[k] = ui.Anchor(k, href=h)
        for h in unsafe:  # refused in Python; the renderer filter is defence in depth
            with pytest.raises(ValidationError):
                ui.Anchor("bad", href=h)
        quote = ui.Blockquote("q", icon="definitely-not-an-icon")
        icon = ui.Icon("check", size=32, color="red")
        with ui.Indicator(label="5", color="red", size=18) as indicator:
            ui.Icon("bell", size=24)
        link = ui.Anchor("click me", href="#x", on_click=lambda e: clicks.append(1))
    s = await _ready(app)
    try:
        for k in ("https", "http", "mail", "hash"):
            assert await drive(s, "selAttr", selector=sel(anchors[k]), name="href") == hrefs[k], k
        # external links never navigate the window and carry rel=noopener
        assert (
            await drive(s, "selAttr", selector=sel(anchors["https"]), name="rel")
            == "noopener noreferrer"
        )
        await drive(s, "click", id=link.id)
        await until(lambda: clicks)
        # Icon renders an svg from the offline registry
        await becomes(lambda: drive(s, "disp_tag", id=icon.id), "svg")
        assert await drive(s, "selAttr", selector=sel(icon), name="data-icon") == "check"
        assert await drive(s, "selAttr", selector=sel(icon), name="width") == "32"
        # unknown icon names in icon props fall back to a placeholder
        await until(lambda: drive(s, "disp_count", selector=sel(quote, " svg")))
        assert (
            await drive(s, "disp_attr", selector=sel(quote, " svg"), name="data-icon") == "unknown"
        )
        # Indicator label and live update
        lab = f"{sel(indicator)} .mantine-Indicator-indicator"
        await becomes(lambda: drive(s, "disp_text", selector=lab), "5")
        indicator.label = "9"
        await s.drain()
        await becomes(lambda: drive(s, "disp_text", selector=lab), "9")
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()
    with pytest.raises(ValidationError):
        with ui.detached():
            ui.Icon("not-a-registered-icon")  # type: ignore[arg-type]


async def test_scroll_area_toolbar_and_static_display(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app("static", runtime_bin, sandbox)
    reached: list[Any] = []
    toggles: list[Any] = []
    group_events: list[Any] = []
    badge_clicks: list[Any] = []
    with app.page("/"), ui.Stack():
        with ui.ScrollArea(h=60, on_bottom_reached=lambda e: reached.append(1)) as area:
            for i in range(30):
                ui.Text(f"row {i}")
        with ui.Toolbar():
            tg = ui.ToolbarToggle("B", active=False, on_change=lambda e: toggles.append(e.value))
            with ui.ToolbarToggleGroup(
                type="single", value="l", on_change=lambda e: group_events.append(e.value)
            ) as grp:
                with ui.ToolbarToggleItem(value="l") as left:
                    ui.Icon("align-left")
                with ui.ToolbarToggleItem(value="r") as right:
                    ui.Icon("align-right")
        table = ui.Table(
            data={
                "head": ["Name", "Qty"],
                "body": [["Bolt", 10], ["Nut", {"x": 1}]],
                "caption": "Stock",
            }
        )
        with ui.DataList() as dl:
            with ui.DataListItem(label="Status"):
                ui.Badge("Paid", on_click=lambda e: badge_clicks.append(1))
        with ui.Timeline(active=1) as tl:
            ui.TimelineItem(title="One", bullet="plus")
            ui.TimelineItem(title="Two")
            ui.TimelineItem(title="Three")
        with ui.Card(with_border=True) as card:
            with ui.CardSection(with_border=True):
                ui.Text("section")
            ui.Text("body")
        nf = ui.NumberFormatter(
            value=1234.5,
            prefix="$ ",
            thousand_separator=True,
            decimal_scale=2,
            fixed_decimal_scale=True,
        )
        av = ui.Avatar(name="Ada Lovelace", color="initials")
        hl = ui.Highlight("Find the needle here", highlight="needle")
        with ui.AppShell(
            header_height=30,
            navbar_width=80,
            footer_height=20,
            mode="static",
            navbar_breakpoint="xs",
        ) as shell:
            ui.Text("main area")
    s = await _ready(app)
    try:
        # ScrollArea: bottom_reached fires once the viewport reaches the end
        vp = f"{sel(area)} .mantine-ScrollArea-viewport"
        await until(lambda: drive(s, "disp_count", selector=vp))
        await drive(s, "disp_scroll_bottom", selector=vp)
        await until(lambda: reached)
        # Toolbar toggle click + single group selection
        await drive(s, "click", id=tg.id)
        await until(lambda: toggles)
        await drive(s, "click", id=right.id)
        await until(lambda: group_events == ["r"])
        assert grp.value == "r"
        assert await drive(s, "selAttr", selector=sel(left), name="aria-pressed") in ("false", None)
        # static table: head, body (object cells become text), caption
        txt = await drive(s, "text", id=table.id)
        for want in ("Name", "Qty", "Bolt", "10", "Nut", '{"x":1}', "Stock"):
            assert want in txt, (want, txt)
        # data list label/value and a badge click inside
        assert "Status" in await drive(s, "text", id=dl.id)
        await drive(s, "clickSelector", selector=".mantine-Badge-root")
        await until(lambda: badge_clicks)
        # timeline: three items, the first two active
        assert await drive(s, "disp_count", selector=f"{sel(tl)} .mantine-Timeline-item") == 3
        assert (
            await drive(s, "disp_count", selector=f"{sel(tl)} .mantine-Timeline-item[data-active]")
            == 2
        )
        # card section carries the markers Mantine's Card would add
        assert await drive(s, "disp_count", selector=f"{sel(card)} [data-first-section]") == 1
        assert "$ 1,234.50" in await drive(s, "text", id=nf.id)
        assert "AL" in await drive(s, "text", id=av.id)
        assert await drive(s, "disp_count", selector=f"{sel(hl)} mark") == 1
        assert await drive(s, "disp_text", selector=f"{sel(hl)} mark") == "needle"
        # app shell: only configured regions exist; header slot added live
        assert await drive(s, "disp_count", selector=f"{sel(shell)} main") == 1
        assert await drive(s, "disp_count", selector=f"{sel(shell)} header") == 0
        shell.add(ui.Text("HEAD"), slot="header")
        await s.drain()
        await until(lambda: drive(s, "disp_count", selector=f"{sel(shell)} header"))
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()

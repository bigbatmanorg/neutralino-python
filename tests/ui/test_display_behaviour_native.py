"""Observable DOM behaviour of display/layout components on the real runtime.

One page per test; every component gets one property asserted in the DOM and
(mostly) a Python-side prop change that the DOM must follow."""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

GIF = "data:image/gif;base64,R0lGODlhAQABAAAAACw="
GIF2 = "data:image/gif;base64,R0lGODlhAgACAAAAACw="


def sel(c: ui.Component, extra: str = "") -> str:
    return f'[data-ui-id="{c.id}"]{extra}'


class Page:
    def __init__(self, s: Any) -> None:
        self.s = s

    async def css(self, c: ui.Component, prop: str, extra: str = "", index: int = 0) -> Any:
        return await drive(self.s, "disp_style", selector=sel(c, extra), prop=prop, index=index)

    async def attr(self, c: ui.Component, name: str, extra: str = "", index: int = 0) -> Any:
        return await drive(self.s, "disp_attr", selector=sel(c, extra), name=name, index=index)

    async def text(self, c: ui.Component, extra: str = "") -> Any:
        return await drive(self.s, "disp_text", selector=sel(c, extra))

    async def count(self, c: ui.Component, extra: str = "") -> int:
        return await drive(self.s, "disp_count", selector=sel(c, extra))

    async def tag(self, c: ui.Component) -> Any:
        return await drive(self.s, "disp_tag", id=c.id)

    async def rect(self, c: ui.Component) -> dict[str, float]:
        return await drive(self.s, "rect", id=c.id)

    async def settle(
        self, fn: Callable[[], Awaitable[Any]], want: Any, timeout: float = 10.0
    ) -> None:
        """Flush Python-side changes, then wait until ``await fn() == want``."""
        await self.s.drain()
        last: list[Any] = []

        async def check() -> bool:
            last[:] = [await fn()]
            return last[0] == want

        try:
            await until(check, timeout=timeout)
        except TimeoutError:
            raise AssertionError(f"expected {want!r}, last saw {last!r}") from None


async def open_page(app: ui.AsyncApplication) -> tuple[Any, Page]:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    return s, Page(s)


def new_app(title: str, runtime_bin: Path, sandbox: native.Sandbox) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=900, height=900, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


async def test_content_components_follow_their_props(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """Kbd, Mark, Code, Image, BackgroundImage, RollingNumber, EmptyState, Loader,
    RingProgress, SemiCircleProgress, Skeleton, Fieldset, Divider, List/ListItem."""
    app = new_app("display-content", runtime_bin, sandbox)
    with app.page("/"), ui.Stack():
        kbd = ui.Kbd("Ctrl")
        mark = ui.Mark("hit")
        code = ui.Code("x = 1")
        img = ui.Image(src=GIF, alt="pic", w=50, fit="contain")
        broken = ui.Image(src="file:///nonexistent/missing.png", alt="b", fallback_src=GIF2)
        bg = ui.BackgroundImage(src=GIF, h=40)
        roll = ui.RollingNumber(value=12345, thousand_separator=",", prefix="$")
        empty = ui.EmptyState(title="Nothing", description="No rows yet", align="center")
        loader = ui.Loader(type="bars", size=30)
        ring = ui.RingProgress(sections=[{"value": 40, "color": "blue"}], label="40%")
        semi = ui.SemiCircleProgress(value=40, label="Left")
        skel = ui.Skeleton(height=20, width=30, circle=True)
        with ui.Fieldset(legend="Account", disabled=True) as fs:
            field = ui.TextInput(label="Name")
        div = ui.Divider(label="Section", orientation="horizontal")
        with ui.List(type="ordered") as lst:
            item = ui.ListItem("first")
    s, p = await open_page(app)
    try:
        # Kbd renders <kbd> and follows text
        assert await p.tag(kbd) == "kbd" and await p.text(kbd) == "Ctrl"
        kbd.text = "Shift"
        await p.settle(lambda: p.text(kbd), "Shift")

        # Mark renders <mark>; color feeds the background variable
        assert await p.tag(mark) == "mark" and await p.text(mark) == "hit"
        assert "yellow" in await p.attr(mark, "style")
        mark.color = "red"
        await p.settle(lambda: _has(p.attr(mark, "style"), "red"), True)
        mark.text = "found"
        await p.settle(lambda: p.text(mark), "found")

        # Code: inline <code>, block=True -> <pre>
        assert await p.tag(code) == "code" and await p.text(code) == "x = 1"
        code.block = True
        await p.settle(lambda: p.tag(code), "pre")
        assert await p.attr(code, "data-block") == "true"
        code.text = "a\nb"
        await p.settle(lambda: p.text(code), "a\nb")

        # Image: src/alt/fit reach the <img>; a broken src falls back
        assert await p.tag(img) == "img"
        assert await p.attr(img, "src") == GIF and await p.attr(img, "alt") == "pic"
        assert await p.css(img, "objectFit") == "contain"
        img.alt = "other"
        img.src = GIF2
        img.fit = "cover"
        await p.settle(
            lambda: _all(p.attr(img, "alt"), p.attr(img, "src"), p.css(img, "objectFit")),
            ["other", GIF2, "cover"],
        )
        await p.settle(lambda: p.attr(broken, "src"), GIF2)  # error -> fallback_src

        # BackgroundImage: src -> background-image url(...)
        assert GIF in await p.css(bg, "backgroundImage")
        bg.src = GIF2
        await p.settle(lambda: _has(p.css(bg, "backgroundImage"), GIF2), True)
        assert (await p.rect(bg))["h"] == 40

        # RollingNumber: formatted with prefix and thousand separator, then re-formatted
        assert await p.attr(roll, "aria-label") == "$12,345"
        roll.value = 9876543
        await p.settle(lambda: p.attr(roll, "aria-label"), "$9,876,543")
        roll.thousand_separator = " "
        roll.suffix = " pts"
        await p.settle(lambda: p.attr(roll, "aria-label"), "$9 876 543 pts")

        # EmptyState
        assert await p.text(empty, " .mantine-EmptyState-title") == "Nothing"
        assert await p.text(empty, " .mantine-EmptyState-description") == "No rows yet"
        assert await p.attr(empty, "data-align") == "center"
        empty.title = "Gone"
        empty.description = "Try later"
        empty.align = "left"
        await p.settle(
            lambda: _all(
                p.text(empty, " .mantine-EmptyState-title"),
                p.text(empty, " .mantine-EmptyState-description"),
                p.attr(empty, "data-align"),
            ),
            ["Gone", "Try later", "left"],
        )

        # Loader: the type picks a different loader element; size is a CSS variable
        seen: dict[str, str] = {}
        for t in ("bars", "dots", "oval"):
            loader.type = t
            await p.settle(lambda t=t: _loader_kind(p, loader, seen, t), True)
        assert len(set(seen.values())) == 3, seen
        assert await p.count(loader, " span") == 0  # oval has no child spans
        assert "30px" in await p.attr(loader, "style") or "1.875rem" in await p.attr(
            loader, "style"
        )

        # RingProgress: one track + one circle per section, label text
        assert await p.count(ring, " circle") == 2
        assert await p.text(ring, " .mantine-RingProgress-label") == "40%"
        ring.sections = [{"value": 30, "color": "red"}, {"value": 20, "color": "green"}]
        ring.label = "50%"
        await p.settle(
            lambda: _all(p.count(ring, " circle"), p.text(ring, " .mantine-RingProgress-label")),
            [3, "50%"],
        )

        # SemiCircleProgress: label and value (stroke-dashoffset offset is linear in value)
        assert await p.text(semi, " .mantine-SemiCircleProgress-label") == "Left"
        before = await _dashoffset(p, semi)
        semi.value = 80
        semi.label = "Right"
        await p.settle(lambda: p.text(semi, " .mantine-SemiCircleProgress-label"), "Right")
        await p.settle(lambda: _gt(_dashoffset(p, semi), before), True)
        assert abs((await _dashoffset(p, semi)) / before - 2.0) < 0.05  # offset is linear in value

        # Skeleton: a circle is as wide as it is tall; without it width applies
        assert await p.css(skel, "height") == "20px" and await p.css(skel, "width") == "20px"
        skel.circle = False
        await p.settle(lambda: p.css(skel, "width"), "30px")
        assert await p.css(skel, "height") == "20px"
        skel.width = 60
        skel.height = 12
        await p.settle(lambda: _all(p.css(skel, "width"), p.css(skel, "height")), ["60px", "12px"])
        assert await p.attr(skel, "data-animate") == "true"
        skel.animate = False
        await p.settle(lambda: p.attr(skel, "data-animate"), None)

        # Fieldset: legend text, disabled -> <fieldset disabled> disabling its inputs
        assert await p.tag(fs) == "fieldset" and await p.text(fs, " legend") == "Account"
        assert await p.attr(fs, "disabled") == ""
        assert await drive(s, "disp_count", selector=sel(fs, " input:disabled")) == 1
        fs.disabled = False
        fs.legend = "Profile"
        await p.settle(
            lambda: _all(p.attr(fs, "disabled"), p.text(fs, " legend")), [None, "Profile"]
        )
        assert await drive(s, "disp_count", selector=sel(fs, " input:disabled")) == 0
        assert field.id  # the field lives inside the fieldset

        # Divider: label text and orientation
        assert await p.text(div, " .mantine-Divider-label") == "Section"
        assert await p.attr(div, "data-orientation") == "horizontal"
        div.label = "Other"
        div.orientation = "vertical"
        await p.settle(
            lambda: _all(p.text(div, " .mantine-Divider-label"), p.attr(div, "data-orientation")),
            ["Other", "vertical"],
        )

        # List: type ordered -> <ol>, unordered -> <ul>; ListItem text follows
        assert await p.tag(lst) == "ol" and await p.text(lst, " li") == "first"
        item.text = "second"
        await p.settle(lambda: p.text(lst, " li"), "second")
        lst.type = "unordered"
        await p.settle(lambda: p.tag(lst), "ul")
        assert await p.text(lst, " li") == "second"
        assert (await drive(s, "state"))["errors"] == []
    finally:
        await app.shutdown()


async def test_layout_components_follow_their_props(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """AspectRatio, Center, Container, Flex, Grid/GridColumn, Space, VisuallyHidden,
    Marquee, Scroller, TableOfContents (scroll-spy), Affix, LoadingOverlay, Overlay."""
    app = new_app("display-layout", runtime_bin, sandbox)
    with app.page("/"), ui.Stack():
        with ui.AspectRatio(ratio=2, w=200) as ar:
            ui.Text("ratio")
        with ui.Center(h=50) as center:
            ui.Text("centred")
        with ui.Container(size=300) as cont:
            ui.Text("contained")
        with ui.Flex(gap=10, direction="column", justify="center") as flex:
            ui.Text("one")
            ui.Text("two")
        with ui.Grid(columns=12, gap=0) as grid, ui.GridColumn(span=4) as col:
            ui.Text("cell")
        space = ui.Space(h=33)
        with ui.VisuallyHidden() as vh:
            vh_text = ui.Text("only for screen readers")
        with ui.Marquee(duration=5000, reverse=True) as marq:
            ui.Text("ticker")
        with ui.Scroller(styles={"width": "200px"}, scroll_amount=100) as scr:
            ui.Space(w=2000)
        with ui.Scroller(styles={"width": "200px"}) as short:
            ui.Space(w=10)
        with ui.Box(styles={"position": "relative", "height": "60px"}):
            lo = ui.LoadingOverlay(visible=True)
        with ui.Box(styles={"position": "relative", "height": "60px"}):
            ov = ui.Overlay(background_opacity=0.3, blur=2)
        toc = ui.TableOfContents(scroll_spy_options={"selector": "h2.spy"})
        ui.Title("Alpha", order=2, classes="spy")
        ui.Space(h=700)
        ui.Title("Beta", order=2, classes="spy")
        ui.Space(h=700)
        ui.Title("Gamma", order=3, classes="spy3")
        with ui.Affix(position={"bottom": 20, "right": 20}) as affix:
            ui.Text("pinned")
    s, p = await open_page(app)
    try:
        # AspectRatio: height follows width / ratio
        r = await p.rect(ar)
        assert (r["w"], r["h"]) == (200, 100)
        ar.ratio = 1
        await p.settle(lambda: _wh(p, ar), (200, 200))

        # Center: flex centering and height
        assert await p.css(center, "display") == "flex"
        assert await p.css(center, "justifyContent") == "center"
        assert await p.css(center, "alignItems") == "center"
        assert (await p.rect(center))["h"] == 50
        center.inline = True
        center.h = 80
        # inline-flex is blockified inside the flex Stack, so assert the flag
        await p.settle(
            lambda: _all(p.attr(center, "data-inline"), p.css(center, "height")), ["true", "80px"]
        )

        # Container: size -> max-width
        assert await p.css(cont, "maxWidth") == "300px"
        cont.size = 450
        await p.settle(lambda: p.css(cont, "maxWidth"), "450px")

        # Flex: computed display/direction/justify/gap, then reflow
        assert await p.css(flex, "display") == "flex"
        assert await p.css(flex, "flexDirection") == "column"
        assert await p.css(flex, "justifyContent") == "center"
        assert await p.css(flex, "rowGap") == "10px"
        flex.direction = "row"
        flex.justify = "space-between"
        flex.gap = 24
        await p.settle(
            lambda: _all(
                p.css(flex, "flexDirection"), p.css(flex, "justifyContent"), p.css(flex, "gap")
            ),
            ["row", "space-between", "24px"],
        )

        # Grid: a span-4 column of 12 takes a third of the row; span change resizes it
        g = await p.rect(grid)
        c = await p.rect(col)
        assert abs(c["w"] / g["w"] - 1 / 3) < 0.02, (c, g)
        col.span = 6
        await p.settle(lambda: _ratio(p, col, grid), 0.5)

        # Space: height
        assert (await p.rect(space))["h"] == 33
        space.h = 50
        await p.settle(lambda: _h(p, space), 50)

        # VisuallyHidden: content is in the DOM but clipped to 1px and absolute
        assert await p.text(vh) == "only for screen readers"
        assert await p.css(vh, "position") == "absolute"
        assert await p.css(vh, "width") == "1px" and await p.css(vh, "height") == "1px"
        assert await p.css(vh, "overflow") == "hidden"
        vh_text.text = "updated for readers"
        await p.settle(lambda: p.text(vh), "updated for readers")

        # Marquee: duration variable, reverse flag, repeated groups
        assert await p.attr(marq, "style") and "5000ms" in await p.attr(marq, "style")
        assert await p.attr(marq, "data-reverse") == "true"
        assert await p.count(marq, " .mantine-Marquee-group") == 4
        marq.duration = 8000
        marq.reverse = False
        marq.repeat = 2
        await p.settle(
            lambda: _all(
                _has(p.attr(marq, "style"), "8000ms"),
                p.attr(marq, "data-reverse"),
                p.count(marq, " .mantine-Marquee-group"),
            ),
            [True, None, 2],
        )

        # Scroller: overflowing content shows the end control; clicking scrolls by scroll_amount
        end = " .mantine-Scroller-control[data-position='end']"
        start = " .mantine-Scroller-control[data-position='start']"
        await p.settle(lambda: p.attr(scr, "data-hidden", end), None)
        assert await p.attr(scr, "data-hidden", start) == "true"
        await drive(s, "clickSelector", selector=sel(scr, end))
        await p.settle(lambda: _scrolled(p, scr), True)
        await p.settle(lambda: p.attr(scr, "data-hidden", start), None)
        # show_end_control forces the control visible even when nothing overflows
        assert await p.attr(short, "data-hidden", end) == "true"
        short.show_end_control = True
        await p.settle(lambda: p.attr(short, "data-hidden", end), None)

        # LoadingOverlay: visible prop mounts / unmounts the overlay
        await p.settle(lambda: p.css(lo, "position"), "absolute")
        assert await p.count(lo, " .mantine-Loader-root") == 1
        lo.visible = False
        await p.settle(lambda: _gone(s, lo), True)
        lo.visible = True
        await p.settle(lambda: p.count(lo, " .mantine-Loader-root"), 1)

        # Overlay: background opacity and blur reach the CSS variables
        style = await p.attr(ov, "style")
        assert "rgba(0, 0, 0, 0.3)" in style and "blur(" in style
        ov.background_opacity = 0.6
        ov.blur = 0
        await p.settle(lambda: _has(p.attr(ov, "style"), "rgba(0, 0, 0, 0.6)"), True)
        assert "blur(" not in await p.attr(ov, "style")

        # Affix: fixed to the viewport at the requested offsets
        assert await p.css(affix, "position") == "fixed"
        assert await p.css(affix, "bottom") == "20px" and await p.css(affix, "right") == "20px"
        affix.position = {"top": 10, "left": 15}
        await p.settle(lambda: _all(p.css(affix, "top"), p.css(affix, "left")), ["10px", "15px"])

        # TableOfContents (use-scroll-spy): entries come from headings matching the selector
        entries = " .mantine-TableOfContents-control"
        await p.settle(lambda: _entries(s, toc, entries), ["Alpha", "Beta"])
        # scroll-spy: the entry of the heading nearest the top is active
        await p.settle(lambda: _active(s, toc, entries), "Alpha")
        await drive(s, "disp_scroll_into_view", selector="h2.spy", index=1)
        await p.settle(lambda: _active(s, toc, entries), "Beta")
        toc.scroll_spy_options = {"selector": "h3.spy3"}
        await p.settle(lambda: _entries(s, toc, entries), ["Gamma"])
        assert (await drive(s, "state"))["errors"] == []
    finally:
        await app.shutdown()


async def _all(*coros: Awaitable[Any]) -> list[Any]:
    return [await c for c in coros]


async def _has(c: Awaitable[Any], needle: str) -> bool:
    return needle in ((await c) or "")


async def _gt(v: Awaitable[float], bound: float) -> bool:
    return (await v) > bound


async def _loader_kind(p: Page, loader: ui.Component, seen: dict[str, str], t: str) -> bool:
    cls = await p.attr(loader, "class") or ""
    # the loader-type class is the one that is not the shared Mantine root hash
    kind = " ".join(c for c in cls.split() if c.startswith("m_"))
    if t == "bars" or kind not in seen.values():
        seen[t] = kind
    return seen.get(t) == kind and kind != "" and list(seen.values()).count(kind) == 1


async def _dashoffset(p: Page, semi: ui.Component) -> float:
    style = await p.attr(semi, "style", " .mantine-SemiCircleProgress-filledSegment")
    m = re.search(r"stroke-dashoffset:\s*([\d.]+)", style)
    assert m, style
    return float(m.group(1))


async def _wh(p: Page, c: ui.Component) -> tuple[float, float]:
    r = await p.rect(c)
    return (r["w"], r["h"])


async def _h(p: Page, c: ui.Component) -> float:
    return (await p.rect(c))["h"]


async def _ratio(p: Page, col: ui.Component, grid: ui.Component) -> float:
    return round((await p.rect(col))["w"] / (await p.rect(grid))["w"], 2)


async def _scrolled(p: Page, scr: ui.Component) -> bool:
    v = await drive(
        p.s,
        "probe",
        id=scr.id,
        selector=".mantine-Scroller-container",
    )
    return float(v[0]["attrs"].get("data-scrolled", 0) or 0) > 0 or await _scroll_left(p, scr) > 0


async def _scroll_left(p: Page, scr: ui.Component) -> float:
    return await drive(p.s, "scrollLeftOf", id=scr.id, selector=".mantine-Scroller-container")


async def _gone(s: Any, c: ui.Component) -> bool:
    return await drive(s, "disp_count", selector=sel(c)) == 0


async def _entries(s: Any, toc: ui.Component, entries: str) -> list[str]:
    return [n["text"] for n in await drive(s, "probe", id=toc.id, selector=entries.strip())]


async def _active(s: Any, toc: ui.Component, entries: str) -> str | None:
    nodes = await drive(s, "probe", id=toc.id, selector=entries.strip())
    act = [n["text"] for n in nodes if "data-active" in n["attrs"]]
    return act[0] if act else None

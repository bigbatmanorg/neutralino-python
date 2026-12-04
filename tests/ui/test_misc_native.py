"""Real-runtime behaviour of the misc family: ComboboxPopover, OverflowList,
Input/InputWrapper, FocusTrap, Portal, Transition and ThemeScope."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def _app(title: str, runtime_bin: Path, sandbox: native.Sandbox) -> ui.AsyncApplication:
    app = ui.AsyncApplication(title=title, runtime=runtime_bin, env=sandbox.env(), theme="light")
    app.add_js_module(DRIVER)
    return app


async def _ready(app: ui.AsyncApplication) -> Any:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    return s


async def becomes(fn: Any, want: Any, timeout: float = 10.0) -> None:
    async def check() -> bool:
        return (await fn()) == want

    await until(check, timeout=timeout)


def sel(c: ui.Component, extra: str = "") -> str:
    return f'[data-ui-id="{c.id}"]{extra}'


async def test_combobox_popover_and_overflow_list(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app("misc combobox overflow", runtime_bin, sandbox)
    multi_events: list[Any] = []
    single_events: list[Any] = []
    with app.page("/"), ui.Stack():
        multi = ui.ComboboxPopover(
            data=["Books", "Games", "Tools"],
            value=[],
            multiple=True,
            searchable=True,
            dropdown_width=220,
            target=ui.Button("Categories"),
            on_change=lambda e: multi_events.append(e.value),
        )
        single = ui.ComboboxPopover(
            data=["Todo", "Done"],
            value="Todo",
            allow_deselect=False,
            target=ui.Button("Status"),
            on_change=lambda e: single_events.append(e.value),
        )
        with ui.OverflowList(max_visible_items=3, gap="xs") as capped:
            tags = [ui.Badge(f"tag{i}") for i in range(8)]
        with ui.OverflowList(styles={"width": "160px"}) as narrow:
            for i in range(10):
                ui.Badge(f"wide-item-{i}")
        with ui.OverflowList(max_visible_items=1, overflow=ui.Text("and more")) as custom:
            ui.Badge("one")
            ui.Badge("two")
    s = await _ready(app)
    try:

        async def options() -> list[dict[str, Any]]:
            return await drive(s, "misc_options")

        # -- multiple: the target toggles the dropdown; picks reach Python as list[str]
        await drive(s, "click", id=multi.id)
        await drive(s, "clickOption", label="Games")
        await until(lambda: multi_events == [["Games"]])  # handlers run after the commit
        assert multi.value == ["Games"] and isinstance(multi_events[0], list)
        await drive(s, "clickOption", label="Books")  # multiple keeps the dropdown open
        await until(lambda: multi_events[-1:] == [["Games", "Books"]])
        # search narrows the options (focus moves to the search field on open)
        assert await drive(s, "misc_typeActive", text="too") == "too"
        await becomes(lambda: options(), [{"text": "Tools", "checked": False}])
        await drive(s, "clickOption", label="Tools")
        await until(lambda: len(multi_events) == 3)
        assert multi.value == ["Games", "Books", "Tools"] == multi_events[-1]
        # Python wins: the checked options follow without an echo event
        n = len(multi_events)
        multi.value = ["Books"]
        await s.drain()
        await drive(s, "misc_typeActive", text="")

        async def checked() -> list[str]:
            return [o["text"] for o in await options() if o["checked"]]

        await becomes(checked, ["Books"])
        await s.drain()
        assert len(multi_events) == n
        await drive(s, "pressEscape")
        await becomes(options, [])

        # -- single: str value
        await drive(s, "click", id=single.id)
        await becomes(checked, ["Todo"])
        await drive(s, "clickOption", label="Done")
        await until(lambda: single_events == ["Done"])
        assert single.value == "Done" and isinstance(single_events[0], str)
        await becomes(options, [])  # closes
        single.value = "Todo"
        await s.drain()
        await drive(s, "click", id=single.id)
        await becomes(checked, ["Todo"])
        await drive(s, "pressEscape")

        # -- OverflowList: max_visible_items -> "+5" popover lists the hidden items
        count_sel = sel(capped, " [data-ui-overflow-count]")
        await becomes(lambda: drive(s, "disp_text", selector=count_sel), "+5")
        visible = await drive(s, "selector", selector=sel(capped, " .mantine-Badge-root"))
        assert visible[:3] == ["tag0", "tag1", "tag2"] and "+5" in visible
        await drive(s, "clickSelector", selector=count_sel)
        hidden_sel = "[data-ui-overflow-items] .mantine-Badge-root"
        await becomes(
            lambda: drive(s, "selector", selector=hidden_sel), [f"tag{i}" for i in range(3, 8)]
        )
        # the hidden items are the real child components (same ids)
        assert await drive(s, "exists", id=tags[7].id)
        await drive(s, "pressEscape")
        # width-driven collapse: not all 10 wide badges fit in 160px on one row
        nsel = sel(narrow, " [data-ui-overflow]")
        await until(lambda: drive(s, "disp_count", selector=nsel))
        hidden_n = int(await drive(s, "disp_attr", selector=nsel, name="data-ui-overflow"))
        shown_n = await drive(s, "disp_count", selector=sel(narrow, " > .mantine-Badge-root"))
        assert hidden_n > 0 and shown_n + hidden_n == 10, (shown_n, hidden_n)
        # custom overflow slot replaces the "+N" badge
        await becomes(
            lambda: drive(s, "disp_text", selector=sel(custom, " [data-ui-overflow]")), "and more"
        )
        # Python removes items -> nothing overflows any more
        for t in tags[2:]:
            t.remove()
        await s.drain()
        await becomes(
            lambda: drive(s, "disp_count", selector=sel(capped, " [data-ui-overflow]")), 0
        )
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()


async def test_input_wrapper_focus_trap_and_portal(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app("misc input trap portal", runtime_bin, sandbox)
    changes: list[Any] = []
    with app.page("/"), ui.Stack():
        with ui.InputWrapper(
            label="Search", description="Product name", error="Required", required=True
        ) as wrap:
            inp = ui.Input(
                value="lamp",
                clearable=True,
                placeholder="Search",
                debounce=2000,
                on_change=lambda e: changes.append(e.value),
            )
        outside = ui.Button("Outside")
        with ui.FocusTrap(active=False) as trap:
            first = ui.TextInput(label="Name")
            ui.TextInput(label="Email")
            last = ui.Button("Save")
        with ui.Paper(with_border=True, p="xs") as target_box:
            ui.Text("Target box")
        with ui.Stack() as declared_in:
            with ui.Portal(target=target_box.id) as to_target:
                moved = ui.Text("moved into the box")
            with ui.Portal() as to_body:
                floating = ui.Text("on the body")
    s = await _ready(app)
    try:
        # -- Input value round trip
        assert await drive(s, "value", id=inp.id) == "lamp"
        await drive(s, "setText", id=inp.id, text="desk")
        await drive(s, "enter", id=inp.id)  # Enter commits before the 2 s debounce
        await until(lambda: changes == ["desk"])
        assert inp.value == "desk"
        inp.value = "chair"
        await s.drain()
        await becomes(lambda: drive(s, "value", id=inp.id), "chair")
        assert changes == ["desk"]
        # clear button -> "" committed at once
        await drive(s, "clickSelector", selector=sel(wrap, " [data-ui-clear]"))
        await until(lambda: changes == ["desk", ""])
        assert inp.value == ""
        assert await drive(s, "value", id=inp.id) == ""
        assert await drive(s, "disp_count", selector=sel(wrap, " [data-ui-clear]")) == 0
        # -- InputWrapper: label (+ required asterisk) linked to the inner Input, error shown
        lab = await drive(s, "misc_labelFor", id=wrap.id)
        assert lab["label"].startswith("Search") and "*" in lab["label"]
        assert lab["htmlFor"] and lab["htmlFor"] == lab["inputId"]
        assert (
            await drive(s, "disp_text", selector=sel(wrap, " .mantine-InputWrapper-error"))
            == "Required"
        )
        assert (
            await drive(s, "disp_text", selector=sel(wrap, " .mantine-InputWrapper-description"))
            == "Product name"
        )
        wrap.error = "Too short"
        await s.drain()
        await becomes(
            lambda: drive(s, "disp_text", selector=sel(wrap, " .mantine-InputWrapper-error")),
            "Too short",
        )

        # -- FocusTrap: inactive -> Tab on the last element does not wrap
        assert await drive(s, "focusId", id=last.id)
        r = await drive(s, "misc_tab")
        assert r["prevented"] is False and await drive(s, "activeIs", id=last.id)
        trap.active = True
        await s.drain()
        await until(lambda: drive(s, "activeIn", id=trap.id))  # activation moves focus in
        assert await drive(s, "focusId", id=last.id)
        r = await drive(s, "misc_tab")
        assert r["prevented"] is True
        await until(lambda: drive(s, "activeIs", id=first.id))  # wraps to the first field
        r = await drive(s, "misc_tab", shift=True)
        assert r["prevented"] is True
        await until(lambda: drive(s, "activeIs", id=last.id))  # Shift+Tab wraps back
        assert not await drive(s, "activeIs", id=outside.id)
        trap.active = False
        await s.drain()
        assert await drive(s, "focusId", id=last.id)
        await becomes(lambda: drive(s, "misc_tab"), {"prevented": False})

        # -- Portal: content mounts under the target / on the body, not where declared
        await until(lambda: drive(s, "exists", id=moved.id))
        assert await drive(s, "misc_within", id=moved.id, ancestor=target_box.id)
        assert not await drive(s, "misc_within", id=moved.id, ancestor=declared_in.id)
        assert await drive(s, "misc_within", id=moved.id, ancestor=to_target.id)
        await until(lambda: drive(s, "exists", id=floating.id))
        assert not await drive(s, "misc_inRoot", id=floating.id)
        assert not await drive(s, "misc_within", id=floating.id, ancestor=declared_in.id)
        to_body.visible = False
        await s.drain()
        await drive(s, "waitExists", id=floating.id, present=False)
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()


async def test_transition_and_theme_scope(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = _app("misc transition theme", runtime_bin, sandbox)
    with app.page("/"), ui.Stack():
        with ui.Transition(mounted=False, transition="fade-up", duration=80) as tr:
            body = ui.Text("animated")
        with ui.Transition(mounted=True, transition="scale", duration=50, keep_mounted=True) as km:
            ui.Text("kept")
        page_btn = ui.Button("Page")
        with ui.ThemeScope(theme={"primary_color": "red", "radius": "xl"}) as scope:
            scoped_btn = ui.Button("Scoped")
        with ui.ThemeScope(theme={"color_scheme": "dark"}) as dark:
            ui.Text("dark text")
    s = await _ready(app)
    try:
        # -- Transition mounts / unmounts its children with `mounted`
        assert not await drive(s, "exists", id=body.id)
        tr.mounted = True
        await s.drain()
        await drive(s, "waitExists", id=body.id)
        tr.mounted = False
        await s.drain()
        await drive(s, "waitExists", id=body.id, present=False)
        tr.update(mounted=True, transition="slide-left")
        await s.drain()
        await drive(s, "waitExists", id=body.id)
        # keep_mounted hides instead of unmounting
        assert await drive(s, "displayed", id=km.id)
        km.mounted = False
        await s.drain()
        await becomes(lambda: drive(s, "displayed", id=km.id), False)
        assert await drive(s, "exists", id=km.id)

        # -- ThemeScope: the subtree resolves another primary colour; the page does not change
        var = "--mantine-primary-color-filled"
        page_var = await drive(s, "cssVar", name=var)
        scoped_var = await drive(s, "misc_cssVar", id=scope.id, name=var)
        assert page_var and scoped_var and scoped_var != page_var, (page_var, scoped_var)
        assert await drive(s, "misc_cssVar", id=page_btn.id, name=var) == page_var

        def bg(c: ui.Component) -> Any:
            return drive(s, "disp_style", selector=sel(c), prop="backgroundColor")

        def radius(c: ui.Component) -> Any:
            return drive(s, "disp_style", selector=sel(c), prop="borderTopLeftRadius")

        page_bg, scoped_bg = await bg(page_btn), await bg(scoped_btn)
        assert page_bg != scoped_bg, page_bg
        assert await radius(page_btn) != await radius(scoped_btn)
        # Python replaces the scoped theme; the page keeps its own
        scope.theme = {"primary_color": "green"}
        await s.drain()

        async def changed() -> bool:
            return (await bg(scoped_btn)) not in (scoped_bg, page_bg)

        await until(changed)
        assert await bg(page_btn) == page_bg
        assert await drive(s, "cssVar", name=var) == page_var
        # a scoped colour scheme: dark inside, the page stays light
        assert await drive(s, "attr", id=dark.id, name="data-mantine-color-scheme") == "dark"
        assert await drive(s, "htmlAttr", name="data-mantine-color-scheme") == "light"
        body_var = "--mantine-color-body"
        assert await drive(s, "misc_cssVar", id=dark.id, name=body_var) != await drive(
            s, "cssVar", name=body_var
        )
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
    finally:
        await app.shutdown()

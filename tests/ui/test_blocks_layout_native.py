"""P04.07 layout/navigation/input blocks on the real runtime (WebKitGTK under
private Xvfb): clicks, menu choices, typing, sliders and switches in the page
reach Python as typed events/values, and Python updates reach the page."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.types import UNSET
from neutralino.ui import blocks
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1000, height=1000, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


async def mount(app: ui.AsyncApplication) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    return s


async def attrs(s: WindowSession, comp: ui.Component, selector: str | None = None) -> Any:
    return (await drive(s, "probe", id=comp.id, selector=selector))[0]["attrs"]


def rec(log: list[Any], name: str) -> Any:
    return lambda ev: log.append((name, ev))


async def test_navigation_shell_sidebar_header_footer(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "blocks navigation")
    log: list[Any] = []
    nav = [
        blocks.NavItem("home", "Home", icon="home"),
        blocks.NavItem(
            "data",
            "Data",
            icon="database",
            children=[
                blocks.NavItem("tables", "Tables"),
                blocks.NavItem("jobs", "Jobs", badge="3"),
            ],
        ),
        blocks.NavItem("help", "Help"),
    ]
    with app.page("/"), ui.Stack(gap="md"):
        side = blocks.Sidebar(nav, variant="search", active="home", on_navigate=rec(log, "nav"))
        rail = blocks.Sidebar(
            [blocks.NavItem("a", "Alpha", icon="home"), blocks.NavItem("b", "Beta", icon="bell")],
            variant="minimal-colored",
            active="a",
            on_navigate=rec(log, "rail"),
        )
        seg = blocks.Sidebar(
            sections=[
                blocks.NavSection("one", "One", [blocks.NavItem("o1", "Only one")]),
                blocks.NavSection("two", "Two", [blocks.NavItem("t1", "Only two")]),
            ],
            variant="segmented",
        )
        # collapse_below="xl": the 1000px window is below it, so the burger shows
        head = blocks.Header(
            "Acme",
            [blocks.HeaderLink("home", "Home"), blocks.HeaderLink("docs", "Docs")],
            active="home",
            collapse_below="xl",
            on_link=rec(log, "head"),
        )
        tabs = blocks.Header(
            "Acme",
            [blocks.HeaderLink("t1", "One"), blocks.HeaderLink("t2", "Two")],
            variant="tabs",
            on_link=rec(log, "tab"),
        )
        foot = blocks.Footer(
            "Acme",
            variant="social",
            socials=[blocks.FooterLink("gh", "GitHub", icon="code")],
            subscribe=True,
            on_social=rec(log, "social"),
            on_subscribe=rec(log, "sub"),
        )
        links = blocks.Footer(
            "Acme", links=[blocks.FooterLink("about", "About")], on_link=rec(log, "flink")
        )
    s = await mount(app)
    try:
        # Sidebar: a page click on a nested link raises a typed navigate event
        await drive(s, "click", id=side.group("data").id)
        await until(lambda: side.group("data").opened is True)
        await drive(s, "waitExists", id=side.link("jobs").id)
        await drive(s, "click", id=side.link("jobs").id)
        await until(lambda: any(e[0] == "nav" for e in log))
        ev = next(e[1] for e in log if e[0] == "nav")
        assert isinstance(ev, blocks.NavigateEvent)
        assert (ev.value, ev.previous) == ("jobs", "home") and side.active == "jobs"
        await until_attr(s, side.link("jobs"), "data-active", "true")
        await until_attr(s, side.link("home"), "data-active", None)
        # Python moves the active link: the page follows, no event
        n = len(log)
        side.active = "home"
        await s.drain()
        await until_attr(s, side.link("home"), "data-active", "true")
        await until_attr(s, side.link("jobs"), "data-active", None)
        assert len(log) == n
        # search box typed in the page filters the links (Python decides visibility)
        assert side.search_input is not None
        await drive(s, "setText", id=side.search_input.id, text="help")
        await until(lambda: side.query == "help")
        await drive(s, "waitExists", id=side.link("home").id, present=False)
        await drive(s, "waitExists", id=side.link("help").id)
        side.query = ""
        await s.drain()
        await drive(s, "waitExists", id=side.link("home").id)

        # Icon rail: click reaches Python; Python moves the filled state
        await drive(s, "click", id=rail.link("b").id)
        await until(lambda: any(e[0] == "rail" for e in log))
        assert rail.active == "b"
        await until_attr(s, rail.link("b"), "data-variant", "filled")
        rail.active = "a"
        await s.drain()
        await until_attr(s, rail.link("a"), "data-variant", "filled")

        # Segmented sidebar: a page choice switches the visible section
        assert seg.segments is not None
        await drive(s, "clickIn", id=seg.segments.id, selector='input[value="two"]')
        await until(lambda: seg.section == "two")
        await drive(s, "waitExists", id=seg.link("o1").id, present=False)
        await drive(s, "waitExists", id=seg.link("t1").id)
        seg.section = "one"
        await s.drain()
        await drive(s, "waitExists", id=seg.link("o1").id)

        # Header: burger opens the drawer (Python state), a drawer link navigates + closes
        assert head.burger is not None and head.drawer is not None
        await drive(s, "click", id=head.burger.id)
        await until(lambda: head.menu_opened is True)
        drawer_links = [c for c in head.drawer.walk() if c.TYPE == "Anchor"]
        await drive(s, "waitExists", id=drawer_links[1].id)
        await drive(s, "click", id=drawer_links[1].id)
        await until(lambda: any(e[0] == "head" for e in log))
        assert next(e[1] for e in log if e[0] == "head").value == "docs"
        await until(lambda: head.menu_opened is False)
        assert head.active == "docs"
        head.menu_opened = True
        await s.drain()
        await drive(s, "waitExists", id=drawer_links[0].id)
        head.menu_opened = False
        await s.drain()
        await drive(s, "waitExists", id=drawer_links[0].id, present=False)
        head.active = "home"

        # Tabs header: clicking a tab raises link; Python selects another tab
        assert tabs.tabs is not None
        t2 = [c for c in tabs.tabs.walk() if c.TYPE == "TabsTab"][1]
        await drive(s, "click", id=t2.id)
        await until(lambda: any(e[0] == "tab" for e in log))
        assert next(e[1] for e in log if e[0] == "tab").value == "t2" and tabs.active == "t2"
        tabs.active = "t1"
        await s.drain()
        t1 = next(c for c in tabs.tabs.walk() if c.TYPE == "TabsTab")
        await until_attr(s, t1, "aria-selected", "true")

        # Footer: link / social clicks and the subscribe field
        about = next(c for c in links.walk() if c.TYPE == "Anchor")
        await drive(s, "click", id=about.id)
        await until(lambda: any(e[0] == "flink" for e in log))
        gh = next(c for c in foot.walk() if c.TYPE == "ActionIcon")
        await drive(s, "click", id=gh.id)
        await until(lambda: any(e[0] == "social" for e in log))
        assert next(e[1] for e in log if e[0] == "social").value == "gh"
        assert foot.email is not None and foot.subscribe_button is not None
        await drive(s, "setText", id=foot.email.id, text="nobody")
        await until(lambda: foot.email.value == "nobody")
        await drive(s, "click", id=foot.subscribe_button.id)
        await until(lambda: foot.email.error == "Enter a valid e-mail address")
        assert not any(e[0] == "sub" for e in log)
        assert await drive(s, "fieldError", id=foot.email.id) == "Enter a valid e-mail address"
        await drive(s, "setText", id=foot.email.id, text="ada@example.com")
        await until(lambda: foot.email.value == "ada@example.com")
        await drive(s, "click", id=foot.subscribe_button.id)
        await until(lambda: any(e[0] == "sub" for e in log))
        assert next(e[1] for e in log if e[0] == "sub").email == "ada@example.com"
        await until(lambda: foot.email.error in ("", UNSET))
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def until_attr(
    s: WindowSession, comp: ui.Component, name: str, want: str | None, timeout: float = 8.0
) -> None:
    async def ok() -> bool:
        return (await attrs(s, comp)).get(name) == want

    await until(ok, timeout)


async def test_menu_blocks_user_language_split(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "blocks menus")
    log: list[Any] = []
    with app.page("/"), ui.Stack(gap="md"):
        user = blocks.UserMenu(
            "Ada Lovelace",
            email="ada@example.com",
            actions=[
                blocks.UserAction("profile", "Profile", icon="user", section="Account"),
                blocks.UserAction(
                    "out", "Sign out", icon="logout", danger=True, divider_before=True
                ),
            ],
            on_select=rec(log, "user"),
        )
        ubtn = blocks.UserMenu("Grace", variant="button", on_click=rec(log, "ubtn"))
        lang = blocks.LanguagePicker(
            ["en", blocks.Language("de", "Deutsch", "DE")], "en", on_change=rec(log, "lang")
        )
        split = blocks.SplitButton(
            "Send",
            [blocks.ActionSpec("later", "Send later"), blocks.ActionSpec("draft", "Save draft")],
            on_click=rec(log, "split"),
            on_select=rec(log, "split-select"),
        )
        menu_btn = blocks.SplitButton(
            "Options",
            [blocks.ActionSpec("a", "Option A"), blocks.ActionSpec("b", "Option B", danger=True)],
            variant="menu",
            on_select=rec(log, "menu-btn"),
        )
    s = await mount(app)
    try:
        # UserMenu: open the dropdown from the page, choose an action
        assert user.menu is not None and user.button is not None
        await drive(s, "click", id=user.button.id)
        await until(lambda: user.menu is not None and user.menu.opened is True)
        out = next(c for c in user.menu.walk() if c.TYPE == "MenuItem" and c.label == "Sign out")
        await drive(s, "waitExists", id=out.id)
        await drive(s, "click", id=out.id)
        await until(lambda: any(e[0] == "user" for e in log))
        ev = next(e[1] for e in log if e[0] == "user")
        assert isinstance(ev, blocks.ValueEvent) and ev.value == "out"
        await until(lambda: user.menu is not None and user.menu.opened is False)
        # button variant: a click event
        await drive(s, "click", id=ubtn.button.id)
        await until(lambda: any(e[0] == "ubtn" for e in log))

        # LanguagePicker: menu choice -> typed change; Python set -> page label
        await drive(s, "click", id=lang.button.id)
        await until(lambda: lang.menu.opened is True)
        await drive(s, "click", id=lang.items["de"].id)
        await until(lambda: lang.value == "de")
        ev = next(e[1] for e in log if e[0] == "lang")
        assert (ev.value, ev.previous) == ("de", "en")
        await drive(s, "waitText", id=lang._label.id, text="Deutsch")  # pyright: ignore[reportPrivateUsage]
        lang.value = "en"
        await s.drain()
        await drive(s, "waitText", id=lang._label.id, text="EN")  # pyright: ignore[reportPrivateUsage]
        assert len([e for e in log if e[0] == "lang"]) == 1

        # SplitButton: primary click, then a menu choice
        assert split.main is not None
        await drive(s, "click", id=split.main.id)
        await until(lambda: any(e[0] == "split" for e in log))
        await drive(s, "click", id=split.toggle.id)
        await until(lambda: split.menu.opened is True)
        draft = [c for c in split.menu.walk() if c.TYPE == "MenuItem"][1]
        await drive(s, "click", id=draft.id)
        await until(lambda: any(e[0] == "split-select" for e in log))
        assert next(e[1] for e in log if e[0] == "split-select").value == "draft"
        # menu variant: only the dropdown
        await drive(s, "click", id=menu_btn.toggle.id)
        await until(lambda: menu_btn.menu.opened is True)
        opt = [c for c in menu_btn.menu.walk() if c.TYPE == "MenuItem"][1]
        await drive(s, "click", id=opt.id)
        await until(lambda: any(e[0] == "menu-btn" for e in log))
        assert next(e[1] for e in log if e[0] == "menu-btn").value == "b"
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_input_blocks_settings_choice_slider_actions(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "blocks inputs")
    log: list[Any] = []

    def only_mail(text: str) -> str | None:
        return None if "@" in text else "Needs an @"

    def provider(q: str) -> list[str]:
        return [f"{q} one", f"{q} two"]

    with app.page("/"), ui.Stack(gap="sm"):
        settings = blocks.SettingsPanel(
            [
                blocks.SettingSpec("emails", "Emails", "Product news"),
                blocks.SettingSpec("beta", "Beta", kind="checkbox"),
                blocks.SettingSpec("theme", "Theme", kind="select", options=["light", "dark"]),
            ],
            title="Notifications",
            on_change=rec(log, "settings"),
        )
        custom = blocks.SettingsPanel(
            [blocks.SettingSpec("dark", "Dark", on_label="ON", off_label="OFF")],
            variant="custom-switch",
            on_change=rec(log, "custom"),
        )
        valid = blocks.InputBlock(
            "validation", label="Mail", validator=only_mail, on_change=rec(log, "valid")
        )
        money = blocks.InputBlock("currency", label="Price", on_change=rec(log, "money"))
        withbtn = blocks.InputBlock("with-button", placeholder="Ask", on_submit=rec(log, "ask"))
        forgot = blocks.InputBlock(
            "forgot-password", label="Password", on_forgot=rec(log, "forgot")
        )
        strong = blocks.InputBlock("password-strength", label="New password")
        auto = blocks.InputBlock("autocomplete-loading", label="Search", provider=provider)
        floating = blocks.InputBlock("floating-label", label="Email")
        cards = blocks.ChoiceCard(
            "checkbox",
            [blocks.ChoiceOption("a", "Alpha", "First"), blocks.ChoiceOption("b", "Beta")],
            on_change=rec(log, "cards"),
        )
        pills = blocks.ChoiceCard(
            "segmented",
            [blocks.ChoiceOption("d", "Day", badge="new"), blocks.ChoiceOption("w", "Week")],
            selected=["d"],
            on_change=rec(log, "pills"),
        )
        hover = blocks.LabeledSlider("hover", value=40, step=5, on_change=rec(log, "slider"))
        linked = blocks.LabeledSlider(
            "input", value=30, label="Speed", on_change=rec(log, "linked")
        )
        scheme = blocks.ActionButton("color-scheme-toggle", on_change=rec(log, "scheme"))
        copy = blocks.ActionButton("copy", value="secret-token", on_copy=rec(log, "copy"))
        prog = blocks.ActionButton(
            "progress", label="Export", on_run=rec(log, "run"), on_cancel=rec(log, "cancel")
        )
        social = blocks.ActionButton("social", providers=["google"], on_provider=rec(log, "prov"))
    s = await mount(app)
    try:
        # SettingsPanel: page toggles reach Python as one typed snapshot; Python set -> page
        sw = settings.input("emails")
        await drive(s, "click", id=sw.id)
        await until(lambda: settings.values["emails"] is True)
        # the handler runs on the engine after the value is applied: wait for it
        await until(lambda: any(e[0] == "settings" for e in log))
        ev = next(e[1] for e in log if e[0] == "settings")
        assert isinstance(ev, blocks.SettingsEvent) and ev.changed == ("emails",)
        assert ev.values == {"emails": True, "beta": False, "theme": "light"}
        await drive(s, "click", id=settings.input("beta").id)
        await until(lambda: settings.values["beta"] is True)
        settings.set_values({"emails": False}, notify=False)
        await s.drain()
        assert (await drive(s, "probe", id=sw.id))[0]["checked"] is False
        await drive(s, "click", id=custom.input("dark").id)
        await until(lambda: custom.values == {"dark": True})
        await until(lambda: any(e[0] == "custom" for e in log))

        # InputBlock validation: server-authoritative error shown in the page
        await drive(s, "setText", id=valid.field.id, text="plain")
        await until(lambda: valid.error == "Needs an @")
        assert await drive(s, "fieldError", id=valid.field.id) == "Needs an @"
        await drive(s, "setText", id=valid.field.id, text="a@b.c")
        await until(lambda: valid.valid)
        await until_true(lambda: drive(s, "fieldError", id=valid.field.id), None)

        # currency: typed amount and currency
        await drive(s, "setText", id=money.field.id, text="12.50")
        await until(lambda: str(money.amount) == "12.50")
        assert money.currency_select is not None
        await drive(s, "selectValue", id=money.currency_select.id, value="EUR")
        await until(lambda: money.currency == "EUR")
        await drive(s, "setText", id=money.field.id, text="x")
        await until(lambda: money.field.error == "Enter a number")

        # with-button submit and forgot link
        await drive(s, "setText", id=withbtn.field.id, text="hello")
        await until(lambda: withbtn.value == "hello")
        assert withbtn.button is not None
        await drive(s, "click", id=withbtn.button.id)
        await until(lambda: any(e[0] == "ask" for e in log))
        assert next(e[1] for e in log if e[0] == "ask").value == "hello"
        assert forgot.forgot_link is not None
        await drive(s, "click", id=forgot.forgot_link.id)
        await until(lambda: any(e[0] == "forgot" for e in log))

        # password strength: focus opens the popover, typing fills the bar
        assert strong.progress is not None and strong.popover is not None
        await drive(s, "focus", id=strong.field.id)
        await until(lambda: strong.popover is not None and strong.popover.opened is True)
        await drive(s, "waitExists", id=strong.progress.id)
        await drive(s, "setText", id=strong.field.id, text="Abcdef1!")
        await until(lambda: strong.strength == 100)
        await until_attr_in(s, strong.progress, "[role=progressbar]", "aria-valuenow", "100")

        # autocomplete with provider: suggestions arrive from Python
        await drive(s, "setText", id=auto.field.id, text="ab")
        await until(lambda: auto.options == ["ab one", "ab two"])
        assert auto.loading is False

        # floating label: label appears when focused
        await drive(s, "focus", id=floating.field.id)
        await until(lambda: floating.field.label == "Email")
        await drive(s, "blur", id=floating.field.id)
        await until(lambda: floating.field.label is UNSET)

        # ChoiceCard: card clicks commit a typed selection
        members = {c.get_prop("value"): c for c in cards.walk() if c.TYPE == "CheckboxCard"}
        await drive(s, "click", id=members["b"].id)
        await until(lambda: cards.selected == ["b"])
        ev = next(e[1] for e in log if e[0] == "cards")
        assert isinstance(ev, blocks.ChoiceEvent) and ev.changed == ("b",)
        cards.selected = ["a", "b"]
        await s.drain()
        await until(lambda: True)
        await until_attr(s, members["a"], "aria-checked", "true")
        await until_attr(s, members["b"], "aria-checked", "true")
        await drive(s, "click", id=pills.cards["w"].id)
        await until(lambda: pills.selected == ["w"])
        await until(lambda: any(e[0] == "pills" for e in log))  # handler: worker thread
        assert next(e[1] for e in log if e[0] == "pills").previous == ["d"]
        pills.selected = ["d"]
        await s.drain()
        await until_attr(s, pills.cards["d"], "data-variant", "filled")

        # LabeledSlider: keyboard step commits a typed number; Python set -> thumb
        await drive(s, "keyOn", id=hover.slider.id, selector='[role="slider"]', key="ArrowRight")
        await until(lambda: hover.value == 45.0)
        await until(lambda: any(e[0] == "slider" for e in log))  # handler: worker thread
        assert next(e[1] for e in log if e[0] == "slider").value == 45.0
        hover.value = 10
        await s.drain()
        thumb = (await drive(s, "probe", id=hover.slider.id, selector='[role="slider"]'))[0]
        assert thumb["attrs"]["aria-valuenow"] == "10"
        # slider + number input stay in sync both ways
        assert linked.number is not None
        await drive(s, "setText", id=linked.number.id, text="80")
        await until(lambda: linked.value == 80.0 and linked.slider.value == 80)
        await until_attr_in(
            s, linked.slider, '[role="slider"]', "aria-valuenow", "80"
        )  # Python -> page
        await drive(s, "keyOn", id=linked.slider.id, selector='[role="slider"]', key="ArrowLeft")
        await until(lambda: linked.value == 79.0)
        await until(lambda: linked.number is not None and linked.number.value == 79)

        # ActionButton: scheme toggle changes the window theme; copy; progress; social
        await drive(s, "click", id=scheme.button.id)
        await until(lambda: scheme.scheme == "dark")
        await until_true(lambda: drive(s, "htmlAttr", name="data-mantine-color-scheme"), "dark")
        scheme.scheme = "light"
        await s.drain()
        await drive(s, "click", id=copy.button.id)
        await until(lambda: any(e[0] == "copy" for e in log))
        assert next(e[1] for e in log if e[0] == "copy").value == "secret-token"
        await drive(s, "click", id=prog.button.id)
        await until(lambda: prog.running)
        prog.set_progress(60)
        await s.drain()
        assert prog.bar is not None
        await until_attr_in(s, prog.bar, "[role=progressbar]", "aria-valuenow", "60")
        await drive(s, "click", id=prog.button.id)
        await until(lambda: any(e[0] == "cancel" for e in log) and not prog.running)
        await drive(s, "click", id=social.provider_buttons["google"].id)
        await until(lambda: any(e[0] == "prov" for e in log))
        assert next(e[1] for e in log if e[0] == "prov").value == "google"
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def until_true(fn: Any, want: Any, timeout: float = 8.0) -> None:
    async def ok() -> bool:
        return (await fn()) == want

    await until(ok, timeout)


async def until_attr_in(
    s: WindowSession, comp: ui.Component, selector: str, name: str, want: str
) -> None:
    async def ok() -> bool:
        nodes = await drive(s, "probe", id=comp.id, selector=selector)
        return bool(nodes) and nodes[0]["attrs"].get(name) == want

    await until(ok, 8.0)

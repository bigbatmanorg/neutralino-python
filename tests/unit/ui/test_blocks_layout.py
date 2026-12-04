"""P04.07 layout/navigation/input blocks: construction, validation, typed values
and events in a fake live window (no runtime). Real-runtime interaction is in
tests/ui/test_blocks_layout_native.py."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.types import UNSET
from neutralino.ui import blocks


class FakeWindow:
    live = True

    def __init__(self) -> None:
        self.events: list[Any] = []
        self.themes: list[dict[str, Any]] = []

    def dispatch(self, comp: Any, event: Any) -> None:
        assert comp.handlers(event.name), event.name
        self.events.append(event)

    def queue_events_changed(self, comp: Any) -> None:
        pass

    def queue_set(self, comp: Any, changed: Any) -> None:
        pass

    def set_theme(self, **kw: Any) -> None:
        self.themes.append(kw)


def attach(block: Any) -> FakeWindow:
    w = FakeWindow()
    block._window = w
    return w


def listen(block: Any, *names: str) -> None:
    for n in names:
        block.on(n, lambda ev: None)


def fire(comp: Any, name: str = "click", window: Any = None, **fields: Any) -> None:
    """Deliver an inner component's event to its handlers like the session does."""
    for h in comp.handlers(name):
        ev: ui.Event = (
            ui.ChangeEvent(name=name, sender=comp, window=window, **fields)
            if fields
            else ui.Event(name=name, sender=comp, window=window)
        )
        out = h.fn(*([ev] if h.arity else []))
        if asyncio.iscoroutine(out):
            asyncio.run(out)


def types(block: Any) -> list[str]:
    return [c.TYPE for c in block.walk()]


NAV = [
    blocks.NavItem("home", "Home", icon="home"),
    blocks.NavItem(
        "data",
        "Data",
        icon="database",
        children=[blocks.NavItem("tables", "Tables"), blocks.NavItem("jobs", "Jobs", badge="3")],
    ),
    blocks.NavItem("help", "Help"),
]


# ------------------------------------------------------------------ all blocks
def test_blocks_are_compositions_of_public_components() -> None:
    names = [
        "Sidebar", "Header", "Footer", "UserMenu", "LanguagePicker", "SettingsPanel",
        "InputBlock", "LabeledSlider", "ChoiceCard", "ActionButton", "SplitButton",
    ]  # fmt: skip
    for n in names:
        assert n in blocks.__all__ and getattr(ui.blocks, n) is getattr(blocks, n)
    # the page can never send an event for a block; none declares wire events
    samples: list[Any] = [
        blocks.Sidebar(NAV),
        blocks.Header("A", [blocks.HeaderLink("a", "A")]),
        blocks.Footer("A", links=[blocks.FooterLink("a", "A")]),
        blocks.UserMenu("Ada", variant="button"),
        blocks.LanguagePicker(["en"]),
        blocks.SettingsPanel([blocks.SettingSpec("a", "A")]),
        blocks.InputBlock("contained"),
        blocks.LabeledSlider(),
        blocks.ChoiceCard("checkbox", [blocks.ChoiceOption("a", "A")]),
        blocks.ActionButton("copy", value="x"),
        blocks.SplitButton("Go", [blocks.ActionSpec("a", "A")]),
    ]
    for b in samples:
        listen(b, *b.EVENTS)
        assert b.wire_events() == []
        with pytest.raises(ValidationError):
            b._on_client_event(next(iter(b.EVENTS)), {})


# --------------------------------------------------------------------- Sidebar
@pytest.mark.parametrize("variant", ["simple", "simple-colored", "nested", "links-group", "search"])
def test_sidebar_link_variants_compose_navlinks(variant: str) -> None:
    sb = blocks.Sidebar(
        NAV,
        variant=variant,
        active="tables",
        title="App",
        footer_items=[blocks.NavItem("out", "Sign out", icon="logout")],
    )
    t = types(sb)
    assert t.count("NavLink") == 6 and "Badge" in t and "Tooltip" not in t
    assert sb.link("tables").active is True and sb.link("home").active is False
    assert sb.group("data").opened is True  # the active child opens its group
    assert sb.TYPE == "Paper" and sb.wire_events() == []
    assert ("TextInput" in t) == (variant == "search")
    assert ("ScrollArea" in t) == (variant == "nested")
    assert sb.styles == ({"color": "white"} if variant == "simple-colored" else UNSET)


def test_sidebar_click_sets_active_and_raises_typed_event() -> None:
    sb = blocks.Sidebar(NAV, active="home")
    w = attach(sb)
    listen(sb, "navigate")
    fire(sb.link("jobs"))
    assert sb.active == "jobs" and sb.link("jobs").active and not sb.link("home").active
    ev = w.events[-1]
    assert isinstance(ev, blocks.NavigateEvent)
    assert (ev.value, ev.previous, ev.sender) == ("jobs", "home", sb)
    fire(sb.link("home"))
    assert w.events[-1].previous == "jobs"
    # Python can move the active link without an event
    n = len(w.events)
    sb.active = "help"
    assert sb.link("help").active and len(w.events) == n
    for bad in ("data", "nope"):  # a group row is not a destination
        with pytest.raises(ValidationError):
            sb.active = bad
    sb.active = None
    assert sb.active is None and not sb.link("help").active


def test_sidebar_group_row_has_no_click_event() -> None:
    sb = blocks.Sidebar(NAV)
    assert sb.group("data").handlers("click") == []
    with pytest.raises(ValidationError):
        sb.group("home")


def test_sidebar_rail_variants() -> None:
    items = [blocks.NavItem("a", "Alpha", icon="home"), blocks.NavItem("b", "Beta", icon="bell")]
    for variant in ("minimal", "minimal-colored"):
        sb = blocks.Sidebar(items, variant=variant, active="a", logo="rocket")
        t = types(sb)
        assert t.count("Tooltip") == 2 and t.count("ActionIcon") == 2 and "NavLink" not in t
        assert "ThemeIcon" in t
        assert sb.link("a").variant == ("filled" if variant.endswith("colored") else "light")
        assert sb.link("b").variant == "subtle"
        sb.active = "b"
        assert sb.link("a").variant == "subtle" and sb.link("b").variant != "subtle"
    w = attach(sb)
    listen(sb, "navigate")
    fire(sb.link("a"))
    assert w.events[-1].value == "a"
    with pytest.raises(ValidationError):  # every rail entry needs an icon, no groups
        blocks.Sidebar([blocks.NavItem("a", "A")], variant="minimal")
    with pytest.raises(ValidationError):
        blocks.Sidebar(NAV, variant="minimal")


def test_sidebar_search_filters_links_and_groups() -> None:
    sb = blocks.Sidebar(NAV, variant="search")
    assert sb.search_input is not None
    sb.query = "job"
    assert sb.link("jobs").visible is not False and sb.link("tables").visible is False
    assert sb.link("home").visible is False and sb.group("data").visible is not False
    # typing in the box (inner change event) filters too
    sb.search_input.value = "HELP"
    fire(sb.search_input, "change", value="HELP", previous="job")
    assert sb.query == "HELP" and sb.link("help").visible is not False
    assert sb.group("data").visible is False
    sb.query = ""
    assert all(sb.link(v).visible is not False for v in ("home", "tables", "jobs", "help"))
    with pytest.raises(ValidationError):
        blocks.Sidebar(NAV).query = "x"


def test_sidebar_sections_titled_segmented_and_double() -> None:
    secs = [
        blocks.NavSection("main", "Main", [blocks.NavItem("a", "A")], icon="home"),
        blocks.NavSection("tools", "Tools", [blocks.NavItem("b", "B")], icon="tool"),
    ]
    titled = blocks.Sidebar(sections=secs, variant="search")
    assert [c.text for c in titled.walk() if c.TYPE == "Text"] == ["Main", "Tools"]
    for variant in ("segmented", "double"):
        sb = blocks.Sidebar(sections=secs, variant=variant, active="a")
        assert sb.section == "main"
        sb.section = "tools"
        assert sb.section == "tools"
        views = sb._views  # pyright: ignore[reportPrivateUsage]
        assert views["main"][0].visible is False and views["tools"][0].visible is not False
    seg = blocks.Sidebar(sections=secs, variant="segmented")
    assert seg.segments is not None
    seg.segments.value = "tools"
    fire(seg.segments, "change", value="tools", previous="main")
    assert seg.section == "tools"
    dbl = blocks.Sidebar(sections=secs, variant="double")
    fire(dbl._rail_buttons["tools"])  # pyright: ignore[reportPrivateUsage]
    assert dbl.section == "tools" and dbl._rail_buttons["tools"].variant == "filled"  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError):
        dbl.section = "nope"
    with pytest.raises(ValidationError):
        blocks.Sidebar(variant="segmented")  # needs sections
    with pytest.raises(ValidationError):
        blocks.Sidebar(NAV, variant="double", sections=secs)  # items not allowed
    with pytest.raises(ValidationError):
        blocks.Sidebar(NAV, section="main")


def test_sidebar_user_footer_and_validation() -> None:
    sb = blocks.Sidebar(NAV, variant="nested", user={"name": "Ada", "variant": "button"})
    assert isinstance(sb.user_menu, blocks.UserMenu) and sb.user_menu in list(sb.walk())
    bad: list[dict[str, Any]] = [
        {"variant": "nope"},
        {"items": [blocks.NavItem("a", "A"), blocks.NavItem("a", "B")]},
        {"items": []},
        {"active": "zzz"},
        {"items": [{"value": "a", "label": "A", "onClick": "x"}]},
        {"items": [{"value": "a", "label": "A", "icon": "no-such-icon"}]},
        {"items": [{"value": "a/ b", "label": "A"}]},
        {"user": {"name": "A"}, "variant": "minimal"},
    ]
    for kw in bad:
        kw = {"items": NAV, **kw} if "items" not in kw else kw
        with pytest.raises(ValidationError):
            blocks.Sidebar(**kw)
    with pytest.raises(ValidationError):  # groups nest one level
        blocks.NavItem(
            "a", "A", children=[blocks.NavItem("b", "B", children=[blocks.NavItem("c", "C")])]
        )
    with pytest.raises(ValidationError):
        blocks.Sidebar(NAV).link("nope")


# ---------------------------------------------------------------------- Header
LINKS = [blocks.HeaderLink("home", "Home"), blocks.HeaderLink("docs", "Docs")]
DROP = [
    blocks.HeaderLink("home", "Home"),
    blocks.HeaderLink(
        "prod",
        "Products",
        children=[
            blocks.HeaderLink("a", "Alpha", description="First", icon="rocket"),
            blocks.HeaderLink("b", "Beta"),
        ],
    ),
]


def test_header_simple_links_drawer_and_events() -> None:
    hd = blocks.Header("Acme", LINKS, active="home", collapse_below="lg")
    t = types(hd)
    assert t.count("Anchor") == 4  # two inline links + two in the drawer
    assert "Burger" in t and "Drawer" in t
    assert hd.burger is not None and hd.burger.get_prop("hidden_from") == "lg"
    assert hd.menu_opened is False
    w = attach(hd)
    listen(hd, "link")
    fire(hd._anchors["docs"])  # pyright: ignore[reportPrivateUsage]
    assert hd.active == "docs"
    ev = w.events[-1]
    assert isinstance(ev, blocks.LinkEvent) and (ev.value, ev.label) == ("docs", "Docs")
    assert hd._anchors["docs"].underline == "always"  # pyright: ignore[reportPrivateUsage]
    # burger opens, a drawer link closes it and navigates
    assert hd.burger is not None and hd.drawer is not None
    fire(hd.burger)
    assert hd.menu_opened is True and hd.burger.opened is True and hd.drawer.opened is True
    drawer_anchor = next(c for c in hd.drawer.walk() if c.TYPE == "Anchor")
    fire(drawer_anchor)
    assert hd.menu_opened is False and w.events[-1].value == "home"
    hd.menu_opened = True
    fire(hd.drawer, "close")
    assert hd.menu_opened is False
    hd.active = None
    assert hd.active is None


def test_header_double_menu_megamenu_search_tabs() -> None:
    dbl = blocks.Header("A", LINKS, variant="double", secondary_links=[blocks.HeaderLink("x", "X")])
    assert types(dbl).count("Group") >= 3
    assert "x" in dbl._anchors  # pyright: ignore[reportPrivateUsage]

    menu = blocks.Header("A", DROP, variant="menu")
    assert "Menu" in types(menu) and "HoverCard" not in types(menu)
    w = attach(menu)
    listen(menu, "link")
    items = [c for c in menu.walk() if c.TYPE == "MenuItem"]
    fire(items[0])
    assert w.events[-1].value == "a" and menu.active is None  # dropdown items are not highlighted

    mega = blocks.Header("A", DROP, variant="mega-menu", actions=[blocks.HeaderLink("go", "Go")])
    mt = types(mega)
    assert "HoverCard" in mt and "ThemeIcon" in mt and "SimpleGrid" in mt
    w = attach(mega)
    listen(mega, "link")
    cta = [c for c in mega.walk() if c.TYPE == "Button" and c.label == "Go"]
    fire(cta[0])
    assert w.events[-1].value == "go"

    srch = blocks.Header("A", LINKS, variant="search", search_options=["apple", "pear"])
    w = attach(srch)
    listen(srch, "search")
    assert srch.search_input is not None
    srch.search_input.value = "pear"
    fire(srch.search_input, "change", value="pear", previous="")
    assert (w.events[-1].query, w.events[-1].selected) == ("pear", True)
    srch.search_input.value = "free text"
    fire(srch.search_input, "change", value="free text", previous="pear")
    assert len(w.events) == 1  # only a suggestion pick counts
    fire(srch.search_input, "enter")
    assert (w.events[-1].query, w.events[-1].selected) == ("free text", False)

    tabs = blocks.Header(
        "A", LINKS, variant="tabs", active="docs", user={"name": "Ada", "variant": "button"}
    )
    assert tabs.tabs is not None and tabs.tabs.value == "docs" and tabs.user_menu is not None
    assert types(tabs).count("TabsTab") == 2
    w = attach(tabs)
    listen(tabs, "link")
    tabs.tabs.value = "home"
    fire(tabs.tabs, "change", value="home", previous="docs")
    assert tabs.active == "home" and w.events[-1].value == "home"
    tabs.active = "docs"
    assert tabs.tabs.value == "docs"


def test_header_validation() -> None:
    bad: list[dict[str, Any]] = [
        {"variant": "nope"},
        {"links": []},
        {"variant": "double"},
        {"secondary_links": LINKS},
        {"variant": "menu"},
        {"links": DROP},
        {"active": "zzz"},
        {"collapse_below": "huge"},
        {"search_options": ["a"]},
        {"actions": LINKS},
        {"variant": "mega-menu", "links": DROP, "user": {"name": "A"}},
        {"links": [*LINKS, blocks.HeaderLink("home", "again")]},
    ]
    for kw in bad:
        with pytest.raises(ValidationError):
            blocks.Header("A", **{"links": LINKS, **kw})
    with pytest.raises(ValidationError):
        blocks.Header("", LINKS)
    with pytest.raises(ValidationError):
        blocks.Header("A", LINKS).active = "zzz"
    with pytest.raises(ValidationError):
        blocks.Header("A", LINKS, variant="tabs").menu_opened = True


# ---------------------------------------------------------------------- Footer
def test_footer_variants_and_events() -> None:
    soc = [
        blocks.FooterLink("tw", "Twitter", icon="share"),
        blocks.FooterLink("gh", "GitHub", icon="code"),
    ]
    ls = [blocks.FooterLink("about", "About"), blocks.FooterLink("blog", "Blog")]
    centered = blocks.Footer("A", variant="centered", links=ls, socials=soc, copyright="c")
    assert types(centered).count("Anchor") == 2 and types(centered).count("ActionIcon") == 2
    links = blocks.Footer(
        "A", variant="links", description="d", groups=[blocks.FooterGroup("Product", ls)]
    )
    assert types(links).count("Anchor") == 2
    simple = blocks.Footer("A", links=ls)
    assert types(simple).count("Anchor") == 2 and simple.TYPE == "Paper"
    social = blocks.Footer("A", variant="social", socials=soc, subscribe=True)
    assert social.email is not None and social.subscribe_button is not None

    w = attach(centered)
    listen(centered, "link", "social")
    fire([c for c in centered.walk() if c.TYPE == "Anchor"][1])
    fire(next(c for c in centered.walk() if c.TYPE == "ActionIcon"))
    assert [(e.name, e.value, e.label) for e in w.events] == [
        ("link", "blog", "Blog"),
        ("social", "tw", "Twitter"),
    ]

    w = attach(social)
    listen(social, "subscribe")
    assert social.email is not None and social.subscribe_button is not None
    social.email.value = "not-an-email"
    fire(social.subscribe_button)
    assert w.events == [] and social.email.error
    social.email.value = " ada@example.com "
    fire(social.subscribe_button)
    assert isinstance(w.events[-1], blocks.SubscribeEvent)
    assert w.events[-1].email == "ada@example.com" and social.email.error in ("", UNSET)
    fire(social.email, "enter")
    assert len(w.events) == 2


def test_footer_validation() -> None:
    ls = [blocks.FooterLink("a", "A")]
    soc = [blocks.FooterLink("t", "T", icon="share")]
    bad: list[dict[str, Any]] = [
        {"variant": "nope", "links": ls},
        {"variant": "links"},
        {"variant": "simple"},
        {"variant": "social"},
        {"variant": "social", "socials": [blocks.FooterLink("t", "T")]},
        {"variant": "simple", "links": ls, "groups": [blocks.FooterGroup("G", ls)]},
        {"variant": "social", "socials": soc, "links": ls},
        {"variant": "simple", "links": ls, "subscribe": True},
        {"variant": "simple", "links": ls, "socials": soc},
        {"variant": "simple", "links": [*ls, *ls]},
        {"variant": "simple", "links": ls, "on_subscribe": lambda: None},
        {"variant": "simple", "links": ls, "on_social": lambda: None},
    ]
    for kw in bad:
        with pytest.raises(ValidationError):
            blocks.Footer("A", **kw)


# -------------------------------------------------------------------- UserMenu
def test_user_menu_variants_and_events() -> None:
    btn = blocks.UserMenu(
        "Ada Lovelace", email="ada@x.io", variant="button", on_click=lambda e: None
    )
    assert btn.menu is None and "Menu" not in types(btn) and "Avatar" in types(btn)
    w = attach(btn)
    fire(btn.button)
    assert (w.events[-1].name, w.events[-1].value) == ("click", None)

    um = blocks.UserMenu(
        "Ada",
        actions=[
            blocks.UserAction("profile", "Profile", icon="user", section="Account"),
            blocks.UserAction("prefs", "Preferences", section="Account"),
            blocks.UserAction("out", "Sign out", icon="logout", danger=True, divider_before=True),
        ],
    )
    items = [c for c in um.walk() if c.TYPE == "MenuItem"]
    kinds = [(i.item_type, i.label) for i in items]
    assert kinds[0] == ("label", "Account") and kinds[-1][1] == "Sign out"
    assert items[-1].color == "red"
    assert any(i.item_type == "divider" for i in items)
    w = attach(um)
    listen(um, "select")
    fire(items[-1])
    assert w.events[-1].value == "out" and isinstance(w.events[-1], blocks.ValueEvent)


def test_user_menu_validation() -> None:
    act = [blocks.UserAction("a", "A")]
    for kw in (
        {"variant": "nope"},
        {"variant": "menu"},
        {"variant": "button", "actions": act},
        {"actions": act, "on_click": lambda e: None},
        {"variant": "button", "on_select": lambda e: None},
        {"actions": [*act, *act]},
        {"actions": [{"value": "a", "label": "A", "onClick": "x"}]},
        {"actions": [{"value": "a", "label": "A", "icon": "nope"}]},
    ):
        with pytest.raises(ValidationError):
            blocks.UserMenu("Ada", **kw)
    with pytest.raises(ValidationError):
        blocks.UserMenu("", actions=act)


# -------------------------------------------------------------- LanguagePicker
def test_language_picker_value_and_change_event() -> None:
    lp = blocks.LanguagePicker(
        ["en", blocks.Language("de", "Deutsch", "DE"), {"code": "fr", "label": "Francais"}]
    )
    assert lp.value == "en" and len(lp.items) == 3
    w = attach(lp)
    listen(lp, "change")
    fire(lp.items["de"])
    assert lp.value == "de" and lp._label.text == "Deutsch"  # pyright: ignore[reportPrivateUsage]
    ev = w.events[-1]
    assert isinstance(ev, ui.ChangeEvent) and (ev.value, ev.previous) == ("de", "en")
    fire(lp.items["de"])  # same language again: no event
    assert len(w.events) == 1
    lp.value = "fr"
    assert lp.value == "fr" and len(w.events) == 1
    with pytest.raises(ValidationError):
        lp.value = "xx"
    for bad in ([], ["en", "en"], ["en bad"]):
        with pytest.raises(ValidationError):
            blocks.LanguagePicker(bad)
    with pytest.raises(ValidationError):
        blocks.LanguagePicker(["en"], "de")


# --------------------------------------------------------------- SettingsPanel
SETTINGS = [
    blocks.SettingSpec("emails", "Emails", "Product news", default=True),
    blocks.SettingSpec("push", "Push"),
    blocks.SettingSpec("beta", "Beta features", kind="checkbox"),
    blocks.SettingSpec(
        "theme", "Theme", kind="select", options=["light", {"value": "dark", "label": "Dark"}]
    ),
]


def test_settings_panel_snapshot_events_and_apply() -> None:
    sp = blocks.SettingsPanel(SETTINGS, title="Notifications", apply_label="Save")
    assert sp.values == {"emails": True, "push": False, "beta": False, "theme": "light"}
    t = types(sp)
    assert (
        t.count("Switch") == 2 and "Checkbox" in t and "Select" in t and sp.apply_button is not None
    )
    w = attach(sp)
    listen(sp, "change", "apply")
    sp.input("push").checked = True
    fire(sp.input("push"), "change", value=True, previous=False)
    ev = w.events[-1]
    assert isinstance(ev, blocks.SettingsEvent) and ev.changed == ("push",)
    assert ev.values["push"] is True and ev.previous["push"] is False
    fire(sp.input("push"), "change", value=True, previous=False)  # unchanged snapshot
    assert len(w.events) == 1
    sp.set_values({"theme": "dark", "beta": True})
    assert w.events[-1].changed == ("beta", "theme") and sp.values["theme"] == "dark"
    sp.set_values({"theme": "light"}, notify=False)
    assert len(w.events) == 2
    fire(sp.apply_button)
    assert w.events[-1].name == "apply" and w.events[-1].values == sp.values
    for bad in ({"nope": True}, {"push": "yes"}, {"theme": "blue"}):
        with pytest.raises(ValidationError):
            sp.set_values(bad)
    with pytest.raises(ValidationError):
        sp.input("nope")


def test_settings_panel_custom_switch_variant_and_validation() -> None:
    sp = blocks.SettingsPanel(
        [blocks.SettingSpec("dark", "Dark mode", on_label="ON", off_label="OFF", default=True)],
        variant="custom-switch",
        value={"dark": False},
    )
    sw = sp.input("dark")
    assert sw.on_label == "ON" and sw.size == "lg" and sw.checked is False
    assert sp.values == {"dark": False}
    bad: list[Any] = [
        [],
        [blocks.SettingSpec("a", "A"), blocks.SettingSpec("a", "B")],
        [{"key": "a b", "label": "A"}],
        [{"key": "a", "label": "A", "kind": "radio"}],
        [{"key": "a", "label": "A", "kind": "select"}],
        [{"key": "a", "label": "A", "options": ["x"]}],
        [{"key": "a", "label": "A", "kind": "select", "options": ["x"], "default": "y"}],
        [{"key": "a", "label": "A", "default": "yes"}],
        [{"key": "a", "label": "A", "kind": "checkbox", "on_label": "x"}],
        [{"key": "a", "label": "A", "onClick": "x"}],
    ]
    for settings in bad:
        with pytest.raises(ValidationError):
            blocks.SettingsPanel(settings)
    with pytest.raises(ValidationError):
        blocks.SettingsPanel(
            [blocks.SettingSpec("s", "S", kind="checkbox")], variant="custom-switch"
        )
    with pytest.raises(ValidationError):
        blocks.SettingsPanel(SETTINGS, on_apply=lambda e: None)
    with pytest.raises(ValidationError):
        blocks.SettingsPanel(SETTINGS, variant="nope")  # type: ignore[arg-type]


# ------------------------------------------------------------------ InputBlock
def change(block: Any, text: str) -> None:
    prev = block.value
    block.field.value = text
    fire(block.field, "change", value=text, previous=prev)


def test_input_block_validation_variant_is_server_authoritative() -> None:
    def rule(text: str) -> str | None:
        return None if "@" in text else "Needs an @"

    ib = blocks.InputBlock("validation", label="Mail", validator=rule, value="plain")
    assert ib.error == "Needs an @" and ib.field.error == "Needs an @" and not ib.valid
    w = attach(ib)
    listen(ib, "change")
    change(ib, "a@b")
    assert ib.error is None and ib.valid and ib.field.error in ("", UNSET)
    ev = w.events[-1]
    assert isinstance(ev, ui.ChangeEvent) and (ev.value, ev.previous) == ("a@b", "plain")
    ib.value = "oops"
    assert ib.error and not ib.valid
    ib.value = ""
    assert ib.error is None and not ib.valid  # empty is neither valid nor an error
    with pytest.raises(ValidationError):
        blocks.InputBlock("validation")
    bad = blocks.InputBlock("validation", validator=lambda t: 5)  # type: ignore[arg-type,return-value]
    with pytest.raises(ValidationError):
        bad.value = "x"


def test_input_block_currency_amount_and_currency() -> None:
    ib = blocks.InputBlock("currency", label="Price", currency="EUR", currencies=["USD", "EUR"])
    assert ib.currency == "EUR" and ib.amount is None and "NativeSelect" in types(ib)
    w = attach(ib)
    listen(ib, "change")
    change(ib, "1,234.50")
    assert ib.amount == Decimal("1234.50") and ib.field.error in ("", UNSET)
    change(ib, "abc")
    assert ib.amount is None and ib.field.error == "Enter a number"
    change(ib, "nan")
    assert ib.amount is None
    assert ib.currency_select is not None
    ib.currency_select.value = "USD"
    fire(ib.currency_select, "change", value="USD", previous="EUR")
    assert ib.currency == "USD" and len(w.events) == 4
    ib.currency = "EUR"
    with pytest.raises(ValidationError):
        ib.currency = "JPY"
    with pytest.raises(ValidationError):
        blocks.InputBlock("currency", currency="JPY")
    with pytest.raises(ValidationError):
        blocks.InputBlock("contained", currency="USD")


def test_input_block_with_button_and_forgot_password() -> None:
    ib = blocks.InputBlock("with-button", placeholder="Ask", button_icon="send", value="hi")
    w = attach(ib)
    listen(ib, "submit")
    assert ib.button is not None
    fire(ib.button)
    fire(ib.field, "enter")
    assert [(e.name, e.value) for e in w.events] == [("submit", "hi"), ("submit", "hi")]
    fp = blocks.InputBlock("forgot-password", label="Password")
    assert fp.forgot_link is not None and "PasswordInput" in types(fp)
    w = attach(fp)
    listen(fp, "forgot")
    fire(fp.forgot_link)
    assert w.events[-1].name == "forgot"
    with pytest.raises(ValidationError):
        blocks.InputBlock("contained", on_submit=lambda e: None)
    with pytest.raises(ValidationError):
        blocks.InputBlock("with-button", button_icon="nope")


def test_input_block_floating_label_moves_with_focus_and_content() -> None:
    ib = blocks.InputBlock("floating-label", label="Email")
    f = ib.field
    assert f.label is UNSET and f.placeholder == "Email"
    fire(f, "focus")
    assert f.label == "Email" and f.placeholder is UNSET
    fire(f, "blur")
    assert f.label is UNSET and f.placeholder == "Email"
    change(ib, "x")
    assert f.label == "Email"  # filled: stays floated after blur
    fire(f, "blur")
    assert f.label == "Email"
    ib.value = ""
    assert f.label is UNSET


def test_input_block_password_strength_and_tooltip() -> None:
    ps = blocks.InputBlock("password-strength", label="Password")
    assert ps.popover is not None and ps.progress is not None and ps.strength == 0
    assert types(ps).count("Icon") == 5  # four requirements + the length rule
    fire(ps.field, "focus")
    assert ps.popover.opened is True
    change(ps, "abc")
    assert ps.strength == 20 and ps.progress.value == 20 and ps.progress.color == "red"
    change(ps, "Abcdef1!")
    assert ps.strength == 100 and ps.progress.color == "teal"
    assert all(ic.name == "check" for ic, _ in ps._rows)  # pyright: ignore[reportPrivateUsage]
    fire(ps.field, "blur")
    assert ps.popover.opened is False
    custom = blocks.InputBlock(
        "password-strength", requirements=[(r"\d", "digit")], min_length=0, value="a1"
    )
    assert custom.strength == 100
    with pytest.raises(ValidationError):
        blocks.InputBlock("password-strength", requirements=[("(", "bad regex")])
    with pytest.raises(ValidationError):
        blocks.InputBlock("password-strength", requirements=["nope"])  # type: ignore[list-item]
    with pytest.raises(ValidationError):
        blocks.InputBlock("password-strength", min_length=1000)

    tt = blocks.InputBlock("tooltip", label="Password")
    assert tt.tooltip is not None and tt.tooltip.opened is False
    assert tt.tooltip.label.startswith("Missing: Includes number")
    fire(tt.field, "focus")
    assert tt.tooltip.opened is True
    change(tt, "Abcdef1!")
    assert tt.tooltip.label == "Requirements met" and tt.tooltip.opened is False
    change(tt, "x")
    assert tt.tooltip.opened is True
    fire(tt.field, "blur")
    assert tt.tooltip.opened is False


def test_input_block_autocomplete_loading_sync_async_and_stale_results() -> None:
    seen: list[str] = []

    def provider(q: str) -> list[str]:
        seen.append(q)
        return [f"{q}-{i}" for i in range(80)]  # bounded to 50 below

    ib = blocks.InputBlock("autocomplete-loading", provider=provider)
    assert ib.loader is not None and ib.loader.visible is False and not ib.loading
    w = attach(ib)
    listen(ib, "change")
    change(ib, "ab")
    assert seen == ["ab"] and len(ib.options) == 50 and ib.options[0] == "ab-0"
    assert ib.loading is False and ib.loader.visible is False
    assert w.events[-1].value == "ab"
    change(ib, "")
    assert ib.options == [] and seen == ["ab"]

    async def aprovider(q: str) -> list[str]:
        return [q.upper()]

    ab = blocks.InputBlock("autocomplete-loading", provider=aprovider)
    change(ab, "xy")
    assert ab.options == ["XY"]

    def boom(q: str) -> list[str]:
        raise RuntimeError("down")

    eb = blocks.InputBlock("autocomplete-loading", provider=boom)
    with pytest.raises(RuntimeError):
        change(eb, "q")
    assert eb.loading is False  # the loader never sticks after a failure

    # a newer query supersedes a slow older answer
    slow = blocks.InputBlock("autocomplete-loading", provider=lambda q: [q])
    slow._seq_no = 5  # pyright: ignore[reportPrivateUsage]
    handler = slow.field.handlers("change")[0].fn
    ev = ui.ChangeEvent(name="change", sender=slow.field, value="old", previous="")
    slow.field.value = "old"
    handler(ev)
    assert slow.options == ["old"]
    with pytest.raises(ValidationError):
        blocks.InputBlock("autocomplete-loading")
    with pytest.raises(ValidationError):
        blocks.InputBlock("contained", provider=provider)


def test_input_block_contained_and_general_validation() -> None:
    ib = blocks.InputBlock("contained", label="Name", value="x")
    assert ib.value == "x" and "Paper" in types(ib)
    w = attach(ib)
    listen(ib, "change")
    change(ib, "yz")
    assert w.events[-1].value == "yz"
    for kw in (
        {"variant": "nope"},
        {"variant": "contained", "label": "x" * 300},
        {"variant": "contained", "value": 5},
        {"variant": "contained", "validator": lambda t: None},
    ):
        with pytest.raises(ValidationError):
            blocks.InputBlock(**kw)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        ib.value = 5  # type: ignore[assignment]


# --------------------------------------------------------------- LabeledSlider
@pytest.mark.parametrize("variant", ["hover", "label", "white"])
def test_labeled_slider_single_values_and_events(variant: str) -> None:
    ls = blocks.LabeledSlider(variant, value=20, minimum=0, maximum=100, step=5)
    assert ls.value == 20.0 and types(ls).count("Slider") == 1
    w = attach(ls)
    listen(ls, "change", "change_end")
    ls.slider.value = 55
    fire(ls.slider, "change", value=55, previous=20)
    fire(ls.slider, "change_end", value=55, previous=20)
    assert ls.value == 55.0
    assert [(e.name, e.value, e.previous) for e in w.events] == [
        ("change", 55.0, 20.0),
        ("change_end", 55.0, 55.0),
    ]
    ls.value = 10
    assert ls.slider.value == 10 and len(w.events) == 2
    for bad in (101, -1, float("nan"), True, "5", [1, 2]):
        with pytest.raises(ValidationError):
            ls.value = bad  # type: ignore[assignment]
    if variant == "hover":
        assert ls.slider.show_label_on_hover is True
    if variant == "label":
        assert ls.slider.label_always_on is True


def test_labeled_slider_range_marks_icon_and_input_sync() -> None:
    rs = blocks.LabeledSlider(
        "marks", range=True, value=(10, 40), marks=[0, (50, "half"), {"value": 100, "label": "max"}]
    )
    assert types(rs).count("RangeSlider") == 1 and rs.value == (10.0, 40.0)
    assert rs.slider.marks == [
        {"value": 0},
        {"value": 50, "label": "half"},
        {"value": 100, "label": "max"},
    ]
    w = attach(rs)
    listen(rs, "change")
    rs.slider.value = [20, 60]
    fire(rs.slider, "change", value=[20, 60], previous=[10, 40])
    assert rs.value == (20.0, 60.0) and w.events[-1].value == (20.0, 60.0)
    rs.value = (0, 100)
    assert rs.slider.value == [0, 100]
    for bad in ((60, 20), (0,), 5, (0, 101)):
        with pytest.raises(ValidationError):
            rs.value = bad  # type: ignore[assignment]

    ic = blocks.LabeledSlider("icon", icon="sun", value=3, maximum=10)
    assert "Icon" in types(ic)

    li = blocks.LabeledSlider("input", value=30, label="Speed")
    assert li.number is not None
    w = attach(li)
    listen(li, "change")
    li.slider.value = 70
    fire(li.slider, "change", value=70, previous=30)
    assert li.number.value == 70
    li.number.value = 150  # clamped into range
    fire(li.number, "change", value=150, previous=70)
    assert li.value == 100.0 and li.slider.value == 100
    fire(li.number, "change", value=None, previous=100)  # cleared field: ignored
    assert li.value == 100.0


def test_labeled_slider_validation() -> None:
    bad: list[dict[str, Any]] = [
        {"variant": "nope"},
        {"minimum": 5, "maximum": 5},
        {"step": 0},
        {"maximum": float("inf")},
        {"variant": "input", "range": True, "value": (1, 2)},
        {"variant": "icon"},
        {"variant": "label", "icon": "sun"},
        {"variant": "marks"},
        {"variant": "label", "marks": [1]},
        {"variant": "marks", "marks": [500]},
        {"value": 500},
        {"range": True, "value": 5},
        {"range": True, "value": (9, 1)},
        {"icon": "nope", "variant": "icon"},
        {"color": 5},
    ]
    for kw in bad:
        with pytest.raises(ValidationError):
            blocks.LabeledSlider(**kw)


# ------------------------------------------------------------------ ChoiceCard
OPTS = [
    blocks.ChoiceOption("a", "Alpha", "First", badge=None),
    blocks.ChoiceOption("b", "Beta", "Second"),
    blocks.ChoiceOption("c", "Gamma"),
]


def test_choice_card_checkbox_group_events() -> None:
    cc = blocks.ChoiceCard("checkbox", OPTS, selected=["a"], label="Pick")
    assert types(cc).count("CheckboxCard") == 3 and "CheckboxGroup" in types(cc)
    assert cc.selected == ["a"] and cc.group is not None and cc.group.value == ["a"]
    w = attach(cc)
    listen(cc, "change")
    cc.group.value = ["a", "c"]
    fire(cc.group, "change", value=["a", "c"], previous=["a"])
    ev = w.events[-1]
    assert isinstance(ev, blocks.ChoiceEvent)
    assert (ev.selected, ev.previous, ev.changed) == (["a", "c"], ["a"], ("c",))
    cc.selected = ["b"]
    assert cc.group.value == ["b"] and len(w.events) == 1  # Python changes raise nothing
    fire(cc.group, "change", value=["b"], previous=["b"])
    assert len(w.events) == 1
    for bad in (["zzz"], ["a", "a"], "a"):
        with pytest.raises(ValidationError):
            cc.selected = bad  # type: ignore[assignment]


def test_choice_card_image_and_segmented() -> None:
    img = [
        blocks.ChoiceOption(v, v.upper(), image=f"https://example.invalid/{v}.png") for v in "ab"
    ]
    ic = blocks.ChoiceCard("image", img, columns=2)
    assert types(ic).count("Image") == 2 and "SimpleGrid" in types(ic)
    seg = blocks.ChoiceCard(
        "segmented",
        [blocks.ChoiceOption("d", "Day", badge="new"), blocks.ChoiceOption("w", "Week")],
        selected=["w"],
    )
    assert seg.selected == ["w"] and "Badge" in types(seg)
    assert seg.cards["w"].variant == "filled" and seg.cards["d"].variant == "default"
    w = attach(seg)
    listen(seg, "change")
    fire(seg.cards["d"])
    assert seg.selected == ["d"] and seg.cards["d"].variant == "filled"
    assert seg.cards["w"].variant == "default"
    assert (w.events[-1].selected, w.events[-1].previous, w.events[-1].changed) == (
        ["d"],
        ["w"],
        ("d", "w"),
    )
    fire(seg.cards["d"])  # re-pick: nothing
    assert len(w.events) == 1
    assert blocks.ChoiceCard("segmented", [blocks.ChoiceOption("x", "X")]).selected == ["x"]
    seg.selected = ["w"]
    assert seg.cards["w"].variant == "filled"


def test_choice_card_validation() -> None:
    bad: list[tuple[Any, ...]] = [
        ("nope", OPTS),
        ("checkbox", []),
        ("checkbox", [*OPTS, OPTS[0]]),
        ("image", OPTS),
        ("checkbox", [blocks.ChoiceOption("a", "A", image="x")]),
        ("checkbox", [blocks.ChoiceOption("a", "A", badge="x")]),
        ("checkbox", [{"value": "a", "label": "A", "html": "<b>"}]),
    ]
    for args in bad:
        with pytest.raises(ValidationError):
            blocks.ChoiceCard(*args)
    for kw in ({"selected": ["q"]}, {"columns": 9}, {"label": ""}):
        with pytest.raises(ValidationError):
            blocks.ChoiceCard("checkbox", OPTS, **kw)
    with pytest.raises(ValidationError):
        blocks.ChoiceCard("segmented", OPTS, selected=["a", "b"])


# ---------------------------------------------------------------- ActionButton
def test_action_button_color_scheme_toggle_applies_theme() -> None:
    ab = blocks.ActionButton("color-scheme-toggle")
    assert ab.scheme == "light" and ab.button.icon == "moon"
    w = attach(ab)
    listen(ab, "change")
    fire(ab.button, window=w)
    assert ab.scheme == "dark" and ab.button.icon == "sun"
    assert w.themes == [{"color_scheme": "dark"}]
    ev = w.events[-1]
    assert isinstance(ev, ui.ChangeEvent) and (ev.value, ev.previous) == ("dark", "light")
    fire(ab.button, window=w)
    assert ab.scheme == "light" and w.themes[-1] == {"color_scheme": "light"}
    ab.scheme = "dark"
    assert ab.button.icon == "sun" and len(w.events) == 2
    quiet = blocks.ActionButton("color-scheme-toggle", scheme="dark", apply_theme=False)
    w2 = attach(quiet)
    listen(quiet, "change")
    fire(quiet.button, window=w2)
    assert w2.themes == [] and quiet.scheme == "light"
    with pytest.raises(ValidationError):
        ab.scheme = "sepia"  # type: ignore[assignment]


def test_action_button_copy_progress_and_social() -> None:
    cp = blocks.ActionButton("copy", value="secret", label="Copy token", copied_label="Done")
    assert cp.copy_value == "secret" and cp.button.copied_label == "Done"
    w = attach(cp)
    listen(cp, "copy")
    fire(cp.button, "copy")
    assert (w.events[-1].name, w.events[-1].value) == ("copy", "secret")
    cp.copy_value = "other"
    assert cp.button.value == "other"

    pr = blocks.ActionButton("progress", label="Export")
    assert pr.running is False and pr.bar is not None and pr.bar.visible is False
    w = attach(pr)
    listen(pr, "run", "cancel")
    fire(pr.button)
    assert pr.running and w.events[-1].name == "run" and pr.button.label == "Cancel"
    pr.set_progress(40)
    assert pr.progress == 40 and pr.bar.value == 40 and pr.bar.visible is not False
    with pytest.raises(ValidationError):
        pr.set_progress(101)
    fire(pr.button)  # click while running cancels
    assert not pr.running and w.events[-1].name == "cancel" and pr.button.label == "Export"
    pr.set_progress(10)  # ignored: nothing is running
    assert pr.progress == 40
    fire(pr.button)
    pr.finish()
    assert pr.progress == 100 and not pr.running and pr.button.label == "Export"

    so = blocks.ActionButton("social", providers=["google", ("github", "Sign in with GitHub")])
    assert [b.label for b in so.provider_buttons.values()] == [
        "Continue with Google",
        "Sign in with GitHub",
    ]
    w = attach(so)
    listen(so, "provider")
    fire(so.provider_buttons["github"])
    assert (w.events[-1].name, w.events[-1].value) == ("provider", "github")


def test_action_button_validation() -> None:
    bad: list[tuple[str, dict[str, Any]]] = [
        ("nope", {}),
        ("social", {}),
        ("social", {"providers": ["a b"]}),
        ("social", {"providers": ["x", "x"]}),
        ("copy", {"providers": ["x"]}),
        ("copy", {"on_run": lambda e: None}),
        ("progress", {"on_provider": lambda e: None}),
        ("copy", {"scheme": "sepia"}),
        ("copy", {"apply_theme": "yes"}),
    ]
    for variant, kw in bad:
        with pytest.raises(ValidationError):
            blocks.ActionButton(variant, **kw)
    with pytest.raises(ValidationError):
        blocks.ActionButton("copy").set_progress(5)
    with pytest.raises(ValidationError):
        blocks.ActionButton("copy").finish()
    with pytest.raises(ValidationError):
        _ = blocks.ActionButton("progress").copy_value


# ----------------------------------------------------------------- SplitButton
def test_split_button_variants_and_events() -> None:
    acts = [
        blocks.ActionSpec("later", "Send later", icon="clock"),
        blocks.ActionSpec("draft", "Save draft"),
        blocks.ActionSpec("del", "Discard", danger=True, disabled=True),
    ]
    sb = blocks.SplitButton("Send", acts)
    t = types(sb)
    assert "ButtonGroup" in t and t.count("MenuItem") == 3 and sb.main is not None
    w = attach(sb)
    listen(sb, "click", "select")
    fire(sb.main)
    assert (w.events[-1].name, w.events[-1].value) == ("click", None)
    items = [c for c in sb.walk() if c.TYPE == "MenuItem"]
    fire(items[1])
    assert (w.events[-1].name, w.events[-1].value) == ("select", "draft")
    assert items[2].color == "red" and items[2].disabled is True

    withdef = blocks.SplitButton("Send", acts, default="later")
    w = attach(withdef)
    listen(withdef, "click")
    assert withdef.main is not None
    fire(withdef.main)
    assert w.events[-1].value == "later"

    menu = blocks.SplitButton("Options", acts, variant="menu")
    assert "ButtonGroup" not in types(menu) and menu.main is None
    assert menu.toggle.TYPE == "Button" and types(menu).count("MenuItem") == 3
    w = attach(menu)
    listen(menu, "select")
    fire(next(c for c in menu.walk() if c.TYPE == "MenuItem"))
    assert w.events[-1].value == "later"


def test_split_button_validation() -> None:
    a = [blocks.ActionSpec("a", "A")]
    for args, kw in (
        (("", a), {}),
        (("Go", []), {}),
        (("Go", [*a, *a]), {}),
        (("Go", a), {"default": "zzz"}),
        (("Go", a), {"variant": "menu", "on_click": lambda e: None}),
        (("Go", a), {"variant": "menu", "default": "a"}),
        (("Go", a), {"variant": "nope"}),
        (("Go", [{"value": "a", "label": "A", "onClick": "x"}]), {}),
        (("Go", [{"value": "a", "label": "A", "icon": "nope"}]), {}),
    ):
        with pytest.raises(ValidationError):
            blocks.SplitButton(*args, **kw)

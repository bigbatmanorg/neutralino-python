"""Layout, navigation and input-pattern blocks (P04.07).

``Sidebar``, ``Header``, ``Footer``, ``UserMenu``, ``LanguagePicker``,
``SettingsPanel``, ``InputBlock``, ``LabeledSlider``, ``ChoiceCard``,
``ActionButton`` and ``SplitButton``: every block is a typed Python
composition of existing ``neutralino.ui`` components (no renderer adapter, no
page command, no payload of its own). A block owns its inner components, keeps
its state in Python on the instance (no global store) and emits typed events
that Python raises itself after the inner components' validated events; the
page can never send an event for a block. Demo *variants* are constructor
parameters, not copies.
"""

from __future__ import annotations

import contextlib
import inspect
import math
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from functools import partial
from typing import Any, ClassVar, Literal, TypeVar, cast

from ...errors import ValidationError
from ...types import UNSET, Unset
from .._component import EventSpec
from .._events import ChangeEvent, Event, Handler
from ..components import (
    ActionIcon,
    Anchor,
    Autocomplete,
    Avatar,
    Badge,
    Box,
    Burger,
    Button,
    ButtonGroup,
    Checkbox,
    CheckboxCard,
    CheckboxGroup,
    CheckboxIndicator,
    CopyButton,
    Divider,
    Drawer,
    Group,
    HoverCard,
    Icon,
    Image,
    Loader,
    Menu,
    MenuItem,
    NativeSelect,
    NavLink,
    NumberInput,
    Paper,
    PasswordInput,
    Popover,
    Progress,
    RangeSlider,
    ScrollArea,
    SegmentedControl,
    Select,
    SimpleGrid,
    Slider,
    Stack,
    Switch,
    Tabs,
    TabsList,
    TabsTab,
    Text,
    TextInput,
    ThemeIcon,
    Tooltip,
    UnstyledButton,
)
from ..components._types import Option

__all__ = [
    "ActionButton",
    "ActionSpec",
    "ChoiceCard",
    "ChoiceEvent",
    "ChoiceOption",
    "Footer",
    "FooterGroup",
    "FooterLink",
    "Header",
    "HeaderLink",
    "InputBlock",
    "LabeledSlider",
    "Language",
    "LanguagePicker",
    "LinkEvent",
    "NavItem",
    "NavSection",
    "NavigateEvent",
    "SearchEvent",
    "SettingSpec",
    "SettingsEvent",
    "SettingsPanel",
    "Sidebar",
    "SplitButton",
    "SubscribeEvent",
    "UserAction",
    "UserMenu",
    "ValueEvent",
]

_VALUE_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:/#@+-]{0,127}$")
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s.]{2,}$")
_MAX_TEXT = 200
_MAX_ITEMS = 200
_ICONS: frozenset[str] = frozenset(cast("tuple[str, ...]", Icon.PROPS["name"].values or ()))
_BREAKPOINTS = ("xs", "sm", "md", "lg", "xl")
Breakpoint = Literal["xs", "sm", "md", "lg", "xl"]
_INPUT_VARIANTS = (
    "autocomplete-loading",
    "contained",
    "currency",
    "floating-label",
    "forgot-password",
    "tooltip",
    "validation",
    "with-button",
    "password-strength",
)


# ---------------------------------------------------------------- validation
def _Icon(name: str, **kw: Any) -> Icon:
    return Icon(cast("Any", name), **kw)


def _text(v: Any, where: str, *, limit: int = _MAX_TEXT, empty: bool = False) -> str:
    if not isinstance(v, str) or len(v) > limit or (not v.strip() and not empty):
        raise ValidationError(f"{where}: expected a non-empty string up to {limit} characters")
    return v


def _opt_text(v: Any, where: str) -> str | None:
    return None if v is None else _text(v, where)


def _value(v: Any, where: str) -> str:
    if not isinstance(v, str) or not _VALUE_RE.fullmatch(v):
        raise ValidationError(f"{where}: value must match {_VALUE_RE.pattern}")
    return v


def _icon(v: Any, where: str) -> str | None:
    if v is None:
        return None
    if not isinstance(v, str) or v not in _ICONS:
        raise ValidationError(f"{where}: unknown icon {v!r}")
    return v


def _flag(v: Any, where: str) -> bool:
    if not isinstance(v, bool):
        raise ValidationError(f"{where}: expected a boolean")
    return v


def _bp(v: Any, where: str) -> Breakpoint:
    if v not in _BREAKPOINTS:
        raise ValidationError(f"{where}: expected one of {list(_BREAKPOINTS)}")
    return v


def _seq(v: Any, where: str, *, limit: int = _MAX_ITEMS) -> list[Any]:
    if isinstance(v, (str, bytes, Mapping)) or not isinstance(v, Iterable):
        raise ValidationError(f"{where}: expected a list")
    out = list(cast("Iterable[Any]", v))
    if len(out) > limit:
        raise ValidationError(f"{where}: at most {limit} entries")
    return out


def _unique(values: Iterable[str], where: str) -> None:
    seen: set[str] = set()
    for v in values:
        if v in seen:
            raise ValidationError(f"{where}: duplicate value {v!r}")
        seen.add(v)


_T = TypeVar("_T")


def _coerce(cls: type[_T], v: Any, where: str) -> _T:
    if isinstance(v, cls):
        return v
    if isinstance(v, Mapping):
        try:
            return cls(**dict(cast("Mapping[str, Any]", v)))
        except TypeError as err:
            raise ValidationError(f"{where}: {err}") from None
    raise ValidationError(f"{where}: expected {cls.__name__} or a mapping")


# -------------------------------------------------------------------- events
@dataclass
class ValueEvent(Event):
    """A block raised a named choice: ``value`` is the item/action/provider id."""

    value: str | None = None


@dataclass
class NavigateEvent(Event):
    """A ``Sidebar`` link was activated (``active`` is already updated)."""

    value: str = ""
    previous: str | None = None
    section: str | None = None


@dataclass
class LinkEvent(Event):
    """A ``Header``/``Footer`` link, tab, action or social icon was activated."""

    value: str = ""
    label: str = ""


@dataclass
class SearchEvent(Event):
    """The header search was submitted (Enter) or a suggestion was picked."""

    query: str = ""
    selected: bool = False


@dataclass
class SubscribeEvent(Event):
    """A footer newsletter field was submitted with a valid e-mail address."""

    email: str = ""


@dataclass
class SettingsEvent(Event):
    """A ``SettingsPanel`` snapshot changed (``values`` is the whole snapshot)."""

    values: dict[str, Any] = field(default_factory=dict[str, Any])
    previous: dict[str, Any] = field(default_factory=dict[str, Any])
    changed: tuple[str, ...] = ()


@dataclass
class ChoiceEvent(Event):
    """A ``ChoiceCard`` selection changed."""

    selected: list[str] = field(default_factory=list[str])
    previous: list[str] = field(default_factory=list[str])
    changed: tuple[str, ...] = ()


def _emit(comp: Any, name: str, cls: type[Event], **fields: Any) -> None:
    """Raise a block event from Python (only in a live window)."""
    w = comp._window  # pyright: ignore[reportPrivateUsage]
    if w is None or not w.live:
        return
    w.dispatch(comp, cls(name=name, sender=comp, window=w, **fields))


def _hook(comp: Any, handlers: Mapping[str, Callable[..., Any] | None]) -> None:
    for event, fn in handlers.items():
        if fn is not None:
            comp.on(event, fn)


class _Local:
    """Mixin: block events come from Python, never from the page."""

    def wire_events(self) -> list[str]:
        return []

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        raise ValidationError(f"{type(self).__name__}.{name}: not a page event")


# ================================================================== Sidebar
@dataclass(frozen=True)
class NavItem:
    """One sidebar entry. ``children`` make it a collapsible group (the group
    row itself is not a destination); ``badge`` is a short counter text."""

    value: str
    label: str
    icon: str | None = None
    description: str | None = None
    badge: str | None = None
    children: Sequence[NavItem | Mapping[str, Any]] = ()
    disabled: bool = False

    def __post_init__(self) -> None:
        w = f"NavItem({self.value!r})"
        _value(self.value, w)
        _text(self.label, f"{w}.label")
        _icon(self.icon, f"{w}.icon")
        _opt_text(self.description, f"{w}.description")
        if self.badge is not None:
            _text(self.badge, f"{w}.badge", limit=16)
        _flag(self.disabled, f"{w}.disabled")
        kids = tuple(_coerce(NavItem, c, f"{w}.children") for c in _seq(self.children, w))
        if any(k.children for k in kids):
            raise ValidationError(f"{w}: groups nest one level only")
        object.__setattr__(self, "children", kids)


@dataclass(frozen=True)
class NavSection:
    """A titled set of sidebar items (``segmented``/``double`` switch between
    sections; other variants show them as titled groups)."""

    value: str
    label: str
    items: Sequence[NavItem | Mapping[str, Any]] = ()
    icon: str | None = None

    def __post_init__(self) -> None:
        w = f"NavSection({self.value!r})"
        _value(self.value, w)
        _text(self.label, f"{w}.label")
        _icon(self.icon, f"{w}.icon")
        object.__setattr__(
            self, "items", tuple(_coerce(NavItem, i, f"{w}.items") for i in _seq(self.items, w))
        )


_SIDEBAR_VARIANTS = (
    "simple",
    "simple-colored",
    "minimal",
    "minimal-colored",
    "nested",
    "links-group",
    "search",
    "segmented",
    "double",
)


class Sidebar(_Local, Paper):
    """Vertical navigation panel (``ui.AppShell`` navbar content).

    ``variant`` picks the demo layout: ``simple`` / ``simple-colored`` (flat
    links with header and footer links), ``minimal`` / ``minimal-colored``
    (icon rail with tooltips), ``nested`` and ``links-group`` (collapsible
    groups, ``nested`` adds a scroll area and a ``user`` footer), ``search``
    (filter box, badges, titled ``sections``), ``segmented`` (a
    SegmentedControl switches the ``sections``), ``double`` (icon rail of
    sections plus the section's links). ``active`` is tracked in Python; a link
    click sets it and raises ``navigate`` (``NavigateEvent``)::

        side = ui.blocks.Sidebar(
            [ui.blocks.NavItem("home", "Home", icon="home"), ui.blocks.NavItem("db", "Data")],
            active="home",
            on_navigate=lambda e: show(e.value),
        )
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {"navigate": EventSpec("navigate", "NavigateEvent")}

    def __init__(
        self,
        items: Iterable[NavItem | Mapping[str, Any]] = (),
        *,
        variant: str = "simple",
        active: str | None = None,
        sections: Iterable[NavSection | Mapping[str, Any]] = (),
        section: str | None = None,
        title: str | None = None,
        footer_items: Iterable[NavItem | Mapping[str, Any]] = (),
        search: bool | None = None,
        search_placeholder: str = "Search",
        user: Mapping[str, Any] | None = None,
        color: str = "blue",
        logo: str | None = None,
        on_navigate: Handler[NavigateEvent] | None = None,
        width: str | float | Unset = UNSET,
        height: str | float | Unset = UNSET,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = "Sidebar",
    ) -> None:
        if variant not in _SIDEBAR_VARIANTS:
            raise ValidationError(f"Sidebar: variant must be one of {list(_SIDEBAR_VARIANTS)}")
        flat = [_coerce(NavItem, i, "Sidebar.items") for i in _seq(items, "Sidebar.items")]
        secs = [
            _coerce(NavSection, s, "Sidebar.sections")
            for s in _seq(sections, "Sidebar.sections", limit=20)
        ]
        foot = [
            _coerce(NavItem, i, "Sidebar.footer_items")
            for i in _seq(footer_items, "Sidebar.footer_items", limit=20)
        ]
        _text(color, "Sidebar.color", limit=40)
        _icon(logo, "Sidebar.logo")
        _opt_text(title, "Sidebar.title")
        _text(search_placeholder, "Sidebar.search_placeholder")
        with_search = variant == "search" if search is None else _flag(search, "Sidebar.search")
        switching = variant in ("segmented", "double")
        rail = variant in ("minimal", "minimal-colored")
        if switching and not secs:
            raise ValidationError(f"Sidebar({variant}): needs sections")
        if not switching and not flat and not secs:
            raise ValidationError("Sidebar: needs items or sections")
        if switching and flat:
            raise ValidationError(f"Sidebar({variant}): use sections, not items")
        if rail:
            if secs or with_search or user:
                raise ValidationError("Sidebar(minimal): flat icon rail only (items, footer_items)")
            if any(i.icon is None or i.children for i in [*flat, *foot]):
                raise ValidationError("Sidebar(minimal): every entry needs an icon, no groups")
        if user is not None and variant not in ("nested", "simple", "simple-colored", "search"):
            raise ValidationError("Sidebar: user footer is for simple/nested/search variants")
        every = [*flat, *foot, *(i for s in secs for i in cast("Sequence[NavItem]", s.items))]
        kids_of = {i.value: cast("Sequence[NavItem]", i.children) for i in every}
        names = [i.value for i in every] + [k.value for ks in kids_of.values() for k in ks]
        _unique(names, "Sidebar")
        if len(names) > _MAX_ITEMS:
            raise ValidationError(f"Sidebar: at most {_MAX_ITEMS} entries")
        group_values = {v for v, ks in kids_of.items() if ks}
        leaves = {n for n in names if n not in group_values}
        if switching:
            _unique([s.value for s in secs], "Sidebar.sections")
        cur_section = section if section is not None else (secs[0].value if switching else None)
        if switching and cur_section not in {s.value for s in secs}:
            raise ValidationError("Sidebar.section: not one of the sections")
        if not switching and section is not None:
            raise ValidationError("Sidebar.section: only for segmented/double")
        if active is not None and active not in leaves:
            raise ValidationError("Sidebar.active: not a link of the sidebar")
        colored = variant in ("simple-colored", "minimal-colored")
        super().__init__(
            with_border=not colored,
            p="xs" if rail else "md",
            radius="md",
            component="nav",
            bg=color if colored else UNSET,
            w=width,
            h=height,
            visible=visible,
            classes=classes,
            styles={"color": "white"} if colored and styles is UNSET else styles,
            aria_label=aria_label,
        )
        self.variant = variant
        self._color = color
        self._colored = colored
        self._active: str | None = active
        self._section: str | None = cur_section
        self._query = ""
        self._links: dict[str, Any] = {}
        self._groups: dict[str, Any] = {}
        self._labels: dict[str, str] = {}
        self._parent_of: dict[str, str] = {}
        self._views: dict[str, list[Any]] = {}
        self._rail_buttons: dict[str, Any] = {}
        self.search_input: TextInput | None = None
        self.segments: SegmentedControl | None = None
        self.user_menu: UserMenu | None = None
        self._build(flat, secs, foot, title, with_search, search_placeholder, user, logo)
        if on_navigate is not None:
            self.on("navigate", on_navigate)
        self._apply_active()
        if switching:
            self._apply_section()

    # ------------------------------------------------------------- building
    def _build(
        self,
        flat: list[NavItem],
        secs: list[NavSection],
        foot: list[NavItem],
        title: str | None,
        with_search: bool,
        placeholder: str,
        user: Mapping[str, Any] | None,
        logo: str | None,
    ) -> None:
        variant = self.variant
        rail = variant in ("minimal", "minimal-colored")
        with self:
            if variant == "double":
                with Group(gap=0, align="flex-start", wrap="nowrap"):
                    with Stack(gap="xs", align="center", p="xs"):
                        for s in secs:
                            self._rail_button(s.value, s.label, s.icon or "list", section=True)
                    with Stack(gap=2, p="xs"):
                        if title:
                            Text(title, fw=700)
                        for s in secs:
                            self._section_stack(s)
                        self._footer(foot)
                return
            with Stack(gap="xs", align="center" if rail else UNSET):
                if rail and logo:
                    with ThemeIcon(size="lg", variant="filled", color=self._color):
                        _Icon(logo)
                if title and not rail:
                    Text(title, fw=700)
                if with_search:
                    self.search_input = TextInput(
                        placeholder=placeholder,
                        left_section=_Icon("search", size=14),
                        debounce=150,
                        on_change=self._on_query,
                        aria_label=placeholder,
                    )
                if variant == "segmented":
                    self.segments = SegmentedControl(
                        data=cast(
                            "list[Option]", [{"value": s.value, "label": s.label} for s in secs]
                        ),
                        value=self._section,
                        full_width=True,
                        on_change=self._on_segment,
                    )
                    for s in secs:
                        self._section_stack(s)
                else:
                    for s in secs:
                        self._titled(s)
                scroll = ScrollArea(h="100%", type="auto") if variant == "nested" else None
                with scroll if scroll is not None else contextlib.nullcontext():
                    for it in flat:
                        self._item(it, rail=rail)
                self._footer(foot, rail=rail)
                if user is not None:
                    Divider()
                    self.user_menu = UserMenu(**dict(user))

    def _footer(self, foot: list[NavItem], *, rail: bool = False) -> None:
        if not foot:
            return
        if not rail:
            Divider()
        for it in foot:
            self._item(it, rail=rail)

    def _titled(self, s: NavSection) -> None:
        with Stack(gap=2):
            Text(s.label, size="xs", dimmed=True, fw=600)
            for it in cast("Sequence[NavItem]", s.items):
                self._item(it, rail=False)

    def _section_stack(self, s: NavSection) -> None:
        with Stack(gap=2) as stack:
            for it in cast("Sequence[NavItem]", s.items):
                self._item(it, rail=False)
        self._views[s.value] = [stack]

    def _rail_button(self, value: str, label: str, icon: str, *, section: bool) -> None:
        with Tooltip(label=label, position="right"):
            btn = ActionIcon(
                icon=cast("Any", icon),
                variant="subtle",
                size="lg",
                aria_label=label,
                on_click=(partial(self._pick_section, value))
                if section
                else (partial(self._go, value)),
            )
        (self._rail_buttons if section else self._links)[value] = btn
        self._labels[value] = label

    def _item(self, it: NavItem, *, rail: bool) -> None:
        if rail:
            self._rail_button(it.value, it.label, cast("str", it.icon), section=False)
        elif it.children:
            with self._nav_link(it, group=True) as grp:
                for kid in cast("Sequence[NavItem]", it.children):
                    self._parent_of[kid.value] = it.value
                    self._nav_link(kid, group=False)
            self._groups[it.value] = grp
            self._labels[it.value] = it.label
        else:
            self._nav_link(it, group=False)

    def _nav_link(self, it: NavItem, *, group: bool) -> NavLink:
        link = NavLink(
            label=it.label,
            description=it.description if it.description else UNSET,
            disabled=it.disabled,
            variant="subtle" if self._colored else "light",
            color="white" if self._colored else self._color,
            opened=False if group else UNSET,
            left_section=_Icon(it.icon, size=18) if it.icon else None,
            right_section=Badge(it.badge, size="xs", circle=True, variant="filled")
            if it.badge
            else None,
            on_click=None if group else (partial(self._go, it.value)),
        )
        if not group:
            self._links[it.value] = link
            self._labels[it.value] = it.label
        return link

    # ------------------------------------------------------------- behaviour
    @property
    def active(self) -> str | None:
        """Value of the active link (set from Python or by a click)."""
        return self._active

    @active.setter
    def active(self, value: str | None) -> None:
        if value is not None and value not in self._links:
            raise ValidationError(f"Sidebar.active: {value!r} is not a link")
        self._active = value
        self._apply_active()

    @property
    def section(self) -> str | None:
        """Selected section of a ``segmented``/``double`` sidebar."""
        return self._section

    @section.setter
    def section(self, value: str) -> None:
        if value not in self._views:
            raise ValidationError("Sidebar.section: not a section")
        self._pick_section(value)

    @property
    def query(self) -> str:
        """The current filter text of a ``search`` sidebar."""
        return self._query

    @query.setter
    def query(self, value: str) -> None:
        if self.search_input is None:
            raise ValidationError("Sidebar.query: this sidebar has no search box")
        self.search_input.value = _text(value, "Sidebar.query", limit=100, empty=True)
        self._query = value
        self._apply_filter()

    def link(self, value: str) -> Any:
        """The inner NavLink / rail ActionIcon of link ``value``."""
        try:
            return self._links[value]
        except KeyError:
            raise ValidationError(f"Sidebar has no link {value!r}") from None

    def group(self, value: str) -> Any:
        """The collapsible NavLink group ``value``."""
        try:
            return self._groups[value]
        except KeyError:
            raise ValidationError(f"Sidebar has no group {value!r}") from None

    def _go(self, value: str) -> None:
        prev, self._active = self._active, value
        self._apply_active()
        _emit(self, "navigate", NavigateEvent, value=value, previous=prev, section=self._section)

    def _pick_section(self, value: str) -> None:
        self._section = value
        self._apply_section()
        if self.segments is not None and self.segments.value != value:
            self.segments.update(value=value)

    def _on_segment(self, ev: Any) -> None:
        if isinstance(ev.value, str) and ev.value in self._views:
            self._section = ev.value
            self._apply_section()

    def _on_query(self, ev: Any) -> None:
        self._query = ev.value if isinstance(ev.value, str) else ""
        self._apply_filter()

    def _apply_active(self) -> None:
        for v, comp in self._links.items():
            on = v == self._active
            if isinstance(comp, ActionIcon):
                comp.update(variant=("filled" if self._colored else "light") if on else "subtle")
            else:
                comp.update(active=on)
        for gv, grp in self._groups.items():
            if self._active is not None and self._parent_of.get(self._active) == gv:
                grp.update(opened=True)

    def _apply_section(self) -> None:
        for v, comps in self._views.items():
            for c in comps:
                c.update(visible=(v == self._section))
        for v, btn in self._rail_buttons.items():
            btn.update(variant="filled" if v == self._section else "subtle")

    def _apply_filter(self) -> None:
        q = self._query.strip().casefold()
        shown: dict[str, bool] = {}
        for v, comp in self._links.items():
            ok = not q or q in self._labels[v].casefold()
            shown[v] = ok
            comp.update(visible=ok)
        for gv, grp in self._groups.items():
            kids = [k for k, p in self._parent_of.items() if p == gv]
            own = not q or q in self._labels[gv].casefold()
            grp.update(visible=own or any(shown.get(k) for k in kids))


# =================================================================== UserMenu
@dataclass(frozen=True)
class UserAction:
    """One entry of a ``UserMenu``: ``danger`` colours it red,
    ``section`` starts a labelled group, ``divider_before`` adds a divider."""

    value: str
    label: str
    icon: str | None = None
    danger: bool = False
    divider_before: bool = False
    section: str | None = None

    def __post_init__(self) -> None:
        w = f"UserAction({self.value!r})"
        _value(self.value, w)
        _text(self.label, f"{w}.label")
        _icon(self.icon, f"{w}.icon")
        _flag(self.danger, f"{w}.danger")
        _flag(self.divider_before, f"{w}.divider_before")
        _opt_text(self.section, f"{w}.section")


class UserMenu(_Local, Group):
    """Avatar and name; ``variant="button"`` is a clickable identity
    (``click``), ``variant="menu"`` opens a dropdown of ``actions`` and raises
    ``select`` (``ValueEvent`` with the action value)::

        ui.blocks.UserMenu("Ada Lovelace", email="ada@example.com",
                           actions=[ui.blocks.UserAction("out", "Sign out", danger=True)],
                           on_select=lambda e: print(e.value))
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "click": EventSpec("click", "ValueEvent"),
        "select": EventSpec("select", "ValueEvent"),
    }

    def __init__(
        self,
        name: str,
        *,
        email: str | None = None,
        image: str | None = None,
        variant: Literal["button", "menu"] = "menu",
        actions: Iterable[UserAction | Mapping[str, Any]] = (),
        with_chevron: bool = True,
        on_click: Handler[ValueEvent] | None = None,
        on_select: Handler[ValueEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in ("button", "menu"):
            raise ValidationError("UserMenu: variant must be 'button' or 'menu'")
        _text(name, "UserMenu.name")
        _opt_text(email, "UserMenu.email")
        _opt_text(image, "UserMenu.image")
        acts = [
            _coerce(UserAction, a, "UserMenu.actions")
            for a in _seq(actions, "UserMenu.actions", limit=50)
        ]
        _unique([a.value for a in acts], "UserMenu.actions")
        if variant == "button" and acts:
            raise ValidationError("UserMenu(button): actions need variant='menu'")
        if variant == "menu" and not acts:
            raise ValidationError("UserMenu(menu): needs at least one action")
        if on_select is not None and variant != "menu":
            raise ValidationError("UserMenu: on_select needs variant='menu'")
        if on_click is not None and variant != "button":
            raise ValidationError("UserMenu: on_click needs variant='button'")
        super().__init__(
            gap="xs",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self.variant = variant
        self.user_name = name
        self.menu: Menu | None = None
        with self:
            btn = self._identity(name, email, image, with_chevron)
            self.button = btn
            if variant == "button":
                btn.on("click", self._clicked)
            else:
                with Menu(target=btn, position="bottom-end", width=220) as menu:
                    last: str | None = None
                    for a in acts:
                        if a.section is not None and a.section != last:
                            MenuItem(label=a.section, item_type="label")
                        elif a.divider_before:
                            MenuItem(item_type="divider")
                        last = a.section
                        MenuItem(
                            label=a.label,
                            color="red" if a.danger else UNSET,
                            left_section=_Icon(a.icon, size=14) if a.icon else None,
                            on_click=partial(_emit, self, "select", ValueEvent, value=a.value),
                        )
                self.menu = cast("Menu", menu)
        _hook(self, {"click": on_click, "select": on_select})

    @staticmethod
    def _identity(name: str, email: str | None, image: str | None, chevron: bool) -> UnstyledButton:
        with UnstyledButton(aria_label=name) as btn, Group(gap="sm", wrap="nowrap"):
            Avatar(src=image if image else UNSET, name=name, radius="xl")
            with Stack(gap=0):
                Text(name, size="sm", fw=500)
                if email:
                    Text(email, size="xs", dimmed=True)
            if chevron:
                _Icon("chevron-right", size=14)
        return cast("UnstyledButton", btn)

    def _clicked(self) -> None:
        _emit(self, "click", ValueEvent, value=None)


# ============================================================== LanguagePicker
@dataclass(frozen=True)
class Language:
    """A locale offered by ``LanguagePicker`` (``flag`` is short text/emoji)."""

    code: str
    label: str
    flag: str | None = None

    def __post_init__(self) -> None:
        _value(self.code, f"Language({self.code!r})")
        _text(self.label, "Language.label", limit=80)
        if self.flag is not None:
            _text(self.flag, "Language.flag", limit=8)


class LanguagePicker(_Local, Group):
    """Menu button of languages; emits ``change`` (``ChangeEvent[str]``) with the
    selected locale code. ``value`` is settable from Python::

        picker = ui.blocks.LanguagePicker(["en", ui.blocks.Language("de", "Deutsch", "DE")], "en")
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {"change": EventSpec("change", "ChangeEvent")}

    def __init__(
        self,
        languages: Iterable[Language | Mapping[str, Any] | str],
        value: str | None = None,
        *,
        on_change: Handler[ChangeEvent[str]] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = "Language",
    ) -> None:
        langs = [
            Language(x, x.upper()) if isinstance(x, str) else _coerce(Language, x, "LanguagePicker")
            for x in _seq(languages, "LanguagePicker.languages", limit=100)
        ]
        if not langs:
            raise ValidationError("LanguagePicker: at least one language")
        _unique([lang.code for lang in langs], "LanguagePicker.languages")
        langs_by_code = {lang.code: lang for lang in langs}
        cur = value if value is not None else langs[0].code
        if cur not in langs_by_code:
            raise ValidationError("LanguagePicker.value: not one of the languages")
        super().__init__(
            gap=0, visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self.languages = langs_by_code
        self._value = cur
        self.items: dict[str, MenuItem] = {}
        with self:
            with UnstyledButton(aria_label="Choose language") as btn, Group(gap=6, wrap="nowrap"):
                self._flag = Text(self._flag_text(cur) or " ")
                self._label = Text(langs_by_code[cur].label, size="sm")
                _Icon("chevron-down", size=14)
            self.button = btn
            with Menu(target=btn, position="bottom-start") as menu:
                for lang in langs:
                    self.items[lang.code] = MenuItem(
                        label=f"{self._flag_text(lang.code)} {lang.label}".strip(),
                        on_click=partial(self._pick, lang.code),
                    )
            self.menu = menu
        if on_change is not None:
            self.on("change", on_change)

    def _flag_text(self, code: str) -> str:
        return self.languages[code].flag or ""

    @property
    def value(self) -> str:
        """Selected locale code."""
        return self._value

    @value.setter
    def value(self, code: str) -> None:
        if code not in self.languages:
            raise ValidationError("LanguagePicker.value: not one of the languages")
        self._value = code
        self._flag.update(text=self._flag_text(code) or " ")
        self._label.update(text=self.languages[code].label)

    def _pick(self, code: str) -> None:
        prev = self._value
        if code == prev:
            return
        self.value = code
        _emit(self, "change", ChangeEvent, value=code, previous=prev)


# ================================================================ SettingsPanel
SettingKind = Literal["switch", "checkbox", "select"]


def _option_of(o: Any, where: str) -> Option:
    if isinstance(o, str):
        return cast("Option", {"value": _text(o, where), "label": o})
    if isinstance(o, Mapping):
        m = cast("Mapping[str, Any]", o)
        if set(m) - {"value", "label"}:
            raise ValidationError(f"{where}: options take value and label only")
        v = _text(m.get("value"), where)
        return cast("Option", {"value": v, "label": _text(m.get("label", v), where)})
    raise ValidationError(f"{where}: option must be a string or mapping")


@dataclass(frozen=True)
class SettingSpec:
    """One setting: ``switch``/``checkbox`` are booleans, ``select`` picks one
    of ``options``. ``on_label``/``off_label`` label a switch's states."""

    key: str
    label: str
    description: str | None = None
    kind: SettingKind = "switch"
    options: Sequence[str | Mapping[str, Any]] = ()
    default: bool | str | None = None
    on_label: str | None = None
    off_label: str | None = None

    def __post_init__(self) -> None:
        w = f"SettingSpec({self.key!r})"
        if not isinstance(self.key, str) or not _KEY_RE.fullmatch(self.key):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"{w}: key must match {_KEY_RE.pattern}")
        _text(self.label, f"{w}.label")
        _opt_text(self.description, f"{w}.description")
        if self.kind not in ("switch", "checkbox", "select"):
            raise ValidationError(f"{w}: kind must be switch, checkbox or select")
        opts = [_option_of(o, w) for o in _seq(self.options, f"{w}.options", limit=100)]
        default: Any
        if self.kind == "select":
            if not opts:
                raise ValidationError(f"{w}: a select needs options")
            _unique([o["value"] for o in opts], w)
            default = self.default if self.default is not None else opts[0]["value"]
            if default not in {o["value"] for o in opts}:
                raise ValidationError(f"{w}: default is not one of the options")
        else:
            if opts:
                raise ValidationError(f"{w}: only a select takes options")
            default = False if self.default is None else self.default
            if not isinstance(default, bool):
                raise ValidationError(f"{w}: default must be a boolean")
        for n in ("on_label", "off_label"):
            if getattr(self, n) is not None:
                if self.kind != "switch":
                    raise ValidationError(f"{w}: {n} is for switches")
                _text(getattr(self, n), f"{w}.{n}", limit=12)
        object.__setattr__(self, "options", tuple(opts))
        object.__setattr__(self, "default", default)


class SettingsPanel(_Local, Paper):
    """Card of labelled switches, checkboxes and selects that commit as one
    settings snapshot.

    ``variant="switches"`` is a titled card of toggle rows with descriptions;
    ``variant="custom-switch"`` shows large switches with their on/off labels.
    Every change raises ``change`` (``SettingsEvent``: whole ``values``,
    ``previous``, ``changed`` keys); with ``apply_label`` the panel also has an
    apply button that raises ``apply`` with the same snapshot::

        panel = ui.blocks.SettingsPanel(
            [ui.blocks.SettingSpec("emails", "Emails", "Product news"), ...],
            title="Notifications", on_change=lambda e: save(e.values),
        )
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "change": EventSpec("change", "SettingsEvent"),
        "apply": EventSpec("apply", "SettingsEvent"),
    }

    def __init__(
        self,
        settings: Iterable[SettingSpec | Mapping[str, Any]],
        *,
        variant: Literal["switches", "custom-switch"] = "switches",
        title: str | None = None,
        description: str | None = None,
        value: Mapping[str, Any] | None = None,
        apply_label: str | None = None,
        on_change: Handler[SettingsEvent] | None = None,
        on_apply: Handler[SettingsEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = "Settings",
    ) -> None:
        if variant not in ("switches", "custom-switch"):
            raise ValidationError("SettingsPanel: variant must be switches or custom-switch")
        specs = [
            _coerce(SettingSpec, s, "SettingsPanel")
            for s in _seq(settings, "SettingsPanel", limit=64)
        ]
        if not specs:
            raise ValidationError("SettingsPanel: at least one setting")
        _unique([s.key for s in specs], "SettingsPanel")
        _opt_text(title, "SettingsPanel.title")
        _opt_text(description, "SettingsPanel.description")
        if variant == "custom-switch" and any(s.kind != "switch" for s in specs):
            raise ValidationError("SettingsPanel(custom-switch): switches only")
        if apply_label is not None:
            _text(apply_label, "SettingsPanel.apply_label", limit=60)
        if on_apply is not None and apply_label is None:
            raise ValidationError("SettingsPanel: on_apply needs apply_label")
        super().__init__(
            with_border=True,
            p="md",
            radius="md",
            component="section",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self.variant = variant
        self.specs = {s.key: s for s in specs}
        self._inputs: dict[str, Any] = {}
        self._last: dict[str, Any] = {}
        self.apply_button: Button | None = None
        with self, Stack(gap="sm"):
            if title:
                Text(title, fw=600)
            if description:
                Text(description, size="sm", dimmed=True)
            for s in specs:
                self._row(s)
            if apply_label:
                self.apply_button = Button(apply_label, on_click=self._apply)
        _hook(self, {"change": on_change, "apply": on_apply})
        if value:
            self.set_values(value, notify=False)
        self._last = self.values

    def _row(self, s: SettingSpec) -> None:
        custom = self.variant == "custom-switch"
        if s.kind == "select":
            self._inputs[s.key] = Select(
                label=s.label,
                description=s.description or UNSET,
                data=cast("list[Option]", list(s.options)),
                value=cast("str", s.default),
                allow_deselect=False,
                on_change=self._changed,
            )
            return
        with Group(justify="space-between", wrap="nowrap", align="center"):
            if not custom or s.description:
                with Stack(gap=0):
                    Text(s.label, size="sm", fw=500)
                    if s.description:
                        Text(s.description, size="xs", dimmed=True)
            if s.kind == "switch":
                self._inputs[s.key] = Switch(
                    checked=bool(s.default),
                    aria_label=s.label,
                    on_label=s.on_label or ("ON" if custom else UNSET),
                    off_label=s.off_label or ("OFF" if custom else UNSET),
                    size="lg" if custom else "md",
                    with_thumb_indicator=custom,
                    label=s.label if custom and not s.description else UNSET,
                    on_change=self._changed,
                )
            else:
                self._inputs[s.key] = Checkbox(
                    checked=bool(s.default), aria_label=s.label, on_change=self._changed
                )

    def input(self, key: str) -> Any:
        """The inner input of setting ``key``."""
        try:
            return self._inputs[key]
        except KeyError:
            raise ValidationError(f"SettingsPanel has no setting {key!r}") from None

    @property
    def values(self) -> dict[str, Any]:
        """The typed snapshot: ``bool`` for switches/checkboxes, ``str`` for selects."""
        out: dict[str, Any] = {}
        for k, s in self.specs.items():
            comp = self._inputs[k]
            if s.kind == "select":
                v = comp.value
                out[k] = v if isinstance(v, str) else s.default
            else:
                out[k] = bool(comp.checked)
        return out

    def set_values(self, values: Mapping[str, Any], *, notify: bool = True) -> None:
        """Change settings from Python (unknown keys and wrong types are rejected)."""
        for k, v in values.items():
            s = self.specs.get(k)
            if s is None:
                raise ValidationError(f"SettingsPanel has no setting {k!r}")
            if s.kind == "select":
                if v not in {cast("Mapping[str, str]", o)["value"] for o in s.options}:
                    raise ValidationError(f"SettingsPanel.{k}: not one of the options")
            elif not isinstance(v, bool):
                raise ValidationError(f"SettingsPanel.{k}: expected a boolean")
        for k, v in values.items():
            self._inputs[k].update(
                **({"value": v} if self.specs[k].kind == "select" else {"checked": v})
            )
        if notify:
            self._changed()
        else:
            self._last = self.values

    def _changed(self) -> None:
        now = self.values
        prev, self._last = self._last, now
        if now == prev:
            return
        keys = tuple(sorted(k for k in now if now[k] != prev.get(k)))
        _emit(self, "change", SettingsEvent, values=now, previous=prev, changed=keys)

    def _apply(self) -> None:
        now = self.values
        _emit(self, "apply", SettingsEvent, values=now, previous=dict(now), changed=())


# =================================================================== InputBlock
@dataclass
class _Requirement:
    pattern: re.Pattern[str]
    label: str


DEFAULT_REQUIREMENTS: tuple[tuple[str, str], ...] = (
    (r"[0-9]", "Includes number"),
    (r"[a-z]", "Includes lowercase letter"),
    (r"[A-Z]", "Includes uppercase letter"),
    (r"[^A-Za-z0-9]", "Includes special symbol"),
)


class InputBlock(_Local, Stack):
    """Single-field input patterns; ``variant`` selects the pattern.

    ``value`` is the field text (the amount for ``currency``). ``change`` is a
    ``ChangeEvent[str]``; ``submit`` (``ValueEvent``, ``with-button`` variant:
    button click or Enter) and ``forgot`` (``forgot-password`` link) are the
    other events.

    * ``autocomplete-loading``: ``provider(query) -> list[str]`` (sync or
      async) fills the suggestions; ``loading`` shows the Loader meanwhile.
    * ``contained``: the input inside a filled (theme hover colour) container.
    * ``currency``: amount plus ``currencies`` select; ``currency`` and
      ``amount`` (``Decimal`` or None) are typed.
    * ``floating-label``: the label sits inside the field until it is focused
      or filled, then moves above it (driven from Python).
    * ``forgot-password``: password field with a *Forgot* link in the label row.
    * ``tooltip``: password field whose tooltip lists unmet ``requirements``
      while focused.
    * ``validation``: ``validator(text) -> error | None`` decides ``error``
      and ``valid`` (server-authoritative).
    * ``with-button``: text field with a submit icon button.
    * ``password-strength``: popover with a strength bar and a checklist of
      ``requirements`` (``(regex, label)`` pairs plus ``min_length``);
      ``strength`` is 0-100.
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "change": EventSpec("change", "ChangeEvent"),
        "submit": EventSpec("submit", "ValueEvent"),
        "forgot": EventSpec("forgot", "Event"),
    }

    def __init__(
        self,
        variant: str,
        *,
        label: str | None = None,
        description: str | None = None,
        placeholder: str | None = None,
        value: str = "",
        provider: Callable[[str], Sequence[str] | Awaitable[Sequence[str]]] | None = None,
        currencies: Sequence[str] = ("USD", "EUR", "GBP"),
        currency: str | None = None,
        validator: Callable[[str], str | None] | None = None,
        requirements: Sequence[tuple[str, str]] = DEFAULT_REQUIREMENTS,
        min_length: int = 6,
        forgot_label: str = "Forgot password?",
        button_icon: str = "arrow-right",
        on_change: Handler[ChangeEvent[str]] | None = None,
        on_submit: Handler[ValueEvent] | None = None,
        on_forgot: Handler[Event] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in _INPUT_VARIANTS:
            raise ValidationError(f"InputBlock: variant must be one of {list(_INPUT_VARIANTS)}")
        _opt_text(label, "InputBlock.label")
        _opt_text(description, "InputBlock.description")
        _opt_text(placeholder, "InputBlock.placeholder")
        _text(value, "InputBlock.value", limit=1000, empty=True)
        _icon(button_icon, "InputBlock.button_icon")
        _text(forgot_label, "InputBlock.forgot_label", limit=60)
        only: dict[str, tuple[Any, str]] = {
            "provider": (provider, "autocomplete-loading"),
            "validator": (validator, "validation"),
            "on_submit": (on_submit, "with-button"),
            "on_forgot": (on_forgot, "forgot-password"),
        }
        for n, (v, want) in only.items():
            if v is not None and variant != want:
                raise ValidationError(f"InputBlock: {n} is for variant {want!r}")
        if variant == "autocomplete-loading" and provider is None:
            raise ValidationError("InputBlock(autocomplete-loading): needs a provider")
        if variant == "validation" and validator is None:
            raise ValidationError("InputBlock(validation): needs a validator")
        cur_list = [
            _text(c, "InputBlock.currencies", limit=8)
            for c in _seq(currencies, "InputBlock.currencies", limit=50)
        ]
        if variant == "currency":
            if not cur_list:
                raise ValidationError("InputBlock(currency): needs currencies")
            _unique(cur_list, "InputBlock.currencies")
            if currency is not None and currency not in cur_list:
                raise ValidationError("InputBlock.currency: not one of the currencies")
        elif currency is not None:
            raise ValidationError("InputBlock: currency is for variant 'currency'")
        if (
            not isinstance(min_length, int)  # pyright: ignore[reportUnnecessaryIsInstance]
            or isinstance(min_length, bool)
            or not 0 <= min_length <= 128
        ):
            raise ValidationError("InputBlock.min_length: 0..128")
        reqs: list[_Requirement] = []
        if variant in ("password-strength", "tooltip"):
            for pair in _seq(requirements, "InputBlock.requirements", limit=12):
                if not (isinstance(pair, (tuple, list)) and len(cast("Sequence[Any]", pair)) == 2):
                    raise ValidationError("InputBlock.requirements: (regex, label) pairs")
                rx, lab = cast("Sequence[str]", pair)
                try:
                    reqs.append(
                        _Requirement(re.compile(_text(rx, "regex", limit=100)), _text(lab, "label"))
                    )
                except re.error as err:
                    raise ValidationError(f"InputBlock.requirements: bad regex ({err})") from None
            if min_length:
                reqs.append(
                    _Requirement(
                        re.compile(f"^.{{{min_length},}}$", re.DOTALL),
                        f"At least {min_length} characters",
                    )
                )
        super().__init__(
            gap=4, visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self.variant = variant
        self._provider = provider
        self._validator = validator
        self._reqs = reqs
        self._focused = False
        self._seq_no = 0
        self._loading = False
        self._error: str | None = None
        self._float_text = label or placeholder or ""
        self._rows: list[tuple[Icon, Text]] = []
        self.currencies = tuple(cur_list)
        self.field: Any = None
        self.currency_select: NativeSelect | None = None
        self.button: ActionIcon | None = None
        self.loader: Loader | None = None
        self.popover: Popover | None = None
        self.tooltip: Tooltip | None = None
        self.progress: Progress | None = None
        self.forgot_link: Anchor | None = None
        p = _Params(
            label=label,
            description=description,
            placeholder=placeholder,
            value=value,
            currency=currency,
            forgot_label=forgot_label,
            icon=button_icon,
        )
        with self:
            getattr(self, "_build_" + variant.replace("-", "_"))(p)
        _hook(self, {"change": on_change, "submit": on_submit, "forgot": on_forgot})
        if variant == "validation":
            self._validate(value)
        if variant in ("password-strength", "tooltip"):
            self._refresh_requirements(value)

    # ---------------------------------------------------------- variants
    @staticmethod
    def _kw(p: _Params, placeholder: str | None = None) -> dict[str, Any]:
        ph = placeholder if placeholder is not None else p.placeholder
        return {
            "label": p.label if p.label else UNSET,
            "description": p.description if p.description else UNSET,
            "placeholder": ph if ph else UNSET,
        }

    def _build_autocomplete_loading(self, p: _Params) -> None:
        self.loader = Loader(size="xs", visible=False)
        self.field = Autocomplete(
            **self._kw(p),
            value=p.value,
            data=[],
            debounce=250,
            right_section=self.loader,
            on_change=self._provider_handler(),
        )

    def _build_contained(self, p: _Params) -> None:
        with Paper(bg="var(--mantine-color-default-hover)", p="md", radius="md"):
            self.field = TextInput(
                **self._kw(p), value=p.value, debounce=150, on_change=self._on_text
            )

    def _build_currency(self, p: _Params) -> None:
        self.currency_select = NativeSelect(
            data=cast("list[Option]", [{"value": c, "label": c} for c in self.currencies]),
            value=p.currency or self.currencies[0],
            aria_label="Currency",
            size="xs",
            on_change=self._on_currency,
        )
        self.field = TextInput(
            **self._kw(p, p.placeholder or "0.00"),
            value=p.value,
            debounce=150,
            right_section=self.currency_select,
            on_change=self._on_amount,
        )

    def _build_floating_label(self, p: _Params) -> None:
        self.field = TextInput(
            description=p.description if p.description else UNSET,
            value=p.value,
            debounce=150,
            placeholder=self._float_text or UNSET,
            aria_label=self._float_text or UNSET,
            on_change=self._on_floating,
            on_focus=self._on_float_focus,
            on_blur=self._on_float_blur,
        )
        self._float()

    def _build_forgot_password(self, p: _Params) -> None:
        with Group(justify="space-between"):
            if p.label:
                Text(p.label, size="sm", fw=500)
            self.forgot_link = Anchor(p.forgot_label, size="xs", on_click=self._forgot)
        self.field = PasswordInput(
            description=p.description if p.description else UNSET,
            placeholder=p.placeholder if p.placeholder else UNSET,
            value=p.value,
            debounce=150,
            aria_label=p.label if p.label else "Password",
            on_change=self._on_text,
        )

    def _build_tooltip(self, p: _Params) -> None:
        with Tooltip(
            label=self._missing_text(p.value), opened=False, position="right", with_arrow=True
        ) as tip:
            self.field = PasswordInput(
                **self._kw(p),
                value=p.value,
                debounce=150,
                on_change=self._on_tip_change,
                on_focus=self._on_focus,
                on_blur=self._on_blur,
            )
        self.tooltip = cast("Tooltip", tip)

    def _build_validation(self, p: _Params) -> None:
        self.field = TextInput(
            **self._kw(p), value=p.value, debounce=150, on_change=self._on_validated
        )

    def _build_with_button(self, p: _Params) -> None:
        self.button = ActionIcon(
            icon=cast("Any", p.icon), variant="filled", aria_label="Submit", on_click=self._submit
        )
        self.field = TextInput(
            **self._kw(p),
            value=p.value,
            debounce=150,
            right_section=self.button,
            on_change=self._on_text,
            on_enter=self._submit,
        )

    def _build_password_strength(self, p: _Params) -> None:
        self.field = PasswordInput(
            **self._kw(p),
            value=p.value,
            debounce=150,
            on_change=self._on_strength,
            on_focus=self._on_focus,
            on_blur=self._on_blur,
        )
        with Popover(
            target=self.field,
            opened=False,
            position="bottom",
            width="target",
            with_arrow=True,
            trap_focus=False,
        ) as pop:
            with Stack(gap="xs"):
                self.progress = Progress(value=0, size="sm", color="red")
                for r in self._reqs:
                    with Group(gap=6, wrap="nowrap"):
                        ic = _Icon("x", size=14, color="red")
                        tx = Text(r.label, size="sm", c="red")
                    self._rows.append((ic, tx))
        self.popover = cast("Popover", pop)

    # ----------------------------------------------------------- state
    @property
    def value(self) -> str:
        """The field text (the amount for ``currency``)."""
        v = self.field.value
        return v if isinstance(v, str) else ""

    @value.setter
    def value(self, text: str) -> None:
        _text(text, "InputBlock.value", limit=1000, empty=True)
        self.field.value = text
        if self.variant == "validation":
            self._validate(text)
        elif self.variant in ("password-strength", "tooltip"):
            self._refresh_requirements(text)
        elif self.variant == "floating-label":
            self._float()

    @property
    def error(self) -> str | None:
        """The validation error of a ``validation`` input (None when fine)."""
        return self._error

    @property
    def valid(self) -> bool:
        """``validation``: non-empty and accepted by the validator."""
        return self.variant == "validation" and bool(self.value) and self._error is None

    @property
    def currency(self) -> str | None:
        """Selected currency of a ``currency`` input."""
        return None if self.currency_select is None else str(self.currency_select.value)

    @currency.setter
    def currency(self, code: str) -> None:
        if self.currency_select is None or code not in self.currencies:
            raise ValidationError("InputBlock.currency: not one of the currencies")
        self.currency_select.value = code

    @property
    def amount(self) -> Decimal | None:
        """The parsed amount of a ``currency`` input (None when empty/invalid)."""
        try:
            d = Decimal(self.value.strip().replace(",", ""))
        except InvalidOperation:
            return None
        return d if d.is_finite() else None

    @property
    def loading(self) -> bool:
        """``autocomplete-loading``: whether suggestions are being fetched."""
        return self._loading

    @property
    def options(self) -> list[str]:
        """``autocomplete-loading``: the current suggestions."""
        data: Sequence[Any] = (
            cast("Sequence[Any]", self.field.data or [])
            if self.variant == "autocomplete-loading"
            else []
        )
        return [
            str(cast("Mapping[str, Any]", o)["value"]) if isinstance(o, Mapping) else str(o)
            for o in data
        ]

    @property
    def strength(self) -> int:
        """Share of met requirements, 0-100 (password variants)."""
        if not self._reqs:
            return 0
        met = sum(1 for r in self._reqs if r.pattern.search(self.value))
        return round(100 * met / len(self._reqs))

    # ---------------------------------------------------------- handlers
    def _fire_change(self, ev: Any) -> None:
        _emit(self, "change", ChangeEvent, value=self.value, previous=ev.previous)

    def _on_text(self, ev: Any) -> None:
        self._fire_change(ev)

    def _on_amount(self, ev: Any) -> None:
        text = self.value.strip()
        self.field.update(error="" if not text or self.amount is not None else "Enter a number")
        self._fire_change(ev)

    def _on_currency(self, ev: Any) -> None:
        _emit(self, "change", ChangeEvent, value=self.value, previous=self.value)

    def _on_validated(self, ev: Any) -> None:
        self._validate(self.value)
        self._fire_change(ev)

    def _validate(self, text: str) -> None:
        assert self._validator is not None
        err = self._validator(text) if text else None
        if err is not None and not isinstance(err, str):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("InputBlock.validator must return an error text or None")
        self._error = err or None
        self.field.update(error=self._error or "")

    def _provider_handler(self) -> Callable[..., Any]:
        provider = self._provider
        assert provider is not None

        def start(text: str) -> int:
            self._seq_no += 1
            self._set_loading(bool(text))
            if not text:
                self.field.update(data=[])
            return self._seq_no

        def finish(n: int, found: Any) -> None:
            if n != self._seq_no:
                return  # a newer query superseded this answer
            data = [str(x)[:_MAX_TEXT] for x in list(cast("Iterable[Any]", found))[:50]]
            self.field.update(data=data)
            self._set_loading(False)

        if inspect.iscoroutinefunction(provider):

            async def run_async(ev: Any) -> None:
                text = ev.value if isinstance(ev.value, str) else ""
                n = start(text)
                self._fire_change(ev)
                if text:
                    try:
                        finish(n, await cast("Awaitable[Any]", provider(text)))
                    except Exception:
                        self._set_loading(False)
                        raise

            return run_async

        def run_sync(ev: Any) -> None:
            text = ev.value if isinstance(ev.value, str) else ""
            n = start(text)
            self._fire_change(ev)
            if text:
                try:
                    finish(n, provider(text))
                except Exception:
                    self._set_loading(False)
                    raise

        return run_sync

    def _set_loading(self, on: bool) -> None:
        self._loading = on
        if self.loader is not None:
            self.loader.update(visible=on)

    def _float(self) -> None:
        up = self._focused or bool(self.value)
        self.field.update(
            label=self._float_text if up and self._float_text else UNSET,
            placeholder=UNSET if up or not self._float_text else self._float_text,
        )

    def _on_floating(self, ev: Any) -> None:
        self._float()
        self._fire_change(ev)

    def _on_float_focus(self) -> None:
        self._focused = True
        self._float()

    def _on_float_blur(self) -> None:
        self._focused = False
        self._float()

    def _forgot(self) -> None:
        _emit(self, "forgot", Event)

    def _submit(self) -> None:
        _emit(self, "submit", ValueEvent, value=self.value)

    def _missing_text(self, text: str) -> str:
        miss = [r.label for r in self._reqs if not r.pattern.search(text)]
        return "Requirements met" if not miss else "Missing: " + ", ".join(miss)

    def _refresh_requirements(self, text: str) -> None:
        if self.tooltip is not None:
            self.tooltip.update(label=self._missing_text(text))
        if self.progress is not None:
            s = self.strength
            self.progress.update(
                value=s, color="red" if s < 50 else "yellow" if s < 100 else "teal"
            )
            for r, (ic, tx) in zip(self._reqs, self._rows, strict=True):
                ok = bool(r.pattern.search(text))
                ic.update(name="check" if ok else "x", color="teal" if ok else "red")
                tx.update(c="teal" if ok else "red")

    def _on_strength(self, ev: Any) -> None:
        self._refresh_requirements(self.value)
        self._fire_change(ev)

    def _on_tip_change(self, ev: Any) -> None:
        self._refresh_requirements(self.value)
        self._tip_visibility()
        self._fire_change(ev)

    def _on_focus(self) -> None:
        self._focused = True
        if self.popover is not None:
            self.popover.update(opened=True)
        self._tip_visibility()

    def _on_blur(self) -> None:
        self._focused = False
        if self.popover is not None:
            self.popover.update(opened=False)
        self._tip_visibility()

    def _tip_visibility(self) -> None:
        if self.tooltip is not None:
            unmet = any(not r.pattern.search(self.value) for r in self._reqs)
            self.tooltip.update(opened=self._focused and unmet)


@dataclass
class _Params:
    label: str | None
    description: str | None
    placeholder: str | None
    value: str
    currency: str | None
    forgot_label: str
    icon: str


# ================================================================ LabeledSlider
_SLIDER_VARIANTS = ("hover", "icon", "input", "label", "marks", "white")


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _mark(m: Any, lo: float, hi: float) -> dict[str, Any]:
    v: Any
    lab: Any
    if isinstance(m, Mapping):
        mm = cast("Mapping[str, Any]", m)
        v, lab = mm.get("value"), mm.get("label")
    elif isinstance(m, (tuple, list)) and len(cast("Sequence[Any]", m)) == 2:
        v, lab = cast("Sequence[Any]", m)[0], cast("Sequence[Any]", m)[1]
    else:
        v, lab = cast("Any", m), None
    if not _is_num(v) or not lo <= v <= hi:
        raise ValidationError("LabeledSlider.marks: values must be numbers inside [min, max]")
    out: dict[str, Any] = {"value": v}
    if lab is not None:
        out["label"] = _text(lab, "LabeledSlider.marks label", limit=40)
    return out


def _num(v: Any, lo: float, hi: float) -> float:
    if not _is_num(v):
        raise ValidationError("LabeledSlider.value: expected finite numbers")
    if not lo <= v <= hi:
        raise ValidationError(f"LabeledSlider.value: {v} outside [{lo}, {hi}]")
    return float(v)


class LabeledSlider(_Local, Stack):
    """Slider / RangeSlider presets. ``value`` is a number (``range=False``) or a
    ``(low, high)`` pair (``range=True``).

    Variants: ``hover`` (label only while hovering/dragging, small thumb),
    ``icon`` (an ``icon`` beside a larger-thumb slider), ``input`` (a NumberInput
    kept in sync with a thin slider, single value only), ``label`` (labels always
    visible), ``marks`` (``marks`` on the track), ``white`` (light grey thumb and
    bar). ``change`` raises with the committed value (``ChangeEvent``) and
    ``change_end`` when the thumb is released.
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "change": EventSpec("change", "ChangeEvent"),
        "change_end": EventSpec("change_end", "ChangeEvent"),
    }

    def __init__(
        self,
        variant: str = "label",
        *,
        value: float | Sequence[float] | None = None,
        minimum: float = 0,
        maximum: float = 100,
        step: float = 1,
        range: bool = False,
        label: str | None = None,
        icon: str | None = None,
        marks: Sequence[float | tuple[float, str] | Mapping[str, Any]] = (),
        color: str | None = None,
        on_change: Handler[ChangeEvent[Any]] | None = None,
        on_change_end: Handler[ChangeEvent[Any]] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in _SLIDER_VARIANTS:
            raise ValidationError(f"LabeledSlider: variant must be one of {list(_SLIDER_VARIANTS)}")
        for n, v in (("minimum", minimum), ("maximum", maximum), ("step", step)):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):  # pyright: ignore[reportUnnecessaryIsInstance]
                raise ValidationError(f"LabeledSlider.{n}: expected a finite number")
        if not minimum < maximum or step <= 0:
            raise ValidationError("LabeledSlider: need minimum < maximum and step > 0")
        _flag(range, "LabeledSlider.range")
        _opt_text(label, "LabeledSlider.label")
        _icon(icon, "LabeledSlider.icon")
        if color is not None:
            _text(color, "LabeledSlider.color", limit=40)
        if variant == "input" and range:
            raise ValidationError("LabeledSlider(input): single value only")
        if variant == "icon" and icon is None:
            raise ValidationError("LabeledSlider(icon): needs an icon")
        if icon is not None and variant != "icon":
            raise ValidationError("LabeledSlider: icon is for variant 'icon'")
        mk = [_mark(m, minimum, maximum) for m in _seq(marks, "LabeledSlider.marks", limit=50)]
        if variant == "marks" and not mk:
            raise ValidationError("LabeledSlider(marks): needs marks")
        if mk and variant != "marks":
            raise ValidationError("LabeledSlider: marks are for variant 'marks'")
        init: float | tuple[float, float]
        raw = value if value is not None else ((minimum, maximum) if range else minimum)
        if range:
            if (
                isinstance(raw, (str, bytes))
                or not isinstance(raw, Sequence)
                or len(cast("Sequence[Any]", raw)) != 2
            ):
                raise ValidationError("LabeledSlider.value: expected a (low, high) pair")
            pair = cast("Sequence[Any]", raw)
            init = (_num(pair[0], minimum, maximum), _num(pair[1], minimum, maximum))
            if init[0] > init[1]:
                raise ValidationError("LabeledSlider.value: low must not exceed high")
        else:
            init = _num(raw, minimum, maximum)
        super().__init__(
            gap="xs", visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self.variant = variant
        self.is_range = range
        self.minimum, self.maximum, self.step = float(minimum), float(maximum), float(step)
        self._value: float | tuple[float, float] = init
        self.number: NumberInput | None = None
        kw: dict[str, Any] = {"min": minimum, "max": maximum, "step": step}
        if variant == "hover":
            kw.update(show_label_on_hover=True, thumb_size=12, size="xs")
        elif variant == "icon":
            kw.update(thumb_size=26)
        elif variant == "input":
            kw.update(size="xs")
        elif variant == "label":
            kw.update(label_always_on=True)
        elif variant == "marks":
            kw.update(marks=mk)
        else:
            kw.update(color="gray.2", thumb_size=20)
        if color:
            kw["color"] = color
        with self:
            if label:
                Text(label, size="sm", fw=500)
            with Group(gap="md", align="center", wrap="nowrap"):
                if icon:
                    _Icon(icon, size=18)
                self.slider: Slider | RangeSlider
                if isinstance(init, tuple):
                    self.slider = RangeSlider(value=list(init), on_change=self._on_slide, **kw)
                else:
                    self.slider = Slider(value=init, on_change=self._on_slide, **kw)
                if variant == "input":
                    self.number = NumberInput(
                        value=cast("float", init),
                        min=minimum,
                        max=maximum,
                        step=step,
                        debounce=150,
                        aria_label=label or "Value",
                        on_change=self._on_number,
                    )
        self.slider.on("change_end", self._on_end)
        _hook(self, {"change": on_change, "change_end": on_change_end})

    @property
    def value(self) -> float | tuple[float, float]:
        """The committed value (a pair for ranges)."""
        return self._value

    @value.setter
    def value(self, v: float | Sequence[float]) -> None:
        new: float | tuple[float, float]
        if self.is_range:
            if isinstance(v, (str, bytes)) or not isinstance(v, Sequence) or len(v) != 2:
                raise ValidationError("LabeledSlider.value: expected a (low, high) pair")
            new = (_num(v[0], self.minimum, self.maximum), _num(v[1], self.minimum, self.maximum))
            if new[0] > new[1]:
                raise ValidationError("LabeledSlider.value: low must not exceed high")
        else:
            new = _num(v, self.minimum, self.maximum)
        self._value = new
        self.slider.update(value=list(new) if isinstance(new, tuple) else new)
        if self.number is not None and not isinstance(new, tuple):
            self.number.update(value=new)

    def _read(self) -> float | tuple[float, float]:
        v = self.slider.value
        if self.is_range:
            a, b = cast("Sequence[float]", v)
            return (float(a), float(b))
        return float(cast("float", v))

    def _on_slide(self, ev: Any) -> None:
        prev, self._value = self._value, self._read()
        if self.number is not None and not isinstance(self._value, tuple):
            self.number.update(value=self._value)
        _emit(self, "change", ChangeEvent, value=self._value, previous=prev)

    def _on_end(self, ev: Any) -> None:
        _emit(self, "change_end", ChangeEvent, value=self._read(), previous=self._value)

    def _on_number(self, ev: Any) -> None:
        v = ev.value
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            return
        clamped = float(v)
        clamped = self.minimum if clamped < self.minimum else min(clamped, self.maximum)
        prev, self._value = self._value, clamped
        self.slider.update(value=clamped)
        _emit(self, "change", ChangeEvent, value=clamped, previous=prev)


# ================================================================== ChoiceCard
@dataclass(frozen=True)
class ChoiceOption:
    """One choice: ``image`` (``image`` variant) is an image source,
    ``badge`` a short tag (``segmented`` variant)."""

    value: str
    label: str
    description: str | None = None
    image: str | None = None
    badge: str | None = None

    def __post_init__(self) -> None:
        w = f"ChoiceOption({self.value!r})"
        _value(self.value, w)
        _text(self.label, f"{w}.label")
        _opt_text(self.description, f"{w}.description")
        _opt_text(self.image, f"{w}.image")
        if self.badge is not None:
            _text(self.badge, f"{w}.badge", limit=16)


class ChoiceCard(_Local, Stack):
    """Selectable cards and rich segmented choices.

    ``checkbox``: bordered cards with title/description (any number selected);
    ``image``: grid of image cards (``columns``); ``segmented``: one choice from
    a row of buttons with optional badges. ``selected`` is the typed selection
    (a list, exactly one entry for ``segmented``); ``change`` raises
    ``ChoiceEvent``::

        ui.blocks.ChoiceCard("checkbox", [ui.blocks.ChoiceOption("a", "Alpha", "First")],
                             on_change=lambda e: print(e.selected))
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {"change": EventSpec("change", "ChoiceEvent")}

    def __init__(
        self,
        variant: Literal["checkbox", "image", "segmented"],
        options: Iterable[ChoiceOption | Mapping[str, Any]],
        *,
        selected: Iterable[str] = (),
        label: str | None = None,
        columns: int = 3,
        color: str = "blue",
        on_change: Handler[ChoiceEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in ("checkbox", "image", "segmented"):
            raise ValidationError("ChoiceCard: variant must be checkbox, image or segmented")
        opts = [
            _coerce(ChoiceOption, o, "ChoiceCard.options")
            for o in _seq(options, "ChoiceCard.options", limit=60)
        ]
        if not opts:
            raise ValidationError("ChoiceCard: at least one option")
        _unique([o.value for o in opts], "ChoiceCard.options")
        if variant == "image" and any(o.image is None for o in opts):
            raise ValidationError("ChoiceCard(image): every option needs an image")
        if variant != "image" and any(o.image for o in opts):
            raise ValidationError("ChoiceCard: images are for variant 'image'")
        if variant != "segmented" and any(o.badge for o in opts):
            raise ValidationError("ChoiceCard: badges are for variant 'segmented'")
        if not isinstance(columns, int) or isinstance(columns, bool) or not 1 <= columns <= 6:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("ChoiceCard.columns: 1..6")
        _opt_text(label, "ChoiceCard.label")
        _text(color, "ChoiceCard.color", limit=40)
        sel = _check_selection(list(_seq(selected, "ChoiceCard.selected")), opts, variant)
        super().__init__(
            gap="xs", visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self.variant = variant
        self.options = {o.value: o for o in opts}
        self._selected: list[str] = sel
        self._color = color
        self.cards: dict[str, Any] = {}
        self.group: CheckboxGroup | None = None
        with self:
            if label:
                Text(label, size="sm", fw=500)
            if variant == "segmented":
                with Group(gap=4, wrap="wrap"):
                    for o in opts:
                        self.cards[o.value] = self._pill(o)
                self._paint()
            else:
                with CheckboxGroup(value=list(sel), on_change=self._on_group) as grp:
                    wrap = (
                        SimpleGrid(cols=columns, spacing="sm")
                        if variant == "image"
                        else Stack(gap="xs")
                    )
                    with wrap:
                        for o in opts:
                            self.cards[o.value] = self._card(o)
                self.group = cast("CheckboxGroup", grp)
        if on_change is not None:
            self.on("change", on_change)

    @staticmethod
    def _card(o: ChoiceOption) -> CheckboxCard:
        with CheckboxCard(value=o.value, with_border=True, radius="md", aria_label=o.label) as card:
            with Stack(gap=6, p="sm"):
                if o.image:
                    Image(src=o.image, alt=o.label, h=80, fit="cover", radius="sm")
                with Group(gap="sm", wrap="nowrap", align="flex-start"):
                    CheckboxIndicator()
                    with Stack(gap=0):
                        Text(o.label, size="sm", fw=500)
                        if o.description:
                            Text(o.description, size="xs", dimmed=True)
        return cast("CheckboxCard", card)

    def _pill(self, o: ChoiceOption) -> Button:
        return Button(
            o.label,
            variant="default",
            size="sm",
            right_section=Badge(o.badge, size="xs") if o.badge else None,
            on_click=partial(self._pick, o.value),
        )

    def _paint(self) -> None:
        for v, btn in self.cards.items():
            on = v in self._selected
            btn.update(variant="filled" if on else "default", color=self._color if on else UNSET)

    @property
    def selected(self) -> list[str]:
        """The selected option values."""
        return list(self._selected)

    @selected.setter
    def selected(self, values: Iterable[str]) -> None:
        sel = _check_selection(
            list(_seq(values, "ChoiceCard.selected")), list(self.options.values()), self.variant
        )
        self._selected = sel
        if self.group is not None:
            self.group.update(value=list(sel))
        else:
            self._paint()

    def _on_group(self, ev: Any) -> None:
        v = ev.value
        now = [x for x in cast("list[Any]", v) if x in self.options] if isinstance(v, list) else []
        prev, self._selected = self._selected, now
        if now != prev:
            ch = tuple(sorted(set(now) ^ set(prev)))
            _emit(self, "change", ChoiceEvent, selected=list(now), previous=list(prev), changed=ch)

    def _pick(self, value: str) -> None:
        prev = self._selected
        if prev == [value]:
            return
        self._selected = [value]
        self._paint()
        _emit(
            self,
            "change",
            ChoiceEvent,
            selected=[value],
            previous=list(prev),
            changed=tuple(sorted({value, *prev})),
        )


def _check_selection(sel: list[Any], opts: list[ChoiceOption], variant: str) -> list[str]:
    known = {o.value for o in opts}
    if any(not isinstance(s, str) or s not in known for s in sel):
        raise ValidationError("ChoiceCard.selected: not one of the options")
    out = cast("list[str]", sel)
    _unique(out, "ChoiceCard.selected")
    if variant == "segmented":
        if len(out) > 1:
            raise ValidationError("ChoiceCard(segmented): one selection at most")
        return out or [opts[0].value]
    return list(out)


# ================================================================= ActionButton
_ACTION_VARIANTS = ("color-scheme-toggle", "copy", "progress", "social")


class ActionButton(_Local, Group):
    """Buttons with a built-in behaviour (``variant``).

    * ``color-scheme-toggle``: icon button flipping ``scheme`` (``light`` /
      ``dark``); it also switches the window theme unless ``apply_theme=False``.
      Raises ``change`` (``ChangeEvent[str]``).
    * ``copy``: copies ``value`` to the clipboard and shows ``copied_label``;
      raises ``copy`` (``ValueEvent`` with the copied text).
    * ``progress``: a long-running task button. Click raises ``run``; Python
      reports ``set_progress(0-100)`` and ``finish()``; clicking while running
      raises ``cancel``. ``running`` and ``progress`` are readable.
    * ``social``: one button per provider; raises ``provider`` (``ValueEvent``
      with the provider id). It never signs in; brand marks are not bundled, a
      lettered avatar stands in.
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "change": EventSpec("change", "ChangeEvent"),
        "copy": EventSpec("copy", "ValueEvent"),
        "run": EventSpec("run", "ValueEvent"),
        "cancel": EventSpec("cancel", "ValueEvent"),
        "provider": EventSpec("provider", "ValueEvent"),
    }
    _EVENT_VARIANT: ClassVar[Mapping[str, str]] = {
        "change": "color-scheme-toggle",
        "copy": "copy",
        "run": "progress",
        "cancel": "progress",
        "provider": "social",
    }

    def __init__(
        self,
        variant: str,
        *,
        label: str | None = None,
        scheme: Literal["light", "dark"] = "light",
        apply_theme: bool = True,
        value: str = "",
        copied_label: str = "Copied",
        providers: Iterable[str | tuple[str, str]] = (),
        on_change: Handler[ChangeEvent[str]] | None = None,
        on_copy: Handler[ValueEvent] | None = None,
        on_run: Handler[ValueEvent] | None = None,
        on_cancel: Handler[ValueEvent] | None = None,
        on_provider: Handler[ValueEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in _ACTION_VARIANTS:
            raise ValidationError(f"ActionButton: variant must be one of {list(_ACTION_VARIANTS)}")
        given: dict[str, Callable[..., Any] | None] = {
            "change": on_change,
            "copy": on_copy,
            "run": on_run,
            "cancel": on_cancel,
            "provider": on_provider,
        }
        for n, fn in given.items():
            if fn is not None and self._EVENT_VARIANT[n] != variant:
                raise ValidationError(
                    f"ActionButton: on_{n} is for variant {self._EVENT_VARIANT[n]!r}"
                )
        if scheme not in ("light", "dark"):
            raise ValidationError("ActionButton.scheme: light or dark")
        _opt_text(label, "ActionButton.label")
        _text(value, "ActionButton.value", limit=10000, empty=True)
        _text(copied_label, "ActionButton.copied_label", limit=40)
        provs: list[tuple[str, str]] = []
        if variant == "social":
            for p in _seq(providers, "ActionButton.providers", limit=12):
                pid, text = (p, f"Continue with {p.title()}") if isinstance(p, str) else p
                provs.append((_value(pid, "provider"), _text(text, "provider label")))
            if not provs:
                raise ValidationError("ActionButton(social): needs providers")
            _unique([p[0] for p in provs], "ActionButton.providers")
        elif providers:
            raise ValidationError("ActionButton: providers are for variant 'social'")
        super().__init__(
            gap="xs", visible=visible, classes=classes, styles=styles, aria_label=aria_label
        )
        self.variant = variant
        self.apply_theme = _flag(apply_theme, "ActionButton.apply_theme")
        self._scheme: str = scheme
        self._running = False
        self._progress = 0.0
        self._label = label
        self.button: Any = None
        self.bar: Progress | None = None
        self.provider_buttons: dict[str, Button] = {}
        with self:
            if variant == "color-scheme-toggle":
                self.button = ActionIcon(
                    icon="sun" if scheme == "dark" else "moon",
                    variant="default",
                    size="lg",
                    aria_label=label or "Toggle color scheme",
                    on_click=self._toggle,
                )
            elif variant == "copy":
                self.button = CopyButton(
                    value,
                    label=label or "Copy",
                    copied_label=copied_label,
                    timeout=2000,
                    on_copy=self._copied,
                )
            elif variant == "progress":
                with Box(w=260), Stack(gap=4):
                    self.button = Button(label or "Start", on_click=self._click_run)
                    self.bar = Progress(value=0, size="sm", visible=False)
            else:
                for pid, text in provs:
                    self.provider_buttons[pid] = Button(
                        text,
                        variant="default",
                        left_section=Avatar(text=pid[:1].upper(), size=18, radius="xl"),
                        on_click=partial(_emit, self, "provider", ValueEvent, value=pid),
                    )
        _hook(self, given)

    # ---- color-scheme toggle
    @property
    def scheme(self) -> str:
        """``"light"`` or ``"dark"`` (``color-scheme-toggle``)."""
        return self._scheme

    @scheme.setter
    def scheme(self, v: Literal["light", "dark"]) -> None:
        if v not in ("light", "dark"):
            raise ValidationError("ActionButton.scheme: light or dark")
        self._scheme = v
        if self.variant == "color-scheme-toggle":
            self.button.update(icon="sun" if v == "dark" else "moon")

    def _toggle(self, ev: Event) -> None:
        prev = self._scheme
        self.scheme = "dark" if prev == "light" else "light"
        w: Any = ev.window
        if self.apply_theme and w is not None and hasattr(w, "set_theme"):
            w.set_theme(color_scheme=self._scheme)
        _emit(self, "change", ChangeEvent, value=self._scheme, previous=prev)

    # ---- copy
    @property
    def copy_value(self) -> str:
        """The text the ``copy`` variant copies."""
        if self.variant != "copy":
            raise ValidationError("ActionButton.copy_value: variant 'copy' only")
        return cast("str", self.button.get_prop("value"))

    @copy_value.setter
    def copy_value(self, text: str) -> None:
        if self.variant != "copy":
            raise ValidationError("ActionButton.copy_value: variant 'copy' only")
        self.button.update(value=_text(text, "copy_value", limit=10000, empty=True))

    def _copied(self) -> None:
        _emit(self, "copy", ValueEvent, value=self.copy_value)

    # ---- progress
    @property
    def running(self) -> bool:
        """Whether a task is running (``progress`` variant)."""
        return self._running

    @property
    def progress(self) -> float:
        """0-100 progress of the running task."""
        return self._progress

    def _click_run(self) -> None:
        if self._running:
            self._running = False
            self._paint_progress()
            _emit(self, "cancel", ValueEvent, value=None)
        else:
            self._running, self._progress = True, 0.0
            self._paint_progress()
            _emit(self, "run", ValueEvent, value=None)

    def set_progress(self, percent: float) -> None:
        """Report progress of the running task (0-100)."""
        if self.variant != "progress":
            raise ValidationError("ActionButton.set_progress: variant 'progress' only")
        if (
            isinstance(percent, bool)
            or not isinstance(percent, (int, float))  # pyright: ignore[reportUnnecessaryIsInstance]
            or not 0 <= percent <= 100
        ):
            raise ValidationError("ActionButton.set_progress: a number from 0 to 100")
        if self._running:
            self._progress = float(percent)
            self._paint_progress()

    def finish(self) -> None:
        """The task is done: progress shows 100 and the button resets."""
        if self.variant != "progress":
            raise ValidationError("ActionButton.finish: variant 'progress' only")
        self._running, self._progress = False, 100.0
        self._paint_progress()

    def _paint_progress(self) -> None:
        assert self.bar is not None
        self.bar.update(
            value=self._progress,
            visible=self._running or self._progress >= 100,
            animated=self._running,
        )
        self.button.update(
            label="Cancel" if self._running else (self._label or "Start"),
            variant="light" if self._running else "filled",
            color="red" if self._running else UNSET,
        )


# ================================================================= SplitButton
@dataclass(frozen=True)
class ActionSpec:
    """One alternative action of a ``SplitButton``."""

    value: str
    label: str
    icon: str | None = None
    disabled: bool = False
    danger: bool = False

    def __post_init__(self) -> None:
        w = f"ActionSpec({self.value!r})"
        _value(self.value, w)
        _text(self.label, f"{w}.label")
        _icon(self.icon, f"{w}.icon")
        _flag(self.disabled, f"{w}.disabled")
        _flag(self.danger, f"{w}.danger")


class SplitButton(_Local, Group):
    """Primary button joined to a dropdown of alternative actions.

    ``variant="split"``: the main button raises ``click`` (``ValueEvent`` with the
    ``default`` action value, or None) and a chevron button opens the menu;
    ``variant="menu"``: one button opens the menu. Choosing an entry raises
    ``select`` (``ValueEvent``)::

        ui.blocks.SplitButton("Send", [ui.blocks.ActionSpec("later", "Send later")],
                              on_select=lambda e: print(e.value))
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "click": EventSpec("click", "ValueEvent"),
        "select": EventSpec("select", "ValueEvent"),
    }

    def __init__(
        self,
        label: str,
        actions: Iterable[ActionSpec | Mapping[str, Any]],
        *,
        variant: Literal["split", "menu"] = "split",
        default: str | None = None,
        color: str | Unset = UNSET,
        on_click: Handler[ValueEvent] | None = None,
        on_select: Handler[ValueEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in ("split", "menu"):
            raise ValidationError("SplitButton: variant must be 'split' or 'menu'")
        _text(label, "SplitButton.label", limit=80)
        acts = [
            _coerce(ActionSpec, a, "SplitButton.actions")
            for a in _seq(actions, "SplitButton.actions", limit=50)
        ]
        if not acts:
            raise ValidationError("SplitButton: at least one action")
        _unique([a.value for a in acts], "SplitButton.actions")
        if default is not None and default not in {a.value for a in acts}:
            raise ValidationError("SplitButton.default: not one of the actions")
        if on_click is not None and variant != "split":
            raise ValidationError("SplitButton: on_click needs variant='split'")
        if default is not None and variant != "split":
            raise ValidationError("SplitButton: default is for variant 'split'")
        super().__init__(
            gap=0,
            wrap="nowrap",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self.variant = variant
        self.default = default
        self.actions = {a.value: a for a in acts}
        self.main: Button | None = None
        with self:
            if variant == "split":
                with ButtonGroup():
                    self.main = Button(label, color=color, on_click=self._clicked)
                    self.toggle: Any = ActionIcon(
                        icon="chevron-down",
                        variant="filled",
                        color=color,
                        size=36,
                        aria_label="More actions",
                    )
                    self._menu(acts)
            else:
                self.toggle = Button(
                    label, color=color, right_section=_Icon("chevron-down", size=14)
                )
                self._menu(acts)
        _hook(self, {"click": on_click, "select": on_select})

    def _menu(self, acts: list[ActionSpec]) -> None:
        with Menu(target=self.toggle, position="bottom-end", width=220) as menu:
            for a in acts:
                MenuItem(
                    label=a.label,
                    disabled=a.disabled,
                    color="red" if a.danger else UNSET,
                    left_section=_Icon(a.icon, size=14) if a.icon else None,
                    on_click=partial(_emit, self, "select", ValueEvent, value=a.value),
                )
        self.menu = menu

    def _clicked(self) -> None:
        _emit(self, "click", ValueEvent, value=self.default)


# ===================================================================== Header
@dataclass(frozen=True)
class HeaderLink:
    """A header link. ``children`` turn it into a dropdown (``menu`` variant: plain
    items; ``mega-menu``: cards with ``icon`` and ``description``)."""

    value: str
    label: str
    children: Sequence[HeaderLink | Mapping[str, Any]] = ()
    description: str | None = None
    icon: str | None = None

    def __post_init__(self) -> None:
        w = f"HeaderLink({self.value!r})"
        _value(self.value, w)
        _text(self.label, f"{w}.label")
        _opt_text(self.description, f"{w}.description")
        _icon(self.icon, f"{w}.icon")
        kids = tuple(_coerce(HeaderLink, c, w) for c in _seq(self.children, w, limit=30))
        if any(k.children for k in kids):
            raise ValidationError(f"{w}: dropdowns nest one level only")
        object.__setattr__(self, "children", kids)


_HEADER_VARIANTS = ("simple", "double", "menu", "mega-menu", "search", "tabs")


class Header(_Local, Paper):
    """Application header: brand, links, dropdowns, search or tabs, with a
    burger-opened drawer below ``collapse_below``.

    ``variant``: ``simple`` (brand + links), ``double`` (``secondary_links`` row
    above the main links), ``menu`` (links with ``children`` open a dropdown),
    ``mega-menu`` (hover card of linked cards, ``actions`` as call-to-action
    buttons), ``search`` (links plus a search field with ``search_options``),
    ``tabs`` (tab row under the brand row, optional ``user`` menu). Activating
    a link/tab/action raises ``link`` (``LinkEvent``) and, for plain links and
    tabs, sets ``active``; Enter in the search field raises ``search``
    (``SearchEvent``)::

        hd = ui.blocks.Header("Acme", [ui.blocks.HeaderLink("home", "Home")], active="home",
                              on_link=lambda e: show(e.value))
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "link": EventSpec("link", "LinkEvent"),
        "search": EventSpec("search", "SearchEvent"),
    }

    def __init__(
        self,
        brand: str,
        links: Iterable[HeaderLink | Mapping[str, Any]] = (),
        *,
        variant: str = "simple",
        active: str | None = None,
        secondary_links: Iterable[HeaderLink | Mapping[str, Any]] = (),
        actions: Iterable[HeaderLink | Mapping[str, Any]] = (),
        search_options: Iterable[str] = (),
        search_placeholder: str = "Search",
        user: Mapping[str, Any] | None = None,
        collapse_below: str = "sm",
        on_link: Handler[LinkEvent] | None = None,
        on_search: Handler[SearchEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = "Header",
    ) -> None:
        if variant not in _HEADER_VARIANTS:
            raise ValidationError(f"Header: variant must be one of {list(_HEADER_VARIANTS)}")
        _text(brand, "Header.brand", limit=80)
        bp = _bp(collapse_below, "Header.collapse_below")
        main = [
            _coerce(HeaderLink, x, "Header.links") for x in _seq(links, "Header.links", limit=30)
        ]
        second = [
            _coerce(HeaderLink, x, "Header.secondary_links")
            for x in _seq(secondary_links, "Header.secondary_links", limit=30)
        ]
        acts = [
            _coerce(HeaderLink, x, "Header.actions")
            for x in _seq(actions, "Header.actions", limit=6)
        ]
        opts = [
            _text(o, "Header.search_options", limit=80)
            for o in _seq(search_options, "Header.search_options", limit=200)
        ]
        _text(search_placeholder, "Header.search_placeholder", limit=80)
        if not main:
            raise ValidationError("Header: needs links")
        if variant == "double" and not second:
            raise ValidationError("Header(double): needs secondary_links")
        if second and variant != "double":
            raise ValidationError("Header: secondary_links are for variant 'double'")
        if opts and variant != "search":
            raise ValidationError("Header: search_options are for variant 'search'")
        if acts and variant != "mega-menu":
            raise ValidationError("Header: actions are for variant 'mega-menu'")
        if variant in ("menu", "mega-menu") and not any(m.children for m in main):
            raise ValidationError(f"Header({variant}): at least one link needs children")
        if variant not in ("menu", "mega-menu") and any(m.children for m in main):
            raise ValidationError("Header: children are for variants menu/mega-menu")
        if user is not None and variant not in ("tabs", "simple", "double", "menu", "search"):
            raise ValidationError("Header: user is not available for this variant")
        if on_search is not None and variant != "search":
            raise ValidationError("Header: on_search is for variant 'search'")
        everything = [*main, *second, *acts]
        labels: dict[str, str] = {}
        for x in everything:
            labels[x.value] = x.label
            for c in cast("Sequence[HeaderLink]", x.children):
                labels[c.value] = c.label
        names = [x.value for x in everything] + [
            c.value for x in everything for c in cast("Sequence[HeaderLink]", x.children)
        ]
        _unique(names, "Header")
        dest = {x.value for x in everything if not x.children} | {
            c.value for x in everything for c in cast("Sequence[HeaderLink]", x.children)
        }
        if active is not None and active not in dest:
            raise ValidationError("Header.active: not a link of the header")
        super().__init__(
            with_border=True,
            p="sm",
            radius="md",
            component="header",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self.variant = variant
        self.brand = brand
        self._active = active
        self._labels = labels
        self._anchors: dict[str, Anchor] = {}
        self._bp: Breakpoint = bp
        self.tabs: Tabs | None = None
        self.search_input: Autocomplete | None = None
        self.user_menu: UserMenu | None = None
        self.burger: Burger | None = None
        self.drawer: Drawer | None = None
        self._search_options = set(opts)
        with self:
            if variant == "tabs":
                with Stack(gap="xs"):
                    with Group(justify="space-between", wrap="nowrap"):
                        Text(brand, fw=700, size="lg")
                        self._tail(user)
                    self.tabs = self._tab_row(main)
            elif variant == "double":
                with Stack(gap="xs"):
                    with Group(justify="space-between", wrap="nowrap"):
                        Text(brand, fw=700, size="lg")
                        self._links_row(second)
                        self._tail(user)
                        self._burger([*main, *second], acts)
                    with Group(visible_from=bp):
                        self._links_row(main)
            else:
                with Group(justify="space-between", wrap="nowrap"):
                    Text(brand, fw=700, size="lg")
                    self._links_row(main, mega=variant == "mega-menu", acts=acts)
                    if variant == "mega-menu":
                        with Group(gap="xs", visible_from=bp):
                            for i, a in enumerate(acts):
                                Button(
                                    a.label,
                                    variant="default" if i == 0 else "filled",
                                    on_click=partial(self._go, a.value),
                                )
                    if variant == "search":
                        self.search_input = Autocomplete(
                            placeholder=search_placeholder,
                            data=list(opts),
                            left_section=_Icon("search", size=14),
                            visible_from="xs",
                            aria_label=search_placeholder,
                            on_change=self._search_changed,
                            on_enter=self._search_enter,
                        )
                    self._tail(user)
                    self._burger(main, acts)
        _hook(self, {"link": on_link, "search": on_search})
        self._paint()

    # ----------------------------------------------------------- pieces
    def _links_row(
        self, links: Sequence[HeaderLink], *, mega: bool = False, acts: Sequence[HeaderLink] = ()
    ) -> None:
        with Group(gap="md", wrap="nowrap", visible_from=self._bp):
            for ln in links:
                if not ln.children:
                    self._anchors[ln.value] = Anchor(
                        ln.label, underline="hover", on_click=partial(self._go, ln.value)
                    )
                elif mega:
                    self._mega(ln, acts)
                else:
                    self._dropdown(ln)

    @staticmethod
    def _drop_label(link: HeaderLink) -> UnstyledButton:
        with UnstyledButton(aria_label=link.label) as b, Group(gap=4, wrap="nowrap"):
            Text(link.label, size="sm", fw=500)
            _Icon("chevron-down", size=14)
        return cast("UnstyledButton", b)

    def _dropdown(self, ln: HeaderLink) -> None:
        with Menu(target=self._drop_label(ln), position="bottom-start", trigger="hover"):
            for c in cast("Sequence[HeaderLink]", ln.children):
                MenuItem(label=c.label, on_click=partial(self._go, c.value))

    def _mega(self, ln: HeaderLink, acts: Sequence[HeaderLink]) -> None:
        with HoverCard(target=self._drop_label(ln), position="bottom", width=480, with_arrow=True):
            with Stack(gap="sm"):
                Text(ln.label, fw=600)
                with SimpleGrid(cols=2, spacing="xs"):
                    for c in cast("Sequence[HeaderLink]", ln.children):
                        with (
                            UnstyledButton(aria_label=c.label, on_click=partial(self._go, c.value)),
                            Group(wrap="nowrap", align="flex-start", gap="sm"),
                        ):
                            if c.icon:
                                with ThemeIcon(variant="light", size=34, radius="md"):
                                    _Icon(c.icon, size=18)
                            with Stack(gap=0):
                                Text(c.label, size="sm", fw=500)
                                if c.description:
                                    Text(c.description, size="xs", dimmed=True)
                if acts:
                    Divider()
                    with Group(justify="space-between"):
                        for a in acts:
                            Button(a.label, variant="default", on_click=partial(self._go, a.value))

    def _burger(self, links: Sequence[HeaderLink], acts: Sequence[HeaderLink]) -> None:
        self.burger = Burger(
            opened=False,
            hidden_from=self._bp,
            aria_label="Toggle navigation",
            on_click=self._toggle_drawer,
        )
        with (
            Drawer(
                opened=False,
                title=self.brand,
                position="right",
                size="xs",
                on_close=self._drawer_closed,
            ) as dr,
            Stack(gap="xs"),
        ):
            for ln in links:
                if ln.children:
                    Text(ln.label, size="xs", dimmed=True, fw=600)
                    for c in cast("Sequence[HeaderLink]", ln.children):
                        Anchor(c.label, on_click=partial(self._go, c.value, close=True))
                else:
                    Anchor(ln.label, on_click=partial(self._go, ln.value, close=True))
            for a in acts:
                Button(a.label, variant="default", on_click=partial(self._go, a.value, close=True))
        self.drawer = cast("Drawer", dr)

    def _tab_row(self, main: Sequence[HeaderLink]) -> Tabs:
        with Tabs(value=self._active or main[0].value, on_change=self._tab_changed) as tabs:
            with TabsList():
                for ln in main:
                    TabsTab(value=ln.value, label=ln.label)
        return cast("Tabs", tabs)

    def _tail(self, user: Mapping[str, Any] | None) -> None:
        if user is not None:
            self.user_menu = UserMenu(**dict(user))

    # --------------------------------------------------------- behaviour
    @property
    def active(self) -> str | None:
        """The active link value (highlighted; set by clicks or from Python)."""
        return self._active

    @active.setter
    def active(self, value: str | None) -> None:
        if (
            value is not None
            and value not in self._anchors
            and (self.tabs is None or value not in self._labels)
        ):
            raise ValidationError("Header.active: not a link of the header")
        self._active = value
        self._paint()

    @property
    def menu_opened(self) -> bool:
        """Whether the small-screen drawer is open."""
        return bool(self.drawer is not None and self.drawer.opened is True)

    @menu_opened.setter
    def menu_opened(self, on: bool) -> None:
        if self.drawer is None or self.burger is None:
            raise ValidationError("Header: this variant has no drawer")
        self.drawer.update(opened=bool(on))
        self.burger.update(opened=bool(on))

    def _toggle_drawer(self) -> None:
        self.menu_opened = not self.menu_opened

    def _drawer_closed(self) -> None:
        self.menu_opened = False

    def _paint(self) -> None:
        for v, a in self._anchors.items():
            on = v == self._active
            a.update(c="blue" if on else UNSET, underline="always" if on else "hover")
        if self.tabs is not None and self._active is not None:
            self.tabs.update(value=self._active)

    def _go(self, value: str, *, close: bool = False) -> None:
        if close and self.drawer is not None:
            self.menu_opened = False
        if value in self._anchors:
            self._active = value
            self._paint()
        _emit(self, "link", LinkEvent, value=value, label=self._labels.get(value, ""))

    def _tab_changed(self, ev: Any) -> None:
        v = ev.value
        if isinstance(v, str) and v in self._labels and v != self._active:
            self._active = v
            _emit(self, "link", LinkEvent, value=v, label=self._labels[v])

    def _search_changed(self, ev: Any) -> None:
        v = ev.value
        if isinstance(v, str) and v in self._search_options:
            _emit(self, "search", SearchEvent, query=v, selected=True)

    def _search_enter(self) -> None:
        v = self.search_input.value if self.search_input is not None else ""
        _emit(self, "search", SearchEvent, query=v if isinstance(v, str) else "", selected=False)


# ===================================================================== Footer
@dataclass(frozen=True)
class FooterLink:
    """A footer link or social action (``icon`` required for socials)."""

    value: str
    label: str
    icon: str | None = None

    def __post_init__(self) -> None:
        _value(self.value, f"FooterLink({self.value!r})")
        _text(self.label, "FooterLink.label")
        _icon(self.icon, "FooterLink.icon")


@dataclass(frozen=True)
class FooterGroup:
    """A titled column of footer links."""

    title: str
    links: Sequence[FooterLink | Mapping[str, Any]] = ()

    def __post_init__(self) -> None:
        _text(self.title, "FooterGroup.title", limit=80)
        object.__setattr__(
            self,
            "links",
            tuple(
                _coerce(FooterLink, x, "FooterGroup.links")
                for x in _seq(self.links, "FooterGroup.links", limit=30)
            ),
        )


_FOOTER_VARIANTS = ("centered", "links", "simple", "social")


class Footer(_Local, Paper):
    """Application footer. ``variant``: ``centered`` (brand, link row, socials),
    ``links`` (brand + description beside titled ``groups``), ``simple`` (brand and
    inline links), ``social`` (brand, social icon actions and a ``subscribe``
    e-mail field). Raises ``link`` / ``social`` (``LinkEvent``) and ``subscribe``
    (``SubscribeEvent``, only for a syntactically valid e-mail; an invalid one
    shows an error and raises nothing)."""

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "link": EventSpec("link", "LinkEvent"),
        "social": EventSpec("social", "LinkEvent"),
        "subscribe": EventSpec("subscribe", "SubscribeEvent"),
    }

    def __init__(
        self,
        brand: str,
        *,
        variant: str = "simple",
        description: str | None = None,
        links: Iterable[FooterLink | Mapping[str, Any]] = (),
        groups: Iterable[FooterGroup | Mapping[str, Any]] = (),
        socials: Iterable[FooterLink | Mapping[str, Any]] = (),
        subscribe: bool = False,
        subscribe_label: str = "Subscribe",
        copyright: str | None = None,
        on_link: Handler[LinkEvent] | None = None,
        on_social: Handler[LinkEvent] | None = None,
        on_subscribe: Handler[SubscribeEvent] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = "Footer",
    ) -> None:
        if variant not in _FOOTER_VARIANTS:
            raise ValidationError(f"Footer: variant must be one of {list(_FOOTER_VARIANTS)}")
        _text(brand, "Footer.brand", limit=80)
        _opt_text(description, "Footer.description")
        _opt_text(copyright, "Footer.copyright")
        _text(subscribe_label, "Footer.subscribe_label", limit=40)
        ls = [_coerce(FooterLink, x, "Footer.links") for x in _seq(links, "Footer.links", limit=30)]
        gs = [
            _coerce(FooterGroup, x, "Footer.groups") for x in _seq(groups, "Footer.groups", limit=8)
        ]
        ss = [
            _coerce(FooterLink, x, "Footer.socials")
            for x in _seq(socials, "Footer.socials", limit=10)
        ]
        if any(s.icon is None for s in ss):
            raise ValidationError("Footer.socials: every social needs an icon")
        if gs and variant != "links":
            raise ValidationError("Footer: groups are for variant 'links'")
        if variant == "links" and not gs:
            raise ValidationError("Footer(links): needs groups")
        if variant in ("centered", "simple") and not ls:
            raise ValidationError(f"Footer({variant}): needs links")
        if ls and variant in ("links", "social"):
            raise ValidationError(f"Footer({variant}): links are for centered/simple")
        if ss and variant not in ("centered", "social"):
            raise ValidationError("Footer: socials are for variants centered/social")
        if variant == "social" and not ss:
            raise ValidationError("Footer(social): needs socials")
        if _flag(subscribe, "Footer.subscribe") and variant != "social":
            raise ValidationError("Footer: subscribe is for variant 'social'")
        if on_social is not None and not ss:
            raise ValidationError("Footer: on_social needs socials")
        if on_subscribe is not None and not subscribe:
            raise ValidationError("Footer: on_subscribe needs subscribe=True")
        flat_groups = [x for g in gs for x in cast("Sequence[FooterLink]", g.links)]
        _unique(
            [x.value for x in ls] + [x.value for x in flat_groups] + [s.value for s in ss], "Footer"
        )
        super().__init__(
            with_border=True,
            p="md",
            radius="md",
            component="footer",
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
        )
        self.variant = variant
        self._labels = {x.value: x.label for x in [*ls, *flat_groups, *ss]}
        self.email: TextInput | None = None
        self.subscribe_button: Button | None = None
        with self:
            getattr(self, "_build_" + variant)(
                brand, description, ls, gs, ss, subscribe, subscribe_label, copyright
            )
        _hook(self, {"link": on_link, "social": on_social, "subscribe": on_subscribe})

    def _links(self, ls: Sequence[FooterLink]) -> None:
        for x in ls:
            Anchor(
                x.label,
                size="sm",
                c="dimmed",
                on_click=partial(self._emit_link, x.value, "link"),
            )

    def _socials(self, ss: Sequence[FooterLink]) -> None:
        with Group(gap="xs", wrap="nowrap"):
            for s in ss:
                ActionIcon(
                    icon=cast("Any", s.icon),
                    variant="default",
                    size="lg",
                    aria_label=s.label,
                    on_click=partial(self._emit_link, s.value, "social"),
                )

    def _build_centered(
        self, brand: str, desc: Any, ls: Any, gs: Any, ss: Any, sub: Any, sl: Any, copy: Any
    ) -> None:
        with Stack(align="center", gap="sm"):
            Text(brand, fw=700, size="lg")
            with Group(gap="md", justify="center"):
                self._links(ls)
            if ss:
                self._socials(ss)
            if copy:
                Text(copy, size="xs", dimmed=True)

    def _build_links(
        self, brand: str, desc: Any, ls: Any, gs: Any, ss: Any, sub: Any, sl: Any, copy: Any
    ) -> None:
        with Group(justify="space-between", align="flex-start", wrap="wrap"):
            with Stack(gap=4):
                Text(brand, fw=700, size="lg")
                if desc:
                    Text(desc, size="xs", dimmed=True)
                if copy:
                    Text(copy, size="xs", dimmed=True)
            with Group(gap=48, align="flex-start", wrap="wrap"):
                for g in cast("Sequence[FooterGroup]", gs):
                    with Stack(gap=4):
                        Text(g.title, fw=600, size="sm")
                        self._links(cast("Sequence[FooterLink]", g.links))

    def _build_simple(
        self, brand: str, desc: Any, ls: Any, gs: Any, ss: Any, sub: Any, sl: Any, copy: Any
    ) -> None:
        with Group(justify="space-between", wrap="wrap"):
            Text(brand, fw=700, size="lg")
            with Group(gap="md"):
                self._links(ls)
            if copy:
                Text(copy, size="xs", dimmed=True)

    def _build_social(
        self, brand: str, desc: Any, ls: Any, gs: Any, ss: Any, sub: Any, sl: Any, copy: Any
    ) -> None:
        with Group(justify="space-between", align="flex-start", wrap="wrap"):
            with Stack(gap=4):
                Text(brand, fw=700, size="lg")
                if desc:
                    Text(desc, size="xs", dimmed=True)
                if copy:
                    Text(copy, size="xs", dimmed=True)
            with Stack(gap="sm", align="flex-end"):
                self._socials(ss)
                if sub:
                    with Group(gap="xs", align="flex-start", wrap="nowrap"):
                        self.email = TextInput(
                            placeholder="you@example.com",
                            aria_label="Email",
                            on_enter=self._subscribe,
                        )
                        self.subscribe_button = Button(sl, on_click=self._subscribe)

    def _emit_link(self, v: str, kind: str) -> None:
        _emit(self, kind, LinkEvent, value=v, label=self._labels[v])

    def _subscribe(self) -> None:
        email = cast("TextInput", self.email)
        text = str(email.value or "").strip()
        if not _EMAIL_RE.fullmatch(text):
            email.update(error="Enter a valid e-mail address")
            return
        email.update(error="")
        _emit(self, "subscribe", SubscribeEvent, email=text)

"""Live previews of ``ui.blocks`` for the Explorer: one sample per block, built
with the real block class in the requested variant. Sample data is static and
local to the preview (no store, no I/O); events are not handled here."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from neutralino import ui
from neutralino.ui import blocks

NAV = [
    blocks.NavItem("home", "Home", icon="home"),
    blocks.NavItem("data", "Data", icon="database"),
    blocks.NavItem("help", "Help", icon="help-circle"),
]
GROUPED = [
    blocks.NavItem("home", "Home", icon="home"),
    blocks.NavItem(
        "data",
        "Data",
        icon="database",
        children=[blocks.NavItem("tables", "Tables"), blocks.NavItem("jobs", "Jobs")],
    ),
]
SECTIONS = [
    blocks.NavSection("main", "Main", [blocks.NavItem("home", "Home")], icon="home"),
    blocks.NavSection("data", "Data", [blocks.NavItem("tables", "Tables")], icon="database"),
]
HEADER_LINKS = [
    blocks.HeaderLink("home", "Home"),
    blocks.HeaderLink(
        "docs",
        "Docs",
        children=[blocks.HeaderLink("guide", "Guide", description="Getting started")],
    ),
]
STATS = [
    blocks.StatItem("revenue", "Revenue", 13456, delta=12, prefix="$", icon="currency-dollar"),
    blocks.StatItem("orders", "Orders", 745, delta=-3, icon="receipt"),
    blocks.StatItem("users", "Users", 188, delta=8, icon="user"),
]
SEGMENTS = [
    blocks.StatItem("a", "Page views", 447, share=47, color="teal"),
    blocks.StatItem("b", "New users", 268, share=32, color="blue"),
    blocks.StatItem("c", "Returning", 125, share=21, color="grape"),
]
PEOPLE = [
    {"id": "1", "name": "Ada Lovelace", "email": "ada@example.test", "role": "admin"},
    {"id": "2", "name": "Alan Turing", "email": "alan@example.test", "role": "user"},
]
PIXEL = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='80' height='40'%3E"
    "%3Crect width='80' height='40' fill='%2374c0fc'/%3E%3C/svg%3E"
)
TABLE_ROWS = [
    {"id": "1", "name": "Bolt", "qty": 10},
    {"id": "2", "name": "Nut", "qty": 25},
]


def _dashboard(variant: Any) -> ui.Component:
    if variant == "actions":
        return blocks.DashboardGrid(
            variant="actions",
            actions=[
                blocks.GridAction("pay", "Pay", icon="currency-dollar"),
                blocks.GridAction("send", "Send"),
            ],
        )
    tiles: list[ui.Component] = []
    with ui.detached():
        for i in range(4):
            tile = ui.Paper(p="md", with_border=True)
            tile.add(ui.Text(f"Tile {i + 1}"))
            tiles.append(tile)
    return blocks.DashboardGrid(tiles, variant=variant or "asymmetrical")


def _footer(variant: Any) -> ui.Component:
    v = variant or "simple"
    links = [blocks.FooterLink("about", "About"), blocks.FooterLink("blog", "Blog")]
    return blocks.Footer(
        "Acme",
        variant=v,
        description="Tools for small teams",
        links=links if v in ("centered", "simple") else (),
        groups=[blocks.FooterGroup("Product", links)] if v == "links" else (),
        socials=[blocks.FooterLink("code", "Code", icon="code")]
        if v in ("centered", "social")
        else (),
    )


def _slider(variant: Any) -> ui.Component:
    v = variant or "label"
    return blocks.LabeledSlider(
        v,
        value=40,
        label="Volume",
        icon="volume" if v == "icon" else None,
        marks=[0, 50, 100] if v == "marks" else (),
    )


def _stats_card(variant: Any) -> ui.Component:
    if variant == "stepper":
        return blocks.StatsCard(variant="stepper", items=STATS, date="2026-01-15")
    return blocks.StatsCard(
        variant=variant or "plain",
        title="Monthly goal",
        value=42,
        goal=100,
        delta=5,
        icon="flag",
        days_left=4,
        unit="orders",
    )


SAMPLES: dict[str, Callable[[Any], ui.Component]] = {
    "Sidebar": lambda v: blocks.Sidebar(
        sections=SECTIONS if v in ("segmented", "double") else (),
        items=()
        if v in ("segmented", "double")
        else (GROUPED if v in ("nested", "links-group") else NAV),
        variant=v or "simple",
        active="home",
        height=260,
    ),
    "Header": lambda v: blocks.Header(
        "Acme",
        HEADER_LINKS if v in ("menu", "mega-menu") else HEADER_LINKS[:1],
        variant=v or "simple",
        active="home",
        secondary_links=[blocks.HeaderLink("account", "Account")] if v == "double" else (),
        search_options=["Reports", "Settings"] if v == "search" else (),
    ),
    "Footer": _footer,
    "StatsCard": _stats_card,
    "StatsGrid": lambda v: blocks.StatsGrid(
        SEGMENTS if v == "segments" else STATS, variant=v or "plain", cols=3, total=840
    ),
    "InfoCard": lambda v: blocks.InfoCard(
        variant=v or "badge",
        title="Release 2.0",
        description="Faster sync and a new editor.",
        badge="New",
        badges=["sync", "editor"],
        stats=[("Downloads", "1.2k"), ("Stars", "310")],
        progress=60,
        assignee="Ada Lovelace",
        due="2026-12-24",
        action_label="Open",
    ),
    "UserCard": lambda v: blocks.UserCard(
        variant=v or "image",
        name="Ada Lovelace",
        role="Engineer",
        email="ada@example.test",
        phone="+1 555 0100",
        stats=[("Posts", "34"), ("Followers", "1.2k")],
        action_label="Message",
    ),
    "UserMenu": lambda v: blocks.UserMenu(
        "Ada Lovelace",
        email="ada@example.test",
        variant=v or "menu",
        actions=[blocks.UserAction("settings", "Settings"), blocks.UserAction("out", "Log out")]
        if v != "button"
        else (),
    ),
    "UsersTable": lambda v: blocks.UsersTable(users=PEOPLE, variant=v or "table"),
    "SettingsPanel": lambda v: blocks.SettingsPanel(
        [
            blocks.SettingSpec("mail", "Email alerts", description="Daily summary"),
            blocks.SettingSpec("sync", "Background sync"),
        ],
        variant=v or "switches",
        title="Notifications",
    ),
    "DashboardGrid": _dashboard,
    "ActionButton": lambda v: blocks.ActionButton(
        v or "copy",
        label="Copy" if v == "copy" else None,
        value="https://example.test",
        providers=["github", "google"] if v == "social" else (),
    ),
    "SplitButton": lambda v: blocks.SplitButton(
        "Send",
        [blocks.ActionSpec("later", "Send later"), blocks.ActionSpec("draft", "Save draft")],
        variant=v or "split",
    ),
    "CardCarousel": lambda v: blocks.CardCarousel(
        [
            {"key": "forest", "title": "Forest", "description": "Green and quiet"},
            {"key": "coast", "title": "Coast", "description": "Wind and waves"},
        ],
        variant=v or "cards",
        title="Trips",
        price="$120",
        height=200,
    ),
    "SortableList": lambda v: blocks.SortableList(
        [
            {"key": "a", "label": "Alpha", "cells": ["Alpha", "1"]},
            {"key": "b", "label": "Beta", "cells": ["Beta", "2"]},
        ],
        variant=v or "list",
        columns=["Name", "Rank"] if v == "table" else None,
    ),
    "UploadPanel": lambda v: blocks.UploadPanel(accept=["image/*"]),
    "InputBlock": lambda v: blocks.InputBlock(
        v or "contained",
        label="Your input",
        placeholder="Type here",
        provider=(lambda q: [f"{q} one", f"{q} two"]) if v == "autocomplete-loading" else None,
        validator=(lambda s: None if "@" in s else "needs @") if v == "validation" else None,
    ),
    "ChoiceCard": lambda v: blocks.ChoiceCard(
        v or "checkbox",
        [
            blocks.ChoiceOption(k, k.upper(), image=PIXEL if v == "image" else None)
            for k in ("alpha", "beta")
        ],
        selected=["alpha"],
        label="Pick",
    ),
    "LanguagePicker": lambda v: blocks.LanguagePicker(["en", "de", "fr"], value="en"),
    "LabeledSlider": _slider,
    "TableBlock": lambda v: blocks.TableBlock(
        [{"key": "name", "title": "Name"}, {"key": "qty", "title": "Qty"}],
        variant=v or "sort",
        rows=TABLE_ROWS,
        height=160,
    ),
    "FilterPanel": lambda v: blocks.FilterPanel(
        [{"key": "q", "label": "Search", "kind": "search"}],
    ),
    "EmptyState": lambda v: blocks.EmptyState("Nothing here yet", description="Add an item"),
    "TerminalPanel": lambda v: _terminal_panel(),
    "ProcessOutput": lambda v: _process_output(),
}

# Terminal samples write fixed ANSI text: a preview never starts a process.
TERMINAL_SAMPLE = (
    "\x1b[1m$ pytest -q\x1b[0m\r\n"
    "\x1b[32m........................................\x1b[0m [100%]\r\n"
    "\x1b[32m40 passed\x1b[0m in 0.42s\r\n"
)


def _terminal_panel() -> ui.Component:
    panel = blocks.TerminalPanel("Shell", height=160)
    panel.terminal.write(TERMINAL_SAMPLE)
    return panel


def _process_output() -> ui.Component:
    out = blocks.ProcessOutput("Build", height=120)
    out.terminal.write("compiling app.py\r\n\x1b[31mwarning: unused import os\x1b[0m\r\ndone\r\n")
    return out


def block_preview(name: str, variant: str | None) -> ui.Component:
    """Build the sample of block ``name`` in ``variant`` into the current container."""
    return SAMPLES[name](variant)

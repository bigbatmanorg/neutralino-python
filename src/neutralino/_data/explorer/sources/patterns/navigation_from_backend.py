"""Navigation as Python data: a side menu and an actions menu built from one list.

Run: uv run python examples/patterns/navigation_from_backend.py

``ITEMS`` is plain data (a server, a plugin list or a permission check could
produce it). Every route shares the same ``Nav``: a ``NavLink`` per visible item
with a named icon from ``ICONS`` (an unknown name falls back to ``circle``, it
never breaks the page), an optional badge and a disabled flag. A ``ui.Menu``
lists the same destinations. ``Nav.set_item`` changes an item at run time (a new
badge count, hidden, disabled) and every rendered copy updates live; a click
navigates with ``Window.navigate``.
"""

from __future__ import annotations

from typing import Any

from neutralino import ui

ICONS = {"home": "home", "mail": "inbox", "chart": "chart-bar", "gear": "settings"}
FALLBACK_ICON = "circle"
ITEMS: list[dict[str, Any]] = [
    {"id": "home", "label": "Home", "route": "/", "icon": "home"},
    {"id": "inbox", "label": "Inbox", "route": "/inbox", "icon": "mail", "badge": "3"},
    {"id": "reports", "label": "Reports", "route": "/reports", "icon": "chart"},
    {"id": "admin", "label": "Admin", "route": "/admin", "icon": "not-an-icon", "hidden": True},
]


def icon_for(name: str | None) -> Any:
    """The registry icon behind an application icon name (unknown names fall back)."""
    return ICONS.get(name or "", FALLBACK_ICON)


def go(route: str) -> None:
    window = ui.current_window()
    if window is not None:
        window.navigate(route)


class Nav:
    """The side navigation of one page; all instances follow ``items``."""

    def __init__(self, items: ui.State[list[dict[str, Any]]], current: str) -> None:
        self.items = items
        self.current = current
        self.links: dict[str, ui.NavLink] = {}
        self.badges: dict[str, ui.Badge] = {}
        self.icons: dict[str, ui.Icon] = {}
        self.menu_items: dict[str, ui.MenuItem] = {}
        with ui.Stack(gap="xs", styles={"width": "200px"}):
            for it in items.value:
                with ui.detached():  # slot content, attached by the NavLink below
                    icon = ui.Icon(icon_for(it.get("icon")), size=18)
                    badge = ui.Badge(it.get("badge") or "", size="xs", circle=True)
                self.icons[it["id"]], self.badges[it["id"]] = icon, badge
                self.links[it["id"]] = ui.NavLink(
                    label=it["label"],
                    active=it["route"] == current,
                    left_section=icon,
                    right_section=badge,
                    on_click=lambda ev, route=it["route"]: go(route),
                )
            with ui.detached():
                trigger = ui.Button("Go to", variant="default")
            self.trigger = trigger
            with ui.Menu(target=trigger, position="bottom-start"):
                for it in items.value:
                    self.menu_items[it["id"]] = ui.MenuItem(
                        label=it["label"], on_click=lambda ev, route=it["route"]: go(route)
                    )
        self.sub = items.subscribe(self.refresh, immediate=True)

    def refresh(self, items: list[dict[str, Any]]) -> None:
        for it in items:
            hidden = bool(it.get("hidden"))
            link = self.links[it["id"]]
            link.update(visible=not hidden, disabled=bool(it.get("disabled")))
            self.menu_items[it["id"]].update(visible=not hidden, disabled=bool(it.get("disabled")))
            badge = it.get("badge") or ""
            self.badges[it["id"]].update(text=badge, visible=bool(badge))
            self.icons[it["id"]].update(name=icon_for(it.get("icon")))


def build(app: ui.Application | ui.AsyncApplication) -> dict[str, Any]:
    items: ui.State[list[dict[str, Any]]] = ui.State([dict(i) for i in ITEMS])
    navs: dict[str, Nav] = {}

    def set_item(item_id: str, **changes: Any) -> None:
        """Change one item (``badge``, ``hidden``, ``disabled``, ``icon``); every page follows."""
        items.set([{**i, **changes} if i["id"] == item_id else i for i in items.value])

    for it in ITEMS:
        with app.page(it["route"]), ui.Group(align="flex-start", gap="xl", wrap="nowrap"):
            navs[it["id"]] = Nav(items, it["route"])
            with ui.Stack(gap="xs"):
                ui.Title(it["label"], order=3)
                ui.Text(f"This is the {it['label']} page")
    return {"items": items, "navs": navs, "set_item": set_item}


def main() -> None:
    app = ui.Application(title="Navigation from Python", width=640, height=380)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

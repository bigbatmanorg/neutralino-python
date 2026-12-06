"""Structure rules of a design: where a component may stand (spec 04, F04).

One table, as data, of the rules the renderer applies when it draws a page:

* **parents**: a compound part needs one of the named types *above* it (an
  ancestor, not necessarily the direct parent), because it reads its Mantine
  parent's context. Two sources, both the renderer's own: ``STANDALONE`` in
  ``renderer/src/adapters/display.tsx`` (mirrored in :data:`STANDALONE_NEEDS`;
  a unit test pins the two tables equal) and the contracts' ``renderer.parent``
  (read from the contracts, not copied).
* **accepts**: a container whose adapter turns its children into parts
  (Tabs, Stepper, Tour, SplitPane, Timeline) takes only those types in that
  slot; anything else would be dropped or drawn wrong.

:func:`check_page` reports ``INVALID_PARENT`` for a node that breaks a rule;
``design.validate_design`` (and so ``apply_commands``) refuses such a page.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from typing import Any, cast

__all__ = [
    "ACCEPTS",
    "NARROWER",
    "STANDALONE_NEEDS",
    "allowed_parents",
    "check_page",
    "slot_rules",
]

# renderer/src/adapters/display.tsx STANDALONE[type].needs (pinned by a test).
STANDALONE_NEEDS: dict[str, tuple[str, ...]] = {
    "CardSection": ("Card",),
    "GridColumn": ("Grid",),
    "ToolbarGroup": ("Toolbar",),
    "ToolbarDivider": ("Toolbar",),
    "ToolbarToggle": ("Toolbar",),
    "ToolbarToggleGroup": ("Toolbar",),
    "ToolbarToggleItem": ("ToolbarToggleGroup",),
    "ListItem": ("List",),
    "AccordionItem": ("Accordion",),
    "DataListItem": ("DataList",),
}

# (container type, slot) -> the only types that slot takes. The adapters of
# these containers build their parts from the children (navigation.tsx
# stepper/tour, display.tsx splitter/timeline) or Mantine expects only them
# (Tabs: one TabsList with the TabsTab buttons, one TabsPanel per tab).
ACCEPTS: dict[tuple[str, str], tuple[str, ...]] = {
    ("Tabs", "children"): ("TabsList", "TabsPanel"),
    ("Stepper", "children"): ("StepperStep",),
    ("Tour", "children"): ("TourStep",),
    ("SplitPane", "children"): ("SplitterPane",),
    ("Timeline", "children"): ("TimelineItem",),
}

# Narrower than the renderer's ``renderer.parent`` where the contract says so:
# the TabsTab buttons belong in the TabsList ("Children are one TabsList (with
# TabsTab buttons) and one TabsPanel per tab"), not in a panel.
NARROWER: dict[str, tuple[str, ...]] = {"TabsTab": ("TabsList",)}


@functools.cache
def _table() -> dict[str, tuple[str, ...]]:
    from .design import contracts

    out = dict(STANDALONE_NEEDS)
    for name, c in contracts().items():
        renderer = cast("Mapping[str, Any]", c.get("renderer") or {})
        parents = renderer.get("parent")
        if isinstance(parents, list):
            merged = {*out.get(name, ()), *(str(p) for p in cast("list[Any]", parents))}
            out[name] = tuple(sorted(merged))
    for (container, _slot), types in ACCEPTS.items():
        for t in types:  # a part a container takes cannot stand anywhere else
            out[t] = tuple(sorted({*out.get(t, ()), container}))
    out.update(NARROWER)
    return out


def allowed_parents(ctype: str) -> list[str] | None:
    """The types one of which must stand above a ``ctype`` node (an ancestor
    on the page), or None: it may stand anywhere."""
    found = _table().get(ctype)
    return list(found) if found else None


def slot_rules(ctype: str) -> dict[str, dict[str, Any]]:
    """``{slot: {"multiple": bool, "accepts": [type] | None}}`` for every
    slot of ``ctype`` (``children`` first when it takes children)."""
    from .design import contracts

    c = contracts().get(ctype)
    if c is None:
        return {}
    out: dict[str, dict[str, Any]] = {}
    if c.get("children"):
        out["children"] = {"multiple": True, "accepts": _accepts(ctype, "children")}
    for s in cast("list[Any]", c.get("slots") or []):
        if isinstance(s, dict):
            name = str(cast("dict[str, Any]", s)["name"])
            out[name] = {
                "multiple": bool(cast("dict[str, Any]", s).get("multiple")),
                "accepts": _accepts(ctype, name),
            }
    return out


def _accepts(ctype: str, slot: str) -> list[str] | None:
    found = ACCEPTS.get((ctype, slot))
    return list(found) if found else None


def check_page(root: Mapping[str, Any], path: str, err: Callable[..., None]) -> None:
    """Report every node of a structurally valid page tree that breaks a rule
    (``err(code, path, message, node)``)."""
    table = _table()
    # (node, path, ancestor types, container type, slot)
    stack: list[tuple[Mapping[str, Any], str, tuple[str, ...], str | None, str]] = [
        (root, path, (), None, "children")
    ]
    while stack:
        node, at, ancestors, container, slot = stack.pop()
        ctype = str(node["type"])
        nid = str(node["id"])
        if container is not None:
            accepts = ACCEPTS.get((container, slot))
            if accepts is not None and ctype not in accepts:
                err(
                    "INVALID_PARENT",
                    at,
                    f"{container} takes only {' / '.join(accepts)} in {slot!r}, not {ctype}",
                    nid,
                )
        needs = table.get(ctype)
        if needs and not set(needs) & set(ancestors):
            err(
                "INVALID_PARENT",
                at,
                f"{ctype} must stand inside {' / '.join(needs)}",
                nid,
            )
        below = (*ancestors, ctype)
        kids: list[tuple[Mapping[str, Any], str, tuple[str, ...], str | None, str]] = []
        for i, c in enumerate(cast("list[Any]", node.get("children") or [])):
            kids.append((c, f"{at}.children[{i}]", below, ctype, "children"))
        for name, items in cast("dict[str, Any]", node.get("slots") or {}).items():
            for i, c in enumerate(cast("list[Any]", items)):
                kids.append((c, f"{at}.slots.{name}[{i}]", below, ctype, str(name)))
        stack.extend(reversed(kids))

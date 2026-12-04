"""Build components from the ``examples`` declared in contracts/ui/components.

Shared by the generic unit test (every contract constructs and serialises)
and the real-runtime family smoke (every example renders without errors).
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from typing import Any

from neutralino import ui
from neutralino.ui._component import Component

REGISTRY_PATH = "_data/ui/contracts.json"


def registry() -> list[dict[str, Any]]:
    from importlib.resources import files

    data = json.loads((files("neutralino") / REGISTRY_PATH).read_text("utf-8"))
    return list(data["components"])


def families() -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {}
    for c in registry():
        out.setdefault(c["family"], []).append(c)
    return out


def examples(c: Mapping[str, Any]) -> Iterator[tuple[int, Mapping[str, Any]]]:
    yield from enumerate(c.get("examples", []))


def _node(spec: Mapping[str, Any]) -> Component:
    cls = getattr(ui, spec["type"])
    kw: dict[str, Any] = dict(spec.get("props", {}))
    for slot, kids in spec.get("slots", {}).items():
        built = [_node(k) for k in kids]
        kw[slot] = built if len(built) != 1 else built[0]
    with ui.detached():
        comp = cls(**kw)
    for k in spec.get("children", []):
        comp.add(_node(k))
    return comp


def build(c: Mapping[str, Any], example: Mapping[str, Any]) -> Component:
    """Construct one example as a detached component (attach it yourself)."""
    return _node({"type": c["name"], **{k: v for k, v in example.items() if k != "title"}})

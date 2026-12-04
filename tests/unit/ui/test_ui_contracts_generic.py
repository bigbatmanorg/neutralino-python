"""Every contract: has examples, constructs from them, serialises to a valid node,
and agrees with the generated class (props, events, slots). No runtime needed."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._component import Component
from neutralino.ui._protocol import check_value
from tests.ui.contract_examples import build, examples, registry

CONTRACTS = registry()
_COV = Path(__file__).resolve().parents[3] / "contracts" / "ui" / "showcase-coverage.json"
SEED_ONLY = set(json.loads(_COV.read_text())["frozen"]["seed_only"])
IDS = [c["name"] for c in CONTRACTS]


def _all_examples() -> list[Any]:
    return [pytest.param(c, ex, id=f"{c['name']}[{i}]") for c in CONTRACTS for i, ex in examples(c)]


@pytest.mark.parametrize("c", CONTRACTS, ids=IDS)
def test_contract_has_examples_and_sources(c: dict[str, Any]) -> None:
    assert c.get("examples"), f"{c['name']}: add at least one example to its contract"
    assert c["sources"] or c["name"] in SEED_ONLY, f"{c['name']}: no coverage rows"
    ids = {e["id"] for e in json.loads(_COV.read_text())["entries"]}
    assert set(c["sources"]) <= ids, set(c["sources"]) - ids


@pytest.mark.parametrize("c", CONTRACTS, ids=IDS)
def test_generated_class_matches_contract(c: dict[str, Any]) -> None:
    cls = getattr(ui, c["name"])
    assert issubclass(cls, Component)
    assert c["name"] == cls.TYPE
    assert {p["name"] for p in c["props"]} == set(cls.PROPS)
    assert {e["name"] for e in c["events"]} == set(cls.EVENTS)
    assert tuple(s["name"] for s in c["slots"]) == cls.SLOTS
    assert bool(c["children"]) == cls.CHILDREN
    for p in c["props"]:
        assert cls.PROPS[p["name"]].wire == p["wire"]
        assert cls.PROPS[p["name"]].kind == p["kind"]


@pytest.mark.parametrize(("c", "ex"), _all_examples())
def test_example_constructs_and_serialises(c: dict[str, Any], ex: dict[str, Any]) -> None:
    comp = build(c, ex)
    node = comp.to_node()
    assert node["type"] == c["name"]
    check_value(node)  # finite, JSON-safe, bounded
    json.dumps(node, allow_nan=False)
    wire = {p["wire"] for p in c["props"]} | {
        "className",
        "style",
        "aria-label",
        "visible",
        "visibleFrom",
        "hiddenFrom",
    }
    assert set(node["props"]) <= wire, set(node["props"]) - wire
    for slot in ex.get("slots", {}):
        assert node["slots"].get(slot), f"slot {slot} empty"
    if ex.get("children"):
        assert len(node["slots"]["children"]) == len(ex["children"])


@pytest.mark.parametrize("c", CONTRACTS, ids=IDS)
def test_unknown_prop_rejected(c: dict[str, Any]) -> None:
    cls = getattr(ui, c["name"])
    with ui.detached(), pytest.raises(TypeError):
        cls(definitely_not_a_prop=1)


def test_registry_names_unique_and_exported() -> None:
    assert len(IDS) == len(set(IDS))
    for n in IDS:
        assert n in ui.__all__, n

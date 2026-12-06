"""F04: structure rules (development/structure.py): parents and slot rules."""

from __future__ import annotations

import itertools
import re
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import design, structure
from neutralino.development.design import DesignError, apply_commands, errors, new_design

REPO = Path(__file__).resolve().parents[2]
DISPLAY_TSX = REPO / "renderer" / "src" / "adapters" / "display.tsx"


def test_standalone_table_equals_the_renderers() -> None:
    text = DISPLAY_TSX.read_text("utf-8")
    block = text[text.index("const STANDALONE") :]
    block = block[: block.index("\n};")]
    found = {
        name: tuple(re.findall(r"'(\w+)'", needs))
        for name, needs in re.findall(r"^\s+(\w+): \{\s*needs: \[([^\]]*)\]", block, re.M)
    }
    assert found, "STANDALONE not found in display.tsx"
    assert found == structure.STANDALONE_NEEDS


def test_accepts_names_real_types_and_slots() -> None:
    comps = design.contracts()
    for (container, slot), types in structure.ACCEPTS.items():
        assert slot in structure.slot_rules(container), (container, slot)
        assert all(t in comps for t in types)


def _page(*children: dict[str, Any]) -> dict[str, Any]:
    doc = new_design()
    doc["pages"][0]["root"]["children"] = list(children)
    return doc


def _n(nid: str, ctype: str, *children: dict[str, Any], **props: Any) -> dict[str, Any]:
    node: dict[str, Any] = {"id": nid, "type": ctype, "props": props}
    if children:
        node["children"] = list(children)
    return node


def _codes(doc: dict[str, Any]) -> list[tuple[str, str]]:
    return [(d.code, d.path) for d in errors(design.validate_design(doc))]


@pytest.mark.parametrize(
    ("doc", "path"),
    [
        (_page(_n("c", "GridColumn")), "$.pages[0].root.children[0]"),
        (
            _page(_n("t", "Tabs", _n("x", "Text", text="no"))),
            "$.pages[0].root.children[0].children[0]",
        ),
        (_page(_n("s", "StepperStep", label="a")), "$.pages[0].root.children[0]"),
        (
            _page(_n("s", "SplitPane", _n("x", "Text", text="no"))),
            "$.pages[0].root.children[0].children[0]",
        ),
    ],
)
def test_a_node_under_a_wrong_parent_is_invalid(doc: dict[str, Any], path: str) -> None:
    assert ("INVALID_PARENT", path) in _codes(doc)


def test_parts_are_valid_below_their_parent_not_only_directly() -> None:
    tabs = _n(
        "tabs",
        "Tabs",
        _n("list", "TabsList", _n("tab", "TabsTab", label="A", value="a")),
        _n("panel", "TabsPanel", _n("x", "Text", text="A"), value="a"),
        value="a",
    )
    grid = _n("g", "Grid", _n("col", "GridColumn", _n("box", "Box", _n("t", "Text", text="x"))))
    assert _codes(_page(tabs, grid)) == []


def _cmd(**kw: Any) -> dict[str, Any]:
    return {"page": "main", **kw}


def test_insert_and_move_refuse_a_wrong_parent() -> None:
    doc = _page(_n("g", "Grid", _n("col", "GridColumn")))
    with pytest.raises(DesignError) as e:
        apply_commands(
            doc,
            [
                _cmd(
                    op="insert_node",
                    parent="root",
                    slot="children",
                    index=0,
                    node=_n("c2", "GridColumn"),
                )
            ],
        )
    assert e.value.diagnostics[0].code == "INVALID_PARENT"
    with pytest.raises(DesignError) as e:
        apply_commands(
            doc, [_cmd(op="move_node", node="col", parent="root", slot="children", index=0)]
        )
    assert e.value.diagnostics[0].code == "INVALID_PARENT"


def test_every_contract_example_validates_under_its_required_parent() -> None:
    # The contract examples are real usage: none may break a structure rule
    # once a part stands under the parent it needs.
    counter = itertools.count()

    def node(e: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": f"n{next(counter)}",
            "type": e["type"],
            "props": e.get("props", {}),
        }
        if e.get("children"):
            out["children"] = [node(c) for c in e["children"]]
        if e.get("slots"):
            out["slots"] = {k: [node(c) for c in v] for k, v in e["slots"].items()}
        return out

    bad: list[Any] = []
    for name, c in design.contracts().items():
        for ex in c.get("examples") or []:
            tree = node({"type": name, **ex})
            needs = structure.allowed_parents(name)
            while needs:  # wrap in the first allowed parent, and its own, ...
                tree = {
                    "id": f"n{next(counter)}",
                    "type": needs[0],
                    "props": {},
                    "children": [tree],
                }
                needs = structure.allowed_parents(needs[0])
            root = {"id": "root", "type": "Stack", "props": {}, "children": [tree]}
            structure.check_page(root, "$", lambda *a, name=name: bad.append((name, a)))
    assert bad == []


def test_slot_rules_and_parents() -> None:
    rules = structure.slot_rules("AppShell")
    assert set(rules) == {"children", "header", "navbar", "aside", "footer", "main"}
    assert rules["header"] == {"multiple": True, "accepts": None}
    assert structure.slot_rules("Tabs")["children"]["accepts"] == ["TabsList", "TabsPanel"]
    assert structure.slot_rules("Stepper")["completed"] == {"multiple": False, "accepts": None}
    assert structure.slot_rules("Nope") == {}
    assert structure.allowed_parents("Button") is None
    assert structure.allowed_parents("GridColumn") == ["Grid"]
    assert structure.allowed_parents("TabsTab") == ["TabsList"]
    assert structure.allowed_parents("MenuItem") == ["Menu", "MenuSub", "MenubarMenu"]


def test_catalogue_entries_carry_parents_and_slots_info() -> None:
    from neutralino.designer import DesignerService

    by = {c["name"]: c for c in DesignerService().catalogue()["components"]}
    assert by["GridColumn"]["parents"] == ["Grid"]
    assert by["Button"]["parents"] is None
    assert by["AppShell"]["slots_info"]["navbar"]["multiple"] is True
    assert by["Text"]["slots_info"] == structure.slot_rules("Text")

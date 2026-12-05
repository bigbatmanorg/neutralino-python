"""F02-02: the design document (spec 03): validation against the component
contracts and the real SDK classes, bindings, and the command set (all or
nothing)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import design
from neutralino.development.design import DesignError, apply_commands, errors, validate_design

REPO = Path(__file__).resolve().parents[2]
FIXTURES = REPO / "final-cycle" / "fixtures"


def example() -> dict[str, Any]:
    doc = json.loads((FIXTURES / "example-design.json").read_text("utf-8"))
    doc["contract_digest"] = design.contract_digest()
    return doc


def codes(doc: Any) -> list[tuple[str, str]]:
    return [(d.code, d.path) for d in errors(validate_design(doc))]


def apply_one(doc: dict[str, Any], **cmd: Any) -> dict[str, Any]:
    return apply_commands(doc, [cmd])


def refused(doc: dict[str, Any], *cmds: dict[str, Any]) -> DesignError:
    before = copy.deepcopy(doc)
    with pytest.raises(DesignError) as e:
        apply_commands(doc, list(cmds))
    assert doc == before  # the input is never modified
    return e.value


# ------------------------------------------------------------- validation
def test_fixture_and_new_design_are_valid() -> None:
    assert validate_design(example()) == []
    doc = design.new_design(title="Demo")
    assert validate_design(doc) == []
    assert doc["windows"] == [{"id": "main", "title": "Demo", "pages": ["main"]}]


def test_contract_drift_is_a_warning() -> None:
    doc = example()
    doc["contract_digest"] = "0" * 64
    diags = validate_design(doc)
    assert [(d.code, d.severity) for d in diags] == [("CONTRACT_DRIFT", "warning")]
    assert errors(diags) == []


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda d: d.update(extra=1), ("UNKNOWN_KEY", "$.extra")),
        (lambda d: d.pop("pages"), ("MISSING", "$.pages")),
        (lambda d: d.update(schema_version=2), ("UNSUPPORTED", "$.schema_version")),
        (lambda d: d.update(project_id="x"), ("INVALID_ARGUMENT", "$.project_id")),
        (lambda d: d.update(revision=-1), ("INVALID_ARGUMENT", "$.revision")),
        (lambda d: d.update(pages=[]), ("INVALID_ARGUMENT", "$.pages")),
        (lambda d: d["pages"][0].update(route="nope"), ("INVALID_ARGUMENT", "$.pages[0].route")),
        (lambda d: d["pages"][0].update(id="9x"), ("INVALID_ARGUMENT", "$.pages[0].id")),
        (
            lambda d: d["pages"].append({**copy.deepcopy(d["pages"][0]), "id": "MAIN"}),
            ("DUPLICATE", "$.pages[1].id"),
        ),
        (
            lambda d: d["pages"][0]["root"]["children"][0].update(type="Nope"),
            ("UNSUPPORTED", "$.pages[0].root.children[0].type"),
        ),
        (
            lambda d: d["pages"][0]["root"]["children"][3]["props"].update(bogus=1),
            ("UNKNOWN_PROP", "$.pages[0].root.children[3].props.bogus"),
        ),
        (
            lambda d: d["pages"][0]["root"]["children"][3].update(
                children=[{"id": "x", "type": "Text", "props": {}}]
            ),
            ("NOT_ALLOWED", "$.pages[0].root.children[3].children"),
        ),
        (
            lambda d: d["pages"][0]["root"]["children"][3].update(
                slots={"nope": [{"id": "x", "type": "Text", "props": {}}]}
            ),
            ("NOT_ALLOWED", "$.pages[0].root.children[3].slots.nope"),
        ),
        (
            lambda d: d["pages"][0]["root"]["children"][3].update(
                slots={
                    "left_section": [
                        {"id": "x", "type": "Text", "props": {}},
                        {"id": "y", "type": "Text", "props": {}},
                    ]
                }
            ),
            ("NOT_ALLOWED", "$.pages[0].root.children[3].slots.left_section"),
        ),
        (
            lambda d: d["pages"][0]["root"]["children"][4].update(id="run"),
            ("DUPLICATE", "$.pages[0].root.children[4].id"),
        ),
        (
            lambda d: d["pages"][0]["root"].update(alias="1"),
            ("INVALID_ARGUMENT", "$.pages[0].root.alias"),
        ),
    ],
)
def test_structural_errors_name_their_path(mutate: Any, expected: tuple[str, str]) -> None:
    doc = example()
    mutate(doc)
    assert expected in codes(doc)


def test_prop_values_are_checked_by_the_real_sdk_classes() -> None:
    doc = example()
    doc["pages"][0]["root"]["children"][0]["props"]["order"] = 9  # Title order is 1..6
    diags = errors(validate_design(doc))
    assert [(d.code, d.node) for d in diags] == [("INVALID_VALUE", "heading")]
    assert diags[0].path == "$.pages[0].root.children[0].props"
    assert errors(validate_design(doc, check_values=False)) == []


def test_slots_are_built_with_the_sdk() -> None:
    doc = example()
    doc["pages"][0]["root"]["children"][3]["slots"] = {
        "left_section": [{"id": "icon", "type": "Text", "props": {"text": "*"}}]
    }
    assert validate_design(doc) == []
    built = design.build_page(doc["pages"][0]["root"])
    assert type(built).__name__ == "Stack"


@pytest.mark.parametrize("bad", [None, 1, "x", [], {"pages": "x"}, {"pages": [1]}])
def test_malformed_documents_are_reported_not_raised(bad: Any) -> None:
    assert errors(validate_design(bad))


def test_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(design.LIMITS, "nodes", 3)
    assert any(c == "LIMIT" for c, _ in codes(example()))
    monkeypatch.setitem(design.LIMITS, "depth", 0)
    assert any(c == "LIMIT" for c, _ in codes(example()))


# ---------------------------------------------------------------- bindings
@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        (lambda d: d["bindings"][0].update(page="nope"), ("NOT_FOUND", "$.bindings[0].page")),
        (
            lambda d: d["bindings"][0]["trigger"].update(node="nope"),
            ("NOT_FOUND", "$.bindings[0].trigger.node"),
        ),
        (
            lambda d: d["bindings"][0]["trigger"].update(event="hover"),
            ("NOT_ALLOWED", "$.bindings[0].trigger.event"),
        ),
        (lambda d: d["bindings"][0].update(function="x"), ("NOT_FOUND", "$.bindings[0].function")),
        (
            lambda d: d["bindings"][0]["arguments"].update(nope={"kind": "literal", "value": 1}),
            ("NOT_FOUND", "$.bindings[0].arguments.nope"),
        ),
        (
            lambda d: d["bindings"][0]["arguments"].pop("query"),
            ("MISSING", "$.bindings[0].arguments"),
        ),
        (
            lambda d: d["bindings"][0]["arguments"]["query"].update(node="nope"),
            ("NOT_FOUND", "$.bindings[0].arguments.query.node"),
        ),
        (
            lambda d: d["bindings"][0]["result"].update(property="nope"),
            ("NOT_FOUND", "$.bindings[0].result.property"),
        ),
        (
            lambda d: d["bindings"][0].update(concurrency="queue"),
            ("INVALID_ARGUMENT", "$.bindings[0].concurrency"),
        ),
        (
            lambda d: d["functions"][0].update(module="a..b"),
            ("INVALID_ARGUMENT", "$.functions[0].module"),
        ),
        (
            lambda d: d["functions"].append(copy.deepcopy(d["functions"][0])),
            ("DUPLICATE", "$.functions[1].id"),
        ),
        (
            lambda d: d["functions"][0]["parameters"].append(
                copy.deepcopy(d["functions"][0]["parameters"][0])
            ),
            ("DUPLICATE", "$.functions[0].parameters[2].name"),
        ),
    ],
)
def test_binding_errors(mutate: Any, expected: tuple[str, str]) -> None:
    doc = example()
    mutate(doc)
    assert expected in codes(doc)


# ---------------------------------------------------------------- commands
def test_fixture_command_applies() -> None:
    cmd = json.loads((FIXTURES / "example-command.json").read_text("utf-8"))
    out = apply_commands(example(), cmd["commands"])
    assert out["pages"][0]["root"]["children"][3]["props"]["label"] == "Generate report"


def test_insert_move_duplicate_and_remove() -> None:
    doc = example()
    doc = apply_one(
        doc,
        op="insert_node",
        page="main",
        parent="root",
        slot="children",
        index=0,
        node={"id": "box", "type": "Card", "props": {"padding": "md"}},
    )
    doc = apply_one(
        doc, op="move_node", page="main", node="output", parent="box", slot="children", index=0
    )
    root = doc["pages"][0]["root"]
    assert root["children"][0]["children"][0]["id"] == "output"
    doc = apply_one(doc, op="duplicate_node", page="main", node="box")
    ids = [c["id"] for c in doc["pages"][0]["root"]["children"]]
    assert ids[:2] == ["box", "box_2"] or ids[1].startswith("box")
    clone = doc["pages"][0]["root"]["children"][1]
    assert clone["children"][0]["id"] != "output"
    doc = apply_one(doc, op="remove_node", page="main", node=clone["id"])
    assert next(c["id"] for c in doc["pages"][0]["root"]["children"]) == "box"


def test_props_alias_and_unset() -> None:
    doc = apply_commands(
        example(),
        [
            {"op": "update_props", "page": "main", "node": "run", "props": {"variant": "light"}},
            {"op": "set_alias", "page": "main", "node": "run", "alias": "run_button"},
            {"op": "unset_props", "page": "main", "node": "run", "properties": ["variant"]},
        ],
    )
    run = doc["pages"][0]["root"]["children"][3]
    assert run["alias"] == "run_button" and run["props"] == {"label": "Run report"}
    doc = apply_one(doc, op="set_alias", page="main", node="run", alias=None)
    assert "alias" not in doc["pages"][0]["root"]["children"][3]


def test_remove_referenced_node_needs_remove_references() -> None:
    e = refused(example(), {"op": "remove_node", "page": "main", "node": "run"})
    assert e.code == "CONFLICT" and e.diagnostics[0].code == "REFERENCED"
    doc = apply_one(example(), op="remove_node", page="main", node="run", remove_references=True)
    assert doc["bindings"] == []


def test_pages_windows_theme_state_functions_and_bindings() -> None:
    page = {
        "id": "about",
        "route": "/about",
        "title": "About",
        "root": {"id": "root", "type": "Stack", "props": {}},
    }
    doc = design.new_design()
    doc = apply_commands(
        doc,
        [
            {"op": "add_page", "page": page},
            {"op": "update_page", "page": "about", "title": "About us"},
            {"op": "set_theme", "theme": {"primary_color": "teal"}},
            {"op": "set_state", "name": "count", "value": 1},
            {
                "op": "set_window",
                "window": {"id": "tools", "title": "Tools", "pages": ["about"]},
            },
        ],
    )
    assert doc["pages"][1]["title"] == "About us"
    assert doc["windows"][0]["pages"] == ["main", "about"]
    assert doc["theme"] == {"primary_color": "teal"} and doc["state"] == {"count": 1}
    doc = apply_commands(
        doc,
        [
            {"op": "remove_window", "id": "tools"},
            {"op": "remove_page", "page": "about"},
            {"op": "set_state", "name": "count", "remove": True},
        ],
    )
    assert [p["id"] for p in doc["pages"]] == ["main"] and doc["state"] == {}
    assert [w["id"] for w in doc["windows"]] == ["main"]

    ex = example()
    fn = copy.deepcopy(ex["functions"][0])
    e = refused(ex, {"op": "remove_function", "id": "make_report"})
    assert e.diagnostics[0].code == "REFERENCED"
    doc = apply_commands(
        ex,
        [
            {"op": "remove_binding", "id": "run_report"},
            {"op": "remove_function", "id": "make_report"},
        ],
    )
    assert doc["functions"] == [] and doc["bindings"] == []
    binding = copy.deepcopy(ex["bindings"][0])
    doc = apply_commands(
        doc, [{"op": "set_function", "function": fn}, {"op": "set_binding", "binding": binding}]
    )
    assert validate_design(doc) == []


@pytest.mark.parametrize(
    ("cmd", "code"),
    [
        ({"op": "nope"}, "UNSUPPORTED"),
        ({"op": "update_props", "page": "main", "node": "run", "props": {}, "x": 1}, "UNKNOWN_KEY"),
        ({"op": "update_props", "page": "main", "node": "nope", "props": {}}, "NOT_FOUND"),
        ({"op": "update_props", "page": "nope", "node": "run", "props": {}}, "NOT_FOUND"),
        ({"op": "update_props", "page": "main", "node": "run"}, "MISSING"),
        (
            {"op": "update_props", "page": "main", "node": "run", "props": {"bogus": 1}},
            "UNKNOWN_PROP",
        ),
        (
            {"op": "update_props", "page": "main", "node": "heading", "props": {"order": 9}},
            "INVALID_VALUE",
        ),
        ({"op": "remove_node", "page": "main", "node": "root"}, "NOT_ALLOWED"),
        (
            {
                "op": "move_node",
                "page": "main",
                "node": "root",
                "parent": "run",
                "slot": "children",
                "index": 0,
            },
            "NOT_ALLOWED",
        ),
        (
            {
                "op": "insert_node",
                "page": "main",
                "parent": "root",
                "slot": "children",
                "index": 0,
                "node": {"id": "run", "type": "Text", "props": {}},
            },
            "DUPLICATE",
        ),
        (
            {
                "op": "insert_node",
                "page": "main",
                "parent": "run",
                "slot": "children",
                "index": 0,
                "node": {"id": "x", "type": "Text", "props": {}},
            },
            "NOT_ALLOWED",
        ),
        ({"op": "remove_page", "page": "main", "remove_references": True}, "NOT_ALLOWED"),
        ({"op": "remove_window", "id": "main"}, "NOT_ALLOWED"),
        ({"op": "remove_binding", "id": "nope"}, "NOT_FOUND"),
    ],
)
def test_invalid_commands(cmd: dict[str, Any], code: str) -> None:
    e = refused(example(), cmd)
    assert e.diagnostics[0].code == code, e.diagnostics


def test_commands_are_all_or_nothing() -> None:
    doc = example()
    e = refused(
        doc,
        {"op": "update_props", "page": "main", "node": "run", "props": {"label": "ok"}},
        {"op": "update_props", "page": "main", "node": "nope", "props": {}},
    )
    assert e.diagnostics[0].path.startswith("$.commands[1]")


def test_command_list_limits() -> None:
    assert refused(example()).diagnostics[0].path == "$.commands"
    many = [{"op": "set_state", "name": "a", "value": 1}] * (design.LIMITS["commands"] + 1)
    assert refused(example(), *many).diagnostics[0].code == "LIMIT"

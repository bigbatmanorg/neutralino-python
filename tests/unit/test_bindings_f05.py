"""F05-01/02: validation of the function descriptor and binding fields added
in reports/final-cycle/F05/DESIGN.md (origin, fingerprint, discovery,
override; parameter intent/constraints/widget/structure/fields; outputs,
transforms, page_build, loading/progress/error/cancel, type checks), and the
JSON schema staying in step with ``bindings.py``."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import bindings, design
from neutralino.development.bindings import annotation_kind
from neutralino.development.design import errors, validate_design

REPO = Path(__file__).resolve().parents[2]
SCHEMA = REPO / "final-cycle" / "contracts" / "design.schema.json"


def doc() -> dict[str, Any]:
    """A page with every input the checks need and a function using them."""
    d = design.new_design(title="F05")
    d["pages"][0]["root"]["children"] = [
        {"id": "path", "type": "TextInput", "props": {"label": "Path", "value": ""}},
        {"id": "count", "type": "NumberInput", "props": {"label": "Count"}},
        {"id": "deep", "type": "Switch", "props": {"label": "Deep"}},
        {"id": "run", "type": "Button", "props": {"label": "Run"}},
        {"id": "stop", "type": "Button", "props": {"label": "Stop"}},
        {"id": "bar", "type": "Progress", "props": {"value": 0}},
        {"id": "out", "type": "Text", "props": {"text": ""}},
        {
            "id": "table",
            "type": "DataTable",
            "props": {"columns": [{"key": "name", "title": "Name"}], "rows": []},
        },
    ]
    d["pages"].append(
        {
            "id": "done",
            "route": "/done",
            "title": "Done",
            "root": {"id": "r2", "type": "Stack", "props": {}},
        }
    )
    d["state"] = {"last": None}
    d["functions"] = [
        {
            "id": "scan",
            "module": "app.functions.files",
            "callable": "scan",
            "execution": "generator",
            "parameters": [
                {
                    "name": "path",
                    "kind": "positional_or_keyword",
                    "type": "Path",
                    "required": True,
                    "intent": "directory",
                },
                {
                    "name": "count",
                    "kind": "keyword_only",
                    "type": "int",
                    "required": False,
                    "default": 3,
                    "default_known": True,
                    "constraints": {"min": 1, "max": 10},
                },
                {
                    "name": "deep",
                    "kind": "keyword_only",
                    "type": "bool | None",
                    "required": False,
                    "default": None,
                },
                {
                    "name": "ctx",
                    "kind": "keyword_only",
                    "type": "CallContext | None",
                    "required": False,
                    "default": None,
                },
            ],
            "returns": "Iterator[str]",
            "origin": {"path": "app/functions/files.py", "line": 12},
            "signature_fingerprint": "a" * 64,
            "source_digest": "b" * 64,
            "discovery": "static",
            "override": False,
            "description": "Scan a folder.",
        }
    ]
    d["bindings"] = [
        {
            "id": "scan_run",
            "page": "main",
            "trigger": {"node": "run", "event": "click"},
            "function": "scan",
            "arguments": {
                "path": {"kind": "component", "node": "path", "property": "value"},
                "count": {"kind": "component", "node": "count", "property": "value"},
                "deep": {"kind": "literal", "value": None},
            },
            "outputs": [
                {"kind": "component", "node": "out", "property": "text"},
                {"kind": "state", "key": "last"},
                {"kind": "notify", "level": "success"},
                {"kind": "navigate", "route": "/done"},
            ],
            "loading": {"node": "run"},
            "progress": {"node": "bar", "property": "value"},
            "error": {"kind": "component", "node": "out", "property": "text"},
            "cancel": {"node": "stop", "event": "click"},
            "concurrency": "latest_wins",
        }
    ]
    return d


def diags(d: dict[str, Any]) -> list[tuple[str, str, str]]:
    return [(x.code, x.path, x.severity) for x in validate_design(d) if x.code != "CONTRACT_DRIFT"]


def test_the_full_shape_is_valid() -> None:
    assert errors(validate_design(doc())) == []
    assert diags(doc()) == []


def b0(d: dict[str, Any]) -> dict[str, Any]:
    return d["bindings"][0]


def f0(d: dict[str, Any]) -> dict[str, Any]:
    return d["functions"][0]


def p(d: dict[str, Any], i: int) -> dict[str, Any]:
    return f0(d)["parameters"][i]


@pytest.mark.parametrize(
    ("mutate", "expected"),
    [
        # descriptor
        (
            lambda d: f0(d).update(origin={"path": "../x.py", "line": 1}),
            ("INVALID_ARGUMENT", "$.functions[0].origin"),
        ),
        (
            lambda d: f0(d).update(origin={"path": "x.py", "line": 0}),
            ("INVALID_ARGUMENT", "$.functions[0].origin"),
        ),
        (
            lambda d: f0(d).update(origin={"path": "/abs/x.py", "line": 3}),
            ("INVALID_ARGUMENT", "$.functions[0].origin"),
        ),
        (
            lambda d: f0(d).update(signature_fingerprint="xyz"),
            ("INVALID_ARGUMENT", "$.functions[0].signature_fingerprint"),
        ),
        (
            lambda d: f0(d).update(source_digest="A" * 64),
            ("INVALID_ARGUMENT", "$.functions[0].source_digest"),
        ),
        (
            lambda d: f0(d).update(discovery="guess"),
            ("INVALID_ARGUMENT", "$.functions[0].discovery"),
        ),
        (lambda d: f0(d).update(override="yes"), ("INVALID_ARGUMENT", "$.functions[0].override")),
        (lambda d: f0(d).update(bogus=1), ("UNKNOWN_KEY", "$.functions[0].bogus")),
        # parameters
        (
            lambda d: p(d, 0).update(intent="url"),
            ("INVALID_ARGUMENT", "$.functions[0].parameters[0].intent"),
        ),
        (
            lambda d: p(d, 0).update(widget="NoSuchWidget"),
            ("NOT_FOUND", "$.functions[0].parameters[0].widget"),
        ),
        (
            lambda d: p(d, 1).update(constraints={"min": "1"}),
            ("INVALID_ARGUMENT", "$.functions[0].parameters[1].constraints.min"),
        ),
        (
            lambda d: p(d, 1).update(constraints={"max_length": -1}),
            ("INVALID_ARGUMENT", "$.functions[0].parameters[1].constraints.max_length"),
        ),
        (
            lambda d: p(d, 1).update(constraints={"options": [{"a": 1}]}),
            ("INVALID_ARGUMENT", "$.functions[0].parameters[1].constraints.options"),
        ),
        (
            lambda d: p(d, 1).update(constraints={"step": 1}),
            ("UNKNOWN_KEY", "$.functions[0].parameters[1].constraints.step"),
        ),
        (
            lambda d: p(d, 1).update(default_known="no"),
            ("INVALID_ARGUMENT", "$.functions[0].parameters[1].default_known"),
        ),
        (
            lambda d: p(d, 1).update(fields=[]),
            ("NOT_ALLOWED", "$.functions[0].parameters[1].fields"),
        ),
        (
            lambda d: p(d, 1).update(structure="record"),
            ("INVALID_ARGUMENT", "$.functions[0].parameters[1].structure"),
        ),
        # trigger
        (
            lambda d: b0(d).update(trigger={"lifecycle": "page_close"}),
            ("INVALID_ARGUMENT", "$.bindings[0].trigger.lifecycle"),
        ),
        (
            lambda d: b0(d).update(trigger={"lifecycle": "page_build", "node": "run"}),
            ("INVALID_ARGUMENT", "$.bindings[0].trigger"),
        ),
        # ctx is never bound
        (
            lambda d: b0(d)["arguments"].update(ctx={"kind": "literal", "value": None}),
            ("NOT_ALLOWED", "$.bindings[0].arguments.ctx"),
        ),
        # transforms
        (
            lambda d: b0(d)["arguments"]["path"].update(transform={"convert": "decimal"}),
            ("INVALID_ARGUMENT", "$.bindings[0].arguments.path.transform.convert"),
        ),
        (
            lambda d: b0(d)["arguments"]["path"].update(transform={"path": [""]}),
            ("INVALID_ARGUMENT", "$.bindings[0].arguments.path.transform.path"),
        ),
        (
            lambda d: b0(d)["arguments"]["path"].update(transform={"eval": "x"}),
            ("UNKNOWN_KEY", "$.bindings[0].arguments.path.transform.eval"),
        ),
        (
            lambda d: b0(d)["arguments"]["deep"].update(transform={"convert": "bool"}),
            ("UNKNOWN_KEY", "$.bindings[0].arguments.deep.transform"),
        ),
        # selection
        (
            lambda d: b0(d)["arguments"].update(
                path={"kind": "selection", "node": "out", "path": []}
            ),
            ("NOT_ALLOWED", "$.bindings[0].arguments.path.node"),
        ),
        # outputs
        (
            lambda d: b0(d)["outputs"].append(
                {"kind": "component", "node": "out", "property": "nope"}
            ),
            ("NOT_FOUND", "$.bindings[0].outputs[4].property"),
        ),
        (
            lambda d: b0(d)["outputs"].append({"kind": "state", "key": "nope"}),
            ("NOT_FOUND", "$.bindings[0].outputs[4].key"),
        ),
        (
            lambda d: b0(d)["outputs"].append({"kind": "notify", "level": "loud"}),
            ("INVALID_ARGUMENT", "$.bindings[0].outputs[4].level"),
        ),
        (
            lambda d: b0(d)["outputs"].append({"kind": "navigate", "route": "/nowhere"}),
            ("NOT_FOUND", "$.bindings[0].outputs[4].route"),
        ),
        (
            lambda d: b0(d)["outputs"].append({"kind": "shell", "cmd": "rm"}),
            ("INVALID_ARGUMENT", "$.bindings[0].outputs[4]"),
        ),
        (
            lambda d: b0(d)["outputs"][0].update(path=[True]),
            ("INVALID_ARGUMENT", "$.bindings[0].outputs[0].path"),
        ),
        (lambda d: b0(d).update(outputs={}), ("INVALID_ARGUMENT", "$.bindings[0].outputs")),
        # loading / progress / error / cancel
        (
            lambda d: b0(d).update(loading={"node": "out"}),
            ("NOT_ALLOWED", "$.bindings[0].loading.node"),
        ),
        (
            lambda d: b0(d).update(loading={"node": "nope"}),
            ("NOT_FOUND", "$.bindings[0].loading.node"),
        ),
        (
            lambda d: b0(d).update(progress={"node": "bar", "property": "nope"}),
            ("NOT_FOUND", "$.bindings[0].progress.property"),
        ),
        (lambda d: f0(d).update(execution="sync"), ("NOT_ALLOWED", "$.bindings[0].progress")),
        (
            lambda d: b0(d).update(error={"kind": "email"}),
            ("INVALID_ARGUMENT", "$.bindings[0].error"),
        ),
        (
            lambda d: b0(d).update(cancel={"node": "bar", "event": "click"}),
            ("NOT_ALLOWED", "$.bindings[0].cancel.event"),
        ),
        (
            lambda d: b0(d).update(cancel={"node": "stop"}),
            ("INVALID_ARGUMENT", "$.bindings[0].cancel"),
        ),
    ],
)
def test_refusals(mutate: Any, expected: tuple[str, str]) -> None:
    d = doc()
    mutate(d)
    assert (*expected, "error") in diags(d)


def test_type_mismatch_is_an_error_when_the_annotation_is_resolved() -> None:
    d = doc()
    b0(d)["arguments"]["count"] = {"kind": "component", "node": "deep", "property": "checked"}
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.count", "error") in diags(d)
    d = doc()
    b0(d)["arguments"]["count"] = {"kind": "literal", "value": "three"}
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.count", "error") in diags(d)
    # null for a required, non-optional parameter
    d = doc()
    b0(d)["arguments"]["path"] = {"kind": "literal", "value": None}
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.path", "error") in diags(d)
    # an explicit conversion fixes a kind mismatch
    d = doc()
    b0(d)["arguments"]["count"] = {
        "kind": "component",
        "node": "path",
        "property": "value",
        "transform": {"convert": "int"},
    }
    assert diags(d) == []
    d = doc()
    b0(d)["arguments"]["count"]["transform"] = {"convert": "str"}
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.count", "error") in diags(d)
    # convert path fits a Path parameter, not an int one
    d = doc()
    b0(d)["arguments"]["path"]["transform"] = {"convert": "path"}
    assert diags(d) == []
    b0(d)["arguments"]["count"] = {
        "kind": "component",
        "node": "path",
        "property": "value",
        "transform": {"convert": "path"},
    }
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.count", "error") in diags(d)


def test_convert_json_reads_a_text_as_any_json_value() -> None:
    d = doc()
    p(d, 1)["type"] = "dict[str, int]"
    b0(d)["arguments"]["count"] = {"kind": "component", "node": "path", "property": "value"}
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.count", "error") in diags(d)
    b0(d)["arguments"]["count"]["transform"] = {"convert": "json"}
    assert diags(d) == []


def test_unresolved_annotation_is_a_warning_only() -> None:
    d = doc()
    p(d, 1)["type"] = "Quantity"
    assert diags(d) == [("TYPE_MISMATCH", "$.bindings[0].arguments.count", "warning")]
    assert errors(validate_design(d)) == []
    p(d, 1)["type"] = "Any"
    assert diags(d) == []


def test_lifecycle_trigger_and_result_shorthand_are_valid() -> None:
    d = doc()
    b0(d)["trigger"] = {"lifecycle": "page_build"}
    b0(d)["result"] = {"node": "out", "property": "text", "path": ["a", 0]}
    del b0(d)["cancel"]
    assert diags(d) == []


def test_selection_path_and_error_notify_are_valid() -> None:
    d = doc()
    p(d, 0).update(type="list[str]")
    p(d, 0).pop("intent")
    b0(d)["arguments"]["path"] = {"kind": "selection", "node": "table", "path": ["name"]}
    b0(d)["error"] = {"kind": "notify"}
    assert diags(d) == []
    p(d, 0).update(type="int")
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.path", "error") in diags(d)


def dataclass_doc() -> dict[str, Any]:
    d = doc()
    p(d, 0).update(
        type="Options",
        structure="dataclass",
        fields=[
            {"name": "root", "type": "str", "required": True},
            {
                "name": "limit",
                "type": "int",
                "required": False,
                "default": 5,
                "default_known": True,
            },
        ],
    )
    p(d, 0).pop("intent")
    b0(d)["arguments"]["path"] = {
        "kind": "fields",
        "fields": {
            "root": {"kind": "component", "node": "path", "property": "value"},
            "limit": {"kind": "component", "node": "count", "property": "value"},
        },
    }
    return d


def test_fields_source_fills_a_dataclass() -> None:
    assert diags(dataclass_doc()) == []
    d = dataclass_doc()
    del b0(d)["arguments"]["path"]["fields"]["root"]
    assert ("MISSING", "$.bindings[0].arguments.path.fields", "error") in diags(d)
    d = dataclass_doc()
    b0(d)["arguments"]["path"]["fields"]["nope"] = {"kind": "literal", "value": 1}
    assert ("NOT_FOUND", "$.bindings[0].arguments.path.fields.nope", "error") in diags(d)
    d = dataclass_doc()
    b0(d)["arguments"]["path"]["fields"]["limit"] = {"kind": "literal", "value": "x"}
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.path.fields.limit", "error") in diags(d)
    d = doc()
    b0(d)["arguments"]["count"] = {"kind": "fields", "fields": {}}
    assert ("NOT_ALLOWED", "$.bindings[0].arguments.count", "error") in diags(d)


def test_enum_parameter_checks_against_its_options() -> None:
    d = doc()
    p(d, 1).update(type="Color", structure="enum", constraints={"options": ["red", "green"]})
    p(d, 1).pop("default")
    assert ("TYPE_MISMATCH", "$.bindings[0].arguments.count", "error") in diags(d)
    b0(d)["arguments"]["count"] = {"kind": "component", "node": "path", "property": "value"}
    assert diags(d) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("str", ("str", False)),
        ("int | None", ("int", True)),
        ("None | float", ("float", True)),
        ("Optional[bool]", ("bool", True)),
        ("typing.Optional[Path]", ("path", True)),
        ("pathlib.Path", ("path", False)),
        ("list[str]", ("list_str", False)),
        ("list[dict[str, Any]]", ("list", False)),
        ("dict[str, int]", ("dict", False)),
        ("datetime.date", ("date", False)),
        ("datetime", ("datetime", False)),
        ('Literal["a", "b"]', ("str", False)),
        ("Literal[1, 2] | None", ("int", True)),
        ("Literal[1, 'a']", (None, False)),
        ("int | str", (None, False)),
        ("Any", (None, False)),
        ("Color", (None, False)),
        ("", (None, False)),
        ("def (", (None, False)),
        ("__import__('os')", (None, False)),
    ],
)
def test_annotation_kind(text: str, expected: tuple[str | None, bool]) -> None:
    assert annotation_kind(text) == expected


def test_existing_designs_stay_valid() -> None:
    fixture = json.loads(
        (REPO / "final-cycle" / "fixtures" / "example-design.json").read_text("utf-8")
    )
    fixture["contract_digest"] = design.contract_digest()
    assert validate_design(copy.deepcopy(fixture)) == []


def test_schema_enums_match_the_validator() -> None:
    defs = json.loads(SCHEMA.read_text("utf-8"))["$defs"]
    sources = {s["properties"]["kind"]["const"] for s in defs["source"]["oneOf"]}
    assert sources == set(bindings.SOURCE_KINDS)
    assert tuple(defs["transform"]["properties"]["convert"]["enum"]) == bindings.CONVERSIONS
    param = defs["parameter"]["properties"]
    assert tuple(param["intent"]["enum"]) == bindings.INTENTS
    assert set(param) == bindings._PARAM_KEYS  # pyright: ignore[reportPrivateUsage]
    assert set(param["constraints"]["properties"]) == bindings._CONSTRAINT_KEYS  # pyright: ignore[reportPrivateUsage]
    assert set(defs["function"]["properties"]) == bindings._FUNCTION_KEYS  # pyright: ignore[reportPrivateUsage]
    assert set(defs["binding"]["properties"]) == bindings._BINDING_KEYS  # pyright: ignore[reportPrivateUsage]
    assert tuple(defs["binding"]["properties"]["concurrency"]["enum"]) == bindings.CONCURRENCY
    assert tuple(defs["function"]["properties"]["discovery"]["enum"]) == bindings.DISCOVERY
    outputs = {o["properties"]["kind"]["const"] for o in defs["output"]["oneOf"]}
    assert outputs == {"component", "state", "notify", "navigate"}
    levels = defs["output"]["oneOf"][2]["properties"]["level"]["enum"]
    assert tuple(levels) == bindings.NOTIFY_LEVELS

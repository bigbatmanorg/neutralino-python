"""P04.08 server-driven schemas: validation and building (no runtime)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.execution import ExecutionEngine
from neutralino.ui.schema import SchemaError, SchemaLimits


@dataclass
class FakeCore:
    engine: ExecutionEngine
    limits: ui.UiLimits = field(default_factory=ui.UiLimits)
    errors: list[Any] = field(default_factory=list[Any])

    def report_error(
        self, window: Any, err: BaseException, where: str, *, notify: bool = True
    ) -> None:
        self.errors.append((where, err))


@dataclass
class FakeWindow:
    core: FakeCore


@pytest.fixture
async def window() -> AsyncIterator[FakeWindow]:
    engine = ExecutionEngine()
    yield FakeWindow(FakeCore(engine))
    await engine.shutdown(grace=0.1)


def actions() -> ui.schema.Actions:
    a = ui.schema.Actions()
    a.add("save", lambda ev: None)
    a.add_provider("rows", lambda q: ui.TablePage(rows=[], total=0))
    return a


def test_builds_typed_tree_with_keys_slots_and_bound_actions() -> None:
    got: list[ui.schema.ActionEvent] = []
    a = ui.schema.Actions()
    a.add("save", got.append)
    tree = ui.schema.build(
        {
            "type": "Stack",
            "props": {"gap": "sm"},
            "children": [
                {"type": "Title", "props": {"text": "Hi", "order": 2}, "key": "title"},
                {
                    "type": "Button",
                    "props": {"label": "Save"},
                    "slots": {"left_section": [{"type": "Icon", "props": {"name": "check"}}]},
                    "on": {"click": {"action": "save", "args": {"id": 3}}},
                    "key": "save",
                },
            ],
        },
        actions=a,
    )
    assert isinstance(tree.root, ui.Stack) and tree.root.get_prop("gap") == "sm"
    title, button = tree.root.children
    assert tree.refs == {"title": title, "save": button}
    assert isinstance(button, ui.Button) and len(button.slot("left_section")) == 1
    # the binding calls the registered action with the static args and the event
    h = button.handlers("click")[0]
    ev = button._on_client_event("click", {})  # pyright: ignore[reportPrivateUsage]
    h.fn(ev)
    assert got[0].name == "save" and got[0].args == {"id": 3} and got[0].sender is button


def test_build_inside_container_attaches_root() -> None:
    with ui.Stack() as outer:
        tree = ui.schema.build({"type": "Text", "props": {"text": "x"}})
    assert outer.children == (tree.root,)


@pytest.mark.parametrize(
    ("spec", "where"),
    [
        ({"type": "Nope"}, "unknown or not allowed component type"),
        ({"type": "CustomComponent"}, "not allowed"),
        ({"type": "Portal", "props": {"target": "x"}}, "not allowed"),
        ({"type": "Text", "props": {"colour": "red"}}, "no schema prop"),
        ({"type": "Button", "props": {"label": "x", "on_click": "alert(1)"}}, "no schema prop"),
        ({"type": "Html", "props": {"html": "x", "trusted": True}}, "no schema prop 'trusted'"),
        ({"type": "Anchor", "props": {"text": "x", "href": "javascript:alert(1)"}}, "executable"),
        ({"type": "Anchor", "props": {"text": "x", "href": "JavaScript :alert(1)"}}, "executable"),
        ({"type": "Image", "props": {"src": "data:text/html;base64,PHNjcmlwdD4="}}, "executable"),
        ({"type": "Text", "props": {"text": "<script>alert(1)</script>"}}, "executable"),
        ({"type": "Text", "props": {"text": "<img src=x onerror=alert(1)>"}}, "executable"),
        (
            {"type": "Text", "props": {"text": "x", "styles": {"width": "expression(alert(1))"}}},
            "executable",
        ),
        ({"type": "Button", "props": {"label": "x"}, "on": {"click": "rm"}}, "not registered"),
        ({"type": "Button", "props": {"label": "x"}, "on": {"hover": "save"}}, "no event"),
        (
            {
                "type": "Button",
                "props": {"label": "x"},
                "on": {"click": {"action": "save", "code": "x"}},
            },
            "binding",
        ),
        (
            {
                "type": "Button",
                "props": {"label": "x"},
                "on": {"click": {"action": "save", "args": {"x": "y" * 5000}}},
            },
            "args larger",
        ),
        ({"type": "Text", "props": {"text": 5}}, "expected str"),
        ({"type": "Text", "children": [{"type": "Text"}]}, "takes no children"),
        ({"type": "Stack", "children": "x"}, "children is a list"),
        ({"type": "Button", "slots": {"nope": []}}, "no slot"),
        ({"type": "Text", "script": "x"}, "unknown node keys"),
        ({"type": "Text", "props": {"text": "x", "__proto__": {}}}, "no schema prop"),
        ({"type": "Text", "props": {"text": "x", "styles": {"__proto__": "x"}}}, "reserved key"),
        ({"type": "DataTable", "props": {"columns": []}, "provider": "missing"}, "not registered"),
        ({"type": "Text", "provider": "rows"}, "takes no provider"),
        ({"type": "Stack", "item": []}, "only a FieldList"),
        (
            {
                "type": "Stack",
                "children": [{"type": "Text", "key": "a"}, {"type": "Text", "key": "a"}],
            },
            "duplicate key",
        ),
        ({"type": "Text", "key": "a b"}, "key:"),
        ("Text", "object with a type"),
    ],
)
def test_invalid_schemas_rejected_with_path(spec: Any, where: str) -> None:
    with pytest.raises(SchemaError) as exc:
        ui.schema.build(spec, actions=actions())
    assert where in str(exc.value)
    assert str(exc.value).startswith("root")


def test_oversize_deep_and_too_many_nodes_rejected() -> None:
    big = {"type": "Text", "props": {"text": "x" * 300_000}}
    with pytest.raises(SchemaError, match="bytes"):
        ui.schema.build(big)
    deep: dict[str, Any] = {"type": "Text", "props": {"text": "leaf"}}
    for _ in range(30):
        deep = {"type": "Stack", "children": [deep]}
    with pytest.raises(SchemaError, match="deeper"):
        ui.schema.build(deep)
    many = {"type": "Stack", "children": [{"type": "Text", "props": {"text": "x"}}] * 50}
    with pytest.raises(SchemaError, match="more than 20 nodes"):
        ui.schema.build(many, limits=SchemaLimits(max_nodes=20))
    with pytest.raises(SchemaError, match="text longer"):
        ui.schema.build(
            {"type": "Text", "props": {"text": "x" * 30}}, limits=SchemaLimits(max_string=10)
        )
    with pytest.raises(SchemaError, match="not plain bounded JSON"):
        ui.schema.build({"type": "Text", "props": {"text": float("nan")}})


def test_json_text_entry_point() -> None:
    tree = ui.schema.build_json('{"type": "Text", "props": {"text": "hi"}}')
    assert isinstance(tree.root, ui.Text)
    for bad, msg in (
        ('{"type": "Text", "type": "Html"}', "duplicate key"),
        ('{"type": "Text", "props": {"size": NaN}}', "not JSON"),
        ("{not json", "invalid JSON"),
        ("[" * 200_000 + "]" * 200_000, "bytes"),
        ("[" * 50_000 + "]" * 50_000, "invalid JSON"),
    ):
        with pytest.raises(SchemaError, match=msg):
            ui.schema.build_json(bad)


def test_unknown_types_as_placeholders_and_type_allowlist() -> None:
    tree = ui.schema.build(
        {"type": "Stack", "children": [{"type": "Gauge", "props": {"v": 1}}, {"type": "Text"}]},
        unknown="placeholder",
    )
    ph = tree.root.children[0]
    assert isinstance(ph, ui.Alert) and "Gauge" in str(ph.text)
    assert tree.placeholders == ["root.children[0]:Gauge"]
    with pytest.raises(SchemaError, match="not allowed"):
        ui.schema.build({"type": "Button", "props": {"label": "x"}}, types=["Text"])
    with pytest.raises(ValidationError, match="not registered types"):
        ui.schema.build({"type": "Text"}, types=["CustomComponent"])


def test_sanitized_markup_prop_is_left_to_the_sanitizer() -> None:
    tree = ui.schema.build({"type": "Html", "props": {"html": "<p>x</p><script>1</script>"}})
    assert isinstance(tree.root, ui.Html)  # DOMPurify removes the script in the page


def test_actions_registry_validates() -> None:
    a = ui.schema.Actions()
    with pytest.raises(ValidationError, match="invalid action name"):
        a.add("Bad Name", lambda: None)
    a.add("ok", lambda: None)
    with pytest.raises(ValidationError, match="already registered"):
        a.add("ok", lambda: None)
    with pytest.raises(ValidationError, match="0 or 1"):
        a.add("two", lambda x, y: None)
    with pytest.raises(ValidationError, match="callable"):
        a.add_provider("p", "sql")  # type: ignore[arg-type]
    assert "ok" in a and a.names() == ["ok"]


def test_fieldlist_item_template_from_schema() -> None:
    tree = ui.schema.build(
        {
            "type": "Form",
            "children": [
                {
                    "type": "FieldList",
                    "props": {"name": "tags"},
                    "item": [{"type": "TextInput", "props": {"name": "tag", "value": ""}}],
                }
            ],
        }
    )
    form = tree.root
    assert isinstance(form, ui.Form)
    fl = form.children[0]
    assert isinstance(fl, ui.FieldList)
    fl.append({"tag": "a"})
    fl.append({"tag": "b"})
    assert form.values() == {"tags": [{"tag": "a"}, {"tag": "b"}]}
    with pytest.raises(SchemaError, match="no schema prop"):
        ui.schema.build({"type": "FieldList", "item": [{"type": "Text", "props": {"bad": 1}}]})


FORM: dict[str, Any] = {
    "fields": [
        {"name": "email", "type": "email", "label": "E-mail", "required": True},
        {"name": "kind", "type": "select", "options": ["person", "company"], "default": "person"},
        {
            "name": "company",
            "type": "group",
            "label": "Company",
            "visible_when": {"field": "kind", "equals": "company"},
            "fields": [
                {"name": "vat", "type": "text", "required": True, "pattern": "[A-Z]{2}[0-9]+"}
            ],
        },
        {
            "name": "lines",
            "type": "list",
            "min_items": 1,
            "default": [{"sku": "A", "qty": 2}],
            "fields": [
                {"name": "sku", "type": "text", "required": True},
                {"name": "qty", "type": "integer", "min": 1, "max": 9, "default": 1},
            ],
        },
        {"name": "when", "type": "date"},
        {"name": "ok", "type": "checkbox", "label": "OK"},
    ],
    "submit_label": "Send",
    "submit_action": "save",
}


async def test_form_from_schema_conditions_validation_and_action(window: FakeWindow) -> None:
    got: list[ui.schema.ActionEvent] = []
    a = ui.schema.Actions()
    a.add("save", got.append)
    form = ui.Form.from_schema(FORM, actions=a)
    assert isinstance(form, ui.Form)
    f = form.fields()
    assert sorted(f) == ["company.vat", "email", "kind", "lines.0.qty", "lines.0.sku", "ok", "when"]
    assert "company.vat" in form.layout().hidden
    res = await form.handle_submit({f["email"].id: "x", f["when"].id: "2024-02-30"}, window)  # type: ignore[arg-type]
    assert res["ok"] is False
    assert form.errors["email"].code == "email" and form.errors["when"].code == "date"
    res = await form.handle_submit(  # type: ignore[arg-type]
        {
            f["email"].id: "a@b.org",
            f["kind"].id: "company",
            f["company.vat"].id: "no",
            f["lines.0.qty"].id: 12,
        },
        window,
    )
    assert (
        form.errors["company.vat"].code == "matches" and form.errors["lines.0.qty"].code == "range"
    )
    res = await form.handle_submit(  # type: ignore[arg-type]
        {
            f["email"].id: "a@b.org",
            f["kind"].id: "company",
            f["company.vat"].id: "NO123",
            f["lines.0.qty"].id: 3,
            f["when"].id: "2024-02-29",
        },
        window,
    )
    assert res["ok"] is True
    await asyncio.sleep(0.1)
    assert got[0].values == {
        "email": "a@b.org",
        "kind": "company",
        "company": {"vat": "NO123"},
        "lines": [{"sku": "A", "qty": 3}],
        "when": "2024-02-29",
        "ok": False,
    }


@pytest.mark.parametrize(
    ("schema", "msg"),
    [
        ({"fields": []}, "non-empty list"),
        ({"fields": [{"name": "a", "type": "python"}]}, "one of"),
        ({"fields": [{"name": "a", "validate": "lambda v: 1"}]}, "unknown field keys"),
        ({"fields": [{"name": "a b"}]}, "field name"),
        ({"fields": [{"name": "a"}, {"name": "a"}]}, "duplicate field"),
        ({"fields": [{"name": "a", "type": "select"}]}, "needs options"),
        ({"fields": [{"name": "a", "options": ["x"]}]}, "has no options"),
        ({"fields": [{"name": "a", "pattern": "("}]}, "invalid pattern"),
        ({"fields": [{"name": "a", "min": 3}]}, "number fields"),
        ({"fields": [{"name": "a", "visible_when": "a == 1"}]}, "visible_when"),
        ({"fields": [{"name": "a", "visible_when": {"field": "b", "eval": 1}}]}, "visible_when"),
        ({"fields": [{"name": "a", "label": "<script>x</script>"}]}, "executable"),
        ({"fields": [{"name": "a"}], "on_submit": "x"}, "unknown form keys"),
        ({"fields": [{"name": "a"}], "submit_action": "nope"}, "not registered"),
        (
            {
                "fields": [
                    {"name": "g", "type": "group", "min_length": 1, "fields": [{"name": "a"}]}
                ]
            },
            "not groups",
        ),
        (
            {"fields": [{"name": "l", "type": "list", "fields": [{"name": "a", "type": "zip"}]}]},
            "one of",
        ),
    ],
)
def test_bad_form_schemas_rejected(schema: dict[str, Any], msg: str) -> None:
    with pytest.raises(SchemaError, match=msg):
        ui.Form.from_schema(schema, actions=ui.schema.Actions())


def test_registered_types_exclude_denied() -> None:
    reg = ui.schema.registered_types()
    assert "Button" in reg and "DataTable" in reg and "Form" in reg
    assert not ({"CustomComponent", "Portal", "Hotkeys"} & set(reg))
    json.dumps(sorted(reg))

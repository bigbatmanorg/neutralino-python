"""F05 Designer RPCs: designer_discover, designer_inspect, designer_quickgui,
designer_stale (reports/final-cycle/F05/DESIGN.md)."""

from __future__ import annotations

import copy
import shutil
from pathlib import Path
from typing import Any

import pytest

from neutralino.designer import DesignerService
from neutralino.designer import app as designer
from neutralino.designer._run import AppRun
from neutralino.development.design import errors, validate_design
from neutralino.errors import RpcError

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "functions"
MODULE = "my_app/functions/files.py"


@pytest.fixture
def methods(tmp_path: Path) -> tuple[dict[str, Any], DesignerService, Path]:
    got: dict[str, Any] = {}
    svc = DesignerService()
    designer.expose_methods(
        got.__setitem__, svc, AppRun(interpreter="current"), lambda title="": {"path": None}
    )
    root = tmp_path / "my-app"
    got["designer_new"](str(root), "My App")
    shutil.copy(FIXTURES / "file_processor.py", root / MODULE)
    return got, svc, root


def code(e: pytest.ExceptionInfo[RpcError]) -> str:
    return e.value.code


def test_the_function_methods_are_exposed_in_order() -> None:
    assert designer.METHODS[-4:] == (
        "designer_discover",
        "designer_inspect",
        "designer_quickgui",
        "designer_stale",
    )


def test_discover_describes_a_project_module(methods: Any) -> None:
    got, _svc, _root = methods
    out = got["designer_discover"](MODULE)
    assert out["module"] == "my_app.functions.files" and out["path"] == MODULE
    assert [f["id"] for f in out["functions"]] == ["summarize", "follow", "count"]
    assert out["records"] == {"FileInfo": ["name", "size", "lines"]}
    assert {d["code"] for d in out["diagnostics"]} == {"PATH_INTENT"}
    for bad, expected in [
        (None, "INVALID_PARAMS"),
        ("../outside.py", "INVALID_PARAMS"),
        ("my_app/functions/none.py", "INVALID_PARAMS"),
    ]:
        with pytest.raises(RpcError) as e:
            got["designer_discover"](bad)
        assert code(e) == expected


def test_discover_keeps_overridden_metadata_of_the_design(methods: Any) -> None:
    got, svc, _root = methods
    fn = got["designer_discover"](MODULE)["functions"][2]
    fn["parameters"][0]["widget"] = "Textarea"
    fn["override"] = True
    got["designer_edit"](svc.state()["revision"], [{"op": "set_function", "function": fn}])
    again = got["designer_discover"](MODULE)["functions"][2]
    assert again["parameters"][0]["widget"] == "Textarea" and again["override"] is True


def test_inspect_needs_literal_approval(methods: Any) -> None:
    got, _svc, _root = methods
    for approved in (None, False, "yes", 1):
        with pytest.raises(RpcError) as e:
            got["designer_inspect"](MODULE, approved)
        assert code(e) == "NOT_ALLOWED"
    out = got["designer_inspect"](MODULE, True)
    assert [d for d in out["diagnostics"] if d["severity"] == "error"] == []
    fns = {f["callable"]: f for f in out["functions"]}
    assert fns["summarize"]["discovery"] == "dynamic"
    assert fns["summarize"]["returns"] == "list[FileInfo]"


def test_quickgui_dry_run_changes_nothing(methods: Any) -> None:
    got, svc, _root = methods
    before = svc.state()
    out = got["designer_quickgui"](MODULE, ["summarize", "count"], True)
    assert [c["op"] for c in out["commands"]][:3] == ["set_function", "update_page", "insert_node"]
    assert errors(validate_design(out["design"])) == []
    assert [p["route"] for p in out["design"]["pages"]] == ["/", "/count"]
    assert {d["code"] for d in out["diagnostics"]} == {"PATH_INTENT"}
    after = svc.state()
    assert after["revision"] == before["revision"] and after["doc"] == before["doc"]


def test_quickgui_applies_as_one_undoable_edit(methods: Any) -> None:
    got, svc, root = methods
    rev = svc.state()["revision"]
    out = got["designer_quickgui"](MODULE, None, False)
    assert out["revision"] == rev + 1 and out["dirty"] is True and out["can_undo"]
    assert [p["route"] for p in out["doc"]["pages"]] == ["/", "/follow", "/count"]
    assert out["design"] == out["doc"] and sorted(out["wires"]) == ["count", "follow", "main"]
    got["designer_save"]()
    assert (root / "my_app" / "ui" / "follow.py").is_file()
    got["designer_undo"](svc.state()["revision"])  # the whole Quick GUI is one step
    assert svc.state()["doc"]["functions"] == []
    assert [p["route"] for p in svc.state()["doc"]["pages"]] == ["/"]


def test_quickgui_refusals(methods: Any, tmp_path: Path) -> None:
    got, _svc, root = methods
    (root / "tool.py").write_text("def f() -> int:\n    return 1\n", "utf-8")
    cases: list[tuple[tuple[Any, ...], str]] = [
        (("tool.py", None, True), "INVALID_PARAMS"),  # outside the package
        ((MODULE, ["nope"], True), "INVALID_PARAMS"),
        ((MODULE, "count", True), "INVALID_PARAMS"),
        ((MODULE, None, "yes"), "INVALID_PARAMS"),
        ((7, None, True), "INVALID_PARAMS"),
    ]
    for args, expected in cases:
        with pytest.raises(RpcError) as e:
            got["designer_quickgui"](*args)
        assert code(e) == expected, args
    closed: dict[str, Any] = {}
    designer.expose_methods(
        closed.__setitem__,
        DesignerService(),
        AppRun(interpreter="current"),
        lambda title="": {"path": None},
    )
    for name, args in [
        ("designer_discover", (MODULE,)),
        ("designer_quickgui", (MODULE, None, True)),
        ("designer_stale", ()),
    ]:
        with pytest.raises(RpcError) as e:
            closed[name](*args)
        assert code(e) == "NOT_FOUND"


def test_stale_reports_changed_and_missing_functions(methods: Any) -> None:
    got, svc, root = methods
    got["designer_quickgui"](MODULE, ["summarize", "count"], False)
    assert got["designer_stale"]() == {"diagnostics": []}
    path = root / MODULE
    text = path.read_text("utf-8").replace("min_size: int = 0", "min_size: float = 0")
    path.write_text(text.replace("def count(", "def tally("), "utf-8")
    out = got["designer_stale"]()["diagnostics"]
    assert [(d["code"], d["function"], d["path"]) for d in out] == [
        ("STALE_FUNCTION", "summarize", "$.functions[0]"),
        ("MISSING_FUNCTION", "count", "$.functions[1]"),
    ]
    assert svc.state()["revision"] >= 2


def test_accepted_edits_return_their_warnings(methods: Any) -> None:
    """designer_edit / undo / redo: ``diagnostics`` lists the warnings of the
    resulting document (an accepted edit has no errors)."""
    got, svc, _root = methods
    out = got["designer_quickgui"](MODULE, ["count"], False)
    assert [d for d in out["diagnostics"] if d.get("path", "").startswith("$.")] == []
    # a copy, as the page has it (the service returns its working document)
    fn = copy.deepcopy(next(f for f in out["doc"]["functions"] if f["id"] == "count"))
    fn["parameters"][0]["type"] = "Words"  # not resolved statically: a warning
    edited = got["designer_edit"](out["revision"], [{"op": "set_function", "function": fn}])
    assert edited["diagnostics"] == [
        {
            "code": "TYPE_MISMATCH",
            "path": "$.bindings[0].arguments.text",
            "message": edited["diagnostics"][0]["message"],
            "severity": "warning",
        }
    ]
    undone = got["designer_undo"](edited["revision"])
    assert undone["diagnostics"] == []
    redone = got["designer_redo"](undone["revision"])
    assert [d["code"] for d in redone["diagnostics"]] == ["TYPE_MISMATCH"]
    assert svc.state()["revision"] == redone["revision"]


def test_refused_edits_carry_error_severity(methods: Any) -> None:
    got, svc, _root = methods
    with pytest.raises(RpcError) as e:
        got["designer_edit"](
            svc.state()["revision"],
            [{"op": "update_props", "page": "main", "node": "root", "props": {"no_such_prop": 7}}],
        )
    diags = (e.value.details or {})["diagnostics"]
    assert diags and all(d["severity"] == "error" for d in diags)

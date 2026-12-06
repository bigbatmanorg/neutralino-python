"""F04 design ops: paste_nodes, duplicate_node with bindings, set_asset /
remove_asset, the theme keys, and the emitted asset code."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import design
from neutralino.development.design import (
    DesignError,
    apply_commands,
    check_asset_files,
    errors,
    validate_design,
)
from neutralino.development.emitter import emit_project

REPO = Path(__file__).resolve().parents[2]


def example() -> dict[str, Any]:
    doc = json.loads((REPO / "final-cycle/fixtures/example-design.json").read_text("utf-8"))
    doc["contract_digest"] = design.contract_digest()
    return doc


def refused(doc: dict[str, Any], *cmds: dict[str, Any], **kw: Any) -> DesignError:
    before = copy.deepcopy(doc)
    with pytest.raises(DesignError) as e:
        apply_commands(doc, list(cmds), **kw)
    assert doc == before
    return e.value


def kids(doc: dict[str, Any]) -> list[str]:
    return [c["id"] for c in doc["pages"][0]["root"]["children"]]


def paste(nodes: list[dict[str, Any]], index: int = 0, parent: str = "root") -> dict[str, Any]:
    return {
        "op": "paste_nodes",
        "page": "main",
        "parent": parent,
        "slot": "children",
        "index": index,
        "nodes": nodes,
    }


# ------------------------------------------------------------------ paste
def test_paste_inserts_copies_with_free_ids_and_reports_the_map() -> None:
    doc = example()
    run = copy.deepcopy(doc["pages"][0]["root"]["children"][3])  # the "run" button
    group = {"id": "g", "type": "Group", "props": {}, "children": [run]}
    report: list[dict[str, Any]] = []
    heading = copy.deepcopy(doc["pages"][0]["root"]["children"][0])
    out = apply_commands(doc, [paste([group, heading], 5)], report=report)
    assert kids(out)[:5] == kids(doc)
    ids = report[0]["ids"]
    assert report[0]["command"] == 0 and set(ids) == {"g", "run", "heading"}
    new = out["pages"][0]["root"]["children"]
    assert new[5]["id"] == ids["g"] and new[5]["children"][0]["id"] == ids["run"] != "run"
    assert new[6]["id"] == ids["heading"] != "heading"
    twice = refused(doc, paste([heading, heading]))  # an ambiguous id map
    assert twice.diagnostics[0].code == "DUPLICATE"
    assert errors(validate_design(out)) == []


def test_pasted_trigger_nodes_take_their_bindings_along() -> None:
    doc = example()
    run = copy.deepcopy(doc["pages"][0]["root"]["children"][3])
    report: list[dict[str, Any]] = []
    out = apply_commands(doc, [paste([run], 5)], report=report)
    new_id = report[0]["ids"]["run"]
    assert [b["id"] for b in out["bindings"]] == ["run_report", "run_report_2"]
    b = out["bindings"][1]
    assert b["trigger"]["node"] == new_id
    assert b["arguments"]["query"]["node"] == "query"  # outside the copy: unchanged
    assert b["result"]["node"] == "output"


def test_paste_refuses_bad_nodes_and_wrong_parents() -> None:
    doc = example()
    assert refused(doc, paste([])).diagnostics[0].code == "INVALID_ARGUMENT"
    assert refused(doc, paste([{"type": "Text", "props": {}}])).diagnostics[0].code == (
        "INVALID_ARGUMENT"
    )
    col = {"id": "c", "type": "GridColumn", "props": {}}
    assert refused(doc, paste([col])).diagnostics[0].code == "INVALID_PARENT"
    assert refused(doc, paste([col], 99)).diagnostics[0].code == "INVALID_ARGUMENT"


# -------------------------------------------------------------- duplicate
def test_duplicate_copies_the_bindings_of_the_subtree() -> None:
    doc = example()
    report: list[dict[str, Any]] = []
    out = apply_commands(
        doc, [{"op": "duplicate_node", "page": "main", "node": "run"}], report=report
    )
    new_id = report[0]["ids"]["run"]
    assert kids(out)[4] == new_id
    assert [b["trigger"]["node"] for b in out["bindings"]] == ["run", new_id]
    # Removing the copy needs its binding removed too (it is referenced).
    gone = {"op": "remove_node", "page": "main", "node": new_id}
    assert refused(out, gone).diagnostics[0].code == "REFERENCED"


# ----------------------------------------------------------------- assets
def _asset(**kw: Any) -> dict[str, Any]:
    return {
        "op": "set_asset",
        "asset": {"id": "logo", "path": "img/logo.png", "kind": "image", **kw},
    }


def _image(src: str) -> dict[str, Any]:
    node = {"id": "pic", "type": "Image", "props": {"src": src}}
    return {
        "op": "insert_node",
        "page": "main",
        "parent": "root",
        "slot": "children",
        "index": 0,
        "node": node,
    }


@pytest.fixture
def pkg(tmp_path: Path) -> Path:
    (tmp_path / "img").mkdir()
    (tmp_path / "img" / "logo.png").write_bytes(b"\x89PNG")
    return tmp_path


def test_set_asset_checks_the_file_and_a_prop_may_name_it(pkg: Path) -> None:
    out = apply_commands(example(), [_asset(), _image("asset:logo")], asset_root=pkg)
    assert out["assets"] == [{"id": "logo", "path": "img/logo.png", "kind": "image"}]
    again = apply_commands(out, [_asset(kind="file")], asset_root=pkg)  # replace by id
    assert again["assets"][0]["kind"] == "file"


@pytest.mark.parametrize(
    ("asset", "code"),
    [
        ({"path": "/etc/passwd"}, "INVALID_ARGUMENT"),
        ({"path": "../logo.png"}, "INVALID_ARGUMENT"),
        ({"path": "img\\logo.png"}, "INVALID_ARGUMENT"),
        ({"kind": "video"}, "INVALID_ARGUMENT"),
        ({"id": "9"}, "INVALID_ARGUMENT"),
        ({"extra": 1}, "UNKNOWN_KEY"),
        ({"path": "img/missing.png"}, "INVALID_VALUE"),
        ({"path": "img"}, "INVALID_VALUE"),
    ],
)
def test_set_asset_refusals(pkg: Path, asset: dict[str, Any], code: str) -> None:
    e = refused(example(), _asset(**asset), asset_root=pkg)
    assert e.diagnostics[0].code == code


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_set_asset_refuses_a_symlink(pkg: Path, tmp_path: Path) -> None:
    (pkg / "img" / "link.png").symlink_to(pkg / "img" / "logo.png")
    e = refused(example(), _asset(path="img/link.png"), asset_root=pkg)
    assert "symbolic link" in e.diagnostics[0].message
    diags = check_asset_files({"assets": [{"id": "a", "path": "img/link.png"}]}, pkg)
    assert diags and diags[0].path == "$.assets[0].path"


def test_a_prop_naming_an_unknown_asset_is_invalid() -> None:
    e = refused(example(), _image("asset:nope"))
    assert e.diagnostics[0].code == "NOT_FOUND" and e.diagnostics[0].node == "pic"


def test_remove_asset_is_refused_while_a_prop_uses_it(pkg: Path) -> None:
    doc = apply_commands(example(), [_asset(), _image("asset:logo")], asset_root=pkg)
    e = refused(doc, {"op": "remove_asset", "id": "logo"})
    assert e.code == "CONFLICT" and "main/pic.src" in e.diagnostics[0].message
    free = apply_commands(
        doc,
        [
            {"op": "remove_node", "page": "main", "node": "pic"},
            {"op": "remove_asset", "id": "logo"},
        ],
    )
    assert free["assets"] == []
    assert refused(free, {"op": "remove_asset", "id": "logo"}).code == "NOT_FOUND"


def test_assets_are_emitted_as_app_assets(pkg: Path) -> None:
    doc = apply_commands(example(), [_asset(), _image("asset:logo")], asset_root=pkg)
    out = emit_project(doc, package="demo_app")
    init = out.generated["demo_app/ui/__init__.py"].decode()
    assert 'app.add_asset("img/logo.png", "logo.png")' in init
    page = out.generated["demo_app/ui/main.py"].decode()
    assert 'src="custom/files/logo.png"' in page and "asset:" not in page


# ------------------------------------------------------------------ theme
def test_theme_keys_are_the_sdk_themes_and_checked_by_it() -> None:
    doc = example()
    theme = {
        "color_scheme": "auto",
        "primary_color": "teal",
        "font_family": "Inter, sans-serif",
        "radius": "md",
        "spacing": {"md": "1rem"},
        "font_sizes": {"sm": 13},
    }
    out = apply_commands(doc, [{"op": "set_theme", "theme": theme}])
    assert out["theme"] == theme
    init = emit_project(out, package="demo_app").generated["demo_app/ui/__init__.py"].decode()
    assert '"spacing": {"md": "1rem"}' in init
    bad = refused(doc, {"op": "set_theme", "theme": {"spacing": {"huge": 1}}})
    assert bad.diagnostics[0].code == "INVALID_VALUE"
    assert refused(doc, {"op": "set_theme", "theme": {"breakpoints": {}}}).diagnostics[0].code == (
        "UNKNOWN_KEY"
    )


# ---------------------------------------------------------------- schemas
def test_command_schema_lists_every_op_with_its_keys() -> None:
    schema = json.loads((REPO / "final-cycle/contracts/commands.schema.json").read_text("utf-8"))
    items = schema["properties"]["commands"]["items"]["oneOf"]
    found = {i["properties"]["op"]["const"]: set(i["properties"]) - {"op"} for i in items}
    assert found == {op: set(keys) for op, keys in design.OP_KEYS.items()}
    defs = schema["$defs"]
    assert set(defs["theme"]["properties"]) == design._THEME  # pyright: ignore[reportPrivateUsage]
    assert defs["asset"]["properties"]["kind"]["enum"] == list(design.ASSET_KINDS)

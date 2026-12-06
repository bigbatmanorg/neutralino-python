"""Designer Python service: wire trees, catalogue, new/open/edit/save (F03 DESIGN.md)."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino.designer import DesignerService, wire_page
from neutralino.development.design import new_design
from neutralino.errors import RpcError


def _code(exc: pytest.ExceptionInfo[RpcError]) -> str:
    return exc.value.code


def test_wire_page_uses_design_ids() -> None:
    root = {
        "id": "root",
        "type": "Stack",
        "props": {"gap": "md"},
        "children": [
            {"id": "title", "type": "Title", "props": {"text": "Hi"}},
            {"id": "go", "type": "Button", "props": {"label": "Go"}},
        ],
    }
    wire = wire_page(root)
    assert wire["id"] == "root" and wire["type"] == "Stack"
    kids = wire["slots"]["children"]
    assert [k["id"] for k in kids] == ["title", "go"]
    assert kids[1]["props"]["label"] == "Go"


def test_wire_page_reports_a_page_that_does_not_build() -> None:
    out = wire_page({"id": "root", "type": "NoSuchThing", "props": {}})
    assert "error" in out and out["error"][0]["node"] == "root"


def test_catalogue_lists_described_components() -> None:
    cat = DesignerService().catalogue()
    by = {c["name"]: c for c in cat["components"]}
    assert "Button" in by and "Stack" in by
    assert any(p["name"] == "label" for p in by["Button"]["props"])


def test_every_palette_entry_inserts_with_its_insert_props(svc: DesignerService) -> None:
    # The palette inserts entry["insert_props"] (a part under the parents in
    # entry["parents"]); an entry it cannot insert into a page is marked
    # insertable: false (and is not offered).
    entries = svc.catalogue()["components"]
    by = {c["name"]: c for c in entries}
    assert any(c["name"] == "Burger" and c["insertable"] for c in entries)
    rev = svc.state()["revision"]
    refused = []
    for i, c in enumerate(e for e in entries if e["insertable"]):
        node = {"id": f"n{i}", "type": c["name"], "props": c["insert_props"]}
        parents = c["parents"]
        while parents:  # wrap a part in the parent it needs (and that one's)
            node = {"id": f"{node['id']}p", "type": parents[0], "props": {}, "children": [node]}
            parents = by[parents[0]]["parents"]
        cmd = {**_insert(node["id"]), "node": node}
        try:
            rev = svc.edit(rev, [cmd])["revision"]
        except RpcError as e:
            refused.append((c["name"], e.message))
    assert refused == []
    assert all(isinstance(c["insert_props"], dict) for c in entries)


def test_no_project_state() -> None:
    st = DesignerService().state()
    assert st["project"] is None and st["dirty"] is False and st["wires"] == {}


@pytest.fixture
def svc(tmp_path: Path) -> DesignerService:
    s = DesignerService()
    s.new(str(tmp_path / "app"), "My App")
    return s


def test_new_creates_a_designer_project(svc: DesignerService, tmp_path: Path) -> None:
    st = svc.state()
    assert st["project"]["root"] == str((tmp_path / "app").resolve())
    assert st["project"]["name"] == "My App"
    assert st["revision"] == st["saved_revision"] == 1 and not st["dirty"]
    assert st["wires"]["main"]["id"] == "root"
    assert (tmp_path / "app" / "design" / "project.json").is_file()


def test_new_refuses_a_non_empty_folder(tmp_path: Path) -> None:
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "keep.txt").write_text("mine")
    with pytest.raises(RpcError) as e:
        DesignerService().new(str(tmp_path / "x"), "X")
    assert _code(e) == "CONFLICT"
    assert sorted(p.name for p in (tmp_path / "x").iterdir()) == ["keep.txt"]


def test_open_refuses_a_folder_without_a_design(tmp_path: Path) -> None:
    with pytest.raises(RpcError) as e:
        DesignerService().open(str(tmp_path))
    assert _code(e) == "NOT_FOUND"
    with pytest.raises(RpcError) as e:
        DesignerService().open(str(tmp_path / "missing"))
    assert _code(e) == "NOT_FOUND"


def _insert(node_id: str, index: int = 0) -> dict[str, Any]:
    return {
        "op": "insert_node",
        "page": "main",
        "parent": "root",
        "slot": "children",
        "index": index,
        "node": {"id": node_id, "type": "Button", "props": {"label": node_id}},
    }


def test_edit_is_in_memory_until_save(svc: DesignerService) -> None:
    root = Path(svc.state()["project"]["root"])
    on_disk = (root / "design" / "project.json").read_bytes()
    out = svc.edit(1, [_insert("a")])
    assert out["revision"] == 2
    assert [k["id"] for k in out["wires"]["main"]["slots"]["children"]] == ["a"]
    assert svc.state()["dirty"] is True
    assert (root / "design" / "project.json").read_bytes() == on_disk
    svc.edit(2, [_insert("b", 1)])
    saved = svc.save()
    assert saved["saved_revision"] == 2 == saved["revision"]  # one disk transaction
    assert "design/project.json" in saved["written"]
    doc = json.loads((root / "design" / "project.json").read_text("utf-8"))
    kids = doc["pages"][0]["root"]["children"]
    assert [k["id"] for k in kids] == ["a", "b"]
    st = svc.state()
    assert st["dirty"] is False and st["revision"] == st["saved_revision"] == 2
    reopened = DesignerService()
    reopened.open(str(root))
    assert reopened.state()["doc"]["pages"][0]["root"]["children"] == kids


def test_edit_with_a_stale_base_is_a_conflict_carrying_the_state(svc: DesignerService) -> None:
    svc.edit(1, [_insert("a")])
    with pytest.raises(RpcError) as e:
        svc.edit(1, [_insert("b")])
    assert _code(e) == "CONFLICT" and e.value.details["revision"] == 2


def test_an_invalid_command_changes_nothing(svc: DesignerService) -> None:
    before = svc.state()
    with pytest.raises(RpcError) as e:
        svc.edit(1, [{"op": "remove_node", "page": "main", "node": "nope"}])
    assert _code(e) == "INVALID_PARAMS" and e.value.details["diagnostics"]
    assert svc.state() == before


def test_save_refuses_when_the_project_changed_on_disk(
    svc: DesignerService, tmp_path: Path
) -> None:
    root = tmp_path / "app"
    other = DesignerService()
    other.open(str(root))
    other.edit(1, [_insert("theirs")])
    other.save()
    svc.edit(1, [_insert("mine")])
    with pytest.raises(RpcError) as e:
        svc.save()
    assert _code(e) == "CONFLICT" and e.value.details["reason"] == "STALE_REVISION"
    doc = json.loads((root / "design" / "project.json").read_text("utf-8"))
    assert [k["id"] for k in doc["pages"][0]["root"]["children"]] == ["theirs"]
    assert svc.state()["dirty"] is True  # the user's edits are kept, not lost


def test_save_with_nothing_to_save_writes_nothing(svc: DesignerService) -> None:
    assert svc.save()["written"] == []


def test_edits_past_the_command_limit_ask_for_a_save(
    svc: DesignerService, monkeypatch: pytest.MonkeyPatch
) -> None:
    import neutralino.designer._service as mod

    monkeypatch.setattr(mod, "MAX_PENDING", 2)
    svc.edit(1, [_insert("a")])
    svc.edit(2, [_insert("b")])
    with pytest.raises(RpcError) as e:
        svc.edit(3, [_insert("c")])
    assert _code(e) == "LIMIT" and "save" in e.value.message.lower()


def test_edit_without_a_project_and_bad_params() -> None:
    s = DesignerService()
    with pytest.raises(RpcError) as e:
        s.edit(0, [_insert("a")])
    assert _code(e) == "NOT_FOUND"
    with pytest.raises(RpcError) as e:
        s.new("", "x")
    assert _code(e) == "INVALID_PARAMS"


def test_design_documents_match_the_generator(svc: DesignerService) -> None:
    # The working document is a valid design document of this SDK.
    doc = svc.state()["doc"]
    assert doc["schema_version"] == new_design()["schema_version"]


def test_designing_never_imports_or_runs_project_code(tmp_path: Path) -> None:
    # Open, catalogue, edit, wire trees, save and reopen: the project's own
    # modules (entry point, package, functions) must never run.
    root = tmp_path / "app"
    DesignerService().new(str(root), "Trap")
    marker = tmp_path / "ran.txt"
    trap = f"open({str(marker)!r}, 'a').write(__name__ + '\\n')\n"
    pkg = next(p for p in root.iterdir() if (p / "functions").is_dir())
    for f in (root / "app.py", pkg / "__init__.py", pkg / "functions" / "__init__.py"):
        f.write_text(trap + f.read_text("utf-8"), "utf-8")
    code = (
        "import sys\n"
        "from neutralino.designer import DesignerService\n"
        "s = DesignerService()\n"
        "s.catalogue()\n"
        f"st = s.open({str(root)!r})\n"
        "s.edit(st['revision'], [{'op': 'insert_node', 'page': 'main', 'parent': 'root',\n"
        "    'slot': 'children', 'index': 0,\n"
        "    'node': {'id': 'b', 'type': 'Button', 'props': {'label': 'B'}}}])\n"
        "s.save()\n"
        f"DesignerService().open({str(root)!r})\n"
        f"assert {pkg.name!r} not in sys.modules\n"
    )
    out = subprocess.run(
        [sys.executable, "-c", code], cwd=tmp_path, capture_output=True, text=True, check=False
    )
    assert out.returncode == 0, out.stderr
    assert not marker.exists(), marker.read_text()


def test_runtime_does_not_import_the_designer() -> None:
    code = (
        "import sys, neutralino, neutralino.ui\n"
        "assert not [m for m in sys.modules if m.startswith('neutralino.designer')]\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr

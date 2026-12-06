"""F04 Designer service: undo/redo, the draft and its restore, external
changes and reload, fragments (F04/DESIGN.md RPC additions)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from neutralino.designer import DesignerService
from neutralino.designer._service import DRAFT_FILE
from neutralino.errors import RpcError


def _insert(node_id: str, index: int = 0, parent: str = "root") -> dict[str, Any]:
    return {
        "op": "insert_node",
        "page": "main",
        "parent": parent,
        "slot": "children",
        "index": index,
        "node": {"id": node_id, "type": "Button", "props": {"label": node_id}},
    }


def _kids(svc: DesignerService) -> list[str]:
    return [k["id"] for k in svc.state()["doc"]["pages"][0]["root"].get("children", [])]


@pytest.fixture
def svc(tmp_path: Path) -> DesignerService:
    s = DesignerService()
    s.new(str(tmp_path / "app"), "My App")
    return s


def _root(svc: DesignerService) -> Path:
    return Path(svc.state()["project"]["root"])


def _disk_kids(root: Path) -> list[str]:
    doc = json.loads((root / "design/project.json").read_text("utf-8"))
    return [k["id"] for k in doc["pages"][0]["root"].get("children", [])]


# ------------------------------------------------------------- undo / redo
def test_undo_and_redo_step_one_gesture_each(svc: DesignerService) -> None:
    svc.edit(1, [_insert("a"), _insert("b", 1)])  # one gesture, two commands
    out = svc.edit(2, [_insert("c", 2)])
    assert out["can_undo"] and not out["can_redo"]
    out = svc.undo(3)
    assert out["revision"] == 4 and _kids(svc) == ["a", "b"] and out["can_redo"]
    svc.undo(4)
    st = svc.state()
    assert _kids(svc) == [] and st["dirty"] is False and not st["can_undo"]
    svc.redo(5)
    assert _kids(svc) == ["a", "b"] and svc.state()["dirty"] is True
    svc.edit(6, [_insert("d")])  # a new edit drops the redo branch
    assert not svc.state()["can_redo"]
    with pytest.raises(RpcError) as e:
        svc.redo(7)
    assert e.value.code == "NOT_FOUND"


def test_undo_and_redo_need_the_current_base(svc: DesignerService) -> None:
    svc.edit(1, [_insert("a")])
    with pytest.raises(RpcError) as e:
        svc.undo(1)
    assert e.value.code == "CONFLICT" and e.value.details["revision"] == 2
    with pytest.raises(RpcError) as e:
        svc.undo("2")
    assert e.value.code == "INVALID_PARAMS"


def test_undo_past_a_save_is_a_new_unsaved_change(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("a")])
    svc.save()
    assert _disk_kids(root) == ["a"] and not svc.state()["dirty"]
    out = svc.undo(svc.state()["revision"])
    assert out["dirty"] is True and _kids(svc) == []
    svc.save()
    assert _disk_kids(root) == []
    svc.redo(svc.state()["revision"])
    svc.save()
    assert _disk_kids(root) == ["a"]


def test_edit_reports_the_id_maps_of_copies(svc: DesignerService) -> None:
    svc.edit(1, [_insert("a")])
    out = svc.edit(2, [{"op": "duplicate_node", "page": "main", "node": "a"}])
    assert out["ids"] == [{"command": 0, "ids": {"a": "a_2"}}]
    assert _kids(svc) == ["a", "a_2"]


# ------------------------------------------------------------------ drafts
def test_every_unsaved_change_is_in_the_draft(svc: DesignerService) -> None:
    root = _root(svc)
    draft = root / DRAFT_FILE
    assert not draft.exists()
    svc.edit(1, [_insert("a")])
    body = json.loads(draft.read_text("utf-8"))
    assert body["base_revision"] == 1 and body["commands"] == 1
    assert [k["id"] for k in body["doc"]["pages"][0]["root"]["children"]] == ["a"]
    svc.undo(2)  # back to the saved state: nothing unsaved, no draft
    assert not draft.exists()
    svc.redo(3)
    assert draft.exists()
    svc.save()
    assert not draft.exists()
    gitignore = (root / ".gitignore").read_text("utf-8").splitlines()
    assert ".neutralino/" in gitignore


def test_a_fresh_service_offers_the_draft_and_restores_it(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("a")])
    svc.edit(2, [_insert("b", 1)])
    fresh = DesignerService()
    st = fresh.open(str(root))
    assert st["draft"] == {"commands": 2, "base_revision": 1}
    assert st["dirty"] is False and _disk_kids(root) == []
    with pytest.raises(RpcError) as e:  # edits wait for the decision
        fresh.edit(st["revision"], [_insert("x")])
    assert e.value.details["reason"] == "DRAFT_PENDING"
    st = fresh.restore_draft(True)
    assert st["draft"] is None and st["dirty"] is True and st["can_undo"]
    assert _kids(fresh) == ["a", "b"]
    fresh.save()
    assert _disk_kids(root) == ["a", "b"] and not (root / DRAFT_FILE).exists()


def test_a_draft_can_be_discarded(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("a")])
    fresh = DesignerService()
    fresh.open(str(root))
    st = fresh.restore_draft(False)
    assert st["draft"] is None and not (root / DRAFT_FILE).exists() and _kids(fresh) == []
    with pytest.raises(RpcError) as e:
        fresh.restore_draft(True)
    assert e.value.code == "NOT_FOUND"
    with pytest.raises(RpcError) as e:
        fresh.restore_draft("yes")
    assert e.value.code == "INVALID_PARAMS"


def test_a_draft_on_an_older_revision_is_a_conflict(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("mine")])
    other = DesignerService()
    other.open(str(root))
    other.restore_draft(False)  # (removes the file; write it back as left by a crash)
    svc.edit(2, [_insert("mine2", 1)])
    other.edit(1, [_insert("theirs")])
    other.save()
    fresh = DesignerService()
    assert fresh.open(str(root))["draft"]["base_revision"] == 1
    with pytest.raises(RpcError) as e:
        fresh.restore_draft(True)
    assert e.value.code == "CONFLICT" and e.value.details["reason"] == "STALE_REVISION"
    assert (root / DRAFT_FILE).exists()  # kept until the user discards it


def test_a_draft_equal_to_the_disk_is_dropped_and_junk_is_ignored(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("a")])
    draft = (root / DRAFT_FILE).read_bytes()
    svc.save()
    (root / DRAFT_FILE).write_bytes(draft)  # as if killed after the commit, before cleanup
    body = json.loads(draft)
    body["doc"]["revision"] = 2
    (root / DRAFT_FILE).write_text(json.dumps(body), "utf-8")
    assert DesignerService().open(str(root))["draft"] is None
    assert not (root / DRAFT_FILE).exists()
    (root / DRAFT_FILE).write_text("{not json", "utf-8")
    assert DesignerService().open(str(root))["draft"] is None
    (root / DRAFT_FILE).write_text(json.dumps({**body, "project_id": "other"}), "utf-8")
    assert DesignerService().open(str(root))["draft"] is None


def test_another_designers_draft_is_never_replaced_or_removed(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("mine")])
    theirs = (root / DRAFT_FILE).read_bytes()
    other = DesignerService()
    other.open(str(root))
    other.restore_draft(False)
    (root / DRAFT_FILE).write_bytes(theirs)  # svc is still running with its draft
    other._draft = None  # pyright: ignore[reportPrivateUsage]  (decided: ignore it)
    other.edit(other.state()["revision"], [_insert("x")])
    other.save()
    other.reload(discard=True)
    assert (root / DRAFT_FILE).read_bytes() == theirs


# -------------------------------------------------------- external changes
def test_external_change_detection_and_reload(svc: DesignerService) -> None:
    root = _root(svc)
    assert svc.external() == {"changed": False, "disk_revision": 1}
    other = DesignerService()
    other.open(str(root))
    other.edit(1, [_insert("theirs")])
    other.save()
    assert svc.external() == {"changed": True, "disk_revision": 2}
    assert svc.state()["external"]["changed"] is True
    svc.edit(1, [_insert("mine")])
    with pytest.raises(RpcError) as e:
        svc.reload()
    assert e.value.code == "CONFLICT" and e.value.details["reason"] == "DIRTY"
    st = svc.reload(discard=True)
    assert st["external"] == {"changed": False, "disk_revision": 2}
    assert _kids(svc) == ["theirs"] and not (root / DRAFT_FILE).exists()
    assert svc.reload()["revision"] == 2  # clean: reload is allowed


def test_new_methods_need_an_open_project() -> None:
    s = DesignerService()
    for call in (
        lambda: s.undo(0),
        lambda: s.redo(0),
        lambda: s.restore_draft(True),
        s.external,
        s.reload,
        s.fragments,
        lambda: s.fragment("x"),
        lambda: s.save_fragment("x", "main", ["a"]),
    ):
        with pytest.raises(RpcError) as e:
            call()
        assert e.value.code == "NOT_FOUND"


# --------------------------------------------------------------- fragments
def test_fragments_round_trip(svc: DesignerService) -> None:
    root = _root(svc)
    group = {
        "op": "insert_node",
        "page": "main",
        "parent": "root",
        "slot": "children",
        "index": 0,
        "node": {"id": "g", "type": "Group", "props": {}},
    }
    svc.edit(1, [group, _insert("a", 0, "g"), _insert("b", 1)])
    assert svc.fragments() == {"fragments": []}
    out = svc.save_fragment("toolbar", "main", ["g", "b"])
    assert out == {"name": "toolbar", "nodes": 2, "path": "design/fragments/toolbar.json"}
    body = json.loads((root / out["path"]).read_text("utf-8"))
    assert body["schema_version"] == 1 and [n["id"] for n in body["nodes"]] == ["g", "b"]
    assert svc.fragments() == {"fragments": [{"name": "toolbar", "nodes": 2}]}
    frag = svc.fragment("toolbar")
    paste = {
        "op": "paste_nodes",
        "page": "main",
        "parent": "root",
        "slot": "children",
        "index": 0,
        "nodes": frag["nodes"],
    }
    res = svc.edit(svc.state()["revision"], [paste])
    assert res["ids"][0]["ids"] == {"g": "g_2", "a": "a_2", "b": "b_2"}
    assert _kids(svc)[:2] == ["g_2", "b_2"]


def test_fragment_refusals(svc: DesignerService) -> None:
    root = _root(svc)
    svc.edit(1, [_insert("a")])
    cases = [
        (lambda: svc.save_fragment("Bad Name", "main", ["a"]), "INVALID_PARAMS"),
        (lambda: svc.save_fragment("x", "nope", ["a"]), "NOT_FOUND"),
        (lambda: svc.save_fragment("x", "main", ["zz"]), "NOT_FOUND"),
        (lambda: svc.save_fragment("x", "main", []), "INVALID_PARAMS"),
        (lambda: svc.save_fragment("x", "main", ["root", "a"]), "INVALID_PARAMS"),
        (lambda: svc.fragment("missing"), "NOT_FOUND"),
        (lambda: svc.fragment("../x"), "INVALID_PARAMS"),
    ]
    for call, code in cases:
        with pytest.raises(RpcError) as e:
            call()
        assert e.value.code == code
    (root / "design/fragments").mkdir(parents=True)
    (root / "design/fragments/broken.json").write_text("[1]", "utf-8")
    listed = svc.fragments()["fragments"]
    assert listed[0]["name"] == "broken" and "error" in listed[0]

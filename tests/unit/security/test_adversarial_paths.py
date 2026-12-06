"""F09-04 adversarial path tests that the per-feature suites do not already cover:
Designer reads of its own project files (fragments, draft, data inspector) through
planted links, and the MCP launch scopes for every write/exec tool.

Already covered elsewhere (not repeated): MCP project/source traversal and symlinked
directories (tests/unit/agent_mcp/test_service.py), file writes through links
(tests/unit/test_development_files.py, test_project_txn.py), Designer open of a
symlinked ``design/`` (refused at open), fragment name validation
(tests/unit/designer/test_history.py)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino.designer import DesignerService
from neutralino.designer import app as designer
from neutralino.designer._run import AppRun
from neutralino.designer._service import DRAFT_FILE, FRAGMENTS_DIR
from neutralino.designer._tools import DesignerTools
from neutralino.errors import RpcError
from neutralino.mcp._service import TOOLS, McpService, Policy

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks")

SECRET = "OUTSIDE-SECRET"
_FRAGMENT = {
    "schema_version": 1,
    "name": "evil",
    "nodes": [{"id": "z", "type": "Button", "props": {"label": SECRET}}],
}


def _insert(node_id: str) -> dict[str, Any]:
    return {
        "op": "insert_node",
        "page": "main",
        "parent": "root",
        "slot": "children",
        "index": 0,
        "node": {"id": node_id, "type": "Button", "props": {"label": node_id}},
    }


def _code(fn: Any, *args: Any, **kw: Any) -> str:
    with pytest.raises(RpcError) as e:
        fn(*args, **kw)
    return e.value.code


@pytest.fixture
def outside(tmp_path: Path) -> Path:
    out = tmp_path / "outside"
    out.mkdir()
    (out / "secret.json").write_text(json.dumps({"a": SECRET}), "utf-8")
    (out / "evil.json").write_text(json.dumps(_FRAGMENT), "utf-8")
    return out


# ------------------------------------------------------- Designer fragments
def test_fragment_read_refuses_a_symlinked_fragment_file(tmp_path: Path, outside: Path) -> None:
    svc = DesignerService()
    root = Path(svc.new(str(tmp_path / "p"), "P")["project"]["root"])
    (root / FRAGMENTS_DIR).mkdir(parents=True, exist_ok=True)
    os.symlink(outside / "evil.json", root / FRAGMENTS_DIR / "evil.json")
    assert _code(svc.fragment, "evil") == "INVALID_PARAMS"
    listed = svc.fragments()["fragments"]
    assert [f["name"] for f in listed] == ["evil"] and "error" in listed[0]
    assert SECRET not in json.dumps(listed)


def test_fragments_are_not_read_through_a_symlinked_fragments_folder(
    tmp_path: Path, outside: Path
) -> None:
    svc = DesignerService()
    root = Path(svc.new(str(tmp_path / "p"), "P")["project"]["root"])
    folder = root / FRAGMENTS_DIR
    if folder.exists():
        folder.rmdir()
    folder.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, folder)
    # the write side already refuses the link; the read side must too
    svc.edit(1, [_insert("b")])
    assert _code(svc.save_fragment, "new", "main", ["b"]) == "PERMISSION_DENIED"
    assert _code(svc.fragment, "evil") == "INVALID_PARAMS"
    assert SECRET not in json.dumps(svc.fragments())
    assert sorted(p.name for p in outside.iterdir()) == ["evil.json", "secret.json"]


# ------------------------------------------------------------ Designer draft
def _project_with_draft(tmp_path: Path) -> tuple[Path, bytes]:
    svc = DesignerService()
    root = Path(svc.new(str(tmp_path / "p"), "P")["project"]["root"])
    svc.edit(1, [_insert("b")])
    draft = root / DRAFT_FILE
    assert draft.is_file()
    return root, draft.read_bytes()


def test_a_symlinked_draft_is_not_offered(tmp_path: Path, outside: Path) -> None:
    root, body = _project_with_draft(tmp_path)
    (outside / "draft.json").write_bytes(body)
    draft = root / DRAFT_FILE
    draft.unlink()
    os.symlink(outside / "draft.json", draft)
    st = DesignerService().open(str(root))
    assert st.get("draft") is None
    assert (outside / "draft.json").read_bytes() == body  # never written through


def test_a_draft_below_a_symlinked_folder_is_not_offered(tmp_path: Path, outside: Path) -> None:
    root, body = _project_with_draft(tmp_path)
    (outside / "draft.json").write_bytes(body)
    folder = (root / DRAFT_FILE).parent
    (root / DRAFT_FILE).unlink()
    folder.rmdir()
    os.symlink(outside, folder)
    svc = DesignerService()
    assert svc.open(str(root)).get("draft") is None
    svc.edit(1, [_insert("c")])  # a new draft is not written through the link either
    assert (outside / "draft.json").read_bytes() == body
    svc.undo(2)  # nothing unsaved: the draft is removed, but never through the link
    assert (outside / "draft.json").read_bytes() == body
    svc.edit(3, [_insert("d")])
    svc.reload(discard=True)
    assert (outside / "draft.json").read_bytes() == body


# ---------------------------------------------------- Designer data inspector
@pytest.fixture
def tools(tmp_path: Path) -> Any:
    got: dict[str, Any] = {}
    svc = DesignerService()
    run = AppRun(interpreter="current")
    t = DesignerTools(svc, run.jobs, settings_path=tmp_path / "profile" / "designer.json")
    designer.expose_methods(got.__setitem__, svc, run, lambda title="": {"path": None}, t)
    got["designer_new"](str(tmp_path / "p"), "P")
    yield got, tmp_path / "p"
    run.jobs.close()


def test_inspect_data_refuses_links_and_absolute_paths_out_of_the_project(
    tools: Any, outside: Path
) -> None:
    got, root = tools
    os.symlink(outside / "secret.json", root / "link.json")
    os.symlink(outside, root / "linkdir")
    for path in ("link.json", "linkdir/secret.json", str(outside / "secret.json")):
        assert _code(got["designer_inspect_data"], path=path) == "PERMISSION_DENIED", path


# -------------------------------------------------------------- MCP scopes
def _mcp(tmp_path: Path, **flags: bool) -> McpService:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return McpService(Policy(ws, **flags))


@pytest.mark.parametrize(
    ("flags", "denied"),
    [
        ({}, {"write", "exec"}),
        ({"allow_write": True}, {"exec"}),
        ({"allow_exec": True}, {"write"}),
        ({"allow_network": True}, {"write", "exec"}),
    ],
)
def test_every_scoped_tool_is_refused_before_its_arguments_are_read(
    tmp_path: Path, flags: dict[str, bool], denied: set[str]
) -> None:
    s = _mcp(tmp_path, **flags)
    try:
        names = [n for n, scope in TOOLS.items() if scope in denied]
        assert names
        for name in names:
            # hostile arguments must not matter: the scope check comes first
            r = s.call(name, project="../outside", path="/etc/passwd", job_id="j1", bogus=1)
            assert r["ok"] is False and r["error"]["code"] == "PERMISSION_DENIED", (name, r)
            assert r["error"]["details"] == {"scope": TOOLS[name]}
        assert list((tmp_path / "ws").iterdir()) == []
        assert s.jobs.list() == []
    finally:
        s.close()


def test_mcp_reads_refuse_a_symlinked_source_file(tmp_path: Path, outside: Path) -> None:
    s = _mcp(tmp_path, allow_write=True)
    try:
        assert s.call("create_project", project="p", name="P", template="blank")["ok"]
        os.symlink(outside / "secret.json", tmp_path / "ws" / "p" / "leak.json")
        r = s.call("read_project_source", project="p", path="leak.json")
        assert r["ok"] is False and r["error"]["code"] == "PERMISSION_DENIED"
        assert SECRET not in json.dumps(r)
    finally:
        s.close()


@pytest.mark.parametrize("how", ["dotdot", "absolute", "link"])
def test_mcp_discovery_refuses_a_quickgui_shim_target_outside_the_project(
    tmp_path: Path, outside: Path, how: str
) -> None:
    # Review F07-F09 (PATH-004): a shim's QUICKGUI_SOURCE was resolved and read
    # with no containment, so the read-scope discover_functions leaked names and
    # defaults of any .py file the user can read.
    (outside / "leak.py").write_text(f'def leaked(token: str = "{SECRET}") -> None: ...\n', "utf-8")
    s = _mcp(tmp_path, allow_write=True)
    try:
        assert s.call("create_project", project="p", name="P", template="blank")["ok"]
        root = tmp_path / "ws" / "p"
        ref = {
            "dotdot": "../../../outside/leak.py",
            "absolute": (outside / "leak.py").as_posix(),
            "link": "linked/leak.py",
        }[how]
        if how == "link":
            os.symlink(outside, root / "p" / "linked")
        (root / "p" / "shim.py").write_text(f"QUICKGUI_SOURCE = {ref!r}\n", "utf-8")
        r = s.call("discover_functions", project="p", target="p/shim.py")
        assert r["ok"] is False, r
        assert SECRET not in json.dumps(r) and "leaked" not in json.dumps(r)
    finally:
        s.close()


# ------------------------------------------------------------- project lock
def test_project_lock_refuses_a_linked_lock_file(tmp_path: Path, outside: Path) -> None:
    from neutralino.development.project import ProjectError, ProjectLock

    (tmp_path / ".neutralino").mkdir()
    os.symlink(outside / "secret.json", tmp_path / ".neutralino" / "lock")
    with pytest.raises(ProjectError) as e:
        ProjectLock(tmp_path).acquire()
    assert e.value.code == "PERMISSION_DENIED"
    assert json.loads((outside / "secret.json").read_text("utf-8")) == {"a": SECRET}


def test_project_lock_timeout_never_reads_the_owner_record_through_a_link(
    tmp_path: Path, outside: Path
) -> None:
    # Review F07-F09: the timeout message read lock.owner with read_bytes (follows
    # a planted link) and returned its content in the error details (MCP shows them).
    from neutralino.development.project import ProjectError, ProjectLock

    with ProjectLock(tmp_path):
        owner = tmp_path / ".neutralino" / "lock.owner"
        owner.unlink()
        os.symlink(outside / "secret.json", owner)
        with pytest.raises(ProjectError) as e:
            ProjectLock(tmp_path, timeout=0.05).acquire()
    assert e.value.code == "TIMEOUT"
    assert SECRET not in json.dumps(e.value.as_dict())


def test_project_lock_owner_record_is_never_written_through_a_link(
    tmp_path: Path, outside: Path
) -> None:
    from neutralino.development.project import ProjectLock

    meta = tmp_path / ".neutralino"
    meta.mkdir()
    before = (outside / "secret.json").read_bytes()
    # a planted link at the owner record's temporary name and at the record itself
    os.symlink(outside / "secret.json", meta / f"lock.owner.{os.getpid()}.tmp")
    with ProjectLock(tmp_path):
        assert (outside / "secret.json").read_bytes() == before
    os.symlink(outside / "secret.json", meta / "lock.owner")
    with ProjectLock(tmp_path):
        assert (outside / "secret.json").read_bytes() == before
    assert (outside / "secret.json").read_bytes() == before
    assert sorted(p.name for p in outside.iterdir()) == ["evil.json", "secret.json"]

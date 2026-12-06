"""The MCP tool service without the MCP SDK: scopes, paths, shared operations."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any

import pytest

import neutralino
from neutralino.development.catalogue import read_resource
from neutralino.mcp._service import TOOLS, McpService, Policy

WRITE = {"create_project", "apply_commands", "generate_source", "write_project_source"}
EXEC = {"run_application", "test_application", "build_application", "stop_application"}


def svc(tmp_path: Path, **flags: bool) -> McpService:
    ws = tmp_path / "ws"
    ws.mkdir(exist_ok=True)
    return McpService(Policy(ws, **flags))


def ok(r: dict[str, Any]) -> dict[str, Any]:
    assert r["ok"] is True, r
    return r


def err(r: dict[str, Any]) -> str:
    assert r["ok"] is False, r
    assert set(r["error"]) == {"code", "message", "details"}
    return r["error"]["code"]


def test_tool_scopes_have_no_generic_shell() -> None:
    assert {n for n, s in TOOLS.items() if s == "write"} == WRITE
    assert {n for n, s in TOOLS.items() if s == "exec"} == EXEC
    assert set(TOOLS.values()) == {"read", "write", "exec"}
    for bad in ("shell", "exec", "eval", "run_command", "fetch_url", "bash"):
        assert bad not in TOOLS


def test_the_mcp_sdk_is_imported_only_by_the_server() -> None:
    import subprocess
    import sys

    code = (
        "import sys, neutralino, neutralino.cli, neutralino.ui, neutralino.mcp._service\n"
        "print(sorted(m for m in sys.modules if m == 'mcp' or m.startswith('mcp.')))\n"
    )
    r = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", timeout=60
    )
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "[]"


def test_capabilities_name_the_version_and_the_launch_policy(tmp_path: Path) -> None:
    caps = ok(svc(tmp_path, allow_write=True).call("get_capabilities"))
    assert caps["sdk_version"] == neutralino.__version__
    assert caps["policy"] == {"write": True, "exec": False, "network": False}
    by = {t["name"]: t for t in caps["tools"]}
    assert by["apply_commands"]["enabled"] and not by["test_application"]["enabled"]
    assert caps["entry_skill"] == "skill://neutralino-python/SKILL.md"


def test_skills_fallback_returns_exact_bytes_and_digests(tmp_path: Path) -> None:
    s = svc(tmp_path)
    listed = ok(s.call("list_skills", limit=100))
    names = [e["name"] for e in listed["skills"]]
    assert len(names) == 9 and "neutralino-python" in names and listed["next_cursor"] is None
    page = ok(s.call("list_skills", cursor=0, limit=4))
    assert len(page["skills"]) == 4 and page["next_cursor"] == 4
    for entry in listed["skills"]:
        for f in entry["files"]:
            data = read_resource(f["uri"])
            assert f["sha256"] == hashlib.sha256(data).hexdigest() and f["size"] == len(data)
    got = ok(s.call("get_skill", name="neutralino-ui"))
    data = read_resource("skill://neutralino-ui/SKILL.md")
    assert got["text"] == data.decode("utf-8") and got["next_offset"] is None
    assert got["sha256"] == hashlib.sha256(data).hexdigest()
    assert "references/components-and-tree.md" in got["references"]
    part = ok(s.call("get_skill", name="neutralino-ui", max_chars=100))
    assert part["text"] == got["text"][:100] and part["next_offset"] == 100
    assert err(s.call("get_skill", name="neutralino-ui", path="../neutralino-rpc/SKILL.md")) in (
        "NOT_FOUND",
        "INVALID_ARGUMENT",
    )
    assert err(s.call("get_skill", name="nope")) == "NOT_FOUND"


def test_search_documentation_is_bounded_and_lexical(tmp_path: Path) -> None:
    hits = ok(svc(tmp_path).call("search_documentation", query="TerminalSession", limit=3))
    assert 0 < len(hits["results"]) <= 3
    assert all(r["uri"].startswith(("skill://", "neutralino://docs/")) for r in hits["results"])
    assert all("terminalsession" in r["text"].lower() for r in hits["results"])


def test_components_and_templates(tmp_path: Path) -> None:
    s = svc(tmp_path)
    assert "Button" in [c["name"] for c in ok(s.call("list_components", query="butt"))["items"]]
    assert ok(s.call("describe_component", name="Button"))["component"]["name"] == "Button"
    assert err(s.call("describe_component", name="Nope")) == "INVALID_ARGUMENT"
    t = ok(s.call("list_templates"))
    assert "blank" in [x["id"] for x in t["templates"]]
    assert "tests" in [f["name"] for f in t["features"]]


def test_plan_then_create_uses_the_one_planner(tmp_path: Path) -> None:
    s = svc(tmp_path, allow_write=True)
    plan = ok(s.call("plan_project", name="Notes", template="blank"))
    paths = [f["path"] for f in plan["files"]]
    assert "pyproject.toml" in paths and "notes/app.py" in paths
    assert err(s.call("create_project", project="notes", name="Notes", plan_id="0" * 64)) == (
        "STALE_REVISION"
    )
    made = ok(
        s.call(
            "create_project",
            project="notes",
            name="Notes",
            template="blank",
            plan_id=plan["plan_id"],
        )
    )
    assert sorted(made["created"]) == sorted(paths)
    root = tmp_path / "ws" / "notes"
    for f in plan["files"]:
        assert hashlib.sha256((root / f["path"]).read_bytes()).hexdigest() == f["sha256"]
    again = s.call("create_project", project="notes", name="Notes", template="blank")
    assert err(again) == "CONFLICT"
    info = ok(s.call("get_project", project="notes"))
    assert info["kind"] == "code" and "notes/app.py" in info["files"]


def test_create_project_in_a_nested_missing_folder_writes_there(tmp_path: Path) -> None:
    # Review F07-F09: a missing nested path used to resolve to its first missing
    # ancestor, so "a/b/c" was written into ws/a/ and reported ok.
    s = svc(tmp_path, allow_write=True)
    made = ok(s.call("create_project", project="a/b/c", name="Nested", template="blank"))
    ws = tmp_path / "ws"
    assert made["project"] == "a/b/c"
    for rel in made["created"]:
        assert (ws / "a" / "b" / "c" / rel).is_file(), rel
    assert sorted(p.name for p in (ws / "a").iterdir()) == ["b"]
    assert sorted(p.name for p in (ws / "a" / "b").iterdir()) == ["c"]
    info = ok(s.call("get_project", project="a/b/c"))
    assert info["kind"] == "code" and "nested/app.py" in info["files"]


def test_write_and_exec_need_the_launch_flags(tmp_path: Path) -> None:
    s = svc(tmp_path)
    r = s.call("create_project", project="a", name="A")
    assert err(r) == "PERMISSION_DENIED" and "--allow-write" in r["error"]["message"]
    assert not (tmp_path / "ws" / "a").exists()
    r = s.call("test_application", project="a")
    assert err(r) == "PERMISSION_DENIED" and "--allow-exec" in r["error"]["message"]


@pytest.mark.parametrize(
    "project", ["../outside", "/etc", "a/../../outside", "", "link", "link/inner", "a\x00b"]
)
def test_project_paths_stay_in_the_workspace(tmp_path: Path, project: str) -> None:
    s = svc(tmp_path, allow_write=True)
    outside = tmp_path / "outside"
    (outside / "inner").mkdir(parents=True)
    os.symlink(outside, tmp_path / "ws" / "link")
    assert err(s.call("get_project", project=project)) in ("PERMISSION_DENIED", "INVALID_ARGUMENT")
    assert err(s.call("create_project", project=project, name="X")) in (
        "PERMISSION_DENIED",
        "INVALID_ARGUMENT",
    )
    assert list(outside.rglob("*")) == [outside / "inner"]


def test_source_read_write_is_scoped_and_hash_checked(tmp_path: Path) -> None:
    s = svc(tmp_path, allow_write=True)
    ok(s.call("create_project", project="p", name="P", template="blank"))
    src = ok(s.call("read_project_source", project="p", path="p/app.py"))
    data = (tmp_path / "ws" / "p" / "p" / "app.py").read_bytes()
    assert src["text"] == data.decode("utf-8") and src["sha256"] == hashlib.sha256(data).hexdigest()
    new = src["text"] + "\n# edited by an agent\n"
    stale = s.call("write_project_source", project="p", path="p/app.py", content=new)
    assert err(stale) == "STALE_REVISION"  # no expected hash for an existing file
    w = ok(
        s.call(
            "write_project_source",
            project="p",
            path="p/app.py",
            content=new,
            expected_sha256=src["sha256"],
        )
    )
    assert (tmp_path / "ws" / "p" / "p" / "app.py").read_text("utf-8") == new
    assert w["sha256"] == hashlib.sha256(new.encode("utf-8")).hexdigest()
    ok(s.call("write_project_source", project="p", path="p/extra.py", content="X = 1\n"))
    for bad in ("../x.py", "/etc/passwd", ".neutralino/x", "p\\x.py"):
        assert err(s.call("read_project_source", project="p", path=bad)) == "PERMISSION_DENIED"
        r = s.call("write_project_source", project="p", path=bad, content="x")
        assert err(r) == "PERMISSION_DENIED"
    gen = s.call("write_project_source", project="p", path="p/_app_metadata.json", content="{}")
    assert err(gen) == "NOT_ALLOWED"
    os.symlink(tmp_path / "ws", tmp_path / "ws" / "p" / "loop")
    r = s.call("write_project_source", project="p", path="loop/x.py", content="x")
    assert err(r) == "PERMISSION_DENIED"


def test_write_project_source_takes_the_project_lock(tmp_path: Path) -> None:
    # Review F07-F09: write_project_source wrote without the project lock, so a
    # concurrent Designer/MCP transaction could interleave with it.
    from neutralino.development.project import ProjectLock

    s = svc(tmp_path, allow_write=True)
    s.lock_timeout = 0.05
    ok(s.call("create_project", project="p", name="P", template="blank"))
    root = tmp_path / "ws" / "p"
    src = ok(s.call("read_project_source", project="p", path="p/app.py"))
    before = (root / "p" / "app.py").read_bytes()
    with ProjectLock(root):
        r = s.call(
            "write_project_source",
            project="p",
            path="p/app.py",
            content="# changed\n",
            expected_sha256=src["sha256"],
        )
        assert err(r) == "TIMEOUT"
        assert (root / "p" / "app.py").read_bytes() == before
        assert err(s.call("write_project_source", project="p", path="p/new.py", content="")) == (
            "TIMEOUT"
        )
        assert not (root / "p" / "new.py").exists()
    ok(
        s.call(
            "write_project_source",
            project="p",
            path="p/app.py",
            content="# changed\n",
            expected_sha256=src["sha256"],
        )
    )
    assert (root / "p" / "app.py").read_text("utf-8") == "# changed\n"


def test_discover_functions_follows_a_shim_only_inside_the_project(tmp_path: Path) -> None:
    s = svc(tmp_path, allow_write=True)
    ok(s.call("create_project", project="p", name="P", template="blank"))
    root = tmp_path / "ws" / "p"
    (root / "tools").mkdir()
    (root / "tools" / "calc.py").write_text("def add(a: int = 1) -> int:\n    return a\n", "utf-8")
    (root / "p" / "shim.py").write_text('QUICKGUI_SOURCE = "../tools/calc.py"\n', "utf-8")
    found = ok(s.call("discover_functions", project="p", target="p/shim.py"))
    assert [f["callable"] for f in found["functions"]] == ["add"]
    assert found["reference"] == str((root / "tools" / "calc.py").resolve())
    (tmp_path / "elsewhere.py").write_text("def other() -> None: ...\n", "utf-8")
    (root / "p" / "shim.py").write_text('QUICKGUI_SOURCE = "../../../elsewhere.py"\n', "utf-8")
    r = s.call("discover_functions", project="p", target="p/shim.py")
    assert err(r) == "PERMISSION_DENIED" and "outside the project" in r["error"]["message"]
    assert "other" not in str(r)

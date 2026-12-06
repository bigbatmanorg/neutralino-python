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

WRITE = {
    "create_project",
    "apply_commands",
    "generate_source",
    "detach_file",
    "write_project_source",
}
REPO = Path(__file__).resolve().parents[3]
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


@pytest.mark.parametrize(
    ("path", "tool"),
    [("design/manifest.json", "apply_commands"), ("design/project.json", "apply_commands")],
)
@pytest.mark.parametrize("template", ["designer", "blank"])
def test_write_project_source_refuses_the_design_and_its_manifest(
    tmp_path: Path, path: str, tool: str, template: str
) -> None:
    # Review R3: an agent could overwrite design/manifest.json (the commit
    # record) with write_project_source; design/project.json was refused only
    # by accident (an INVALID_ARGUMENT from the manifest check).
    s = svc(tmp_path, allow_write=True)
    ok(s.call("create_project", project="p", name="P", template=template))
    target = tmp_path / "ws" / "p" / path
    before = target.read_bytes() if target.exists() else None
    sha = hashlib.sha256(before).hexdigest() if before is not None else None
    r = s.call("write_project_source", project="p", path=path, content="{}", expected_sha256=sha)
    assert err(r) == "NOT_ALLOWED" and tool in r["error"]["message"], r
    assert r["error"]["details"] == {"path": path}
    assert (target.read_bytes() if target.exists() else None) == before
    if template == "designer":
        ok(s.call("get_design", project="p"))


def test_the_refused_design_paths_are_the_engine_constants() -> None:
    from neutralino.development.design_project import DESIGN_FILE
    from neutralino.development.project import MANIFEST
    from neutralino.mcp._service import _DESIGN_STATE  # pyright: ignore[reportPrivateUsage]

    assert set(_DESIGN_STATE) == {DESIGN_FILE, MANIFEST}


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


RESERVED = [
    ".neutralino",
    ".NEUTRALINO",
    ".Neutralino",
    ".neutralino.",
    ".neutralino ",
    ".neutralino. .",
]


@pytest.mark.parametrize("meta", RESERVED)
def test_the_reserved_folder_is_unreachable_as_project_or_path(tmp_path: Path, meta: str) -> None:
    # Review R2: project="p/.neutralino" made the reserved folder a project root,
    # so path "local.json" (the token cache) passed the file check. Names that
    # are the same folder on NTFS or a case-insensitive macOS volume are refused
    # on every platform.
    s = svc(tmp_path, allow_write=True)
    ok(s.call("create_project", project="p", name="P", template="designer"))
    root = tmp_path / "ws" / "p"
    local = root / ".neutralino" / "local.json"
    local.parent.mkdir(exist_ok=True)
    local.write_text('{"schema": 1, "tokens": []}')
    before = {p: p.read_bytes() for p in (root / ".neutralino").rglob("*") if p.is_file()}
    for project, path in (
        (f"p/{meta}", "local.json"),
        ("p", f"{meta}/local.json"),
        ("p", f"sub/{meta}/x.json"),
        (meta, "x.json"),
    ):
        for tool, extra in (
            ("read_project_source", {}),
            ("write_project_source", {"content": "{}"}),
        ):
            r = s.call(tool, project=project, path=path, **extra)
            assert err(r) == "PERMISSION_DENIED", (tool, project, path, r)
            assert ".neutralino" in r["error"]["message"]
        if project != "p":
            assert err(s.call("get_project", project=project)) == "PERMISSION_DENIED"
    assert {p: p.read_bytes() for p in (root / ".neutralino").rglob("*") if p.is_file()} == before
    assert not (tmp_path / "ws" / meta).exists() and not (root / "sub").exists()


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


# ------------------------------------------------- F10 consumer-trial fixes
def _doc_batch() -> list[dict[str, Any]]:
    """The worked example of docs/design-commands.md (its only JSON block)."""
    import json
    import re

    text = (REPO / "docs" / "design-commands.md").read_text("utf-8")
    (block,) = re.findall(r"^```json\n(.*?)^```", text, re.M | re.S)
    return json.loads(block)


def _board(tmp_path: Path) -> tuple[McpService, Path]:
    s = svc(tmp_path, allow_write=True)
    ok(s.call("create_project", project="board", name="Board", template="designer"))
    greet = "def greet(name: str) -> str:\n    return f'Hello, {name}'\n"
    ok(
        s.call(
            "write_project_source", project="board", path="board/functions/greet.py", content=greet
        )
    )
    return s, tmp_path / "ws" / "board"


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".neutralino" not in p.relative_to(root).parts
    }


def test_commands_schema_is_served_byte_for_byte(tmp_path: Path) -> None:
    # M1: the design command language is a resource (the exact frozen contract).
    from neutralino.mcp._service import COMMANDS_GUIDE_URI, COMMANDS_SCHEMA_URI

    contract = REPO / "contracts" / "commands.schema.json"
    assert read_resource(COMMANDS_SCHEMA_URI) == contract.read_bytes()
    design = REPO / "contracts" / "design.schema.json"
    assert read_resource("neutralino://docs/contracts/design.schema.json") == design.read_bytes()
    assert b"set_binding" in read_resource(COMMANDS_GUIDE_URI)
    caps = ok(svc(tmp_path).call("get_capabilities"))
    assert caps["commands_schema"] == COMMANDS_SCHEMA_URI
    assert caps["commands_guide"] == COMMANDS_GUIDE_URI


def test_documented_example_dry_runs_then_commits(tmp_path: Path) -> None:
    # M1: dry_run validates and plans without committing; the docs' example works.
    s, root = _board(tmp_path)
    before = _snapshot(root)
    dry = ok(
        s.call(
            "apply_commands", project="board", expected_revision=1, commands=_doc_batch(),
            dry_run=True,
        )
    )  # fmt: skip
    assert dry["dry_run"] is True and dry["revision"] == 1
    assert "design/project.json" in dry["written"] and "board/ui/main.py" in dry["written"]
    assert [b["id"] for b in dry["design"]["bindings"]] == ["say_hello"]
    assert _snapshot(root) == before
    assert ok(s.call("get_design", project="board"))["revision"] == 1
    bad = s.call(
        "apply_commands", project="board", expected_revision=1, dry_run=True,
        commands=[{"op": "update_page", "page": "nope", "title": "x"}],
    )  # fmt: skip
    assert err(bad) == "NOT_FOUND" and bad["error"]["details"]["diagnostics"]
    stale = s.call(
        "apply_commands", project="board", expected_revision=0, commands=_doc_batch(),
        dry_run=True,
    )  # fmt: skip
    assert err(stale) == "STALE_REVISION"
    real = ok(s.call("apply_commands", project="board", expected_revision=1, commands=_doc_batch()))
    assert real["revision"] == 2 and real["written"] == dry["written"]
    assert ok(s.call("validate_project", project="board"))["valid"] is True


def test_a_dry_run_needs_only_the_read_scope(tmp_path: Path) -> None:
    # Review R9: dry_run writes nothing, yet needed --allow-write because the
    # scope was checked before the arguments.
    _, root = _board(tmp_path)
    everything = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}
    ro = svc(tmp_path)
    dry = ok(
        ro.call(
            "apply_commands", project="board", expected_revision=1, commands=_doc_batch(),
            dry_run=True,
        )
    )  # fmt: skip
    assert dry["dry_run"] is True and dry["revision"] == 1
    for dry_run in (False, "true", None):
        r = ro.call(
            "apply_commands", project="board", expected_revision=1, commands=_doc_batch(),
            dry_run=dry_run,
        )  # fmt: skip
        assert err(r) == "PERMISSION_DENIED" and "--allow-write" in r["error"]["message"]
    r = ro.call("apply_commands", project="board", expected_revision=1, commands=_doc_batch())
    assert err(r) == "PERMISSION_DENIED"
    assert {p: p.read_bytes() for p in root.rglob("*") if p.is_file()} == everything


def test_written_lists_only_files_whose_content_changed(tmp_path: Path) -> None:
    # M7: unchanged files were reported as written.
    s, root = _board(tmp_path)
    ok(s.call("apply_commands", project="board", expected_revision=1, commands=_doc_batch()))
    before = _snapshot(root)
    r = ok(
        s.call(
            "apply_commands", project="board", expected_revision=2,
            commands=[{"op": "update_props", "page": "main", "node": "hello",
                       "props": {"label": "Say hello"}}],
        )
    )  # fmt: skip
    after = _snapshot(root)
    changed = sorted(k for k in before.keys() | after.keys() if before.get(k) != after.get(k))
    assert r["written"] == [k for k in changed if k != "design/manifest.json"]  # bookkeeping
    assert "board/__init__.py" not in r["written"] and "board/ui/main.py" in r["written"]


def test_validate_warns_when_a_function_changed_after_discovery(tmp_path: Path) -> None:
    # M8: a stale descriptor (body or line changed, same signature) passed validation.
    s, root = _board(tmp_path)
    found = ok(s.call("discover_functions", project="board", target="board/functions/greet.py"))
    batch = _doc_batch()
    (fn_cmd,) = [c for c in batch if c["op"] == "set_function"]
    fn_cmd["function"] = found["functions"][0]
    ok(s.call("apply_commands", project="board", expected_revision=1, commands=batch))
    assert ok(s.call("validate_project", project="board"))["diagnostics"] == []
    src = root / "board" / "functions" / "greet.py"
    src.write_text("\n\n" + src.read_text("utf-8").replace("Hello", "Hi"), "utf-8")
    v = ok(s.call("validate_project", project="board"))
    assert v["valid"] is True
    assert [(d["code"], d["severity"], d["function"]) for d in v["diagnostics"]] == [
        ("STALE_FUNCTION", "warning", "greet")
    ]
    assert "line 3" in v["diagnostics"][0]["message"]


def test_detach_file_keeps_a_hand_edited_generated_module(tmp_path: Path) -> None:
    # M5: the refusal suggested detaching, but no tool detached.
    s, root = _board(tmp_path)
    ui = "board/ui/main.py"
    refused = s.call("write_project_source", project="board", path=ui, content="x = 1\n")
    assert err(refused) == "NOT_ALLOWED" and "detach_file" in refused["error"]["message"]
    (root / ui).write_text("# mine\n", "utf-8")
    assert err(s.call("detach_file", project="board", paths=[".neutralino/x"])) == (
        "PERMISSION_DENIED"
    )
    assert err(s.call("detach_file", project="board", paths=["board/app.py"])) == "NOT_FOUND"
    assert err(s.call("detach_file", project="board", paths=[])) == "INVALID_ARGUMENT"
    r = ok(s.call("detach_file", project="board", paths=[ui]))
    assert r["detached"] == [ui] and r["revision"] == 2
    ok(s.call("generate_source", project="board"))
    ok(s.call("apply_commands", project="board", expected_revision=2, commands=_doc_batch()))
    assert (root / ui).read_text("utf-8") == "# mine\n"
    sha = ok(s.call("read_project_source", project="board", path=ui))["sha256"]
    ok(
        s.call(
            "write_project_source", project="board", path=ui, content="# mine too\n",
            expected_sha256=sha,
        )
    )  # fmt: skip
    assert err(svc(tmp_path).call("detach_file", project="board", paths=[ui])) == (
        "PERMISSION_DENIED"
    )


def test_refusal_messages_name_the_real_reason(tmp_path: Path) -> None:
    # M6: misleading messages seen by the MCP-only agent.
    s = svc(tmp_path, allow_write=True)
    ok(s.call("create_project", project="p", name="P", template="blank"))
    r = s.call("read_project_source", project="p", path=".neutralino/manifest.json")
    assert err(r) == "PERMISSION_DENIED" and "reserved" in r["error"]["message"]
    assert "outside" not in r["error"]["message"]
    r = s.call("get_project", project="../x")
    assert err(r) == "PERMISSION_DENIED" and "workspace" in r["error"]["message"]
    r = s.call("discover_functions", project="p", target="../x.py")
    assert err(r) == "PERMISSION_DENIED"
    r = s.call("test_application", project="p")
    assert "is an exec tool" in r["error"]["message"]
    r = s.call("generate_source", project="p")  # code project: still works
    assert r["ok"] is True


# ------------------------------------------------------- error code contract
def _documented_codes(text: str, after: str) -> set[str]:
    """The upper-case codes in the paragraph of ``text`` that starts at ``after``."""
    import re

    para = text.split(after, 1)[1].split("\n\n", 1)[0]
    return set(re.findall(r"\b[A-Z][A-Z_]{2,}\b", para))


def _emitted_codes() -> set[str]:
    """Every constant code the service or the engine it calls raises, after the
    service's RPC code mapping (AST scan of the sources)."""
    import ast

    from neutralino.mcp._service import RPC_CODES

    out: set[str] = set()
    files = [REPO / "src/neutralino/mcp/_service.py"]
    files += sorted((REPO / "src/neutralino/development").glob("*.py"))
    for f in files:
        for n in ast.walk(ast.parse(f.read_text("utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            fn = getattr(n.func, "id", getattr(n.func, "attr", None))
            if fn == "DesignError":
                cands = n.args[1:2] + [k.value for k in n.keywords if k.arg == "code"]
            elif fn in ("ToolError", "ProjectError", "RpcError", "_error"):
                cands = n.args[:1]
            else:
                continue
            for c in cands:
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    out.add(RPC_CODES.get(c.value, c.value) if fn == "RpcError" else c.value)
    return out


def test_every_error_code_the_service_can_return_is_documented() -> None:
    # Review R8: jobs leaked INVALID_PARAMS, and IO_ERROR/TIMEOUT were returned
    # without being in the documented list.
    from neutralino.mcp.server import INSTRUCTIONS

    emitted = _emitted_codes()
    assert {"IO_ERROR", "TIMEOUT", "INVALID_ARGUMENT", "NOT_FOUND"} <= emitted  # the scan works
    docs = _documented_codes((REPO / "docs" / "mcp.md").read_text("utf-8"), "Codes:")
    instructions = _documented_codes(INSTRUCTIONS, "Errors carry a stable code")
    assert emitted <= docs, emitted - docs
    assert docs == instructions


def test_job_errors_use_the_mcp_codes(tmp_path: Path) -> None:
    import sys

    s = McpService(Policy(svc(tmp_path).workspace, allow_exec=True, interpreter="current"))
    try:
        job = s.jobs.start("build", tmp_path, argv=[sys.executable, "-c", "pass"])
        r = s.call("get_logs", job_id=job["id"], since=-1)
        assert err(r) == "INVALID_ARGUMENT" and "since" in r["error"]["message"]
        assert err(s.call("get_logs", job_id="nope")) == "NOT_FOUND"
    finally:
        s.close()

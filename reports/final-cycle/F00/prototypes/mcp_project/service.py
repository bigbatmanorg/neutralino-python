"""F00-06 prototype: one project service, called unchanged by the CLI, MCP and RPC adapters.

Every public function returns the same result shape::

    {"ok": true, ...payload}
    {"ok": false, "error": {"code": <spec-02 code>, "message": str, "details": {...}}}

Permission (``allow_write``) and path-scope decisions are made here, never in
an adapter. Paths are relative to an approved workspace root; absolute paths,
``..``, drive/UNC/ADS forms and links (symlinks, junctions) are refused.
"""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path, PurePosixPath
from typing import Any

from txn import TxError, commit, digest, read_state, recover, sha256

from neutralino import _catalog  # pyright: ignore[reportPrivateUsage]
from neutralino.devtools import (  # pyright: ignore[reportPrivateUsage]
    _check_parents,
    _check_target,
    _read_regular,
)
from neutralino.errors import ValidationError

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
SCHEMA = json.loads((REPO / "final-cycle/contracts/commands.schema.json").read_text("utf-8"))
OPS = {
    c["properties"]["op"]["const"]: c for c in SCHEMA["properties"]["commands"]["items"]["oneOf"]
}
SUPPORTED_OPS = {"insert_node", "update_props", "remove_node"}
DESIGN = "design/project.json"
GENERATED = "src/app/generated_ui.py"
MANIFEST = "generated/manifest.json"
MAX_READ = 256 * 1024


def ok(**payload: Any) -> dict[str, Any]:
    return {"ok": True, **payload}


def err(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "details": details}}


def _guard(fn: Any) -> Any:
    def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
        try:
            return fn(*args, **kwargs)
        except TxError as e:
            return {"ok": False, "error": e.as_dict()}
        except ValidationError as e:
            return err("PERMISSION_DENIED", str(e))
        except OSError as e:
            return err("IO_ERROR", f"{type(e).__name__}: {e.strerror or e}")

    wrapper.__name__ = fn.__name__
    wrapper.__doc__ = fn.__doc__
    return wrapper


# -------------------------------------------------------------------- scope
def _check_rel(rel: str, what: str) -> PurePosixPath:
    p = PurePosixPath(rel)
    bad = (
        not isinstance(rel, str)
        or not rel
        or "\\" in rel
        or ":" in rel  # drive letters, ADS
        or "\x00" in rel
        or p.is_absolute()
        or any(part in ("", ".", "..") for part in rel.split("/"))
    )
    if bad:
        raise TxError(
            "PERMISSION_DENIED",
            f"{what} {rel!r} must be a relative path inside the approved root",
            {"path": rel},
        )
    return p


def resolve_project(workspace: Path, project: str) -> Path:
    rel = _check_rel(project, "project")
    try:
        _check_parents(workspace, rel / "_")  # every component: no link, no junction
    except ValidationError as e:
        raise TxError("PERMISSION_DENIED", str(e), {"path": project}) from None
    root = workspace.joinpath(*rel.parts)
    if not root.is_dir():
        raise TxError("NOT_FOUND", f"project {project!r} does not exist", {"path": project})
    return root


# ---------------------------------------------------------------- knowledge
def _skill_files(name: str) -> dict[str, bytes]:
    entries = {e.name: e for e in _catalog.list_skills()}
    if name not in entries:
        raise TxError("NOT_FOUND", f"no skill named {name!r}", {"skill": name})
    return _catalog._collect_tree(entries[name].path)  # pyright: ignore[reportPrivateUsage]


def skill_manifest() -> list[dict[str, Any]]:
    out = []
    for e in _catalog.list_skills():
        files = _catalog._collect_tree(e.path)  # pyright: ignore[reportPrivateUsage]
        out.append(
            {
                "name": e.name,
                "description": e.description,
                "uri": f"skill://{e.name}/SKILL.md",
                "files": [
                    {
                        "path": rel,
                        "uri": f"skill://{e.name}/{rel}",
                        "sha256": sha256(data),
                        "size": len(data),
                    }
                    for rel, data in sorted(files.items())
                ],
            }
        )
    return out


@_guard
def list_skills(cursor: int = 0, limit: int = 50) -> dict[str, Any]:
    """Skill discovery fallback for hosts without the Skills extension."""
    skills = skill_manifest()
    page = skills[cursor : cursor + limit]
    nxt = cursor + limit if cursor + limit < len(skills) else None
    return ok(skills=page, next_cursor=nxt)


@_guard
def get_skill(name: str, path: str = "SKILL.md") -> dict[str, Any]:
    """Exact text and SHA-256 of one skill file (default SKILL.md)."""
    _check_rel(path, "skill file")
    files = _skill_files(name)
    if path not in files:
        raise TxError("NOT_FOUND", f"skill {name!r} has no file {path!r}", {"skill": name})
    data = files[path]
    return ok(
        name=name,
        path=path,
        uri=f"skill://{name}/{path}",
        sha256=sha256(data),
        size=len(data),
        text=data.decode("utf-8"),
        references=sorted(p for p in files if p != "SKILL.md"),
    )


# ------------------------------------------------------------------ project
def _load_design(root: Path) -> dict[str, Any]:
    try:
        return json.loads(_read_regular(root / DESIGN))
    except FileNotFoundError:
        raise TxError("NOT_FOUND", f"{DESIGN} does not exist", {"path": DESIGN}) from None
    except ValueError as e:
        raise TxError(
            "INVALID_ARGUMENT", f"{DESIGN} is not valid JSON: {e}", {"path": DESIGN}
        ) from None


def _walk(node: dict[str, Any], parent: dict[str, Any] | None = None):
    yield node, parent
    for child in node.get("children", []):
        yield from _walk(child, node)


def _page(design: dict[str, Any], page: str, where: str) -> dict[str, Any]:
    for p in design["pages"]:
        if p["id"] == page:
            return p
    raise TxError("NOT_FOUND", f"page {page!r} does not exist", {"path": where, "page": page})


def _find(page: dict[str, Any], node_id: str, where: str) -> tuple[dict[str, Any], Any]:
    for node, parent in _walk(page["root"]):
        if node["id"] == node_id:
            return node, parent
    raise TxError("NOT_FOUND", f"node {node_id!r} does not exist", {"path": where, "node": node_id})


def _check_request(req: Any) -> None:
    if not isinstance(req, dict):
        raise TxError("INVALID_ARGUMENT", "request must be an object", {"path": "$"})
    for key in SCHEMA["required"]:
        if key not in req:
            raise TxError("INVALID_ARGUMENT", f"missing {key}", {"path": f"$.{key}"})
    extra = set(req) - set(SCHEMA["properties"])
    if extra:
        raise TxError("INVALID_ARGUMENT", f"unknown keys {sorted(extra)}", {"path": "$"})
    rev = req["expected_revision"]
    if not isinstance(rev, int) or isinstance(rev, bool) or rev < 0:
        raise TxError("INVALID_ARGUMENT", "expected_revision must be an integer >= 0", {})
    cmds = req["commands"]
    if (
        not isinstance(cmds, list)
        or not 1 <= len(cmds) <= SCHEMA["properties"]["commands"]["maxItems"]
    ):
        raise TxError("INVALID_ARGUMENT", "commands must hold 1..500 items", {"path": "$.commands"})
    for i, c in enumerate(cmds):
        where = f"$.commands[{i}]"
        op = c.get("op") if isinstance(c, dict) else None
        if op not in OPS:
            raise TxError("INVALID_ARGUMENT", f"unknown op {op!r}", {"path": where})
        if op not in SUPPORTED_OPS:
            raise TxError("UNSUPPORTED", f"op {op!r} is not in this prototype", {"path": where})
        spec = OPS[op]
        missing = [k for k in spec["required"] if k not in c]
        extra = set(c) - set(spec["properties"])
        if missing or extra:
            raise TxError(
                "INVALID_ARGUMENT",
                f"{op}: missing {missing}, unknown {sorted(extra)}",
                {"path": where},
            )


def _apply(design: dict[str, Any], cmds: list[dict[str, Any]]) -> dict[str, Any]:
    d = copy.deepcopy(design)
    for i, c in enumerate(cmds):
        where = f"$.commands[{i}]"
        page = _page(d, c["page"], where)
        if c["op"] == "update_props":
            node, _ = _find(page, c["node"], where)
            node.setdefault("props", {}).update(c["props"])
        elif c["op"] == "remove_node":
            node, parent = _find(page, c["node"], where)
            if parent is None:
                raise TxError("INVALID_ARGUMENT", "cannot remove a page root", {"path": where})
            parent["children"].remove(node)
        elif c["op"] == "insert_node":
            parent, _ = _find(page, c["parent"], where)
            new = c["node"]
            if not isinstance(new, dict) or not {"id", "type"} <= set(new):
                raise TxError("INVALID_ARGUMENT", "node needs id and type", {"path": where})
            ids = {n["id"] for n, _ in _walk(page["root"])}
            if new["id"] in ids:
                raise TxError("CONFLICT", f"node id {new['id']!r} exists", {"path": where})
            if c["slot"] != "children":
                raise TxError("UNSUPPORTED", "only the children slot", {"path": where})
            kids = parent.setdefault("children", [])
            kids.insert(min(c["index"], len(kids)), copy.deepcopy(new))
    return d


def _emit(design: dict[str, Any]) -> tuple[bytes, bytes, bytes]:
    lines = ["# Generated from design/project.json - do not edit.", "NODES = ["]
    for page in design["pages"]:
        for node, parent in _walk(page["root"]):
            pid = parent["id"] if parent else None
            lines.append(f"    ({page['id']!r}, {node['id']!r}, {node['type']!r}, {pid!r}),")
    lines.append("]\n")
    ui = "\n".join(lines).encode()
    design_bytes = json.dumps(design, indent=2, sort_keys=True).encode() + b"\n"
    manifest = json.dumps(
        {"revision": design["revision"], DESIGN: sha256(design_bytes), GENERATED: sha256(ui)},
        indent=1,
        sort_keys=True,
    ).encode()
    return design_bytes, ui, manifest


def request_digest(req: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(req, sort_keys=True).encode()).hexdigest()


@_guard
def create_project(workspace: Path, project: str, design: dict[str, Any], allow_write: bool):
    """Create a new design project (prototype helper; same transaction path)."""
    if not allow_write:
        return err("PERMISSION_DENIED", "server was started without --allow-write")
    rel = _check_rel(project, "project")
    _check_parents(workspace, rel / "_")
    root = workspace.joinpath(*rel.parts)
    root.mkdir(parents=True, exist_ok=False)
    d = {**design, "revision": 1}
    files = dict(zip((DESIGN, GENERATED, MANIFEST), _emit(d), strict=True))
    return ok(
        **commit(
            root,
            expected_revision=0,
            token=f"create-{d['project_id']}",
            request_digest=sha256(files[DESIGN]),
            build=lambda _s: (files, {"project_id": d["project_id"], "changed": sorted(files)}),  # type: ignore[arg-type]
        )
    )


@_guard
def apply_commands(
    workspace: Path, project: str, request: dict[str, Any], allow_write: bool
) -> dict[str, Any]:
    """All-or-nothing command batch with expected_revision and idempotency token."""
    if not allow_write:
        return err("PERMISSION_DENIED", "server was started without --allow-write")
    root = resolve_project(workspace, project)
    _check_request(request)

    def build(state: dict[str, Any]) -> tuple[dict[str, bytes | None], dict[str, Any]]:
        design = _load_design(root)
        if design["project_id"] != request["project_id"]:
            raise TxError("INVALID_ARGUMENT", "project_id does not match", {"path": "$.project_id"})
        new = _apply(design, request["commands"])
        new["revision"] = state["revision"] + 1
        files = dict(zip((DESIGN, GENERATED, MANIFEST), _emit(new), strict=True))
        return dict(files), {  # type: ignore[return-value]
            "project_id": new["project_id"],
            "transaction_id": request["transaction_id"],
            "changed": sorted(files),
            "diagnostics": [],
        }

    result = commit(
        root,
        expected_revision=request["expected_revision"],
        token=request["transaction_id"],
        request_digest=request_digest(request),
        build=build,
    )
    return ok(**result)


@_guard
def inspect_project(workspace: Path, project: str) -> dict[str, Any]:
    """Revision, managed files with drift status, pending journals. Read-only."""
    root = resolve_project(workspace, project)
    state = read_state(root)
    files = {}
    for rel, want in sorted(state["files"].items()):
        cur = digest(root, rel)
        files[rel] = {
            "sha256": want,
            "status": "ok" if cur == want else ("missing" if cur is None else "modified"),
        }
    txn = root / ".neutralino" / "txn"
    pending = sorted(p.name for p in txn.iterdir()) if txn.is_dir() else []
    try:
        design = _load_design(root)
    except TxError as e:
        design, design_error = None, e.as_dict()
    else:
        design_error = None
    return ok(
        project_id=design["project_id"] if design else None,
        revision=state["revision"],
        files=files,
        pending_transactions=pending,
        pages=[p["id"] for p in design["pages"]] if design else [],
        node_count=sum(1 for p in design["pages"] for _ in _walk(p["root"])) if design else 0,
        design_error=design_error,
    )


@_guard
def validate_project(workspace: Path, project: str) -> dict[str, Any]:
    """Structural diagnostics (unique ids, drift). Never imports project code."""
    root = resolve_project(workspace, project)
    design = _load_design(root)
    diags = []
    for p in design["pages"]:
        seen: set[str] = set()
        for node, _ in _walk(p["root"]):
            if node["id"] in seen:
                diags.append(
                    {
                        "severity": "error",
                        "page": p["id"],
                        "node": node["id"],
                        "message": "duplicate id",
                    }
                )
            seen.add(node["id"])
    state = read_state(root)
    for rel, want in state["files"].items():
        if digest(root, rel) != want:
            diags.append(
                {"severity": "warning", "path": rel, "message": "changed outside the service"}
            )
    return ok(valid=not any(d["severity"] == "error" for d in diags), diagnostics=diags)


@_guard
def read_project_source(workspace: Path, project: str, path: str) -> dict[str, Any]:
    """Bounded read of one project file, scoped to the project root."""
    root = resolve_project(workspace, project)
    rel = _check_rel(path, "path")
    st = _check_target(root, rel)
    if st is None:
        return err("NOT_FOUND", f"{path} does not exist", path=path)
    data = _read_regular(root.joinpath(*rel.parts))
    return ok(
        path=path,
        sha256=sha256(data),
        size=len(data),
        text=data[:MAX_READ].decode("utf-8", "replace"),
        truncated=len(data) > MAX_READ,
    )


@_guard
def recover_project(workspace: Path, project: str, allow_write: bool) -> dict[str, Any]:
    if not allow_write:
        return err("PERMISSION_DENIED", "server was started without --allow-write")
    return ok(recovered=recover(resolve_project(workspace, project)))

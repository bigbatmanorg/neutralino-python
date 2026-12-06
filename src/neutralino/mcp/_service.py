"""The MCP tools as plain Python: one method per tool, one result shape.

Every tool returns ``{"ok": true, ...}`` or ``{"ok": false, "error": {code,
message, details}}``. Scopes are fixed when the server starts (:class:`Policy`):
``read`` tools never change anything, ``write`` tools need ``--allow-write``,
``exec`` tools (which run the project's own code and tools) need
``--allow-exec``; jobs run with ``UV_OFFLINE=1`` unless ``--allow-network``.
There is no shell, eval or URL tool. A local STDIO server runs with the
user's rights: the scopes stop an agent's mistakes, they are not a sandbox.

Projects are paths relative to the workspace (no absolute path, no ``..``, no
symbolic link or junction on the way); files are paths relative to a project
(``project.check_rel``). No project or file path may pass through a
``.neutralino`` folder (``project.is_reserved``: any case, trailing dots/spaces).
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, cast

from ..errors import RpcError, ValidationError

__all__ = ["TOOLS", "McpService", "Policy", "ToolError"]

TOOLS: dict[str, str] = {
    "get_capabilities": "read",
    "list_skills": "read",
    "get_skill": "read",
    "search_documentation": "read",
    "list_components": "read",
    "describe_component": "read",
    "list_templates": "read",
    "plan_project": "read",
    "create_project": "write",
    "get_project": "read",
    "get_design": "read",
    "apply_commands": "write",
    "validate_project": "read",
    "preview_generation": "read",
    "generate_source": "write",
    "detach_file": "write",
    "read_project_source": "read",
    "write_project_source": "write",
    "discover_functions": "read",
    "run_application": "exec",
    "test_application": "exec",
    "build_application": "exec",
    "stop_application": "exec",
    "get_execution_status": "read",
    "get_logs": "read",
    "list_artifacts": "read",
}
ENTRY_SKILL = "skill://neutralino-python/SKILL.md"
MANIFEST_URI = "neutralino://manifest"
#: The frozen design command language (the exact contract file) and its guide.
COMMANDS_SCHEMA_URI = "neutralino://docs/contracts/commands.schema.json"
COMMANDS_GUIDE_URI = "neutralino://docs/design-commands.md"
MAX_TEXT = 64 * 1024  # characters returned by one read
MAX_SOURCE_BYTES = 4 * 1024 * 1024
MAX_WRITE_BYTES = 1024 * 1024
MAX_LIST = 100
MAX_FILES = 500
_SKIP_DIRS = frozenset(
    {".git", ".venv", ".neutralino", "__pycache__", "node_modules", "dist", "build"}
)
_FLAG = {"write": "--allow-write", "exec": "--allow-exec"}
#: SDK RPC codes (raised by the shared job manager) as the MCP codes of docs/mcp.md.
RPC_CODES = {"INVALID_PARAMS": "INVALID_ARGUMENT"}
#: Files write_project_source never writes, and the tools that change them
#: (paths are project.MANIFEST and design_project.DESIGN_FILE; a test pins them).
_DESIGN_STATE = {
    "design/project.json": (
        "is the design document: change it with apply_commands (get_design reads it)"
    ),
    "design/manifest.json": (
        "is the project's commit record: apply_commands, generate_source and detach_file write it"
    ),
}


class ToolError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


@dataclass(frozen=True)
class Policy:
    """What the server was started with; nothing a call can change."""

    workspace: Path
    allow_write: bool = False
    allow_exec: bool = False
    allow_network: bool = False
    interpreter: str = "uv"  # "current": jobs use this Python (tests, no uv)

    def allows(self, scope: str) -> bool:
        return (
            scope == "read"
            or (scope == "write" and self.allow_write)
            or (scope == "exec" and self.allow_exec)
        )


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _bounded(limit: Any, cap: int = MAX_LIST) -> int:
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= cap:
        raise ToolError("INVALID_ARGUMENT", f"limit must be an integer from 1 to {cap}")
    return limit


def _slice(text: str, offset: Any, max_chars: Any) -> dict[str, Any]:
    if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
        raise ToolError("INVALID_ARGUMENT", "offset must be a non-negative integer")
    max_chars = _bounded(max_chars, MAX_TEXT)
    end = offset + max_chars
    return {
        "text": text[offset:end],
        "offset": offset,
        "next_offset": end if end < len(text) else None,
    }


class McpService:
    """The tools of one server. Thread-safe as far as the shared operations are
    (design writes are serialized by the project lock)."""

    def __init__(self, policy: Policy) -> None:
        from ..development.jobs import JobManager
        from ..development.project import LOCK_TIMEOUT

        #: Seconds a source write waits for the project lock (then TIMEOUT).
        self.lock_timeout = LOCK_TIMEOUT
        ws = policy.workspace
        if not ws.is_dir():
            raise ValidationError(f"--workspace {ws} is not a folder")
        self.policy = Policy(
            ws.resolve(),
            policy.allow_write,
            policy.allow_exec,
            policy.allow_network,
            policy.interpreter,
        )
        self.workspace = self.policy.workspace
        self.jobs = JobManager(interpreter=policy.interpreter)

    def close(self) -> None:
        """Stop the jobs this server started (no others)."""
        self.jobs.close()

    # ------------------------------------------------------------ dispatch
    def call(self, name: str, /, **args: Any) -> dict[str, Any]:
        from ..development.design import DesignError
        from ..development.project import ProjectError

        scope = TOOLS.get(name)
        if name == "apply_commands" and args.get("dry_run") is True:
            scope = "read"  # a dry run validates and plans; it writes nothing
        try:
            if scope is None:
                raise ToolError("NOT_FOUND", f"no tool {name!r}")
            if not self.policy.allows(scope):
                article = "an" if scope[0] in "aeiou" else "a"
                raise ToolError(
                    "PERMISSION_DENIED",
                    f"{name} is {article} {scope} tool: start the server with {_FLAG[scope]} "
                    "(the user decides; a call cannot grant it)",
                    {"scope": scope},
                )
            fn: Callable[..., dict[str, Any]] = getattr(self, f"_t_{name}")
            return {"ok": True, **fn(**args)}
        except ToolError as e:
            return _error(e.code, e.message, e.details)
        except DesignError as e:
            diags = [d.as_dict() for d in e.diagnostics]
            return _error(e.code, str(e), {"diagnostics": diags})
        except ProjectError as e:
            return _error(e.code, e.message, e.details)
        except RpcError as e:
            raw: Any = e.details
            details = cast("dict[str, Any]", raw) if isinstance(raw, dict) else {}
            return _error(RPC_CODES.get(e.code, e.code), e.message, details)
        except ValidationError as e:
            return _error("INVALID_ARGUMENT", str(e), {})
        except TypeError as e:  # wrong or missing arguments
            return _error("INVALID_ARGUMENT", str(e), {})
        except OSError as e:
            return _error("IO_ERROR", f"{e.strerror or e}: {e.filename or ''}".strip(), {})

    # ------------------------------------------------------------- scoping
    def _root(self, project: Any, *, exists: bool = True) -> Path:
        from ..development.files import is_link, lstat_or_none, relative_inside
        from ..development.project import META_DIR, is_reserved

        if not isinstance(project, str):
            raise ToolError("INVALID_ARGUMENT", "project must be a string")
        try:
            rel = relative_inside("project", project)
        except ValidationError:
            raise ToolError(
                "PERMISSION_DENIED",
                f"project {project!r} must be a folder relative to the workspace "
                "(not empty, not absolute, no '..', no control characters)",
                {"project": project},
            ) from None
        if any(is_reserved(part) for part in rel.parts):
            raise ToolError(
                "PERMISSION_DENIED",
                f"project {project!r} names {META_DIR}/, which holds a project's transaction "
                "state (never a project, never read or written directly)",
                {"project": project},
            )
        here = self.workspace
        for part in rel.parts:
            here = here / part
            st = lstat_or_none(here)
            if st is None:
                if exists:
                    raise ToolError("NOT_FOUND", f"no project {project!r} in the workspace")
                # Nothing exists below a missing part: the requested folder is the
                # full path (its parents are created by the scaffold's checked writes).
                return self.workspace.joinpath(*rel.parts)
            if is_link(st, here):
                raise ToolError(
                    "PERMISSION_DENIED",
                    f"{project!r} passes through a symbolic link or junction",
                    {"project": project},
                )
            if not stat.S_ISDIR(st.st_mode):
                raise ToolError("INVALID_ARGUMENT", f"{project!r} is not a folder")
        if here == self.workspace:
            raise ToolError("INVALID_ARGUMENT", "project must name a folder below the workspace")
        return here

    def _design(self, project: str) -> Any:
        from ..development.design_project import DesignProject, is_design_project

        root = self._root(project)
        if not is_design_project(root):
            raise ToolError(
                "NOT_FOUND",
                f"{project!r} has no design/project.json: it is code-managed; edit its "
                "source with read_project_source / write_project_source",
            )
        return DesignProject(root)

    # ----------------------------------------------------------- knowledge
    def _t_get_capabilities(self) -> dict[str, Any]:
        from .. import __version__

        p = self.policy
        return {
            "sdk_version": __version__,
            "workspace": str(self.workspace),
            "policy": {"write": p.allow_write, "exec": p.allow_exec, "network": p.allow_network},
            "tools": [{"name": n, "scope": s, "enabled": p.allows(s)} for n, s in TOOLS.items()],
            "entry_skill": ENTRY_SKILL,
            "manifest": MANIFEST_URI,
            "commands_schema": COMMANDS_SCHEMA_URI,
            "commands_guide": COMMANDS_GUIDE_URI,
        }

    def _t_list_skills(self, cursor: Any = 0, limit: Any = 50) -> dict[str, Any]:
        from ..development.catalogue import knowledge_index, list_skills

        limit = _bounded(limit)
        if not isinstance(cursor, int) or isinstance(cursor, bool) or cursor < 0:
            raise ToolError("INVALID_ARGUMENT", "cursor must be a non-negative integer")
        files: dict[str, list[dict[str, Any]]] = {}
        for r in knowledge_index():
            if r.kind == "skill":
                files.setdefault(r.name, []).append(
                    {"path": r.rel, "uri": r.uri, "size": r.size, "sha256": r.sha256}
                )
        skills = list_skills()
        page = skills[cursor : cursor + limit]
        nxt = cursor + limit
        return {
            "skills": [
                {
                    "name": e.name,
                    "description": e.description,
                    "uri": f"skill://{e.name}/SKILL.md",
                    "files": files.get(e.name, []),
                }
                for e in page
            ],
            "next_cursor": nxt if nxt < len(skills) else None,
        }

    def _t_get_skill(
        self, name: str, path: str = "SKILL.md", offset: int = 0, max_chars: int = MAX_TEXT
    ) -> dict[str, Any]:
        from ..development.catalogue import knowledge_index, read_resource

        uri = f"skill://{name}/{path}"
        try:
            data = read_resource(uri)
        except ValidationError:
            raise ToolError("NOT_FOUND", f"no skill file {uri}; list_skills names them") from None
        refs = sorted(r.rel for r in knowledge_index() if r.kind == "skill" and r.name == name)
        return {
            "name": name,
            "path": path,
            "uri": uri,
            "sha256": _sha(data),
            "size": len(data),
            "references": [r for r in refs if r != path],
            **_slice(data.decode("utf-8"), offset, max_chars),
        }

    def _t_search_documentation(self, query: str, limit: int = 10) -> dict[str, Any]:
        from ..development.catalogue import knowledge_index, read_resource

        limit = _bounded(limit, 50)
        words = [w for w in str(query).lower().split() if w]
        if not words:
            raise ToolError("INVALID_ARGUMENT", "query must contain a word")
        results: list[dict[str, Any]] = []
        for r in knowledge_index():
            if r.kind not in ("skill", "doc") or r.rel.endswith(".json") or "llms" in r.rel:
                continue
            text = read_resource(r.uri).decode("utf-8", "replace")
            if not all(w in text.lower() for w in words):
                continue
            for n, line in enumerate(text.splitlines(), 1):
                low = line.lower()
                at = min((low.find(w) for w in words if w in low), default=-1)
                if at >= 0:
                    start = max(0, at - 80)
                    results.append({"uri": r.uri, "line": n, "text": line[start : start + 240]})
                    if len(results) >= limit:
                        return {"results": results}
                    break
        return {"results": results}

    def _t_list_components(self, query: str = "", limit: int = MAX_LIST) -> dict[str, Any]:
        from ..development.catalogue import list_components

        limit = _bounded(limit, 300)
        q = str(query).lower()
        rows = [
            c
            for c in list_components()
            if q in str(c.get("name", "")).lower() or q in str(c.get("family", "")).lower()
        ]
        return {"items": rows[:limit], "total": len(rows)}

    def _t_describe_component(self, name: str) -> dict[str, Any]:
        from ..development.catalogue import describe_component

        return {"component": describe_component(name)}

    def _t_list_templates(self) -> dict[str, Any]:
        from ..development.apptemplates import list_templates
        from ..development.features import FEATURES

        return {
            "templates": list_templates(),
            "features": [{"name": f.name, **f.as_dict()} for f in FEATURES.values()],
        }

    # ------------------------------------------------------------ projects
    def _spec(
        self, name: str, template: str | None, features: list[str] | None, app_id: str | None
    ) -> Any:
        from ..development.appspec import DEFAULT_TEMPLATE, ApplicationSpec

        return ApplicationSpec.create(
            name,
            template=template or DEFAULT_TEMPLATE,
            app_id=app_id,
            features=None if features is None else list(features),
        )

    def _t_plan_project(
        self,
        name: str,
        template: str | None = None,
        features: list[str] | None = None,
        app_id: str | None = None,
    ) -> dict[str, Any]:
        from ..development.generator import plan_package

        spec = self._spec(name, template, features, app_id)
        files = [
            {"path": e.path, "owner": e.owner, "size": len(e.data), "sha256": _sha(e.data)}
            for e in plan_package(spec)
        ]
        plan_id = _sha(json.dumps([spec.as_dict(), files], sort_keys=True).encode("utf-8"))
        notes = (
            ["create_project also commits design/project.json and its generated ui/ modules"]
            if spec.template == "designer"
            else []
        )
        return {"spec": spec.as_dict(), "files": files, "plan_id": plan_id, "notes": notes}

    def _t_create_project(
        self,
        project: str,
        name: str,
        template: str | None = None,
        features: list[str] | None = None,
        app_id: str | None = None,
        plan_id: str | None = None,
    ) -> dict[str, Any]:
        from ..development.templates import scaffold_template

        dest = self._root(project, exists=False)
        if dest.exists() and any(dest.iterdir()):
            raise ToolError("CONFLICT", f"{project!r} is not empty; nothing was written")
        planned = self._t_plan_project(name, template, features, app_id)
        if plan_id is not None and plan_id != planned["plan_id"]:
            raise ToolError(
                "STALE_REVISION",
                "the plan changed since plan_project returned this plan_id; plan again",
                {"plan_id": planned["plan_id"]},
            )
        spec = planned["spec"]
        report = scaffold_template(
            dest,
            spec["template"],
            name=spec["display_name"],
            app_id=spec["app_id"],
            features=spec["features"],
        )
        if report.conflicts:
            raise ToolError("CONFLICT", "files appeared while writing", {"paths": report.conflicts})
        return {
            "project": project,
            "kind": "designer" if spec["template"] == "designer" else "code",
            "created": sorted(report.created),
            "plan_id": planned["plan_id"],
        }

    def _t_get_project(self, project: str) -> dict[str, Any]:
        from ..development.design_project import DesignProject, is_design_project

        root = self._root(project)
        out: dict[str, Any] = {"project": project, "files": _list_files(root)}
        if is_design_project(root):
            dp = DesignProject(root)
            manifest = dp.project.manifest()
            out.update(
                kind="designer",
                revision=manifest["revision"],
                package=dp.package_dir,
                changed_outside=sorted(dp.project.changed_files()),
                detached=manifest.get("detached", []),
                pending=dp.project.pending(),
            )
        else:
            code = (root / "pyproject.toml").is_file() or (root / "app.toml").is_file()
            out["kind"] = "code" if code else "unknown"
        return out

    def _t_get_design(self, project: str) -> dict[str, Any]:
        dp = self._design(project)
        return {"revision": dp.project.manifest()["revision"], "design": dp.load()}

    def _t_apply_commands(
        self,
        project: str,
        expected_revision: int,
        commands: list[dict[str, Any]],
        transaction_id: str | None = None,
        dry_run: Any = False,
    ) -> dict[str, Any]:
        if not isinstance(dry_run, bool):
            raise ToolError("INVALID_ARGUMENT", "dry_run must be true or false")
        dp = self._design(project)
        doc = dp.load()
        result = dp.apply(
            {
                "project_id": doc["project_id"],
                "expected_revision": expected_revision,
                "transaction_id": transaction_id or str(uuid.uuid4()),
                "commands": commands,
            },
            dry_run=dry_run,
        )
        out = {"revision": result["revision"], "written": result.get("written", [])}
        if dry_run:
            out.update(dry_run=True, design=result["design"])
        return out

    def _t_validate_project(self, project: str) -> dict[str, Any]:
        from ..development.design_project import DesignProject, is_design_project
        from ..development.generator import plan_project

        root = self._root(project)
        if is_design_project(root):
            diags = DesignProject(root).validate(contain=True)
        else:
            diags = [d.as_dict() for d in plan_project(root).diagnostics]
        valid = all(d.get("severity") == "warning" for d in diags)
        return {"valid": valid, "diagnostics": diags}

    def _t_preview_generation(self, project: str) -> dict[str, Any]:
        from ..development.design_project import DesignProject, is_design_project
        from ..development.generator import plan_project

        root = self._root(project)
        if is_design_project(root):
            return {"plan": DesignProject(root).plan().as_dict()}
        return {"plan": plan_project(root).as_dict()}

    def _t_generate_source(self, project: str, force: list[str] | None = None) -> dict[str, Any]:
        from ..development.design_project import DesignProject, is_design_project
        from ..development.generator import apply_project, plan_project

        root = self._root(project)
        if is_design_project(root):
            r = DesignProject(root).generate(force=force or ())
            return {"revision": r.get("revision"), "written": r.get("written", [])}
        if force:
            raise ToolError("INVALID_ARGUMENT", "force applies to designer projects only")
        return {"written": apply_project(plan_project(root))}

    def _t_detach_file(self, project: str, paths: Any) -> dict[str, Any]:
        if not isinstance(paths, list) or not paths:
            raise ToolError("INVALID_ARGUMENT", "paths must be a non-empty list of file paths")
        root = self._root(project)
        for p in cast("list[Any]", paths):
            self._source_path(root, p)
        r = self._design(project).detach(paths)
        return {"revision": r["revision"], "detached": r["detached"]}

    # -------------------------------------------------------------- source
    def _source_path(self, root: Path, path: Any) -> PurePosixPath:
        from ..development.files import check_target
        from ..development.project import check_rel

        if not isinstance(path, str):
            raise ToolError("INVALID_ARGUMENT", "path must be a string")
        rel = check_rel(path)
        try:
            check_target(root, rel)
        except ValidationError as e:
            raise ToolError("PERMISSION_DENIED", str(e), {"path": path}) from None
        return rel

    def _t_read_project_source(
        self, project: str, path: str, offset: int = 0, max_chars: int = MAX_TEXT
    ) -> dict[str, Any]:
        from ..development.files import read_regular

        root = self._root(project)
        rel = self._source_path(root, path)
        target = root.joinpath(*rel.parts)
        if not target.exists():
            raise ToolError("NOT_FOUND", f"no file {path} in {project!r}")
        if target.stat().st_size > MAX_SOURCE_BYTES:
            raise ToolError("LIMIT", f"{path} is larger than {MAX_SOURCE_BYTES} bytes")
        data = read_regular(target)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError("INVALID_ARGUMENT", f"{path} is not UTF-8 text") from None
        return {
            "path": path,
            "sha256": _sha(data),
            "size": len(data),
            **_slice(text, offset, max_chars),
        }

    def _t_write_project_source(
        self, project: str, path: str, content: str, expected_sha256: str | None = None
    ) -> dict[str, Any]:
        from ..development.design_project import DesignProject, is_design_project
        from ..development.files import safe_write
        from ..development.generator import plan_project
        from ..development.project import ProjectLock, file_digest

        root = self._root(project)
        rel = self._source_path(root, path)
        if rel.as_posix() in _DESIGN_STATE:
            raise ToolError(
                "NOT_ALLOWED", f"{path} {_DESIGN_STATE[rel.as_posix()]}", {"path": path}
            )
        data = content.encode("utf-8")
        if len(data) > MAX_WRITE_BYTES:
            raise ToolError("LIMIT", f"content is larger than {MAX_WRITE_BYTES} bytes")
        if is_design_project(root):
            m = DesignProject(root).project.manifest()
            generated = set(m["files"]) - set(m.get("detached", []))
            how = (
                "change the design with apply_commands, or make it your file with "
                "detach_file (it is then never regenerated)"
            )
        else:
            generated = {e.path for e in plan_project(root).entries if e.owner == "generated"}
            how = "it is generated from app.toml (edit app.toml, then generate_source)"
        if rel.as_posix() in generated:
            raise ToolError("NOT_ALLOWED", f"{path} is a generated file: {how}", {"path": path})
        # Like every other project write: under the project lock, so the hash
        # check and the write are one step against Designer/MCP transactions.
        with ProjectLock(root, self.lock_timeout):
            current = file_digest(root, rel.as_posix())
            if current != expected_sha256:
                raise ToolError(
                    "STALE_REVISION",
                    f"{path} is not the file you read (expected_sha256 is the sha256 from "
                    "read_project_source; omit it only for a new file); nothing was written",
                    {"path": path, "sha256": current},
                )
            safe_write(root, rel, data, replace=True)
        return {"path": path, "sha256": _sha(data), "size": len(data)}

    def _t_discover_functions(self, project: str, target: str) -> dict[str, Any]:
        from ..development.discovery import ReferenceOutsideProject, discover

        root = self._root(project)
        self._source_path(root, target)  # '..', absolute, links: PERMISSION_DENIED
        try:
            # A Quick GUI shim is followed only inside the project (PATH-004).
            return discover(root, target, contain=True)
        except ReferenceOutsideProject as e:
            raise ToolError("PERMISSION_DENIED", str(e), {"target": target}) from None

    # ---------------------------------------------------------------- jobs
    def _start(self, kind: str, project: str) -> dict[str, Any]:
        root = self._root(project)
        env = {} if self.policy.allow_network else {"UV_OFFLINE": "1"}
        return {"job": self.jobs.start(kind, root, env=env)}

    def _t_run_application(self, project: str) -> dict[str, Any]:
        return self._start("run", project)

    def _t_test_application(self, project: str) -> dict[str, Any]:
        return self._start("test", project)

    def _t_build_application(self, project: str) -> dict[str, Any]:
        return self._start("build", project)

    def _t_stop_application(self, job_id: str) -> dict[str, Any]:
        return {"job": self.jobs.cancel(job_id)}

    def _t_get_execution_status(self, job_id: str | None = None) -> dict[str, Any]:
        if job_id is None:
            return {"jobs": self.jobs.list()}
        return {"job": self.jobs.get(job_id)}

    def _t_get_logs(self, job_id: str, since: int = 0) -> dict[str, Any]:
        return self.jobs.log(job_id, since)

    def _t_list_artifacts(self, job_id: str) -> dict[str, Any]:
        job = self.jobs.get(job_id)
        return {"job_id": job_id, "status": job["status"], "artifacts": job.get("artifacts", [])}


def _error(code: str, message: str, details: dict[str, Any]) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "message": message, "details": details}}


def _list_files(root: Path) -> list[str]:
    """Project files (no links followed, build and tool folders skipped), at
    most :data:`MAX_FILES`."""
    out: list[str] = []
    for here, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not d.endswith(".egg-info"))
        rel = Path(here).relative_to(root)
        for f in sorted(files):
            out.append((rel / f).as_posix())
            if len(out) >= MAX_FILES:
                return out
    return out

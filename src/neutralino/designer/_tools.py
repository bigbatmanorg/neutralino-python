"""The Designer's development tools (F06 RPC table): jobs, editor, recent
projects, project settings, generation diff, templates and creation, build,
data inspector and the user fragment library.

Recent projects live in the Designer's own settings file (by default
``AppPaths("org.neutralino.designer").config_dir / "designer.json"``; tests
pass their own path) and list only folders the user opened or created here.
Nothing here publishes; a build is ``neutralino build`` as a job.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import logging
import os
import re
import stat
import tempfile
import threading
from pathlib import Path
from typing import Any, cast

from ..development.jobs import JobManager
from ..errors import RpcError, ValidationError
from ._service import DesignerService

__all__ = ["DESIGNER_APP_ID", "MAX_RECENT", "DesignerTools", "default_settings_path"]

log = logging.getLogger("neutralino.designer")

DESIGNER_APP_ID = "org.neutralino.designer"
MAX_RECENT = 20
MAX_PREVIEW_ROWS = 200
MAX_PREVIEW_COLUMNS = 50
MAX_DATA_BYTES = 5 * 1024 * 1024
MAX_LIBRARY_BYTES = 4 * 1024 * 1024
_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_SDK_DEP = re.compile(r"neutralino-python\s*(?:\[[^\]]*\])?\s*([<>=!~]=?\s*[0-9][^,;\s\"]*)?")


def default_settings_path() -> Path:
    from .._paths import AppPaths

    return AppPaths(DESIGNER_APP_ID).config_dir / "designer.json"


def _params(message: str) -> RpcError:
    return RpcError("INVALID_PARAMS", message)


_CLI_WORDS = (
    ("--app-id ", "id "),
    ("--repo ", "updates_repo "),
    ("--name ", "name "),
    ("--template ", "template "),
)


def _rpc_message(e: ValidationError) -> str:
    """A validation message in the Designer's parameter names, not the CLI's
    flags (the validators are shared with ``neutralino init``)."""
    text = str(e)
    for cli, rpc in _CLI_WORDS:
        text = text.replace(cli, rpc)
    return text


def _path(value: Any, what: str = "path") -> Path:
    if not isinstance(value, str) or not value.strip():
        raise _params(f"{what} must be a non-empty path")
    return Path(value).expanduser().resolve()


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        Path(tmp).replace(path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _read_json(path: Path, limit: int) -> Any:
    from ..development.files import read_regular

    if path.stat().st_size > limit:
        raise _params(f"{path} is larger than {limit} bytes")
    return json.loads(read_regular(path).decode("utf-8"))


class DesignerTools:
    """The F06 methods of one Designer window. Thread-safe."""

    def __init__(
        self,
        svc: DesignerService,
        jobs: JobManager,
        *,
        settings_path: Path | None = None,
    ) -> None:
        self.svc = svc
        self.jobs = jobs
        self.settings_path = settings_path  # None: kept in memory only
        self._memory: dict[str, Any] = {"schema_version": 1, "recent": []}
        self._lock = threading.RLock()

    # ------------------------------------------------------------ settings
    def _settings(self) -> dict[str, Any]:
        if self.settings_path is None:
            return copy.deepcopy(self._memory)
        try:
            data = _read_json(self.settings_path, 1024 * 1024)
        except FileNotFoundError:
            return {"schema_version": 1, "recent": []}
        except (OSError, ValueError, ValidationError, RpcError) as e:
            log.warning("ignoring unreadable Designer settings %s: %s", self.settings_path, e)
            return {"schema_version": 1, "recent": []}
        if not isinstance(data, dict) or cast("dict[str, Any]", data).get("schema_version") != 1:
            return {"schema_version": 1, "recent": []}
        stored = cast("dict[str, Any]", data).get("recent")
        recent = [p for p in cast("list[Any]", stored or []) if isinstance(p, str)]
        return {**cast("dict[str, Any]", data), "recent": recent[:MAX_RECENT]}

    def _save_settings(self, data: dict[str, Any]) -> None:
        if self.settings_path is None:
            self._memory = copy.deepcopy(data)
            return
        body = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"
        try:
            _atomic_write(self.settings_path, body)
        except OSError as e:
            msg = f"could not save the Designer settings: {e}"
            raise RpcError("PERMISSION_DENIED", msg) from None

    def remember(self, root: Path) -> None:
        """Put ``root`` (a folder the user opened or created) first in the
        list. A settings file that cannot be written is logged, not raised:
        the open, new or create that called this has succeeded."""
        with self._lock:
            data = self._settings()
            path = str(root.resolve())
            data["recent"] = [path, *(p for p in data["recent"] if p != path)][:MAX_RECENT]
            try:
                self._save_settings(data)
            except RpcError as e:
                log.warning("%s; %s is not in the recent projects", e.message, path)

    def recent(self) -> dict[str, Any]:
        with self._lock:
            paths = self._settings()["recent"]
        return {"projects": [_project_info(Path(p)) for p in paths]}

    def forget(self, path: Any) -> dict[str, Any]:
        target = str(_path(path))
        with self._lock:
            data = self._settings()
            if target not in data["recent"]:
                raise RpcError("NOT_FOUND", f"{target} is not in the recent projects")
            data["recent"] = [p for p in data["recent"] if p != target]
            self._save_settings(data)
        return self.recent()

    # ------------------------------------------------------------- jobs
    def _root(self) -> Path:
        root = self.svc.root
        if root is None:
            raise RpcError("NOT_FOUND", "no project is open")
        return root

    def job_list(self) -> dict[str, Any]:
        return {"jobs": self.jobs.list()}

    def job_start(self, kind: Any, approved: Any = None) -> dict[str, Any]:
        if approved is not True:
            raise RpcError("NOT_ALLOWED", "running a job needs the user's approval")
        if kind not in ("run", "watch", "test", "build"):
            raise _params("kind must be run, watch, test or build")
        root = self._root()
        if self.svc.state()["dirty"]:
            self.svc.save()  # the job sees what the user sees
        running = [j for j in self.jobs.list() if j["kind"] == kind and j["exit_code"] is None]
        if running and kind in ("run", "watch", "build"):
            raise RpcError("CONFLICT", f"a {kind} job is already running; cancel it first")
        return self.jobs.start(cast("str", kind), root)

    def job_log(self, id: Any, since: Any = 0) -> dict[str, Any]:
        return self.jobs.log(id, since)

    def job_cancel(self, id: Any) -> dict[str, Any]:
        return self.jobs.cancel(id)

    def build(self, approved: Any = None) -> dict[str, Any]:
        """A portable build (``neutralino build``) as a job; when it is done
        the job has ``artifacts: [{path, sha256, files}]``. Never publishes."""
        return self.job_start("build", approved)

    # ------------------------------------------------------------- editor
    def open_editor(self, path: Any, line: Any = None) -> dict[str, Any]:
        from ..development.editor import open_in_editor

        if not isinstance(path, str) or not path:
            raise _params("path must be a project path")
        if line is not None and (not isinstance(line, int) or isinstance(line, bool)):
            raise _params("line must be a positive integer")
        try:
            open_in_editor(self._root(), path, line)
        except ValidationError as e:
            raise RpcError("PERMISSION_DENIED", str(e)) from None
        except FileNotFoundError as e:
            raise RpcError("NOT_FOUND", str(e)) from None
        return {"opened": True}

    # --------------------------------------------------- project settings
    def project_settings(self, changes: Any = None) -> dict[str, Any]:
        """Identity, icon, updates and dependencies of the open project;
        ``changes`` ``{name?, id?, updates_repo?}`` rewrite ``app.toml`` (only
        when it is still as the generator wrote it) and refresh the
        generated metadata through the planner."""
        root = self._root()
        if changes is not None:
            self._apply_settings(root, changes)
        return _settings_of(root)

    def _apply_settings(self, root: Path, changes: Any) -> None:
        from .._appconfig import check_name, load_app_toml, validate_app_id, validate_repository
        from ..development.generator import apply_project, plan_project
        from ..development.templates import render_app_toml

        if not isinstance(changes, dict) or not changes:
            raise _params("changes must be an object with name, id or updates_repo")
        ch = dict(cast("dict[str, Any]", changes))
        unknown = sorted(set(ch) - {"name", "id", "updates_repo"})
        if unknown:
            raise _params(f"unknown setting {unknown[0]!r}: name, id or updates_repo")
        for key in ("name", "id"):
            if key in ch and not isinstance(ch[key], str):
                raise _params(f"{key} must be a string")
        repo_change = ch.get("updates_repo")
        if repo_change is not None and not isinstance(repo_change, str):
            raise _params("updates_repo must be OWNER/NAME, or empty to remove updates")
        if "updates_repo" in ch and not (repo_change or "").strip():
            ch["updates_repo"] = None  # "" removes [updates], as None does
        try:
            if "name" in ch:
                check_name(ch["name"])
            if "id" in ch:
                validate_app_id(ch["id"])
            new_repo = ch.get("updates_repo")
            if isinstance(new_repo, str):
                validate_repository(new_repo)
        except ValidationError as e:
            raise _params(_rpc_message(e)) from None
        toml = root / "app.toml"
        try:
            cfg = load_app_toml(toml)
            current = toml.read_text("utf-8")
            repo = cfg.updates.get("repository") if cfg.updates else None

            def render(app_id: str, name: str, updates_repo: Any) -> str:
                return render_app_toml(
                    app_id=app_id,
                    name=name,
                    entry=cfg.entry,
                    updates_repo=updates_repo,
                    uv=True,
                    icon=cfg.icon,
                )

            if render(cfg.id, cfg.name, repo) != current:
                raise RpcError(
                    "CONFLICT",
                    "app.toml was changed by hand; edit it in your editor (the Designer "
                    "rewrites only an app.toml as neutralino init wrote it)",
                )
            new = render(
                ch.get("id", cfg.id), ch.get("name", cfg.name), ch.get("updates_repo", repo)
            )
        except ValidationError as e:
            raise _params(_rpc_message(e)) from None
        except OSError as e:
            raise _params(str(e)) from None
        from pathlib import PurePosixPath

        from ..development.files import safe_write

        safe_write(root, PurePosixPath("app.toml"), new.encode("utf-8"), replace=True)
        plan = plan_project(root)
        if plan.ok:
            apply_project(plan)

    def plan_diff(self) -> dict[str, Any]:
        """Every generated file: what ``generate`` would do, with the digest
        the generator expects and the one on disk."""
        from ..development.design_project import DesignProject, is_design_project
        from ..development.generator import plan_project
        from ..development.project import file_digest

        root = self._root()
        files: list[dict[str, Any]] = []
        meta = plan_project(root)
        for e, op in zip(meta.entries, meta.operations, strict=True):
            files.append(
                {
                    "path": e.path,
                    "action": op,
                    "owner": e.owner,
                    "expected_sha256": e.sha256,
                    "actual_sha256": file_digest(root, e.path),
                }
            )
        if is_design_project(root):
            project = DesignProject(root)
            owned = cast("dict[str, str]", project.project.manifest()["files"])
            for f in project.plan().files:
                item: dict[str, Any] = {
                    "path": f.path,
                    "action": f.operation,
                    "owner": f.owner,
                    "expected_sha256": owned.get(f.path),
                    "actual_sha256": file_digest(root, f.path),
                }
                if f.message:
                    item["message"] = f.message
                files.append(item)
        return {"files": files, "diagnostics": [d.as_dict() for d in meta.diagnostics]}

    # ---------------------------------------------------- templates/create
    def templates(self) -> dict[str, Any]:
        from ..development.apptemplates import list_templates
        from ..development.features import FEATURES

        return {
            "templates": list_templates(),
            "features": [f.as_dict() for f in FEATURES.values()],
        }

    def create(
        self,
        path: Any,
        name: Any,
        template: Any,
        features: Any = None,
        updates_repo: Any = None,
        dry_run: Any = True,
    ) -> dict[str, Any]:
        """Plan (``dry_run``) or create a project from a template with the
        one planner. Created projects are remembered; a designer project is
        opened."""
        from ..development.appspec import ApplicationSpec
        from ..development.design_project import is_design_project
        from ..development.generator import plan_package
        from ..development.templates import scaffold_template

        dest = _path(path)
        if not isinstance(name, str) or not name.strip():
            raise _params("name must be a non-empty string")
        if not isinstance(template, str):
            raise _params("template must be a template id")
        if features is not None and (
            not isinstance(features, list)
            or not all(isinstance(f, str) for f in cast("list[Any]", features))
        ):
            raise _params("features must be a list of feature names")
        if updates_repo is not None and not isinstance(updates_repo, str):
            raise _params("updates_repo must be OWNER/NAME")
        if isinstance(updates_repo, str) and not updates_repo.strip():
            updates_repo = None  # empty: no updates, as None
        if not isinstance(dry_run, bool):
            raise _params("dry_run must be true or false")
        if template == "vanilla":
            raise _params("the Designer creates Python package templates, not vanilla")
        feats = cast("list[str] | None", features)
        try:
            spec = ApplicationSpec.create(
                name.strip(), template=template, features=feats, updates_repo=updates_repo
            )
            entries = plan_package(spec)
        except ValidationError as e:
            raise _params(_rpc_message(e)) from None
        if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
            raise RpcError("CONFLICT", f"{dest} is not an empty folder; nothing was written")
        files: list[dict[str, Any]] = [
            {"path": e.path, "owner": e.owner, "sha256": e.sha256, "bytes": len(e.data)}
            for e in entries
        ]
        if template == "designer":
            files += _design_files(name.strip(), {e.path for e in entries})
        plan = {"path": str(dest), "spec": spec.as_dict(), "files": files}
        if dry_run:
            return {"plan": plan, "created": False}
        try:
            scaffold_template(
                dest, template, name=name.strip(), features=feats, updates_repo=updates_repo
            )
        except ValidationError as e:
            raise _params(_rpc_message(e)) from None
        self.remember(dest)
        state = None
        if is_design_project(dest):
            state = self.svc.open(str(dest))
        return {"plan": plan, "created": True, "state": state}

    # ------------------------------------------------------ data inspector
    def inspect_data(self, value: Any = None, job: Any = None, path: Any = None) -> dict[str, Any]:
        """A bounded preview of sample data the user obtained: ``value`` (JSON
        from the page) or ``path`` (a .json, .jsonl or .csv file in the
        project, e.g. written by ``job``)."""
        if path is not None:
            if job is not None:
                self.jobs.get(job)  # NOT_FOUND for an unknown job
            root = self._root()
            if not isinstance(path, str):
                raise _params("path must be a project path")
            target = (root / path).resolve()
            if target != root and root not in target.parents:
                raise RpcError("PERMISSION_DENIED", f"{path} is outside the project")
            return preview_file(target)
        return preview(value)

    # --------------------------------------------------------- user library
    def _library(self, path: Path) -> dict[str, Any]:
        try:
            data = _read_json(path, MAX_LIBRARY_BYTES)
        except FileNotFoundError:
            return {"schema_version": 1, "fragments": []}
        except (OSError, ValueError, ValidationError) as e:
            raise _params(f"{path} is not a readable fragment library: {e}") from None
        if (
            not isinstance(data, dict)
            or cast("dict[str, Any]", data).get("schema_version") != 1
            or not isinstance(cast("dict[str, Any]", data).get("fragments"), list)
        ):
            raise _params(f"{path} is not a fragment library ({{schema_version: 1, fragments}})")
        return cast("dict[str, Any]", data)

    def library(self, path: Any) -> dict[str, Any]:
        lib_path = _path(path)
        lib = self._library(lib_path)
        out: list[dict[str, Any]] = []
        for f in cast("list[Any]", lib["fragments"]):
            frag = cast("dict[str, Any]", f) if isinstance(f, dict) else {}
            if isinstance(frag.get("name"), str):
                nodes = frag.get("nodes")
                out.append(
                    {
                        "name": frag["name"],
                        "nodes": len(cast("list[Any]", nodes)) if isinstance(nodes, list) else 0,
                        "description": str(frag.get("description", "")),
                    }
                )
        return {"path": str(lib_path), "fragments": out}

    def library_fragment(self, path: Any, name: Any) -> dict[str, Any]:
        lib = self._library(_path(path))
        for f in cast("list[Any]", lib["fragments"]):
            if isinstance(f, dict) and cast("dict[str, Any]", f).get("name") == name:
                nodes = cast("dict[str, Any]", f).get("nodes")
                if not isinstance(nodes, list) or not all(
                    isinstance(n, dict) for n in cast("list[Any]", nodes)
                ):
                    raise _params(f"fragment {name!r} has no nodes")
                # a copy: the page inserts it with paste_nodes (new ids)
                return {"name": name, "nodes": copy.deepcopy(cast("list[Any]", nodes))}
        raise RpcError("NOT_FOUND", f"no fragment {name!r} in the library")

    def library_save(
        self, path: Any, name: Any, page: Any, nodes: Any, description: Any = ""
    ) -> dict[str, Any]:
        """Copy the subtrees ``nodes`` of ``page`` (working document) into the
        library at ``path`` (created if missing; a fragment of the same name
        is replaced)."""
        from ..development.design import walk

        lib_path = _path(path)
        if not isinstance(name, str) or not _NAME.fullmatch(name):
            raise _params("a fragment name matches [a-z][a-z0-9_-]{0,63}")
        doc = self.svc.state()["doc"]
        if doc is None:
            raise RpcError("NOT_FOUND", "no project is open")
        pages = {p["id"]: p for p in doc["pages"]}
        if not isinstance(page, str) or page not in pages:
            raise RpcError("NOT_FOUND", f"no page {page!r}")
        if (
            not isinstance(nodes, list)
            or not nodes
            or not all(isinstance(n, str) for n in cast("list[Any]", nodes))
        ):
            raise _params("nodes must be a non-empty list of node ids")
        wanted = cast("list[str]", nodes)
        found = {
            str(n["id"]): copy.deepcopy(n)
            for n, _, _ in walk(pages[page]["root"])
            if n["id"] in wanted
        }
        missing = [n for n in wanted if n not in found]
        if missing:
            raise RpcError("NOT_FOUND", f"no node {missing[0]!r} on page {page!r}")
        with self._lock:
            lib = self._library(lib_path)
            frags: list[Any] = [
                f
                for f in cast("list[Any]", lib["fragments"])
                if not (isinstance(f, dict) and cast("dict[str, Any]", f).get("name") == name)
            ]
            frags.append(
                {"name": name, "description": str(description), "nodes": [found[n] for n in wanted]}
            )
            lib["fragments"] = frags
            body = json.dumps(lib, indent=2, ensure_ascii=False).encode("utf-8") + b"\n"
            if len(body) > MAX_LIBRARY_BYTES:
                raise RpcError(
                    "LIMIT", f"the library would be larger than {MAX_LIBRARY_BYTES} bytes"
                )
            try:
                _atomic_write(lib_path, body)
            except OSError as e:
                raise RpcError("PERMISSION_DENIED", f"could not write {lib_path}: {e}") from None
        return self.library(str(lib_path))


# ------------------------------------------------------------- helpers
def _design_files(name: str, planned: set[str]) -> list[dict[str, Any]]:
    """The files a ``designer`` project gets beyond the package plan (the
    design, its manifest, the generated ui/ modules, function starters and
    the project lock): the template is written into a scratch folder and
    listed, so the plan names exactly what creation writes."""
    from ..development.files import read_regular
    from ..development.project import sha256
    from ..development.templates import scaffold_template

    with tempfile.TemporaryDirectory(prefix="neutralino-plan-") as tmp:
        dest = Path(tmp) / "app"
        scaffold_template(dest, "designer", name=name)
        manifest = json.loads((dest / "design" / "manifest.json").read_text("utf-8"))
        generated = set(cast("dict[str, str]", manifest.get("files", {})))
        out: list[dict[str, Any]] = []
        for p in sorted(dest.rglob("*")):
            rel = p.relative_to(dest).as_posix()
            if not p.is_file() or p.is_symlink() or rel in planned or "__pycache__" in p.parts:
                continue
            data = read_regular(p)
            owner = (
                "design"
                if rel.startswith("design/")
                else "generated"
                if rel in generated
                else "project"
                if rel.startswith(".neutralino/")
                else "starter"
            )
            out.append({"path": rel, "owner": owner, "sha256": sha256(data), "bytes": len(data)})
    return out


def _project_info(root: Path) -> dict[str, Any]:
    import tomllib

    info: dict[str, Any] = {
        "path": str(root),
        "name": root.name,
        "sdk_version": None,
        "exists": root.is_dir(),
        # False: no design/project.json (the page offers Adopt or Open in editor)
        "designer": False,
    }
    if not info["exists"]:
        return info
    from ..development.design_project import is_design_project

    info["designer"] = is_design_project(root)  # is_file(): False when unreadable
    try:
        py = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
        project = cast("dict[str, Any]", py.get("project", {}))
        for dep in cast("list[Any]", project.get("dependencies", [])):
            m = _SDK_DEP.match(str(dep)) if isinstance(dep, str) else None
            if m:
                info["sdk_version"] = (m.group(1) or "").replace(" ", "") or "any"
    except (OSError, ValueError):
        pass
    try:
        from .._appconfig import load_app_toml

        info["name"] = load_app_toml(root / "app.toml").name
    except (OSError, ValidationError):
        pass
    return info


def _settings_of(root: Path) -> dict[str, Any]:
    import tomllib

    from .._appconfig import load_app_toml

    try:
        cfg = load_app_toml(root / "app.toml")
    except (OSError, ValidationError) as e:
        raise RpcError("NOT_FOUND", f"no readable app.toml: {e}") from None
    deps: list[str] = []
    python = None
    try:
        py = tomllib.loads((root / "pyproject.toml").read_text("utf-8"))
        project = cast("dict[str, Any]", py.get("project", {}))
        deps = [str(d) for d in cast("list[Any]", project.get("dependencies", []))]
        python = project.get("requires-python")
    except (OSError, ValueError):
        pass
    icon = None
    if cfg.icon:
        p = (root / cfg.icon).resolve()
        icon = {"path": cfg.icon, "exists": p.is_file()}
    updates = {
        k: v for k, v in (cfg.updates or {}).items() if k != "token" and "token" not in str(k)
    }
    return {
        "identity": {"id": cfg.id, "name": cfg.name, "version": cfg.version, "entry": cfg.entry},
        "icon": icon,
        "updates": updates or None,
        "dependencies": {"requires_python": python, "packages": deps},
    }


def preview(value: Any) -> dict[str, Any]:
    """``{kind: records|table|json, rows?, columns?, json?, total, truncated}``."""
    if isinstance(value, list):
        items = cast("list[Any]", value)
        if items and all(isinstance(r, dict) for r in items):
            columns: list[str] = []
            for r in items[:MAX_PREVIEW_ROWS]:
                for k in cast("dict[str, Any]", r):
                    if str(k) not in columns and len(columns) < MAX_PREVIEW_COLUMNS:
                        columns.append(str(k))
            rows = [
                {c: _cell(cast("dict[str, Any]", r).get(c)) for c in columns}
                for r in items[:MAX_PREVIEW_ROWS]
            ]
            return _bounded("records", len(items), rows=rows, columns=columns)
        if items and all(isinstance(r, list) for r in items):
            width = min(MAX_PREVIEW_COLUMNS, max(len(cast("list[Any]", r)) for r in items))
            columns = [str(i) for i in range(width)]
            rows = [
                {str(i): _cell(v) for i, v in enumerate(cast("list[Any]", r)[:width])}
                for r in items[:MAX_PREVIEW_ROWS]
            ]
            return _bounded("table", len(items), rows=rows, columns=columns)
    text = json.dumps(value, ensure_ascii=False, default=str)
    if len(text) > 64 * 1024:
        return {"kind": "json", "json": None, "text": text[: 64 * 1024], "truncated": True}
    return {"kind": "json", "json": value, "truncated": False}


def _bounded(kind: str, total: int, **parts: Any) -> dict[str, Any]:
    return {"kind": kind, **parts, "total": total, "truncated": total > MAX_PREVIEW_ROWS}


def _cell(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, float)):
        return v
    text = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return text if len(text) <= 500 else text[:500] + "…"


def _read_bounded(path: Path, limit: int) -> bytes:
    """At most ``limit`` bytes of the regular file ``path`` (no link, no
    FIFO); LIMIT when it holds more, even if it grew after a size check."""
    from ..development.files import O_BINARY, O_NOFOLLOW, O_NONBLOCK

    fd = os.open(path, os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_BINARY)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValidationError(f"{path} is not a regular file")
        data = f.read(limit + 1)
    if len(data) > limit:
        raise RpcError("LIMIT", f"{path.name} is larger than {limit} bytes")
    return data


def preview_file(path: Path) -> dict[str, Any]:
    try:
        if path.stat().st_size > MAX_DATA_BYTES:
            raise RpcError("LIMIT", f"{path.name} is larger than {MAX_DATA_BYTES} bytes")
        raw = _read_bounded(path, MAX_DATA_BYTES).decode("utf-8-sig")
    except FileNotFoundError:
        raise RpcError("NOT_FOUND", f"{path} does not exist") from None
    except (OSError, UnicodeDecodeError, ValidationError) as e:
        raise _params(f"{path.name} is not readable text: {e}") from None
    suffix = path.suffix.lower()
    try:
        if suffix == ".json":
            return preview(json.loads(raw))
        if suffix == ".jsonl":
            return preview([json.loads(line) for line in raw.splitlines() if line.strip()])
    except RecursionError:
        raise _params(f"{path.name} is nested too deeply to preview") from None
    except ValueError as e:
        raise _params(f"{path.name} is not valid JSON: {e}") from None
    if suffix == ".csv":
        return preview(list(csv.DictReader(io.StringIO(raw))))
    raise _params("the inspector reads .json, .jsonl and .csv files")

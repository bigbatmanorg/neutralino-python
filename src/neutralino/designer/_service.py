"""The Designer's project service: the working document of one open project.

Pure Python, no GUI: ``neutralino.designer.app`` exposes these methods to the
Designer page (RPC table in reports/final-cycle/F03/DESIGN.md). The service
holds the working document, the one source of truth while a project is open.
Edits apply in memory; :meth:`save` writes them as one project transaction.
"""

from __future__ import annotations

import functools
import logging
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from ..errors import RpcError, ValidationError

__all__ = ["MAX_PENDING", "DesignerService", "wire_page"]

log = logging.getLogger("neutralino.designer")

# Unsaved commands kept in memory; one save is one transaction of at most
# the design's command limit (design.LIMITS["commands"]).
MAX_PENDING = 500


def wire_page(root: Mapping[str, Any]) -> dict[str, Any]:
    """The runtime wire tree of a design page, built with the real SDK classes,
    with every node id replaced by its design id (so the canvas's
    ``data-ui-id`` is the design node id). A page that does not build gives
    ``{"error": [diagnostic, ...]}``."""
    from ..development.design import DesignError, build_page

    try:
        comp = build_page(root)
    except DesignError as e:
        return {"error": [d.as_dict() for d in e.diagnostics]}
    wire = cast("dict[str, Any]", comp.to_node())
    _rename(wire, root)
    return wire


def _rename(wire: dict[str, Any], node: Mapping[str, Any]) -> None:
    wire["id"] = str(node["id"])
    slots = cast("dict[str, list[dict[str, Any]]]", wire.get("slots") or {})
    parts: list[tuple[str, list[Any]]] = [
        ("children", cast("list[Any]", node.get("children") or []))
    ]
    parts += list(cast("dict[str, list[Any]]", node.get("slots") or {}).items())
    for slot, items in parts:
        for w, n in zip(slots.get(slot, []), items, strict=True):
            _rename(w, n)


@functools.cache
def _palette() -> list[dict[str, Any]]:
    from ..development.catalogue import describe_component, list_components
    from ..development.designer_meta import classify
    from ..development.structure import allowed_parents, slot_rules

    out: list[dict[str, Any]] = []
    for c in list_components():
        entry = describe_component(c["name"])
        entry.update(classify(entry))
        entry["parents"] = allowed_parents(entry["name"])
        entry["slots_info"] = slot_rules(entry["name"])
        examples = cast("list[dict[str, Any]]", entry.get("examples") or [])
        candidates = [cast("dict[str, Any]", ex.get("props") or {}) for ex in examples] + [{}]
        entry["insert_props"], entry["insertable"] = {}, False
        if entry["class"] != "unsupported":
            for props in candidates:
                if _inserts(entry["name"], props):
                    entry["insert_props"], entry["insertable"] = props, True
                    break
        out.append(entry)
    return out


def _inserts(ctype: str, props: dict[str, Any]) -> bool:
    """True when a ``ctype`` node with ``props`` inserts into a page (under
    the parents it needs) and builds."""
    from ..development.design import DesignError, apply_commands, new_design
    from ..development.structure import allowed_parents

    node: dict[str, Any] = {"id": "probe", "type": ctype, "props": props}
    needs = allowed_parents(ctype)
    depth = 0
    while needs and depth < 8:  # wrap in the first parent it needs, and so on
        depth += 1
        node = {"id": f"parent{depth}", "type": needs[0], "props": {}, "children": [node]}
        needs = allowed_parents(needs[0])
    cmd = {
        "op": "insert_node",
        "page": "main",
        "parent": "root",
        "slot": "children",
        "index": 0,
        "node": node,
    }
    try:
        doc = apply_commands(new_design(), [cmd])
    except DesignError:
        return False
    return "error" not in wire_page(doc["pages"][0]["root"])


def _params(message: str) -> RpcError:
    return RpcError("INVALID_PARAMS", message)


def _path(value: Any, what: str) -> Path:
    if not isinstance(value, str) or not value.strip():
        raise _params(f"{what} must be a non-empty path")
    return Path(value).expanduser().resolve()


class DesignerService:
    """One open designer project (or none). Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._project: Any = None  # DesignProject
        self._name = ""
        self._doc: dict[str, Any] | None = None
        self._revision = 0
        self._saved_revision = 0
        self._pending: list[dict[str, Any]] = []

    # ------------------------------------------------------------- reading
    def catalogue(self) -> dict[str, Any]:
        """Every component as ``describe_component`` gives it, plus
        ``insert_props`` (the first example's props that insert into a page,
        else ``{}``) and ``insertable`` (false: it cannot stand in a page by
        itself, e.g. a part of a compound component)."""
        return {"components": _palette()}

    def state(self) -> dict[str, Any]:
        with self._lock:
            if self._project is None or self._doc is None:
                return {
                    "project": None,
                    "revision": 0,
                    "saved_revision": 0,
                    "dirty": False,
                    "doc": None,
                    "wires": {},
                }
            return {
                "project": {
                    "root": str(self._project.root),
                    "name": self._name,
                    "project_id": self._doc["project_id"],
                },
                "revision": self._revision,
                "saved_revision": self._saved_revision,
                "dirty": bool(self._pending),
                "doc": self._doc,
                "wires": self._wires(),
            }

    def _wires(self) -> dict[str, Any]:
        assert self._doc is not None
        return {p["id"]: wire_page(p["root"]) for p in self._doc["pages"]}

    # ------------------------------------------------------------- opening
    def new(self, path: Any, title: Any) -> dict[str, Any]:
        """Create a uv designer project in an empty (or missing) folder."""
        from ..development.templates import scaffold_template

        dest = _path(path, "path")
        if not isinstance(title, str) or not title.strip():
            raise _params("title must be a non-empty string")
        if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
            raise RpcError("CONFLICT", f"{dest} is not an empty folder; nothing was written")
        try:
            scaffold_template(dest, "designer", name=title.strip())
        except ValidationError as e:
            raise RpcError("INVALID_PARAMS", str(e)) from None
        log.info("new designer project %s", dest)
        return self.open(str(dest))

    def open(self, path: Any) -> dict[str, Any]:
        from ..development.design import DesignError
        from ..development.design_project import DesignProject, is_design_project
        from ..development.project import ProjectError

        root = _path(path, "path")
        if not root.is_dir() or not is_design_project(root):
            raise RpcError("NOT_FOUND", f"{root} has no design/project.json")
        try:
            project = DesignProject(root)
            project.project.recover()
            doc = project.load()
            revision = int(project.project.manifest()["revision"])
        except DesignError as e:
            raise RpcError(
                "INVALID_PARAMS",
                str(e),
                {"diagnostics": [d.as_dict() for d in e.diagnostics]},
            ) from None
        except ProjectError as e:
            raise RpcError(e.code, e.message, e.details) from None
        with self._lock:
            self._project = project
            self._name = str(doc["windows"][0].get("title") or root.name) if doc["windows"] else ""
            self._doc = doc
            self._revision = self._saved_revision = revision
            self._pending = []
            log.info("opened %s at revision %d", root, revision)
            return self.state()

    # ------------------------------------------------------------- editing
    def edit(self, base: Any, commands: Any) -> dict[str, Any]:
        """Apply ``commands`` to the working document at revision ``base``."""
        from ..development.design import DesignError, apply_commands

        with self._lock:
            if self._doc is None:
                raise RpcError("NOT_FOUND", "no project is open")
            if not isinstance(base, int) or isinstance(base, bool):
                raise _params("base must be an integer revision")
            if base != self._revision:
                raise RpcError(
                    "CONFLICT",
                    f"the page edited revision {base}, the document is at {self._revision}",
                    {"revision": self._revision},
                )
            if not isinstance(commands, list):
                raise _params("commands must be a list")
            if len(self._pending) + len(cast("list[Any]", commands)) > MAX_PENDING:
                raise RpcError(
                    "LIMIT", f"more than {MAX_PENDING} unsaved changes: save the project first"
                )
            try:
                doc = apply_commands(self._doc, commands)
            except DesignError as e:
                raise RpcError(
                    "INVALID_PARAMS", str(e), {"diagnostics": [d.as_dict() for d in e.diagnostics]}
                ) from None
            self._doc = doc
            self._pending.extend(cast("list[dict[str, Any]]", commands))
            self._revision += 1
            return {"revision": self._revision, "doc": self._doc, "wires": self._wires()}

    def save(self) -> dict[str, Any]:
        """Write every unsaved command as one project transaction."""
        from ..development.design import DesignError
        from ..development.project import ProjectError

        with self._lock:
            if self._project is None or self._doc is None:
                raise RpcError("NOT_FOUND", "no project is open")
            if not self._pending:
                return {
                    "revision": self._revision,
                    "saved_revision": self._saved_revision,
                    "written": [],
                }
            request = {
                "project_id": self._doc["project_id"],
                "expected_revision": self._saved_revision,
                "transaction_id": str(uuid.uuid4()),
                "commands": self._pending,
            }
            try:
                result = self._project.apply(request)
            except ProjectError as e:
                if e.code == "STALE_REVISION":
                    raise RpcError(
                        "CONFLICT",
                        "the project changed on disk since it was opened; nothing was written",
                        {"reason": "STALE_REVISION", **e.details},
                    ) from None
                raise RpcError(e.code, e.message, e.details) from None
            except DesignError as e:
                raise RpcError(
                    "INVALID_PARAMS", str(e), {"diagnostics": [d.as_dict() for d in e.diagnostics]}
                ) from None
            before = self._saved_revision
            self._saved_revision = int(result["revision"])
            self._revision = self._saved_revision
            self._doc = {**self._doc, "revision": self._saved_revision}
            count = len(self._pending)
            self._pending = []
            written = sorted(result.get("written", []))
            log.info(
                "save rev %d->%d, %d commands, %s", before, self._saved_revision, count, written
            )
            return {
                "revision": self._revision,
                "saved_revision": self._saved_revision,
                "written": written,
            }

    @property
    def root(self) -> Path | None:
        with self._lock:
            return None if self._project is None else cast("Path", self._project.root)

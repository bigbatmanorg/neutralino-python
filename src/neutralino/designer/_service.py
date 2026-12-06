"""The Designer's project service: the working document of one open project.

Pure Python, no GUI: ``neutralino.designer.app`` exposes these methods to the
Designer page (RPC tables in reports/final-cycle/F03/DESIGN.md and
F04/DESIGN.md). The service holds the working document, the one source of
truth while a project is open. Edits apply in memory; :meth:`save` writes the
working document as one project transaction.

Undo/redo keep the documents before each gesture (one ``edit`` call), bounded
by :data:`MAX_HISTORY`. Every change of the unsaved state is persisted to
``.neutralino/designer/draft.json`` (atomic replace, inside the project,
gitignored) so a killed Designer loses nothing: the next open offers the
draft (:meth:`restore_draft`), and edits wait until the user decided.
"""

from __future__ import annotations

import copy
import functools
import hashlib
import json
import logging
import re
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any, cast

from ..errors import RpcError, ValidationError

__all__ = ["DRAFT_FILE", "MAX_HISTORY", "MAX_PENDING", "DesignerService", "wire_page"]

log = logging.getLogger("neutralino.designer")

# Unsaved commands kept in memory before the page is asked to save.
MAX_PENDING = 500
# Undo steps kept (each holds one document).
MAX_HISTORY = 100
DRAFT_FILE = ".neutralino/designer/draft.json"
FRAGMENTS_DIR = "design/fragments"
DESIGN_FILE = "design/project.json"
_FRAGMENT_NAME = re.compile(r"[a-z][a-z0-9_-]{0,63}")
_MAX_FRAGMENT_BYTES = 2 * 1024 * 1024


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


def _semantic(doc: Mapping[str, Any]) -> str:
    """The document without its revision, for "is anything unsaved"."""
    return json.dumps({k: v for k, v in doc.items() if k != "revision"}, sort_keys=True)


def _diag(d: Any) -> dict[str, Any]:
    """A diagnostic for the page, always with its ``severity``."""
    return {**d.as_dict(), "severity": d.severity}


def _invalid(e: Any) -> RpcError:
    return RpcError("INVALID_PARAMS", str(e), {"diagnostics": [_diag(d) for d in e.diagnostics]})


class DesignerService:
    """One open designer project (or none). Thread-safe."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._project: Any = None  # DesignProject
        self._name = ""
        self._doc: dict[str, Any] | None = None
        self._saved_doc: dict[str, Any] | None = None
        self._revision = 0
        self._saved_revision = 0
        self._pending = 0  # unsaved commands (edits; an undo or redo counts one)
        self._undo: list[tuple[dict[str, Any], int]] = []  # (doc before, commands)
        self._redo: list[tuple[dict[str, Any], int]] = []
        self._disk_digest: str | None = None  # design/project.json at open/save
        self._draft: dict[str, Any] | None = None  # found at open, not yet decided
        # Drafts this service may replace: its own, then one it restored.
        self._sessions: list[str] = [uuid.uuid4().hex]

    # ------------------------------------------------------------- reading
    def catalogue(self) -> dict[str, Any]:
        """Every component as ``describe_component`` gives it, plus
        ``insert_props`` (the first example's props that insert into a page,
        else ``{}``), ``insertable`` (false: unsupported, or it cannot stand
        in a page even under the parents it needs), ``class``, ``category``,
        ``reason``?, ``skeleton``? (designer_meta), ``parents`` and
        ``slots_info`` (structure)."""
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
                    "can_undo": False,
                    "can_redo": False,
                    "draft": None,
                    "external": {"changed": False, "disk_revision": None},
                }
            return {
                "project": {
                    "root": str(self._project.root),
                    "name": self._name,
                    "project_id": self._doc["project_id"],
                },
                "revision": self._revision,
                "saved_revision": self._saved_revision,
                "dirty": self._dirty(),
                "doc": self._doc,
                "wires": self._wires(),
                "can_undo": bool(self._undo),
                "can_redo": bool(self._redo),
                "draft": None
                if self._draft is None
                else {
                    "commands": self._draft["commands"],
                    "base_revision": self._draft["base_revision"],
                },
                "external": self._external(),
            }

    def _wires(self) -> dict[str, Any]:
        assert self._doc is not None
        return {p["id"]: wire_page(p["root"]) for p in self._doc["pages"]}

    def _dirty(self) -> bool:
        if self._doc is None or self._saved_doc is None:
            return False
        return _semantic(self._doc) != _semantic(self._saved_doc)

    def _open_project(self) -> Any:
        if self._project is None or self._doc is None:
            raise RpcError("NOT_FOUND", "no project is open")
        return self._project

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
            raise _invalid(e) from None
        except ProjectError as e:
            raise RpcError(e.code, e.message, e.details) from None
        with self._lock:
            self._project = project
            self._name = str(doc["windows"][0].get("title") or root.name) if doc["windows"] else ""
            self._doc = doc
            self._saved_doc = copy.deepcopy(doc)
            self._revision = self._saved_revision = revision
            self._pending = 0
            self._undo, self._redo = [], []
            self._disk_digest = self._digest()
            self._draft = self._read_draft()
            log.info("opened %s at revision %d", root, revision)
            return self.state()

    # ------------------------------------------------------------- editing
    def _check_base(self, base: Any) -> None:
        if not isinstance(base, int) or isinstance(base, bool):
            raise _params("base must be an integer revision")
        if base != self._revision:
            raise RpcError(
                "CONFLICT",
                f"the page edited revision {base}, the document is at {self._revision}",
                {"revision": self._revision},
            )
        if self._draft is not None:
            raise RpcError(
                "CONFLICT",
                "an unsaved draft of this project was found: restore or discard it first",
                {"reason": "DRAFT_PENDING", "revision": self._revision},
            )

    def edit(self, base: Any, commands: Any) -> dict[str, Any]:
        """Apply ``commands`` to the working document at revision ``base``.
        ``ids`` lists the id maps of copying commands (paste/duplicate)."""
        from ..development.design import DesignError, apply_commands

        with self._lock:
            project = self._open_project()
            self._check_base(base)
            if not isinstance(commands, list):
                raise _params("commands must be a list")
            count = len(cast("list[Any]", commands))
            if self._pending + count > MAX_PENDING:
                raise RpcError(
                    "LIMIT", f"more than {MAX_PENDING} unsaved changes: save the project first"
                )
            assert self._doc is not None
            report: list[dict[str, Any]] = []
            try:
                doc = apply_commands(
                    self._doc,
                    commands,
                    asset_root=project.root / project.package_dir,
                    report=report,
                )
            except DesignError as e:
                raise _invalid(e) from None
            self._step(doc, count, self._undo)
            self._redo = []
            return {**self._result(), "ids": report}

    def _step(self, doc: dict[str, Any], count: int, history: list[Any]) -> None:
        assert self._doc is not None
        history.append((self._doc, count))
        del history[:-MAX_HISTORY]
        self._doc = doc
        self._pending += count
        self._revision += 1
        self._write_draft()

    def _result(self) -> dict[str, Any]:
        """The working document after an accepted change, with its warnings
        (``diagnostics``: an accepted document has no errors)."""
        from ..development.design import validate_design

        assert self._doc is not None
        return {
            "revision": self._revision,
            "doc": self._doc,
            "wires": self._wires(),
            "dirty": self._dirty(),
            "can_undo": bool(self._undo),
            "can_redo": bool(self._redo),
            "diagnostics": [
                _diag(d) for d in validate_design(self._doc) if d.severity == "warning"
            ],
        }

    def undo(self, base: Any) -> dict[str, Any]:
        """Back to the document before the last gesture (a new revision; past
        a save it is a new unsaved change)."""
        return self._travel(base, self._undo, self._redo, "undo")

    def redo(self, base: Any) -> dict[str, Any]:
        return self._travel(base, self._redo, self._undo, "redo")

    def _travel(self, base: Any, source: list[Any], target: list[Any], what: str) -> dict[str, Any]:
        with self._lock:
            self._open_project()
            self._check_base(base)
            if not source:
                raise RpcError("NOT_FOUND", f"nothing to {what}")
            doc, _count = source.pop()
            self._step(doc, 1, target)
            return {**self._result(), "ids": []}

    def save(self) -> dict[str, Any]:
        """Write the working document as one project transaction."""
        from ..development.design import DesignError
        from ..development.project import ProjectError

        with self._lock:
            project = self._open_project()
            assert self._doc is not None
            if not self._dirty():
                return {
                    "revision": self._revision,
                    "saved_revision": self._saved_revision,
                    "written": [],
                }
            try:
                result = project.put(
                    self._doc,
                    expected_revision=self._saved_revision,
                    transaction_id=str(uuid.uuid4()),
                )
            except ProjectError as e:
                if e.code == "STALE_REVISION":
                    raise RpcError(
                        "CONFLICT",
                        "the project changed on disk since it was opened; nothing was written",
                        {"reason": "STALE_REVISION", **e.details},
                    ) from None
                raise RpcError(e.code, e.message, e.details) from None
            except DesignError as e:
                raise _invalid(e) from None
            before = self._saved_revision
            self._saved_revision = int(result["revision"])
            self._revision = self._saved_revision
            self._doc = {**self._doc, "revision": self._saved_revision}
            self._saved_doc = copy.deepcopy(self._doc)
            count, self._pending = self._pending, 0
            self._disk_digest = self._digest()
            self._write_draft()  # nothing unsaved: removes the draft
            written = sorted(result.get("written", []))
            log.info(
                "save rev %d->%d, %d commands, %s", before, self._saved_revision, count, written
            )
            return {
                "revision": self._revision,
                "saved_revision": self._saved_revision,
                "written": written,
            }

    # ------------------------------------------------------------- drafts
    def _draft_path(self) -> Path:
        return cast("Path", self._project.root) / DRAFT_FILE

    def _remove_draft(self) -> None:
        """Remove the draft, but never below a linked folder (that file is not
        this project's; a linked draft itself is only the link and goes)."""
        from ..development.files import check_parents

        try:
            check_parents(cast("Path", self._project.root), PurePosixPath(DRAFT_FILE))
        except ValidationError as e:
            log.warning("not removing the draft: %s", e)
            return
        self._draft_path().unlink(missing_ok=True)

    def _write_draft(self) -> None:
        """Persist the unsaved state (or remove the draft when nothing is
        unsaved). Atomic: a temp file replaces the draft."""
        from ..development.files import safe_write

        path = self._draft_path()
        try:
            owner = self._draft_owner(self._project.root)
            if owner is not None and owner not in self._sessions:
                # Another Designer on this project keeps its draft here: never
                # overwrite or remove it (this session's edits stay in memory).
                log.warning("the draft %s belongs to another Designer; not replaced", path)
                return
            if not self._dirty():
                self._remove_draft()
                return
            assert self._doc is not None
            body = {
                "schema_version": 1,
                "session": self._sessions[0],
                "project_id": self._doc["project_id"],
                "base_revision": self._saved_revision,
                "commands": self._pending,
                "doc": self._doc,
            }
            data = json.dumps(body, ensure_ascii=False).encode()
            safe_write(self._project.root, PurePosixPath(DRAFT_FILE), data, replace=True)
        except (OSError, ValidationError) as e:  # the edit stays in memory
            log.warning("could not write the draft %s: %s", path, e)

    @staticmethod
    def _draft_bytes(root: Path) -> bytes:
        """The draft file's bytes, never read through a link (the draft or a
        folder above it below ``root``): such a draft is not this project's."""
        from ..development.files import read_inside

        return read_inside(root, PurePosixPath(DRAFT_FILE))

    @classmethod
    def _draft_owner(cls, root: Path) -> str | None:
        """The session that wrote the draft of the project at ``root`` (None:
        no draft, or one without a readable owner, which any session may
        replace)."""
        try:
            raw = json.loads(cls._draft_bytes(root))
        except (OSError, ValueError):
            return None
        session = cast("dict[str, Any]", raw).get("session") if isinstance(raw, dict) else None
        return session if isinstance(session, str) else None

    def _read_draft(self) -> dict[str, Any] | None:
        """The draft left by an earlier Designer, if it holds unsaved work
        for this project; a draft equal to the disk is removed."""
        path = self._draft_path()
        try:
            raw = json.loads(self._draft_bytes(cast("Path", self._project.root)))
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as e:
            log.warning("ignoring the unreadable draft %s: %s", path, e)
            return None
        assert self._doc is not None
        draft = cast("dict[str, Any]", raw) if isinstance(raw, dict) else {}
        doc = draft.get("doc")
        if (
            draft.get("schema_version") != 1
            or draft.get("project_id") != self._doc["project_id"]
            or not isinstance(doc, dict)
            or not isinstance(draft.get("base_revision"), int)
        ):
            log.warning("ignoring the draft %s: not a draft of this project", path)
            return None
        if _semantic(cast("dict[str, Any]", doc)) == _semantic(self._doc):
            self._remove_draft()  # e.g. the save finished after all
            return None
        draft.setdefault("commands", 0)
        return draft

    def restore_draft(self, accept: Any) -> dict[str, Any]:
        """Re-apply the draft found at open (``accept``) or discard it."""
        from ..development.design import errors, validate_design

        with self._lock:
            self._open_project()
            if not isinstance(accept, bool):
                raise _params("accept must be true or false")
            draft = self._draft
            if draft is None:
                raise RpcError("NOT_FOUND", "there is no draft to restore")
            if accept:
                if draft["base_revision"] != self._saved_revision:
                    raise RpcError(
                        "CONFLICT",
                        f"the draft was made on revision {draft['base_revision']}, the "
                        f"project is at {self._saved_revision}: discard the draft or "
                        "copy what you need from it first",
                        {"reason": "STALE_REVISION", "revision": self._revision},
                    )
                doc = {**cast("dict[str, Any]", draft["doc"]), "revision": self._saved_revision}
                problems = errors(validate_design(doc))
                if problems:
                    from ..development.design import DesignError

                    raise _invalid(DesignError(problems))
                self._draft = None
                owner = draft.get("session")
                if isinstance(owner, str):
                    self._sessions.append(owner)  # it is this session's draft now
                count = int(draft["commands"]) if isinstance(draft["commands"], int) else 1
                self._step(doc, max(count, 1), self._undo)
                self._redo = []
                log.info("restored a draft of %d commands", count)
            else:
                self._draft = None
                self._remove_draft()
                log.info("discarded a draft")
            return self.state()

    # ---------------------------------------------------- external changes
    def _digest(self) -> str | None:
        try:
            return hashlib.sha256((self._project.root / DESIGN_FILE).read_bytes()).hexdigest()
        except OSError:
            return None

    def _external(self) -> dict[str, Any]:
        digest = self._digest()
        disk_revision: int | None = None
        try:
            raw = json.loads((self._project.root / DESIGN_FILE).read_bytes())
            rev = cast("dict[str, Any]", raw).get("revision") if isinstance(raw, dict) else None
            disk_revision = rev if isinstance(rev, int) and not isinstance(rev, bool) else None
        except (OSError, ValueError):
            pass
        return {"changed": digest != self._disk_digest, "disk_revision": disk_revision}

    def external(self) -> dict[str, Any]:
        """``{changed, disk_revision}``: whether design/project.json changed
        on disk since it was opened or saved here."""
        with self._lock:
            self._open_project()
            return self._external()

    def reload(self, discard: Any = False) -> dict[str, Any]:
        """Open the project again from disk; unsaved changes are refused
        (``CONFLICT``) unless ``discard`` is true (then the draft goes too)."""
        with self._lock:
            project = self._open_project()
            if self._dirty() and discard is not True:
                raise RpcError(
                    "CONFLICT",
                    "the design has unsaved changes: save them or reload with discard",
                    {"reason": "DIRTY", "revision": self._revision},
                )
            root = cast("Path", project.root)
            if discard is True and self._draft_owner(root) in (None, *self._sessions):
                self._remove_draft()  # this session's unsaved work only
            return self.open(str(project.root))

    # ------------------------------------------------------------ fragments
    def _fragment_rel(self, name: Any) -> PurePosixPath:
        if not isinstance(name, str) or not _FRAGMENT_NAME.fullmatch(name):
            raise _params("a fragment name matches [a-z][a-z0-9_-]{0,63}")
        return PurePosixPath(FRAGMENTS_DIR, f"{name}.json")

    def _read_fragment(self, rel: PurePosixPath) -> list[dict[str, Any]]:
        from ..development.files import check_parents, read_inside

        root = cast("Path", self._project.root)
        path = root.joinpath(*rel.parts)
        try:
            check_parents(root, rel)  # never read through a linked design/fragments
            if path.lstat().st_size > _MAX_FRAGMENT_BYTES:
                raise _params(f"{rel} is larger than {_MAX_FRAGMENT_BYTES} bytes")
            raw = json.loads(read_inside(root, rel))
        except FileNotFoundError:
            raise RpcError("NOT_FOUND", f"no fragment {rel.stem!r}") from None
        except (OSError, ValueError, ValidationError) as e:
            raise _params(f"{rel} is not a readable fragment: {e}") from None
        data = cast("dict[str, Any]", raw) if isinstance(raw, dict) else {}
        nodes = data.get("nodes")
        if (
            data.get("schema_version") != 1
            or not isinstance(nodes, list)
            or not all(isinstance(n, dict) for n in cast("list[Any]", nodes))
        ):
            raise _params(f"{rel} is not a fragment ({{schema_version: 1, name, nodes}})")
        return cast("list[dict[str, Any]]", nodes)

    def fragments(self) -> dict[str, Any]:
        """The project's fragments: ``{fragments: [{name, nodes: n}]}`` (an
        unreadable file gives ``{name, error}``)."""
        with self._lock:
            self._open_project()
            folder = cast("Path", self._project.root) / FRAGMENTS_DIR
            out: list[dict[str, Any]] = []
            for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
                if not _FRAGMENT_NAME.fullmatch(path.stem):
                    continue
                try:
                    nodes = self._read_fragment(PurePosixPath(FRAGMENTS_DIR, path.name))
                    out.append({"name": path.stem, "nodes": len(nodes)})
                except RpcError as e:
                    out.append({"name": path.stem, "error": e.message})
            return {"fragments": out}

    def fragment(self, name: Any) -> dict[str, Any]:
        """``{name, nodes}``: the page inserts them with ``paste_nodes``."""
        with self._lock:
            self._open_project()
            rel = self._fragment_rel(name)
            return {"name": name, "nodes": self._read_fragment(rel)}

    def save_fragment(self, name: Any, page: Any, nodes: Any) -> dict[str, Any]:
        """Write the subtrees ``nodes`` (ids on ``page``, in this order) of the
        working document to ``design/fragments/<name>.json`` atomically."""
        from ..development.design import walk
        from ..development.files import safe_write

        with self._lock:
            self._open_project()
            rel = self._fragment_rel(name)
            assert self._doc is not None
            pages = {p["id"]: p for p in self._doc["pages"]}
            if not isinstance(page, str) or page not in pages:
                raise RpcError("NOT_FOUND", f"no page {page!r}")
            if (
                not isinstance(nodes, list)
                or not nodes
                or not all(isinstance(n, str) for n in cast("list[Any]", nodes))
            ):
                raise _params("nodes must be a non-empty list of node ids")
            wanted = cast("list[str]", nodes)
            found: dict[str, dict[str, Any]] = {}
            inside: set[str] = set()
            for n, _, _ in walk(pages[page]["root"]):
                nid = str(n["id"])
                if nid in wanted:
                    found[nid] = copy.deepcopy(cast("dict[str, Any]", n))
                    sub = {str(m["id"]) for m, _, _ in walk(n)} - {nid}
                    inside |= sub
            missing = [n for n in wanted if n not in found]
            if missing:
                raise RpcError("NOT_FOUND", f"no node {missing[0]!r} on page {page!r}")
            nested = [n for n in wanted if n in inside]
            if nested or len(set(wanted)) != len(wanted):
                raise _params("a selected node lies inside another selected node (or twice)")
            body = {"schema_version": 1, "name": name, "nodes": [found[n] for n in wanted]}
            data = json.dumps(body, indent=2, ensure_ascii=False).encode() + b"\n"
            if len(data) > _MAX_FRAGMENT_BYTES:
                raise RpcError("LIMIT", f"the fragment is larger than {_MAX_FRAGMENT_BYTES} bytes")
            try:
                safe_write(self._project.root, rel, data, replace=True)
            except (OSError, ValidationError) as e:
                raise RpcError("PERMISSION_DENIED", f"could not write {rel}: {e}") from None
            return {"name": name, "nodes": len(wanted), "path": rel.as_posix()}

    # -------------------------------------------------------------- adoption
    def adopt(self, path: Any, dry_run: Any = True) -> dict[str, Any]:
        """``adopt.adopt``: the static pages of a code-managed project as a
        design; ``dry_run`` false writes it into the project (no ``design/``
        yet). Never imports or runs the project's code."""
        from ..development.adopt import adopt
        from ..development.project import ProjectError

        root = _path(path, "path")
        if not isinstance(dry_run, bool):
            raise _params("dry_run must be true or false")
        if not root.is_dir():
            raise RpcError("NOT_FOUND", f"{root} is not a folder")
        try:
            return adopt(root, dry_run=dry_run)
        except ProjectError as e:
            raise RpcError(e.code, e.message, e.details) from None
        except ValidationError as e:
            raise RpcError("INVALID_PARAMS", str(e)) from None

    # ------------------------------------------------------------- functions (F05)
    def _functions_context(self) -> tuple[Any, list[dict[str, Any]]]:
        """(open project, the working document's function descriptors)."""
        with self._lock:
            project = self._open_project()
            assert self._doc is not None
            return project, copy.deepcopy(self._doc.get("functions") or [])

    @staticmethod
    def _target(value: Any, what: str = "target") -> str:
        if not isinstance(value, str) or not value.strip():
            raise _params(f"{what} must be a project-relative .py path")
        return value

    def discover(self, target: Any) -> dict[str, Any]:
        """``discovery.discover`` on a module of the open project (static:
        nothing is imported); descriptors the design marks ``override`` keep
        their parameter metadata."""
        from ..development.discovery import discover

        rel = self._target(target)
        project, known = self._functions_context()
        try:
            return discover(project.root, rel, known=known)
        except (ValidationError, OSError) as e:
            raise RpcError("INVALID_PARAMS", str(e)) from None

    def inspect(self, target: Any, approved: Any, *, interpreter: str = "uv") -> dict[str, Any]:
        """``discovery.inspect_dynamic``: imports the module in a separate,
        killable process. Runs the user's code: only with ``approved: true``."""
        from ..development.discovery import inspect_dynamic

        if approved is not True:
            raise RpcError(
                "NOT_ALLOWED", "inspecting by running imports the module: it needs approval"
            )
        rel = self._target(target)
        project, _known = self._functions_context()
        try:
            return inspect_dynamic(project.root, rel, approved=True, interpreter=interpreter)
        except (ValidationError, OSError) as e:
            raise RpcError("INVALID_PARAMS", str(e)) from None

    def quickgui(self, file: Any, functions: Any = None, dry_run: Any = True) -> dict[str, Any]:
        """Quick GUI on a module of the open project's package: a page per
        function (``quickgui.plan``). ``dry_run`` returns ``{commands, design,
        diagnostics}`` and changes nothing; otherwise the commands are one
        edit (one undo step) and the result is :meth:`edit`'s plus
        ``commands``, ``design`` and ``diagnostics``."""
        from ..development.design import DesignError, apply_commands
        from ..development.discovery import discover
        from ..development.quickgui import plan

        rel = self._target(file, "file")
        if functions is not None and (
            not isinstance(functions, list)
            or not all(isinstance(f, str) for f in cast("list[Any]", functions))
        ):
            raise _params("functions must be a list of function names (or null for all)")
        if not isinstance(dry_run, bool):
            raise _params("dry_run must be true or false")
        with self._lock:
            project = self._open_project()
            if not rel.startswith(f"{project.package_dir}/"):
                raise _params(
                    f"Quick GUI calls modules of the package: put {rel} under "
                    f"{project.package_dir}/ (for example {project.package_dir}/functions/)"
                )
            assert self._doc is not None
            try:
                commands = plan(
                    project.root, rel, cast("list[str] | None", functions), doc=self._doc
                )
                found = discover(project.root, rel)
                if dry_run:
                    doc = apply_commands(
                        self._doc, commands, asset_root=project.root / project.package_dir
                    )
                    return {
                        "commands": commands,
                        "design": doc,
                        "diagnostics": found["diagnostics"],
                    }
            except DesignError as e:
                raise _invalid(e) from None
            except (ValidationError, OSError) as e:
                raise RpcError("INVALID_PARAMS", str(e)) from None
            result = self.edit(self._revision, commands)
            return {
                **result,
                "commands": commands,
                "design": result["doc"],
                # the edit's warnings, then discovery's (those have a line, no path)
                "diagnostics": [*result["diagnostics"], *found["diagnostics"]],
            }

    def stale(self) -> dict[str, Any]:
        """``{diagnostics}``: STALE_FUNCTION / MISSING_FUNCTION warnings for
        the working document's discovered functions."""
        from ..development.discovery import stale

        with self._lock:
            project = self._open_project()
            assert self._doc is not None
            doc = copy.deepcopy(self._doc)
        return {"diagnostics": stale(doc, project.root)}

    @property
    def root(self) -> Path | None:
        with self._lock:
            return None if self._project is None else cast("Path", self._project.root)

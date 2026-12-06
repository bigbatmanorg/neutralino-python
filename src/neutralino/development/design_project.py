"""Designer-managed projects (specs 03 and 04): one design document, generated
UI modules owned by the generator, starter modules owned by the user, all
changes committed through :class:`~neutralino.development.project.Project`.

Used by ``neutralino generate`` / ``validate`` today and by the Designer RPC
and MCP later, so every caller sees the same revisions, conflicts and
recovery.

Ownership: every file recorded in ``design/manifest.json`` is generated. A
generated file changed outside the service is a conflict: ``generate``
refuses it (all conflicts are reported before anything is written) unless
the caller forces that path, or detaches it (it becomes the user's file and
is never written again). Starters (``<pkg>/functions/``) are written once.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol, cast

from .design import (
    DesignError,
    apply_commands,
    check_asset_files,
    contract_digest,
    errors,
    validate_design,
)
from .project import (
    MANIFEST,
    Project,
    ProjectError,
    Starter,
    Writes,
    dump_json,
    file_digest,
    sha256,
)

__all__ = ["DESIGN_FILE", "DesignPlan", "DesignProject", "FilePlan", "is_design_project"]

DESIGN_FILE = "design/project.json"


class _Emitted(Protocol):
    @property
    def generated(self) -> Mapping[str, bytes]: ...
    @property
    def starters(self) -> Mapping[str, bytes]: ...


Emit = Callable[..., _Emitted]


def _default_emit(doc: Mapping[str, Any], *, package: str) -> _Emitted:
    from .emitter import emit_project

    return emit_project(doc, package=package)


def is_design_project(root: Path) -> bool:
    return (root / DESIGN_FILE).is_file() or (root / MANIFEST).is_file()


@dataclass(frozen=True)
class FilePlan:
    """What ``generate`` would do to one file. ``operation``: create, update,
    delete, unchanged, keep (a starter the user has), conflict."""

    path: str
    operation: str
    owner: str  # generated | starter | design
    message: str = ""

    def as_dict(self) -> dict[str, str]:
        out = {"path": self.path, "operation": self.operation, "owner": self.owner}
        if self.message:
            out["message"] = self.message
        return out


@dataclass
class DesignPlan:
    revision: int
    files: list[FilePlan] = field(default_factory=list[FilePlan])

    @property
    def conflicts(self) -> list[FilePlan]:
        return [f for f in self.files if f.operation == "conflict"]

    @property
    def changes(self) -> list[FilePlan]:
        return [f for f in self.files if f.operation in ("create", "update", "delete")]

    def as_dict(self) -> dict[str, Any]:
        return {
            "revision": self.revision,
            "ok": not self.conflicts,
            "files": [f.as_dict() for f in self.files],
        }


def request_digest(request: Mapping[str, Any]) -> str:
    body = {k: request.get(k) for k in ("project_id", "expected_revision", "commands")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class DesignProject:
    """A uv package project whose UI is generated from ``design/project.json``."""

    def __init__(self, root: Path, *, emit: Emit | None = None) -> None:
        from .generator import _uv_package_dir  # pyright: ignore[reportPrivateUsage]

        self.project = Project(root)
        self.root = self.project.root
        pkg, _dist, diags = _uv_package_dir(self.root)
        if pkg is None:
            msg = diags[0].message if diags else "no pyproject.toml (a uv package project)"
            raise ProjectError("INVALID_ARGUMENT", f"{self.root}: {msg}")
        self.package = pkg.name
        self.package_dir = pkg.relative_to(self.root).as_posix()
        self._emit = emit or _default_emit

    # ------------------------------------------------------------- reading
    def load(self) -> dict[str, Any]:
        """The committed design document, validated."""
        data = self.project.read_bytes(DESIGN_FILE)
        if data is None:
            raise ProjectError(
                "NOT_FOUND", f"no {DESIGN_FILE} (create the project with --template designer)"
            )
        try:
            doc = json.loads(data)
        except ValueError as e:
            raise ProjectError("INVALID_ARGUMENT", f"{DESIGN_FILE} is not JSON: {e}") from None
        problems = errors(validate_design(doc))
        if problems:
            raise DesignError(problems)
        return cast("dict[str, Any]", doc)

    def validate(self, *, contain: bool = False) -> list[dict[str, Any]]:
        """Every problem of the project as diagnostics (empty: valid; warnings
        such as ``STALE_FUNCTION`` leave it valid). ``contain``: a Quick GUI
        shim's file is read only inside the project (the MCP server)."""
        out: list[dict[str, Any]] = []
        for txid in self.project.pending():
            out.append(
                {
                    "code": "INTERRUPTED",
                    "path": f".neutralino/txn/{txid}",
                    "message": "an interrupted change is pending; "
                    "run neutralino generate to recover it",
                }
            )
        try:
            doc = json.loads(self.project.read_bytes(DESIGN_FILE) or b"null")
        except ValueError as e:
            return [*out, {"code": "INVALID_ARGUMENT", "path": DESIGN_FILE, "message": str(e)}]
        if doc is None:
            return [*out, {"code": "NOT_FOUND", "path": DESIGN_FILE, "message": "missing"}]
        out += [{**d.as_dict(), "file": DESIGN_FILE} for d in validate_design(doc)]
        if isinstance(doc, dict):
            from .discovery import stale

            files = check_asset_files(cast("dict[str, Any]", doc), self.root / self.package_dir)
            out += [{**d.as_dict(), "file": DESIGN_FILE} for d in files]
            # descriptors whose code changed since discovery (warnings)
            stale_fns = stale(cast("dict[str, Any]", doc), self.root, contain=contain)
            out += [{**d, "file": DESIGN_FILE} for d in stale_fns]
        manifest = self.project.manifest()
        if (
            isinstance(doc, dict)
            and cast("dict[str, Any]", doc).get("revision") != manifest["revision"]
        ):
            out.append(
                {
                    "code": "REVISION_MISMATCH",
                    "path": DESIGN_FILE,
                    "message": f"design revision differs from the manifest "
                    f"({manifest['revision']}); edit the design only through neutralino",
                }
            )
        for rel, d in self.project.changed_files().items():
            what = "deleted" if d["actual"] is None else "changed outside the project"
            out.append(
                {
                    "code": "MODIFIED",
                    "path": rel,
                    "message": f"generated file {what}; regenerate with --force {rel} "
                    f"or keep it with neutralino generate --detach {rel}",
                }
            )
        return out

    # ------------------------------------------------------------ outputs
    def _outputs(self, doc: Mapping[str, Any]) -> tuple[Writes, set[str]]:
        emitted = self._emit(doc, package=self.package)
        writes: Writes = {DESIGN_FILE: dump_json(doc)}
        prefix = f"{self.package}/"
        for name, data in sorted(emitted.generated.items()):
            writes[self._place(name, prefix)] = bytes(data)
        starters: set[str] = set()
        for name, data in sorted(emitted.starters.items()):
            rel = self._place(name, prefix)
            writes[rel] = Starter(data)
            starters.add(rel)
        return writes, starters

    def generated_paths(self, doc: Mapping[str, Any]) -> list[str]:
        """The files a design writes and owns (starters excluded: they are
        written only when absent)."""
        writes, starters = self._outputs(doc)
        return sorted(set(writes) - starters)

    def _place(self, name: str, prefix: str) -> str:
        if not name.startswith(prefix):
            raise ProjectError(
                "INVALID_ARGUMENT", f"emitter wrote {name!r} outside the package {self.package}"
            )
        return f"{self.package_dir}/{name[len(prefix) :]}"

    def _changed(self, writes: Writes) -> list[str]:
        """The paths of ``writes`` whose bytes on disk would change (a starter
        only when absent, a deletion only when present): the ``written`` list."""
        out: list[str] = []
        for rel, data in writes.items():
            cur = file_digest(self.root, rel)
            if isinstance(data, Starter):
                changed = cur is None
            elif data is None:
                changed = cur is not None
            else:
                changed = cur != sha256(data)
            if changed:
                out.append(rel)
        return sorted(out)

    def _finish(self, writes: Writes, manifest: Mapping[str, Any]) -> Writes:
        """Drop detached paths (the user's files now) and delete generated
        files the design no longer produces."""
        for rel in manifest.get("detached", []):
            writes.pop(rel, None)
        for rel in manifest["files"]:
            if rel not in writes:
                writes[rel] = None
        return writes

    # --------------------------------------------------------------- plan
    def plan(self, *, force: Iterable[str] = ()) -> DesignPlan:
        """What :meth:`generate` would write; every conflict, nothing written."""
        forced = set(force)
        manifest = self.project.manifest()
        owned = cast("dict[str, str]", manifest["files"])
        writes, starters = self._outputs(self.load())
        writes = self._finish(writes, manifest)
        plan = DesignPlan(manifest["revision"])
        for rel in sorted(writes):
            data = writes[rel]
            cur = file_digest(self.root, rel)
            owner = (
                "starter" if rel in starters else "design" if rel == DESIGN_FILE else "generated"
            )
            if rel in starters:
                op = "keep" if cur is not None else "create"
                plan.files.append(FilePlan(rel, op, owner))
                continue
            new = None if data is None else sha256(data)
            if rel in owned and cur != owned[rel] and rel not in forced:
                what = "deleted" if cur is None else "changed"
                plan.files.append(
                    FilePlan(
                        rel,
                        "conflict",
                        owner,
                        f"{what} outside the project; --force {rel} replaces it, "
                        f"--detach {rel} keeps it as your file",
                    )
                )
            elif rel not in owned and cur is not None:
                plan.files.append(
                    FilePlan(rel, "conflict", owner, "exists and is not a generated file")
                )
            elif cur == new:
                plan.files.append(FilePlan(rel, "unchanged", owner))
            else:
                op = "create" if cur is None else "delete" if new is None else "update"
                plan.files.append(FilePlan(rel, op, owner))
        return plan

    # ------------------------------------------------------------- writing
    def _versions(self) -> dict[str, Any]:
        from .. import __version__

        return {"generator": __version__, "contract_digest": contract_digest()}

    def create(self, doc: Mapping[str, Any]) -> dict[str, Any]:
        """First commit: the design and everything generated from it."""
        if self.project.manifest()["revision"] != 0 or is_design_project(self.root):
            raise ProjectError("CONFLICT", f"{self.root} is already a design project")
        problems = errors(validate_design(doc))
        if problems:
            raise DesignError(problems)

        def build(manifest: Mapping[str, Any]) -> tuple[Writes, dict[str, Any]]:
            new = {**doc, "revision": manifest["revision"] + 1}
            writes, _ = self._outputs(new)
            return writes, {"written": self._changed(writes)}

        return self.project.commit(build, expected_revision=0, extra_manifest=self._versions())

    def generate(self, *, force: Iterable[str] = (), dry_run: bool = False) -> dict[str, Any]:
        """Regenerate from the design. Idempotent: nothing to change, no commit."""
        forced = sorted(set(force))
        self.project.recover()
        plan = self.plan(force=forced)
        if plan.conflicts:
            raise ProjectError(
                "CONFLICT",
                f"{len(plan.conflicts)} file(s) conflict; nothing was written",
                {"conflicts": [f.as_dict() for f in plan.conflicts]},
            )
        out = plan.as_dict()
        if dry_run or not plan.changes:
            return {**out, "written": []}

        def build(manifest: Mapping[str, Any]) -> tuple[Writes, dict[str, Any]]:
            doc = {**self.load(), "revision": manifest["revision"] + 1}
            writes, _ = self._outputs(doc)
            writes = self._finish(writes, manifest)
            return writes, {"written": self._changed(writes)}

        result = self.project.commit(
            build,
            expected_revision=plan.revision,
            force=[f for f in forced if f in self.project.manifest()["files"]],
            extra_manifest=self._versions(),
        )
        return {**out, **result}

    def apply(self, request: Mapping[str, Any], *, dry_run: bool = False) -> dict[str, Any]:
        """Apply a command envelope (``contracts/commands.schema.json``).
        ``dry_run``: validate and plan exactly as a commit would (revision,
        project id, commands, conflicts), write nothing; the result names the
        files that would change (``written``) and the would-be ``design``."""
        for key in ("project_id", "expected_revision", "transaction_id", "commands"):
            if key not in request:
                raise ProjectError("INVALID_ARGUMENT", f"the request needs {key!r}")
        expected = request["expected_revision"]
        if not isinstance(expected, int) or isinstance(expected, bool):
            raise ProjectError("INVALID_ARGUMENT", "expected_revision must be an integer")
        preview: dict[str, Any] = {}

        def build(manifest: Mapping[str, Any]) -> tuple[Writes, dict[str, Any]]:
            doc = self.load()
            if doc["project_id"] != request["project_id"]:
                raise ProjectError(
                    "INVALID_ARGUMENT",
                    f"the request is for project {request['project_id']}, "
                    f"this is {doc['project_id']}",
                )
            new = apply_commands(doc, request["commands"], asset_root=self.root / self.package_dir)
            new = {**new, "revision": manifest["revision"] + 1}
            writes, _ = self._outputs(new)
            writes = self._finish(writes, manifest)
            preview.update(design=new)
            return writes, {"written": self._changed(writes)}

        if dry_run:
            return self._dry_run(build, expected) | preview

        return self.project.commit(
            build,
            expected_revision=expected,
            token=str(request["transaction_id"]),
            request_digest=request_digest(request),
            extra_manifest=self._versions(),
        )

    def _dry_run(
        self, build: Callable[[Mapping[str, Any]], tuple[Writes, dict[str, Any]]], expected: int
    ) -> dict[str, Any]:
        """Run ``build`` with the checks of a commit (revision, generated files
        changed outside) and write nothing; ``revision`` stays the current one."""
        manifest = self.project.manifest()
        if expected != manifest["revision"]:
            raise ProjectError(
                "STALE_REVISION",
                f"the project is at revision {manifest['revision']}, "
                f"the request expected {expected}; reload and apply it again",
                {"expected_revision": expected, "current_revision": manifest["revision"]},
            )
        for rel, digest in cast("dict[str, str]", manifest["files"]).items():
            cur = file_digest(self.root, rel)
            if cur != digest:
                raise ProjectError(
                    "CONFLICT",
                    f"{rel} was changed outside the project (keep your edit: detach it; "
                    "or replace it: generate with --force for that file)",
                    {"path": rel, "expected": digest, "actual": cur},
                )
        _writes, result = build(manifest)
        return {**result, "revision": manifest["revision"], "dry_run": True}

    def put(
        self, doc: Mapping[str, Any], *, expected_revision: int, transaction_id: str
    ) -> dict[str, Any]:
        """Write a whole working document (the Designer's save: its undo and
        redo give states that no command list replays) as one transaction at
        ``expected_revision``; validated like an applied command list."""

        def build(manifest: Mapping[str, Any]) -> tuple[Writes, dict[str, Any]]:
            current = self.load()
            if current["project_id"] != doc.get("project_id"):
                raise ProjectError(
                    "INVALID_ARGUMENT",
                    f"the document is for project {doc.get('project_id')}, "
                    f"this is {current['project_id']}",
                )
            new = {**dict(doc), "revision": manifest["revision"] + 1}
            problems = errors(validate_design(new))
            if not problems and new.get("assets") != current.get("assets"):
                problems = check_asset_files(new, self.root / self.package_dir)
            if problems:
                raise DesignError(problems)
            writes, _ = self._outputs(new)
            writes = self._finish(writes, manifest)
            return writes, {"written": self._changed(writes)}

        return self.project.commit(
            build,
            expected_revision=expected_revision,
            token=transaction_id,
            request_digest=hashlib.sha256(dump_json(dict(doc))).hexdigest(),
            extra_manifest=self._versions(),
        )

    def detach(self, paths: Iterable[str]) -> dict[str, Any]:
        """Stop generating ``paths``: they stay on disk as the user's files.
        A detached module is not regenerated; the design keeps describing it."""
        release = sorted(set(paths))
        if DESIGN_FILE in release:
            raise ProjectError("NOT_ALLOWED", f"{DESIGN_FILE} cannot be detached")
        manifest = self.project.manifest()

        def build(m: Mapping[str, Any]) -> tuple[Writes, dict[str, Any]]:
            doc = {**self.load(), "revision": m["revision"] + 1}
            return {DESIGN_FILE: dump_json(doc)}, {"detached": release}

        result = self.project.commit(
            build,
            expected_revision=manifest["revision"],
            release=release,
            extra_manifest={"detached": sorted({*manifest.get("detached", []), *release})},
        )
        return result

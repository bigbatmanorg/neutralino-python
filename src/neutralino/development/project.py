"""Project transactions (spec 04): one writer at a time, all files of a
change or none, and recovery after a crash.

Layout below the project root::

    design/manifest.json            tracked commit point: revision, generator and
                                    contract versions, SHA-256 of every owned file
    .neutralino/lock, lock.owner    OS advisory lock (flock / msvcrt.locking)
    .neutralino/local.json          idempotency tokens (local, never committed)
    .neutralino/txn/<id>/           journal.json, staged/<n>, backup/<n>

A commit, under the project lock: recover leftovers; answer a repeated
transaction id from the token record; refuse a stale revision; refuse when
an owned file was changed outside the service (its digest differs from the
manifest), unless the caller names it in ``force``; let the builder compute
the new files from the locked state; stage the new bytes and back up the old
ones (fsync); journal PREPARED, then APPLYING; replace each file (its digest
checked again just before); write the manifest last (the commit point);
journal COMMITTED; record the token; delete the transaction directory.

Recovery: no journal: discard the staging. PREPARED, or APPLYING with the
old revision in the manifest: roll back. APPLYING with the new revision, or
COMMITTED: roll forward. A file whose digest is neither the old nor the new
one was changed by someone else: it is never written, the conflict is
reported and the journal is kept; commits are refused until it is resolved
(:meth:`Project.discard_blocked`).

Limits: readers that go through the service see one revision or the next;
an editor reading the files directly can see a half-applied change for the
duration of a commit. This protects a project from concurrent tools and
crashes, not from a hostile user on the same machine (no sandbox).

Ported from the F00 prototype (reports/final-cycle/F00/prototypes/mcp_project).
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import socket
import sys
import tempfile
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, cast

from ..errors import ValidationError
from .files import check_parents, check_target, read_inside, read_regular

__all__ = [
    "LOCAL",
    "MANIFEST",
    "META_DIR",
    "Project",
    "ProjectError",
    "ProjectLock",
    "Starter",
    "Writes",
]

META_DIR = ".neutralino"
MANIFEST = "design/manifest.json"
LOCAL = f"{META_DIR}/local.json"
TXN = f"{META_DIR}/txn"
MAX_TOKENS = 64
LOCK_TIMEOUT = 10.0


class Starter(bytes):
    """Bytes of a user-owned starter file: written in the transaction only if
    the path is absent, never recorded in the manifest, never overwritten."""


Writes = dict[str, "bytes | None"]
"""Relative path -> new bytes (a :class:`Starter` for a user-owned file), or
None to delete the file."""
Builder = Callable[[Mapping[str, Any]], tuple[Writes, dict[str, Any]]]

# Test hook: called with the name of each step of a commit (kill injection).
_STEP: Callable[[str], None] | None = None


def _step(point: str) -> None:
    if _STEP is not None:
        _STEP(point)


class ProjectError(ValidationError):
    """A refused transaction. ``code``: ``STALE_REVISION``, ``CONFLICT``,
    ``TIMEOUT``, ``PERMISSION_DENIED``, ``NOT_FOUND`` or ``INVALID_ARGUMENT``."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def dump_json(obj: Any) -> bytes:
    """The canonical file form of the project's JSON: sorted, indented, LF."""
    return (json.dumps(obj, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()


# ---------------------------------------------------------------------- lock
def _owner_record() -> dict[str, Any]:
    return {"pid": os.getpid(), "host": socket.gethostname(), "acquired": time.time()}


def _read_json(root: Path, rel: str) -> dict[str, Any] | None:
    """A JSON object below ``root``, read without following a link (the file
    or a parent: ``read_inside``); None when absent, a link or not an object."""
    try:
        data = json.loads(read_inside(root, PurePosixPath(rel)))
    except (OSError, ValueError):  # ValidationError (a linked parent) is a ValueError
        return None
    return cast("dict[str, Any]", data) if isinstance(data, dict) else None


def _read_owner(path: Path) -> dict[str, Any] | None:
    """The lock owner record for the timeout message: read without following
    a link (O_NOFOLLOW, regular file), bounded, and only its known keys, so a
    planted file or link never reaches the error details (PATH-002)."""
    try:
        data = json.loads(read_regular(path)[:4096])
    except (OSError, ValueError, ValidationError):
        return None
    if not isinstance(data, dict):
        return None
    rec = cast("dict[str, Any]", data)
    return {k: rec[k] for k in ("pid", "host", "acquired") if k in rec}


if sys.platform == "win32":
    import msvcrt

    def _try_lock(fd: int) -> bool:
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]
        except OSError:
            return False
        return True

    def _unlock(fd: int) -> None:
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)  # pyright: ignore[reportAttributeAccessIssue,reportUnknownMemberType]

else:
    import fcntl

    def _try_lock(fd: int) -> bool:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        return True

    def _unlock(fd: int) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)


class ProjectLock:
    """Exclusive, process-safe lock scoped to one project: an OS lock on
    ``.neutralino/lock``, released by the kernel when the holder dies (no
    stale locks). ``lock.owner`` only feeds the timeout message."""

    def __init__(self, root: Path, timeout: float = LOCK_TIMEOUT) -> None:
        meta = root / META_DIR
        check_parents(root, PurePosixPath(META_DIR, "lock"))
        if meta.is_symlink():
            raise ProjectError("PERMISSION_DENIED", f"{meta} is a symlink")
        meta.mkdir(exist_ok=True)
        self.path = meta / "lock"
        self.owner_path = meta / "lock.owner"
        self.timeout = timeout
        self._fd: int | None = None

    def acquire(self) -> None:
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(self.path, flags, 0o644)
        except OSError as e:
            raise ProjectError("PERMISSION_DENIED", f"{self.path}: {e.strerror or e}") from None
        deadline = time.monotonic() + self.timeout
        delay = 0.002
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                os.close(fd)
                owner = _read_owner(self.owner_path)
                who = f" (pid {owner.get('pid')} on {owner.get('host')})" if owner else ""
                raise ProjectError(
                    "TIMEOUT",
                    f"the project is locked by another process{who}; try again when it is done",
                    {"owner": owner},
                )
            time.sleep(delay)  # polled: neither OS API offers a portable timed wait
            delay = min(delay * 2, 0.05)
        self._fd = fd
        # An exclusive new temp file (never a planted link at a guessable
        # name), renamed over the record: a link there is replaced, not followed.
        tfd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix="lock.owner.", suffix=".tmp")
        try:
            with os.fdopen(tfd, "w", encoding="utf-8") as f:
                f.write(json.dumps(_owner_record()))
            Path(tmp).replace(self.owner_path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            self.release()
            raise

    def release(self) -> None:
        if self._fd is None:
            return
        with contextlib.suppress(FileNotFoundError):
            self.owner_path.unlink()
        _unlock(self._fd)
        os.close(self._fd)
        self._fd = None

    def __enter__(self) -> ProjectLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


# --------------------------------------------------------------- file helpers
def _fsync_dir(path: Path) -> None:
    if sys.platform == "win32":
        return  # a directory cannot be opened for fsync there; NTFS journals the rename
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write_durable(path: Path, data: bytes) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with tmp.open("xb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    tmp.replace(path)
    _fsync_dir(path.parent)


def is_reserved(part: str) -> bool:
    """True when the path part names :data:`META_DIR` on some file system:
    compared case-insensitively and without trailing dots and spaces, which
    NTFS drops and a case-insensitive volume ignores (``.NEUTRALINO``,
    ``.neutralino.``). Refused on every platform, so one rule holds."""
    return part.rstrip(". ").casefold() == META_DIR.casefold()


def check_rel(rel: str) -> PurePosixPath:
    """A safe project-relative path: no absolute, drive, ADS (``:``), ``\\``,
    ``.``/``..`` parts, and no part that names ``.neutralino`` (:func:`is_reserved`)."""
    p = PurePosixPath(rel)
    if any(is_reserved(part) for part in rel.replace("\\", "/").split("/")):
        raise ProjectError(
            "PERMISSION_DENIED",
            f"path {rel!r} is in {META_DIR}/, which is reserved for the project's "
            "transaction state (never read or written directly)",
            {"path": rel},
        )
    if (
        not rel
        or "\\" in rel
        or p.is_absolute()
        or ":" in rel
        or any(part in ("", ".", "..") for part in rel.split("/"))
    ):
        raise ProjectError(
            "PERMISSION_DENIED", f"path {rel!r} is outside the project", {"path": rel}
        )
    return p


def file_digest(root: Path, rel: str) -> str | None:
    """SHA-256 of a project file (None if absent); links, junctions and
    non-regular files are refused."""
    p = check_rel(rel)
    try:
        st = check_target(root, p)
    except ValidationError as e:
        raise ProjectError("PERMISSION_DENIED", str(e), {"path": rel}) from None
    if st is None:
        return None
    return sha256(read_regular(root.joinpath(*p.parts)))


def _ensure_parents(root: Path, rel: PurePosixPath) -> None:
    check_parents(root, rel)
    here = root
    for part in rel.parts[:-1]:
        here = here / part
        with contextlib.suppress(FileExistsError):
            here.mkdir()
    check_parents(root, rel)  # again: a link planted meanwhile is refused


def _place(root: Path, rel: str, src: Path | None) -> None:
    """Make ``rel`` hold ``src`` (moved in) or disappear (``src`` None)."""
    p = check_rel(rel)
    target = root.joinpath(*p.parts)
    if src is None:
        with contextlib.suppress(FileNotFoundError):
            target.unlink()
    else:
        _ensure_parents(root, p)
        src.replace(target)
    _fsync_dir(target.parent)


def empty_manifest() -> dict[str, Any]:
    return {"schema": 1, "revision": 0, "files": {}}


# -------------------------------------------------------------------- project
@dataclass
class Project:
    """A project directory with a transaction-managed ``design/``."""

    root: Path
    lock_timeout: float = LOCK_TIMEOUT

    def __post_init__(self) -> None:
        self.root = self.root.resolve()

    # ------------------------------------------------------------- reading
    def manifest(self) -> dict[str, Any]:
        """The committed manifest (an empty one before the first commit)."""
        path = self.root / MANIFEST
        if not path.exists():
            return empty_manifest()
        file_digest(self.root, MANIFEST)  # refuses a link
        data = _read_json(self.root, MANIFEST)
        if data is None or data.get("schema") != 1 or not isinstance(data.get("files"), dict):
            raise ProjectError(
                "INVALID_ARGUMENT",
                f"{path} is not a valid manifest (schema 1); restore it from version control",
            )
        return data

    def read_bytes(self, rel: str) -> bytes | None:
        p = check_rel(rel)
        try:
            if check_target(self.root, p) is None:
                return None
        except ValidationError as e:
            raise ProjectError("PERMISSION_DENIED", str(e), {"path": rel}) from None
        return read_regular(self.root.joinpath(*p.parts))

    def changed_files(self) -> dict[str, dict[str, str | None]]:
        """Owned files whose content differs from the manifest (external
        edits, deletions): path -> {expected, actual}."""
        files = cast("dict[str, str]", self.manifest()["files"])
        out: dict[str, dict[str, str | None]] = {}
        for rel in sorted(files):
            cur = file_digest(self.root, rel)
            if cur != files[rel]:
                out[rel] = {"expected": files[rel], "actual": cur}
        return out

    def _local(self) -> dict[str, Any]:
        data = _read_json(self.root, LOCAL)
        if data is None or not isinstance(data.get("tokens"), list):
            return {"schema": 1, "tokens": []}
        return data

    # ------------------------------------------------------------ recovery
    def recover(self) -> list[dict[str, Any]]:
        """Finish or undo interrupted transactions (see the module doc)."""
        with ProjectLock(self.root, self.lock_timeout):
            return self._recover_locked()

    def pending(self) -> list[str]:
        """Transaction directories left by an interrupted commit."""
        base = self.root / TXN
        return sorted(d.name for d in base.iterdir() if d.is_dir()) if base.is_dir() else []

    def _recover_locked(self) -> list[dict[str, Any]]:
        base = self.root / TXN
        if not base.is_dir():
            return []
        return [self._recover_one(d) for d in sorted(base.iterdir()) if d.is_dir()]

    def _recover_one(self, txdir: Path) -> dict[str, Any]:
        jpath = txdir / "journal.json"
        journal = _read_json(self.root, f"{TXN}/{txdir.name}/journal.json")
        if journal is None:
            shutil.rmtree(txdir)  # died while staging: nothing was applied
            return {"txid": txdir.name, "phase": None, "action": "discarded_staging"}
        phase = journal["phase"]
        revision = self.manifest()["revision"]
        if phase == "COMMITTED":
            self._record_token(journal)
            shutil.rmtree(txdir)
            return {"txid": txdir.name, "phase": phase, "action": "cleaned"}
        forward = phase == "APPLYING" and revision == journal["new_revision"]
        conflicts: list[dict[str, Any]] = []
        for e in journal["entries"]:
            cur = file_digest(self.root, e["path"])
            want, other = (e["new"], e["old"]) if forward else (e["old"], e["new"])
            if cur == want:
                continue
            if cur != other and not (not forward and e.get("forced") and cur == e.get("found")):
                conflicts.append(
                    {"path": e["path"], "expected": [e["old"], e["new"]], "actual": cur}
                )
                continue
            src: Path | None = None
            if forward and e["new"] is not None:
                src = txdir / e["staged"]
            elif not forward and want is not None:  # copy: the backup stays until the end
                src = txdir / f"restore-{e['index']}"
                shutil.copyfile(txdir / e["backup"], src)
            if src is not None and sha256(src.read_bytes()) != want:
                conflicts.append({"path": e["path"], "expected": want, "actual": "staging damaged"})
                continue
            _place(self.root, e["path"], src)
        if conflicts:
            journal["blocked"] = conflicts
            _write_durable(jpath, dump_json(journal))
            return {"txid": txdir.name, "phase": phase, "action": "blocked", "conflicts": conflicts}
        if forward:
            self._record_token(journal)
        shutil.rmtree(txdir)
        return {
            "txid": txdir.name,
            "phase": phase,
            "action": "rolled_forward" if forward else "rolled_back",
        }

    def discard_blocked(self) -> list[str]:
        """Drop interrupted transactions that recovery could not finish
        because files changed meanwhile, keeping the files as they are now.
        The user decides this (the files on disk win)."""
        with ProjectLock(self.root, self.lock_timeout):
            dropped: list[str] = []
            for r in self._recover_locked():
                if r["action"] == "blocked":
                    shutil.rmtree(self.root / TXN / r["txid"])
                    dropped.append(r["txid"])
            return dropped

    def _record_token(self, journal: Mapping[str, Any]) -> None:
        token = journal.get("token")
        if not token:
            return
        local = self._local()
        tokens = [t for t in local["tokens"] if t.get("token") != token]
        tokens.append(
            {
                "token": token,
                "request_digest": journal.get("request_digest"),
                "result": journal.get("result"),
            }
        )
        local["tokens"] = tokens[-MAX_TOKENS:]
        _write_durable(self.root / LOCAL, dump_json(local))

    # -------------------------------------------------------------- commit
    def commit(
        self,
        build: Builder,
        *,
        expected_revision: int,
        token: str | None = None,
        request_digest: str = "",
        force: Iterable[str] = (),
        release: Iterable[str] = (),
        extra_manifest: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run ``build(manifest) -> (writes, result)`` and apply its writes as
        one transaction; returns ``result`` with the new ``revision``.

        ``force``: owned paths the caller may replace although they changed
        outside the service (their current bytes are kept in the journal
        until the commit ends). ``release``: owned paths that stop being
        owned (detach): they stay on disk as the user's files.
        ``extra_manifest``: other manifest keys to record (versions)."""
        with ProjectLock(self.root, self.lock_timeout):
            return self._commit_locked(
                build,
                expected_revision,
                token,
                request_digest,
                frozenset(force),
                frozenset(release),
                dict(extra_manifest or {}),
            )

    def _commit_locked(
        self,
        build: Builder,
        expected_revision: int,
        token: str | None,
        request_digest: str,
        force: frozenset[str],
        release: frozenset[str],
        extra: dict[str, Any],
    ) -> dict[str, Any]:
        blocked = [r for r in self._recover_locked() if r["action"] == "blocked"]
        if blocked:
            raise ProjectError(
                "CONFLICT",
                "an interrupted change could not be finished because files changed meanwhile; "
                "inspect them, then discard the interrupted change (neutralino generate "
                "--discard-interrupted)",
                {"recovery": blocked},
            )
        if token is not None:
            for t in self._local()["tokens"]:
                if t.get("token") == token:
                    if t.get("request_digest") == request_digest:
                        return cast("dict[str, Any]", t["result"])
                    raise ProjectError(
                        "CONFLICT",
                        "this transaction id was already used for a different request",
                        {"transaction_id": token},
                    )
        manifest = self.manifest()
        if expected_revision != manifest["revision"]:
            raise ProjectError(
                "STALE_REVISION",
                f"the project is at revision {manifest['revision']}, "
                f"the request expected {expected_revision}; reload and apply it again",
                {"expected_revision": expected_revision, "current_revision": manifest["revision"]},
            )
        owned = cast("dict[str, str]", manifest["files"])
        unknown = sorted((force | release) - set(owned))
        if unknown:
            raise ProjectError(
                "NOT_FOUND", f"{unknown[0]} is not a generated file", {"path": unknown[0]}
            )
        # The builder reads owned files (the design), so all of them must be
        # unchanged, not only the ones it writes.
        found: dict[str, str | None] = {}
        for rel in sorted(owned):
            cur = file_digest(self.root, rel)
            found[rel] = cur
            if cur != owned[rel] and rel not in force and rel not in release:
                raise ProjectError(
                    "CONFLICT",
                    f"{rel} was changed outside the project (keep your edit: detach it; "
                    "or replace it: generate with --force for that file)",
                    {"path": rel, "expected": owned[rel], "actual": cur},
                )
        writes, result = build(manifest)
        starters: set[str] = set()
        for rel, data in list(writes.items()):
            check_rel(rel)
            if isinstance(data, Starter):
                if rel in owned:
                    raise ProjectError(
                        "CONFLICT", f"{rel} is a generated file, not a starter", {"path": rel}
                    )
                if file_digest(self.root, rel) is not None:
                    del writes[rel]  # the user's file: never overwritten
                    continue
                starters.add(rel)
                found[rel] = None
                continue
            if rel in release:
                raise ProjectError(
                    "CONFLICT", f"{rel} is detached and cannot be written", {"path": rel}
                )
            if rel not in owned:
                cur = file_digest(self.root, rel)
                if cur is not None:
                    raise ProjectError(
                        "CONFLICT",
                        f"{rel} exists and is not a generated file; it is never overwritten",
                        {"path": rel, "actual": cur},
                    )
                found[rel] = None
        new_rev = manifest["revision"] + 1
        result = {**result, "revision": new_rev}
        files = {k: v for k, v in owned.items() if k not in release}
        for rel, data in writes.items():
            if data is None:
                files.pop(rel, None)
            elif rel not in starters:
                files[rel] = sha256(data)
        new_manifest = {
            **manifest,
            **extra,
            "revision": new_rev,
            "files": dict(sorted(files.items())),
        }
        writes = {**writes, MANIFEST: dump_json(new_manifest)}
        found[MANIFEST] = file_digest(self.root, MANIFEST)

        txdir = self.root / TXN / uuid.uuid4().hex
        (txdir / "staged").mkdir(parents=True)
        (txdir / "backup").mkdir()
        entries: list[dict[str, Any]] = []
        for i, (rel, data) in enumerate(sorted(writes.items())):
            cur = found[rel]
            old = owned.get(rel) if rel != MANIFEST else cur
            e: dict[str, Any] = {
                "index": i,
                "path": rel,
                "old": cur,
                "new": None if data is None else sha256(data),
            }
            if rel in force and cur != old:
                e["forced"] = True
                e["found"] = cur
            if cur is not None:
                e["backup"] = f"backup/{i}"
                _write_durable(
                    txdir / e["backup"], read_regular(self.root.joinpath(*check_rel(rel).parts))
                )
            if data is not None:
                e["staged"] = f"staged/{i}"
                _write_durable(txdir / e["staged"], data)
            entries.append(e)
            if i == 0:
                _step("staged_partial")
        # The manifest is the commit point: it is applied last.
        entries.sort(key=lambda x: (x["path"] == MANIFEST, x["path"]))
        journal = {
            "schema": 1,
            "phase": "PREPARED",
            "token": token,
            "request_digest": request_digest,
            "result": result,
            "base_revision": manifest["revision"],
            "new_revision": new_rev,
            "entries": entries,
        }
        jpath = txdir / "journal.json"
        _write_durable(jpath, dump_json(journal))
        _step("prepared")
        journal["phase"] = "APPLYING"
        _write_durable(jpath, dump_json(journal))
        _step("applying")
        for n, e in enumerate(entries):
            if file_digest(self.root, e["path"]) != e["old"]:  # checked again right before
                # Roll back only what was applied (the manifest is unchanged);
                # the file someone else changed was never touched.
                journal["entries"] = entries[:n]
                _write_durable(jpath, dump_json(journal))
                self._recover_locked()
                raise ProjectError(
                    "CONFLICT", f"{e['path']} changed during the commit", {"path": e["path"]}
                )
            _place(self.root, e["path"], txdir / e["staged"] if e["new"] is not None else None)
            if n == 0:
                _step("applied_1")
            if e["path"] == MANIFEST:
                _step("published")
        journal["phase"] = "COMMITTED"
        _write_durable(jpath, dump_json(journal))
        _step("committed")
        if token is not None:
            self._record_token(journal)
        shutil.rmtree(txdir)
        return result

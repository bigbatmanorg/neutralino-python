"""F00-06 prototype: multi-file project commit with a durable journal and recovery.

Stdlib plus the SDK's own path guards (``neutralino.devtools._check_parents``,
``_check_target``, ``_read_regular``), so links, junctions and non-regular files
are refused exactly as ``neutralino init``/``skills export`` refuse them.

Layout below the project root::

    .neutralino/state.json          revision, managed file digests, idempotency tokens
    .neutralino/lock, lock.owner    see projlock.py
    .neutralino/txn/<id>/journal.json, staged/<n>, backup/<n>

Commit (under the project lock): recover leftovers, check idempotency token,
check expected revision, build the new files from the locked state, check every
target's digest against the state (external edit -> CONFLICT), stage new bytes
and back up old bytes (fsync), journal PREPARED, journal APPLYING, replace each
target (digest re-checked just before), publish state.json (the commit point,
written last), journal COMMITTED, delete the transaction directory.

Recovery: no journal -> discard staging. PREPARED, or APPLYING with the old
revision published -> roll back; APPLYING with the new revision published, or
COMMITTED -> roll forward. A file whose digest is neither the old nor the new
one was changed by someone else: it is never written, the conflict is reported
and the journal is kept (the project refuses commits until it is resolved).

Kill injection: ``NPTX_PAUSE_AT=<point>`` makes the writer print
``REACHED <point>`` on stdout and wait, so a parent can kill it there.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import sys
import time
import uuid
from collections.abc import Callable
from pathlib import Path, PurePosixPath
from typing import Any

from projlock import META_DIR, LockTimeout, ProjectLock

from neutralino.devtools import (  # pyright: ignore[reportPrivateUsage]
    _check_parents,
    _check_target,
    _read_regular,
)
from neutralino.errors import ValidationError

STATE = f"{META_DIR}/state.json"
TXN = f"{META_DIR}/txn"
MAX_TOKENS = 64
POINTS = (
    "staged_partial",
    "prepared",
    "applying",
    "applied_1",
    "applied_all",
    "published",
    "committed",
)

Writes = dict[str, bytes | None]
Builder = Callable[[dict[str, Any]], tuple[Writes, dict[str, Any]]]


class TxError(Exception):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def as_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pause(point: str) -> None:
    if os.environ.get("NPTX_PAUSE_AT") == point:
        sys.stdout.write(f"REACHED {point}\n")
        sys.stdout.flush()
        time.sleep(120)  # the parent kills us here; this bound only stops an orphan
        os._exit(99)


def _fsync_dir(path: Path) -> None:
    if sys.platform == "win32":
        return  # directories cannot be opened for fsync on Windows; rename is metadata-journaled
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


def _rel(rel: str) -> PurePosixPath:
    p = PurePosixPath(rel)
    if (
        not rel
        or "\\" in rel
        or p.is_absolute()
        or ":" in rel
        or any(part in ("", ".", "..") for part in rel.split("/"))
        or p.parts[0] == META_DIR
    ):
        raise TxError("PERMISSION_DENIED", f"path {rel!r} is outside the project", {"path": rel})
    return p


def digest(root: Path, rel: str) -> str | None:
    """SHA-256 of a project file (None if absent), refusing links and special files."""
    try:
        st = _check_target(root, _rel(rel))
    except ValidationError as e:
        raise TxError("PERMISSION_DENIED", str(e), {"path": rel}) from None
    if st is None:
        return None
    return sha256(_read_regular(root.joinpath(*_rel(rel).parts)))


def empty_state() -> dict[str, Any]:
    return {"schema": 1, "revision": 0, "files": {}, "tokens": []}


def read_state(root: Path) -> dict[str, Any]:
    try:
        return json.loads((root / STATE).read_bytes())
    except FileNotFoundError:
        return empty_state()


def _dump(obj: Any) -> bytes:
    return json.dumps(obj, indent=1, sort_keys=True).encode()


def _ensure_parents(root: Path, rel: PurePosixPath) -> None:
    _check_parents(root, rel)
    here = root
    for part in rel.parts[:-1]:
        here = here / part
        with contextlib.suppress(FileExistsError):
            here.mkdir()
    _check_parents(root, rel)


def _place(root: Path, rel: str, src: Path | None) -> None:
    """Make ``rel`` hold ``src`` (moved in) or disappear (``src`` None)."""
    p = _rel(rel)
    target = root.joinpath(*p.parts)
    if src is None:
        with contextlib.suppress(FileNotFoundError):
            target.unlink()
    else:
        _ensure_parents(root, p)
        src.replace(target)
    _fsync_dir(target.parent)


# ------------------------------------------------------------------ recovery
def _recover_one(root: Path, txdir: Path) -> dict[str, Any]:
    jpath = txdir / "journal.json"
    try:
        journal = json.loads(jpath.read_bytes())
    except (FileNotFoundError, ValueError):
        shutil.rmtree(txdir)  # died while staging: nothing was applied
        return {"txid": txdir.name, "phase": None, "action": "discarded_staging", "conflicts": []}
    phase = journal["phase"]
    state = read_state(root)
    if phase == "COMMITTED":
        shutil.rmtree(txdir)
        return {"txid": txdir.name, "phase": phase, "action": "cleaned", "conflicts": []}
    forward = phase == "APPLYING" and state["revision"] == journal["new_revision"]
    conflicts: list[dict[str, Any]] = []
    for e in journal["entries"]:
        cur = digest(root, e["path"])
        want, other = (e["new"], e["old"]) if forward else (e["old"], e["new"])
        if cur == want:
            continue
        if cur != other:
            conflicts.append({"path": e["path"], "expected": [e["old"], e["new"]], "actual": cur})
            continue
        if forward:
            src = txdir / e["staged"] if e["new"] is not None else None
        else:
            src = None
            if e["old"] is not None:  # copy: keep the backup until the journal is gone
                src = txdir / f"restore-{e['index']}"
                shutil.copyfile(txdir / e["backup"], src)
        if src is not None and sha256(src.read_bytes()) != want:
            conflicts.append({"path": e["path"], "expected": want, "actual": "staging damaged"})
            continue
        _place(root, e["path"], src)
    action = "rolled_forward" if forward else "rolled_back"
    if conflicts:
        journal["blocked"] = conflicts
        _write_durable(jpath, _dump(journal))
        return {"txid": txdir.name, "phase": phase, "action": "blocked", "conflicts": conflicts}
    shutil.rmtree(txdir)
    return {"txid": txdir.name, "phase": phase, "action": action, "conflicts": []}


def _recover_locked(root: Path) -> list[dict[str, Any]]:
    base = root / TXN
    if not base.is_dir():
        return []
    return [_recover_one(root, d) for d in sorted(base.iterdir()) if d.is_dir()]


def recover(root: Path, lock_timeout: float = 10.0) -> list[dict[str, Any]]:
    try:
        with ProjectLock(root, lock_timeout):
            return _recover_locked(root)
    except LockTimeout as e:
        raise TxError("TIMEOUT", str(e), {"owner": e.owner}) from None


# -------------------------------------------------------------------- commit
def commit(
    root: Path,
    *,
    expected_revision: int,
    token: str,
    request_digest: str,
    build: Builder,
    lock_timeout: float = 10.0,
) -> dict[str, Any]:
    try:
        with ProjectLock(root, lock_timeout):
            return _commit_locked(root, expected_revision, token, request_digest, build)
    except LockTimeout as e:
        raise TxError("TIMEOUT", str(e), {"owner": e.owner}) from None


def _commit_locked(
    root: Path, expected_revision: int, token: str, request_digest: str, build: Builder
) -> dict[str, Any]:
    blocked = [r for r in _recover_locked(root) if r["action"] == "blocked"]
    if blocked:
        raise TxError(
            "CONFLICT",
            "an interrupted transaction could not be recovered because files changed meanwhile",
            {"recovery": blocked},
        )
    state = read_state(root)
    for t in state["tokens"]:
        if t["token"] == token:
            if t["request_digest"] == request_digest:
                return t["result"]
            raise TxError(
                "CONFLICT",
                "transaction id was already used for a different request",
                {"transaction_id": token},
            )
    if expected_revision != state["revision"]:
        raise TxError(
            "STALE_REVISION",
            f"project is at revision {state['revision']}, request expected {expected_revision}",
            {"expected_revision": expected_revision, "current_revision": state["revision"]},
        )
    # The builder reads managed files (the design), so all of them must be
    # unchanged, not only the ones it will write.
    for rel in sorted(set(state["files"])):
        cur = digest(root, rel)
        if cur != state["files"][rel]:
            raise TxError(
                "CONFLICT",
                f"{rel} was changed outside the project service",
                {"path": rel, "expected": state["files"][rel], "actual": cur},
            )
    writes, result = build(state)
    for rel in writes:
        cur = digest(root, rel)
        if cur != state["files"].get(rel):
            raise TxError(
                "CONFLICT",
                f"{rel} was changed outside the project service",
                {"path": rel, "expected": state["files"].get(rel), "actual": cur},
            )
    new_rev = state["revision"] + 1
    result = {**result, "revision": new_rev}
    files = dict(state["files"])
    for rel, data in writes.items():
        if data is None:
            files.pop(rel, None)
        else:
            files[rel] = sha256(data)
    tokens = [
        *state["tokens"],
        {"token": token, "request_digest": request_digest, "result": result},
    ]
    new_state = {**state, "revision": new_rev, "files": files, "tokens": tokens[-MAX_TOKENS:]}

    txdir = root / TXN / uuid.uuid4().hex
    (txdir / "staged").mkdir(parents=True)
    (txdir / "backup").mkdir()
    entries: list[dict[str, Any]] = []
    for i, (rel, data) in enumerate(sorted(writes.items())):
        old = state["files"].get(rel)
        e = {"index": i, "path": rel, "old": old, "new": None if data is None else sha256(data)}
        if old is not None:
            e["backup"] = f"backup/{i}"
            _write_durable(txdir / e["backup"], _read_regular(root.joinpath(*_rel(rel).parts)))
        if data is not None:
            e["staged"] = f"staged/{i}"
            _write_durable(txdir / e["staged"], data)
        entries.append(e)
        if i == 0:
            _pause("staged_partial")
    journal = {
        "schema": 1,
        "phase": "PREPARED",
        "token": token,
        "base_revision": state["revision"],
        "new_revision": new_rev,
        "entries": entries,
    }
    jpath = txdir / "journal.json"
    _write_durable(jpath, _dump(journal))
    _pause("prepared")
    journal["phase"] = "APPLYING"
    _write_durable(jpath, _dump(journal))
    _pause("applying")
    for e in entries:
        if digest(root, e["path"]) != e["old"]:  # revalidate right before replacing
            _recover_locked(root)  # rolls back what was applied (state not published)
            raise TxError("CONFLICT", f"{e['path']} changed during the commit", {"path": e["path"]})
        _place(root, e["path"], txdir / e["staged"] if e["new"] is not None else None)
        if e["index"] == 0:
            _pause("applied_1")
    _pause("applied_all")
    _write_durable(root / STATE, _dump(new_state))  # commit point: revision published last
    _pause("published")
    journal["phase"] = "COMMITTED"
    _write_durable(jpath, _dump(journal))
    _pause("committed")
    shutil.rmtree(txdir)
    return result

"""F02-02: project transactions (spec 04): lock, journal, commit point,
recovery after a crash at every step, stale revisions, idempotency tokens,
external edits, force and detach."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import threading
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import project as txn
from neutralino.development.project import MANIFEST, Project, ProjectError, ProjectLock

POINTS = ("staged_partial", "prepared", "applying", "applied_1", "published", "committed")
FILES = ("design/project.json", "pkg/generated.py")


class Crash(BaseException):
    """Stops a commit at a step like a killed process: nothing below runs."""


def writer(label: str, extra: dict[str, bytes | None] | None = None) -> txn.Builder:
    def build(manifest: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        writes: txn.Writes = {rel: f"{rel}: {label}\n".encode() for rel in FILES}
        writes.update(extra or {})
        return writes, {"label": label, "base": manifest["revision"]}

    return build  # type: ignore[return-value]


def disk(root: Path) -> dict[str, bytes | None]:
    out: dict[str, bytes | None] = {}
    for rel in (*FILES, MANIFEST):
        p = root / rel
        out[rel] = p.read_bytes() if p.exists() else None
    return out


@pytest.fixture
def proj(tmp_path: Path) -> Project:
    p = Project(tmp_path / "app")
    p.root.mkdir()
    assert p.commit(writer("one"), expected_revision=0)["revision"] == 1
    return p


def test_first_commit_writes_files_and_manifest_last(proj: Project) -> None:
    m = proj.manifest()
    assert m["revision"] == 1 and m["schema"] == 1
    assert sorted(m["files"]) == sorted(FILES)
    for rel in FILES:
        assert m["files"][rel] == txn.sha256((proj.root / rel).read_bytes())
    assert proj.changed_files() == {} and proj.pending() == []
    assert not (proj.root / ".neutralino" / "lock.owner").exists()


def test_stale_revision_is_refused_without_writing(proj: Project) -> None:
    before = disk(proj.root)
    with pytest.raises(ProjectError) as e:
        proj.commit(writer("two"), expected_revision=0)
    assert e.value.code == "STALE_REVISION"
    assert e.value.details == {"expected_revision": 0, "current_revision": 1}
    assert disk(proj.root) == before


def test_a_token_replays_its_result_once(proj: Project) -> None:
    calls: list[int] = []

    def build(m: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        calls.append(m["revision"])
        return writer("two")(m)

    r1 = proj.commit(build, expected_revision=1, token="t1", request_digest="d")
    r2 = proj.commit(build, expected_revision=1, token="t1", request_digest="d")
    assert r1 == r2 == {"label": "two", "base": 1, "revision": 2}
    assert calls == [1] and proj.manifest()["revision"] == 2
    with pytest.raises(ProjectError) as e:
        proj.commit(build, expected_revision=2, token="t1", request_digest="other")
    assert e.value.code == "CONFLICT" and "different request" in e.value.message
    local = json.loads((proj.root / txn.LOCAL).read_text("utf-8"))
    assert [t["token"] for t in local["tokens"]] == ["t1"]


def test_token_record_is_bounded(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(txn, "MAX_TOKENS", 3)
    for i in range(5):
        proj.commit(writer(str(i)), expected_revision=1 + i, token=f"t{i}")
    local = json.loads((proj.root / txn.LOCAL).read_text("utf-8"))
    assert [t["token"] for t in local["tokens"]] == ["t2", "t3", "t4"]


def test_external_edit_is_a_conflict_unless_forced(proj: Project) -> None:
    edited = proj.root / FILES[1]
    edited.write_bytes(b"# mine\n")
    assert list(proj.changed_files()) == [FILES[1]]
    with pytest.raises(ProjectError) as e:
        proj.commit(writer("two"), expected_revision=1)
    assert e.value.code == "CONFLICT" and e.value.details["path"] == FILES[1]
    assert edited.read_bytes() == b"# mine\n" and proj.manifest()["revision"] == 1
    proj.commit(writer("two"), expected_revision=1, force=[FILES[1]])
    assert edited.read_bytes() == f"{FILES[1]}: two\n".encode()
    assert proj.changed_files() == {}


def test_detach_keeps_the_file_and_stops_owning_it(proj: Project) -> None:
    edited = proj.root / FILES[1]
    edited.write_bytes(b"# mine\n")

    def build(m: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        return {FILES[0]: b"design two\n"}, {}

    proj.commit(build, expected_revision=1, release=[FILES[1]])
    assert edited.read_bytes() == b"# mine\n"
    assert sorted(proj.manifest()["files"]) == [FILES[0]]
    with pytest.raises(ProjectError) as e:  # now a user file: never overwritten
        proj.commit(writer("three"), expected_revision=2)
    assert e.value.code == "CONFLICT" and "not a generated file" in e.value.message
    with pytest.raises(ProjectError) as e:
        proj.commit(writer("x"), expected_revision=2, release=[FILES[1]])
    assert e.value.code == "NOT_FOUND"


def test_starters_are_written_once_and_never_owned(proj: Project) -> None:
    def build(m: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        return {"pkg/functions.py": txn.Starter(b"def f(): ...\n")}, {}

    proj.commit(build, expected_revision=1)
    starter = proj.root / "pkg" / "functions.py"
    assert starter.read_bytes() == b"def f(): ...\n"
    assert "pkg/functions.py" not in proj.manifest()["files"]
    starter.write_bytes(b"# user code\n")
    proj.commit(build, expected_revision=2)
    assert starter.read_bytes() == b"# user code\n"

    def clash(m: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        return {FILES[0]: txn.Starter(b"x")}, {}

    with pytest.raises(ProjectError, match="not a starter"):
        proj.commit(clash, expected_revision=3)


def test_writing_a_released_path_is_refused(proj: Project) -> None:
    with pytest.raises(ProjectError, match="detached"):
        proj.commit(writer("two"), expected_revision=1, release=[FILES[1]])
    assert proj.manifest()["revision"] == 1


def test_deleting_an_owned_file(proj: Project) -> None:
    def build(m: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        return {FILES[1]: None}, {}

    proj.commit(build, expected_revision=1)
    assert not (proj.root / FILES[1]).exists()
    assert sorted(proj.manifest()["files"]) == [FILES[0]]


@pytest.mark.parametrize(
    "rel", ["../x", "/abs", "a\\b", "c:x", "a/./b", ".neutralino/local.json", ""]
)
def test_paths_outside_the_project_are_refused(proj: Project, rel: str) -> None:
    def build(m: dict[str, Any]) -> tuple[txn.Writes, dict[str, Any]]:
        return {rel: b"x"}, {}

    with pytest.raises(ProjectError) as e:
        proj.commit(build, expected_revision=1)
    assert e.value.code == "PERMISSION_DENIED"
    assert proj.pending() == [] and proj.manifest()["revision"] == 1


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_links_are_never_followed(proj: Project, tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (proj.root / "pkg" / "generated.py").unlink()
    (proj.root / "pkg" / "generated.py").symlink_to(outside / "f")
    with pytest.raises(ProjectError) as e:
        proj.commit(writer("two"), expected_revision=1, force=[FILES[1]])
    assert e.value.code == "PERMISSION_DENIED"
    assert list(outside.iterdir()) == []
    (proj.root / "pkg" / "generated.py").unlink()
    (proj.root / "pkg").rmdir()
    (proj.root / "pkg").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ProjectError):
        proj.commit(writer("two"), expected_revision=1, force=[FILES[1]])
    assert list(outside.iterdir()) == []


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_state_files_are_never_read_through_a_link(proj: Project, tmp_path: Path) -> None:
    # Review R10: the token cache and journals were read following links, so a
    # planted .neutralino/local.json link could replay a fake result.
    fake = tmp_path / "fake.json"
    record = {"token": "t9", "request_digest": "d", "result": {"label": "fake", "revision": 99}}
    fake.write_text(json.dumps({"schema": 1, "tokens": [record]}))
    local = proj.root / txn.LOCAL
    local.unlink(missing_ok=True)
    local.symlink_to(fake)
    r = proj.commit(writer("two"), expected_revision=1, token="t9", request_digest="d")
    assert r == {"label": "two", "base": 1, "revision": 2}
    assert json.loads(fake.read_text())["tokens"] == [record]  # the link target is untouched
    assert not local.is_symlink()
    # A linked journal is not trusted either: the interrupted staging is discarded.
    txdir = proj.root / txn.TXN / "x1"
    txdir.mkdir(parents=True)
    (txdir / "journal.json").symlink_to(fake)
    assert proj.recover() == [{"txid": "x1", "phase": None, "action": "discarded_staging"}]
    assert fake.exists()


def test_invalid_manifest_is_reported(proj: Project) -> None:
    (proj.root / MANIFEST).write_text("[]")
    with pytest.raises(ProjectError, match="not a valid manifest"):
        proj.manifest()


# ------------------------------------------------------------ crash matrix
def _crash_at(monkeypatch: pytest.MonkeyPatch, point: str) -> None:
    def step(p: str) -> None:
        if p == point:
            raise Crash(p)

    monkeypatch.setattr(txn, "_STEP", step)


@pytest.mark.parametrize("point", POINTS)
def test_crash_at_each_step_recovers_to_one_whole_revision(
    proj: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    old = disk(proj.root)
    ref = Project(tmp_path / "ref")
    ref.root.mkdir()
    ref.commit(writer("one"), expected_revision=0)
    ref.commit(writer("two"), expected_revision=1, token="tok")
    new = disk(ref.root)

    _crash_at(monkeypatch, point)
    with pytest.raises(Crash):
        proj.commit(writer("two"), expected_revision=1, token="tok")
    monkeypatch.setattr(txn, "_STEP", None)

    actions = [r["action"] for r in proj.recover()]
    after = disk(proj.root)
    assert after in (old, new), f"mixed state after recovery at {point}"
    want = "new" if point in ("published", "committed") else "old"
    assert after == (new if want == "new" else old)
    expected = {
        "staged_partial": ["discarded_staging"],
        "prepared": ["rolled_back"],
        "applying": ["rolled_back"],
        "applied_1": ["rolled_back"],
        "published": ["rolled_forward"],
        "committed": ["cleaned"],
    }[point]
    assert actions == expected and proj.pending() == []
    # The retry with the same token happens exactly once.
    r = proj.commit(writer("two"), expected_revision=1, token="tok")
    assert r["revision"] == 2 and proj.manifest()["revision"] == 2
    assert disk(proj.root) == new


@pytest.mark.parametrize("point", ["applied_1", "published"])
def test_recovery_never_overwrites_an_edit_made_after_the_crash(
    proj: Project, monkeypatch: pytest.MonkeyPatch, point: str
) -> None:
    _crash_at(monkeypatch, point)
    with pytest.raises(Crash):
        proj.commit(writer("two"), expected_revision=1)
    monkeypatch.setattr(txn, "_STEP", None)
    edited = proj.root / FILES[0]  # applied first in both cases
    edited.write_bytes(b"external\n")
    report = proj.recover()
    assert [r["action"] for r in report] == ["blocked"]
    assert report[0]["conflicts"][0]["path"] == FILES[0]
    assert edited.read_bytes() == b"external\n"
    with pytest.raises(ProjectError) as e:
        proj.commit(writer("three"), expected_revision=proj.manifest()["revision"])
    assert e.value.code == "CONFLICT" and "interrupted" in e.value.message
    assert edited.read_bytes() == b"external\n"
    assert len(proj.discard_blocked()) == 1 and proj.pending() == []
    assert edited.read_bytes() == b"external\n"
    assert FILES[0] in proj.changed_files()


def test_recovery_restores_a_forced_file(proj: Project, monkeypatch: pytest.MonkeyPatch) -> None:
    edited = proj.root / FILES[0]
    edited.write_bytes(b"mine\n")
    _crash_at(monkeypatch, "applied_1")
    with pytest.raises(Crash):
        proj.commit(writer("two"), expected_revision=1, force=[FILES[0]])
    monkeypatch.setattr(txn, "_STEP", None)
    assert edited.read_bytes() != b"mine\n"
    assert [r["action"] for r in proj.recover()] == ["rolled_back"]
    assert edited.read_bytes() == b"mine\n" and proj.manifest()["revision"] == 1


def test_a_concurrent_change_during_apply_rolls_back(
    proj: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = disk(proj.root)

    def step(p: str) -> None:
        if p == "applied_1":
            (proj.root / FILES[1]).write_bytes(b"racing editor\n")

    monkeypatch.setattr(txn, "_STEP", step)
    with pytest.raises(ProjectError, match="changed during the commit"):
        proj.commit(writer("two"), expected_revision=1)
    assert (proj.root / FILES[1]).read_bytes() == b"racing editor\n"
    assert (proj.root / FILES[0]).read_bytes() == old[FILES[0]]
    assert proj.manifest()["revision"] == 1 and proj.pending() == []


# ------------------------------------------------------------------- lock
def test_lock_excludes_other_holders_and_names_the_owner(tmp_path: Path) -> None:
    with ProjectLock(tmp_path):
        owner = json.loads((tmp_path / ".neutralino" / "lock.owner").read_text("utf-8"))
        assert owner["pid"] == os.getpid()
        with pytest.raises(ProjectError) as e:
            ProjectLock(tmp_path, timeout=0.05).acquire()
        assert e.value.code == "TIMEOUT" and f"pid {os.getpid()}" in e.value.message
    with ProjectLock(tmp_path, timeout=0.05):
        pass


def test_threads_serialize_and_exactly_one_wins_each_revision(proj: Project) -> None:
    results: list[str] = []

    def run(i: int) -> None:
        try:
            proj.commit(writer(f"w{i}"), expected_revision=1)
            results.append("ok")
        except ProjectError as e:
            results.append(e.code)

    threads = [threading.Thread(target=run, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert sorted(results) == ["STALE_REVISION"] * 5 + ["ok"]
    assert proj.manifest()["revision"] == 2 and proj.changed_files() == {}


CHILD = textwrap.dedent(
    """
    import sys, time
    from pathlib import Path
    from neutralino.development import project as txn
    root, point = Path(sys.argv[1]), sys.argv[2]
    def step(p):
        if p == point:
            print("REACHED", flush=True)
            time.sleep(120)
    txn._STEP = step
    def build(m):
        return {"design/project.json": b"killed\\n", "pkg/generated.py": b"killed\\n"}, {}
    txn.Project(root).commit(build, expected_revision=1)
    """
)


@pytest.mark.parametrize("point", ["applied_1", "published"])
def test_a_killed_process_releases_the_lock_and_recovers(proj: Project, point: str) -> None:
    proc = subprocess.Popen(
        [sys.executable, "-c", CHILD, str(proj.root), point],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        line = proc.stdout.readline()  # EOF if the child dies first
        assert line.strip() == "REACHED", proc.stderr.read() if proc.stderr else ""
    finally:
        proc.kill()  # SIGKILL / TerminateProcess
        proc.wait(timeout=30)
    report = Project(proj.root, lock_timeout=5).recover()
    forward = point == "published"
    assert [r["action"] for r in report] == ["rolled_forward" if forward else "rolled_back"]
    content = (proj.root / FILES[0]).read_bytes()
    assert content == (b"killed\n" if forward else f"{FILES[0]}: one\n".encode())
    assert proj.manifest()["revision"] == (2 if forward else 1)
    assert proj.changed_files() == {}

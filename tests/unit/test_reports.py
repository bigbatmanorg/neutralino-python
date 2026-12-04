"""Evidence-report honesty (spec 09: a capability not exercised is unverified).

A passing native test that only proves a route fires (under Xvfb, recording
stubs or a contained fixture) must not be reported as native-verified while a
manual checklist item covering the same capability is unverified, and an
acceptance test with unverified manual items must not make its requirements
"verified".
"""

from __future__ import annotations

import importlib.util
import json
import platform
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


coverage_report = _load("coverage_report")


def _entry(eid: str) -> dict[str, Any]:
    return {
        "id": eid,
        "category": "native",
        "status": "wrapped",
        "native_route": eid,
        "client_export": eid,
        "python": {"namespace": eid.split(".")[0], "name": "x"},
    }


def _result(eid: str, outcome: str = "passed", category: str = "native") -> dict[str, Any]:
    return {"nodeid": f"tests/x.py::t_{eid}", "category": category, "outcome": outcome,
            "covers": [eid]}  # fmt: skip


def test_manual_unverified_downgrades_native_pass() -> None:
    inv = {"entries": [_entry("window.maximize"), _entry("window.getTitle"),
                       _entry("os.showMessageBox"), _entry("window.print")]}  # fmt: skip
    manual = {
        "items": [
            {"id": "MC-STATE", "covers": ["window.maximize"], "status": "unverified"},
            {"id": "MC-BOX", "covers": ["os.showMessageBox"], "status": "verified"},
            {"id": "MC-PRINT", "covers": ["window.print"], "status": "unverified"},
        ]
    }
    run = {
        "recorded_at": "t",
        "exit_status": 0,
        "results": [
            _result("window.maximize"),
            _result("window.getTitle"),
            _result("os.showMessageBox"),
        ],
    }
    doc = coverage_report.build(inv, manual, run)
    verdicts = {e["id"]: e["verdict"] for e in doc["entries"]}
    assert verdicts == {
        "window.maximize": "native-route-exercised",
        "window.getTitle": "native-verified",
        "os.showMessageBox": "native-verified",
        "window.print": "manual-only",
    }
    assert doc["totals"]["native_category_entries_verified"] == 2
    assert doc["totals"]["native_category_entries_route_exercised"] == 1
    maximize = next(e for e in doc["entries"] if e["id"] == "window.maximize")
    assert maximize["manual_checks_unverified"] == ["MC-STATE"]
    assert set(doc["verdicts"]) >= set(verdicts.values())


def test_committed_coverage_has_no_manual_unverified_native_verified() -> None:
    cov = json.loads((REPO / "reports" / "api-coverage.json").read_text())
    manual = json.loads((REPO / "reports" / "manual-checklist.json").read_text())
    open_ids = {c for m in manual["items"] if m["status"] != "verified" for c in m["covers"]}
    over = [
        e["id"] for e in cov["entries"] if e["verdict"] == "native-verified" and e["id"] in open_ids
    ]
    assert over == []


def test_committed_traceability_keeps_manual_gated_requirements_partial() -> None:
    trace = json.loads((REPO / "reports" / "traceability.json").read_text())
    manual = json.loads((REPO / "reports" / "manual-checklist.json").read_text())
    if all(m["status"] == "verified" for m in manual["items"]):
        return
    assert trace["acceptance_tests"]["T09"]["status"] != "verified"
    for rid, req in trace["requirements"].items():
        if "T09" in req["acceptance_tests"]:
            assert not req["status"].startswith("verified"), rid


# ---------------------------------------------------------------- recorder
# EVIDENCE-3/7: what pytest-results.json says must follow from every phase.

PROBE = """
import pytest

@pytest.fixture
def broken_setup():
    raise RuntimeError("setup boom")

@pytest.fixture
def broken_teardown():
    yield
    raise RuntimeError("teardown boom")

def test_setup_error(broken_setup):
    pass

def test_teardown_error(broken_teardown):
    pass

@pytest.mark.xfail(reason="expected to fail")
def test_xpass():
    pass

@pytest.mark.xfail(reason="known bug")
def test_xfail():
    raise AssertionError("still broken")

def test_ok():
    pass

def test_fails():
    assert False

def test_skips():
    pytest.skip("not here")
"""


def _record_probe(
    tmp_path: Path, *args: str, probe_src: str = PROBE, **extra_env: str
) -> dict[str, Any]:
    import os
    import subprocess
    import sys

    probe = tmp_path / "test_probe.py"
    probe.write_text(probe_src)
    out = tmp_path / "results.json"
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env.update(
        NEUTRALINO_RECORD_RESULTS=str(out),
        NEUTRALINO_SKIP_NATIVE="1",
        PYTHONPATH=str(REPO),
        **extra_env,
    )
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tests.conftest",
         "-c", os.devnull, "--rootdir", str(tmp_path), *args, str(probe)],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=120, check=False,
    )  # fmt: skip
    assert out.exists(), proc.stdout + proc.stderr
    return json.loads(out.read_text())


def test_recorder_under_xdist_records_every_worker_once(tmp_path: Path) -> None:
    """Workers never write the file; the controller records every test."""
    doc = _record_probe(tmp_path, "-n", "3")
    got = {r["nodeid"].rsplit("::", 1)[1]: r["outcome"] for r in doc["results"]}
    assert got == {
        "test_setup_error": "error",
        "test_teardown_error": "error",
        "test_xpass": "xpassed",
        "test_xfail": "xfailed",
        "test_ok": "passed",
        "test_fails": "failed",
        "test_skips": "skipped",
    }
    assert doc["exit_status"] == 1


def test_recorder_merge_adds_a_second_run(tmp_path: Path) -> None:
    """The gate's serial pass merges into the parallel pass's file."""
    first = _record_probe(tmp_path, "-k", "test_ok")
    assert [r["outcome"] for r in first["results"]] == ["passed"] and first["exit_status"] == 0
    doc = _record_probe(tmp_path, "-k", "test_fails", NEUTRALINO_RECORD_MERGE="1")
    got = {r["nodeid"].rsplit("::", 1)[1]: r["outcome"] for r in doc["results"]}
    assert got == {"test_ok": "passed", "test_fails": "failed"}
    assert doc["exit_status"] == 1  # the worst of both runs
    assert len(doc["runs"]) == 2


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gate recorder records Linux runs (/proc, POSIX uid and signals, .venv/bin)",
)
def test_recorder_records_every_phase_and_run_metadata(tmp_path: Path) -> None:
    import sys

    doc = _record_probe(tmp_path)
    got = {r["nodeid"].rsplit("::", 1)[1]: r["outcome"] for r in doc["results"]}
    assert got == {
        "test_setup_error": "error",
        "test_teardown_error": "error",
        "test_xpass": "xpassed",
        "test_xfail": "xfailed",
        "test_ok": "passed",
        "test_fails": "failed",
        "test_skips": "skipped",
    }
    assert doc["exit_status"] == 1
    # EVIDENCE-7: the run says how and where it was made.
    assert "-c" in doc["command"] and any(a.endswith("test_probe.py") for a in doc["command"])
    assert doc["python"]["version"] == sys.version.split()[0]
    assert doc["platform"]["system"] == platform.system() and doc["platform"]["machine"]
    assert "git_commit" in doc and "recorded_at" in doc
    xfail = next(r for r in doc["results"] if r["nodeid"].endswith("test_xfail"))
    assert xfail["xfail_reason"] == "known bug"


@pytest.mark.parametrize(
    "phases,expected",
    [
        ([("setup", "failed", False)], "error"),
        ([("setup", "passed", False), ("call", "passed", False), ("teardown", "failed", False)],
         "error"),
        ([("setup", "passed", False), ("call", "passed", True), ("teardown", "passed", False)],
         "xpassed"),
        ([("setup", "passed", False), ("call", "skipped", True), ("teardown", "passed", False)],
         "xfailed"),
        ([("setup", "passed", False), ("call", "failed", False), ("teardown", "failed", False)],
         "error"),
        ([("setup", "skipped", False), ("teardown", "passed", False)], "skipped"),
        ([("setup", "passed", False), ("call", "passed", False), ("teardown", "passed", False)],
         "passed"),
        ([("setup", "passed", False)], "incomplete"),
    ],
)  # fmt: skip
def test_recorder_fold(phases: list[tuple[str, str, bool]], expected: str) -> None:
    from tests import conftest as recorder

    outcome: str | None = None
    for when, out, wasxfail in phases:
        outcome = recorder.fold_outcome(outcome, recorder.phase_outcome(when, out, wasxfail))
    assert recorder.final_outcome(outcome) == expected


# ----------------------------------------------------- coverage verdict rules
def test_coverage_counts_only_passed_as_evidence() -> None:
    ids = ["a.err", "a.xpass", "a.xfail", "a.skip", "a.incomplete", "a.ok"]
    inv = {"entries": [_entry(i) for i in ids]}
    run = {
        "recorded_at": "t",
        "exit_status": 0,
        "results": [
            _result("a.err", "error"),
            _result("a.xpass", "xpassed"),
            _result("a.xfail", "xfailed"),
            _result("a.skip", "skipped"),
            _result("a.incomplete", "incomplete"),
            _result("a.ok"),
        ],
    }
    doc = coverage_report.build(inv, {"items": []}, run)
    verdicts = {e["id"]: e["verdict"] for e in doc["entries"]}
    assert verdicts == {
        "a.err": "native-failing",
        "a.xpass": "native-failing",
        "a.xfail": "untested",
        "a.skip": "untested",
        "a.incomplete": "native-failing",
        "a.ok": "native-verified",
    }
    assert doc["run_valid"] is True


def test_coverage_nonzero_exit_status_yields_no_verified_verdict() -> None:
    inv = {"entries": [_entry("window.getTitle")]}
    run = {"recorded_at": "t", "exit_status": 1, "results": [_result("window.getTitle")]}
    doc = coverage_report.build(inv, {"items": []}, run)
    assert doc["run_valid"] is False
    assert [e["verdict"] for e in doc["entries"]] == ["native-unverified-run-invalid"]
    assert doc["totals"]["native_category_entries_verified"] == 0
    assert "native-unverified-run-invalid" in doc["verdicts"]


def test_coverage_route_only_marker_is_not_behaviour_evidence() -> None:
    inv = {"entries": [_entry("window.setBadge"), _entry("window.focus")]}
    badge = _result("window.setBadge")
    badge["route_only"] = {"window.setBadge": "Linux no-op upstream"}
    focus_route = _result("window.focus")
    focus_route["route_only"] = {"window.focus": "called only"}
    focus_behaviour = _result("window.focus")
    focus_behaviour["nodeid"] = "tests/x.py::test_focus_is_per_window"
    run = {"recorded_at": "t", "exit_status": 0,
           "results": [badge, focus_route, focus_behaviour]}  # fmt: skip
    doc = coverage_report.build(inv, {"items": []}, run)
    by = {e["id"]: e for e in doc["entries"]}
    assert by["window.setBadge"]["verdict"] == "native-route-exercised"
    assert by["window.setBadge"]["route_only_reasons"] == ["Linux no-op upstream"]
    assert by["window.focus"]["verdict"] == "native-verified"


# ---------------------------------------------------- traceability rules
build_reports = _load("build_reports")


def _rows(*pairs: tuple[str, str]) -> list[dict[str, Any]]:
    return [{"nodeid": n, "category": "native", "outcome": o, "covers": []} for n, o in pairs]


def test_status_for_only_passed_counts() -> None:
    results = _rows(
        ("tests/a.py::t1", "passed"),
        ("tests/a.py::t2", "passed"),
        ("tests/b.py::t1", "passed"),
        ("tests/b.py::t2", "error"),
        ("tests/c.py::t1", "xpassed"),
        ("tests/d.py::t1", "skipped"),
        ("tests/e.py::t1", "xfailed"),
        ("tests/e.py::t2", "passed"),
        ("tests/f.py::t1", "incomplete"),
    )
    sf = build_reports.status_for
    assert sf(["tests/a.py"], results)[0] == "verified"
    assert sf(["tests/b.py"], results)[0] == "failing"
    assert sf(["tests/c.py"], results)[0] == "failing"
    assert sf(["tests/f.py"], results)[0] == "failing"
    assert sf(["tests/d.py"], results)[0] == "unverified"
    assert sf(["tests/e.py"], results)[0] == "partial"
    assert sf(["tests/a.py", "tests/missing.py"], results)[0] == "partial"
    assert sf(["tests/a.py::t1"], results)[0] == "verified"
    assert sf(["tests/a.py::t"], results)[0] == "unverified"  # prefix must end at :: or [
    _status, rows = sf(["tests/b.py"], results)
    assert rows == [{"test": "tests/b.py", "passed": 1, "failed": 1, "skipped": 0,
                     "outcomes": {"error": 1, "passed": 1}}]  # fmt: skip


def _run(results: list[dict[str, Any]], exit_status: int = 0) -> dict[str, Any]:
    return {"recorded_at": "R", "exit_status": exit_status, "git_commit": "c1", "results": results}


def _coverage(**by_verdict: int) -> dict[str, Any]:
    return {"source_run": {"recorded_at": "R", "exit_status": 0},
            "totals": {"by_verdict": by_verdict}}  # fmt: skip


def test_t01_follows_api_coverage() -> None:
    run = _run(_rows(("tests/a.py::t", "passed")))
    ev = build_reports.evaluate_acceptance
    ok = ev("T01", ["tests/a.py"], run=run, coverage=_coverage(**{"native-verified": 3}),
            manual={"items": []}, off_suite=None)  # fmt: skip
    assert ok["status"] == "verified"
    gaps = ev("T01", ["tests/a.py"], run=run,
              coverage=_coverage(**{"native-verified": 3, "manual-only": 1,
                                    "native-route-exercised": 34}),
              manual={"items": []}, off_suite=None)  # fmt: skip
    assert gaps["status"] == "partial"
    assert gaps["coverage_gaps"] == {"manual-only": 1, "native-route-exercised": 34}
    stale = _coverage(**{"native-verified": 3})
    stale["source_run"]["recorded_at"] = "older"
    st = ev("T01", ["tests/a.py"], run=run, coverage=stale, manual={"items": []}, off_suite=None)
    assert st["status"] == "partial" and any("older" in n for n in st["notes"])
    missing = ev("T01", ["tests/a.py"], run=run, coverage=None, manual={"items": []},
                 off_suite=None)  # fmt: skip
    assert missing["status"] == "partial"


def test_t15_needs_recorded_off_suite_evidence() -> None:
    run = _run(_rows(("tests/a.py::t", "passed")))
    ev = build_reports.evaluate_acceptance
    none = ev("T15", ["tests/a.py"], run=run, coverage=None, manual={"items": []},
              off_suite=None)  # fmt: skip
    assert none["status"] == "partial"
    assert set(none["off_suite_missing"]) == set(build_reports.OFF_SUITE_REQUIRED["T15"])
    items = [
        {"id": f"OSE-{i}", "covers": [key], "command": f"cmd {i}", "date": "2026-12-03",
         "result": "passed", "commit": "c1"}
        for i, key in enumerate(build_reports.OFF_SUITE_REQUIRED["T15"])
    ]  # fmt: skip
    full = ev("T15", ["tests/a.py"], run=run, coverage=None, manual={"items": []},
              off_suite={"items": items})  # fmt: skip
    assert full["status"] == "verified"
    assert [i["command"] for i in full["off_suite_evidence"]] == [i["command"] for i in items]
    items[0]["result"] = "failed"
    failed = ev("T15", ["tests/a.py"], run=run, coverage=None, manual={"items": []},
                off_suite={"items": items})  # fmt: skip
    assert failed["status"] == "failing"


def test_t07_t08_need_named_evidence() -> None:
    ev = build_reports.evaluate_acceptance
    base = _rows(("tests/a.py::t", "passed"))
    t07 = ev("T07", ["tests/a.py"], run=_run(base), coverage=None, manual={"items": []},
             off_suite=None)  # fmt: skip
    assert t07["status"] == "partial"
    assert set(t07["evidence_missing"]) == {"credit cap", "bounded memory"}
    with_tests = _run(
        base
        + _rows(
            ("tests/unit/test_rpc.py::test_credit_cap_limits", "passed"),
            ("tests/unit/test_rpc.py::test_memory_bounded", "passed"),
        )
    )
    t07b = ev("T07", ["tests/a.py"], run=with_tests, coverage=None, manual={"items": []},
              off_suite=None)  # fmt: skip
    assert t07b["status"] == "verified" and t07b["evidence_missing"] == []
    t08 = ev("T08", ["tests/a.py"], run=_run(base), coverage=None, manual={"items": []},
             off_suite=None)  # fmt: skip
    assert t08["status"] == "partial" and t08["evidence_missing"] == ["focus asserted"]
    skipped_focus = _run(base + _rows(("tests/w.py::test_window_focus_is_per_window", "skipped")))
    t08b = ev("T08", ["tests/a.py"], run=skipped_focus, coverage=None, manual={"items": []},
              off_suite=None)  # fmt: skip
    assert t08b["status"] == "partial"


def test_nonzero_exit_status_means_nothing_verified() -> None:
    run = _run(_rows(("tests/a.py::t", "passed")), exit_status=1)
    st = build_reports.evaluate_acceptance(
        "T03", ["tests/a.py"], run=run, coverage=None, manual={"items": []}, off_suite=None
    )
    assert st["status"] == "unverified-run-invalid"
    reqs = build_reports.requirement_status(["unverified-run-invalid"], run_valid=False)
    assert reqs == "unverified-run-invalid"
    assert build_reports.requirement_status(["verified", "verified"], run_valid=True) == (
        "verified-linux-x86_64"
    )
    assert build_reports.requirement_status(["verified", "partial"], run_valid=True) == "partial"
    assert build_reports.requirement_status(["failing", "verified"], run_valid=True) == "failing"


def test_wayland_matrix_row_is_derived_from_the_smoke_file() -> None:
    row = build_reports.wayland_entry
    passing = {"recorded_at": "D", "exit_status": 0, "git_commit": "c1",
               "results": [{"nodeid": "w::t", "outcome": "passed"}]}  # fmt: skip
    ok = row(passing, main_commit="c1")
    assert ok["status"] == "verified-smoke" and ok["recorded_at"] == "D"
    assert ok["commit"] == "c1" and ok["stale"] is False
    stale = row(passing, main_commit="c2")
    assert stale["status"] == "stale-smoke" and stale["stale"] is True
    unknown = row({**passing, "git_commit": None}, main_commit="c1")
    assert unknown["stale"] is True
    failing = row({**passing, "exit_status": 1,
                   "results": [{"nodeid": "w::t", "outcome": "failed"}]}, main_commit="c1")  # fmt: skip
    assert failing["status"] == "failing"
    skipped = row({**passing, "results": [{"nodeid": "w::t", "outcome": "skipped"}]}, "c1")
    assert skipped["status"] == "unverified"
    assert row(None, main_commit="c1")["status"] == "unverified"


def test_py311_label_says_what_the_file_contains() -> None:
    py311 = {"recorded_at": "D", "exit_status": 0, "git_commit": "c0",
             "python": {"version": "3.11.9"},
             "results": _rows(("tests/unit/a.py::t", "passed"), ("tests/x.py::n", "skipped"))}  # fmt: skip
    py311["results"][0]["category"] = "unit"
    label = build_reports.py311_entry(py311, main_commit="c1")
    assert label["python"] == "3.11.9"
    assert label["by_category"] == {"native": {"skipped": 1}, "unit": {"passed": 1}}
    assert label["stale"] is True and label["recorded_at"] == "D"
    legacy = build_reports.py311_entry({"recorded_at": "D", "exit_status": 0, "results": []}, "c1")
    assert legacy["python"] == "not recorded" and legacy["stale"] is True
    assert build_reports.py311_entry(None, "c1") is None


# ------------------------------------------------------- harness hygiene
# EVIDENCE-1/2: stale sandboxes are removed only with proof of ownership; the
# leak detector reports only this session's processes, including grandchildren.
from tests.support import native  # noqa: E402


def _fake_proc(root: Path, pid: int, ppid: int, *, start: int = 100, uid: int | None = None,
               cmd: str = "sleep 30", environ: str = "", state: str = "S") -> None:  # fmt: skip
    import os

    d = root / str(pid)
    d.mkdir(parents=True)
    fields = [state, str(ppid), str(pid), str(pid)] + ["0"] * 15 + [str(start)] + ["0"] * 5
    (d / "stat").write_text(f"{pid} (na)me ) {' '.join(fields)}\n")
    (d / "cmdline").write_bytes(cmd.replace(" ", "\0").encode() + b"\0")
    (d / "environ").write_bytes(environ.replace(";", "\0").encode())
    real = os.getuid() if uid is None else uid
    (d / "status").write_text(f"Name:\tx\nUid:\t{real}\t{real}\t{real}\t{real}\n")


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gate recorder records Linux runs (/proc, POSIX uid and signals, .venv/bin)",
)
def test_proc_start_time_and_owner_record(tmp_path: Path) -> None:
    import os

    proc = tmp_path / "proc"
    _fake_proc(proc, 4242, 1, start=777)
    assert native.proc_start_time(4242, proc) == 777
    assert native.proc_start_time(4243, proc) is None
    d = tmp_path / "box"
    d.mkdir()
    native.write_owner(d)
    owner = json.loads((d / native.OWNER_FILE).read_text())
    assert owner["pid"] == os.getpid()
    assert owner["start"] == native.proc_start_time(os.getpid())


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gate recorder records Linux runs (/proc, POSIX uid and signals, .venv/bin)",
)
def test_sweep_removes_only_provably_stale_owned_dirs(tmp_path: Path) -> None:
    import os

    proc = tmp_path / "proc"
    _fake_proc(proc, 4242, 1, start=777)
    tmp = tmp_path / "tmp"
    tmp.mkdir()

    def box(name: str, owner: dict[str, int] | None) -> Path:
        d = tmp / name
        d.mkdir()
        (d / "payload").write_text("x")
        if owner is not None:
            (d / native.OWNER_FILE).write_text(json.dumps(owner))
        return d

    dead = box("neu-sdk-test-dead", {"pid": 999999, "start": 1})
    reused = box("neu-sdk-test-home-reused", {"pid": 4242, "start": 5})
    live = box("neu-sdk-test-live", {"pid": 4242, "start": 777})
    no_owner = box("neu-sdk-test-noowner", None)
    sdk = box("neutralino-py-dead", {"pid": 999999, "start": 1})
    other = box("unrelated-dead", {"pid": 999999, "start": 1})
    garbage = box("neu-sdk-test-garbage", None)
    (garbage / native.OWNER_FILE).write_text("not json")
    elsewhere = box("elsewhere", {"pid": 999999, "start": 1})
    (tmp / "neu-sdk-test-link").symlink_to(elsewhere)
    linked_owner = box("neu-sdk-test-linked-owner", None)
    (linked_owner / native.OWNER_FILE).symlink_to(dead / native.OWNER_FILE)

    assert native.sweep_stale_dirs(tmp, proc_root=proc, uid=os.getuid() + 1) == []
    removed = native.sweep_stale_dirs(tmp, proc_root=proc, uid=os.getuid())
    assert sorted(p.name for p in removed) == ["neu-sdk-test-dead", "neu-sdk-test-home-reused"]
    assert not dead.exists() and not reused.exists()
    for kept in (live, no_owner, sdk, other, garbage, elsewhere, linked_owner):
        assert (kept / "payload").exists(), kept
    assert (tmp / "neu-sdk-test-link").is_symlink()


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gate recorder records Linux runs (/proc, POSIX uid and signals, .venv/bin)",
)
def test_leak_scan_is_session_scoped(tmp_path: Path) -> None:
    import os

    me = os.getuid()
    marker = "/tmp/neu-sdk-test-home-mine"
    proc = tmp_path / "proc"
    _fake_proc(proc, 100, 1, cmd="python -m pytest")  # this pytest
    _fake_proc(proc, 101, 100, cmd="Xvfb -displayfd 7")  # our child, no marker
    _fake_proc(proc, 102, 101, cmd="/usr/lib/WebKitWebProcess 13 45")  # grandchild
    _fake_proc(proc, 103, 100, cmd="/venv/bin/python3 backend.py")  # python child: still ours
    _fake_proc(proc, 104, 100, cmd="sleep 1", state="Z")  # zombie: already dead
    _fake_proc(proc, 200, 1, cmd="/tmp/neu-sdk-test-x/neutralino --path=/tmp/neu-sdk-test-x",
               environ="HOME=/tmp/neu-sdk-test-home-other;PATH=/bin")  # other session  # fmt: skip
    _fake_proc(
        proc, 201, 1, cmd="sleep 30", environ=f"HOME={marker};PATH=/bin"
    )  # spawnProcess orphan
    _fake_proc(proc, 202, 1, cmd="sleep 30", environ=f"HOME={marker}", uid=me + 1)  # not our uid
    _fake_proc(
        proc, 250, 1, cmd="neutralino-linux_x64 --path=/tmp/pytest-of-u/x"
    )  # reparented runtime
    _fake_proc(proc, 251, 250, cmd="/usr/lib/WebKitNetworkProcess 7")
    _fake_proc(proc, 300, 1, cmd=f"neutralino --path={marker}/app")  # marker in argv
    # stdlib helpers of this interpreter (exit with it): not leaks when they
    # are our direct children; anything else running that code still is.
    tracker = "/venv/bin/python -B -c from multiprocessing.resource_tracker import main;main(13)"
    _fake_proc(proc, 105, 100, cmd=tracker)
    _fake_proc(proc, 106, 100, cmd="/venv/bin/python -c from multiprocessing.forkserver import "
               "main; main(5, 6, ['__main__'])")  # fmt: skip
    _fake_proc(proc, 107, 101, cmd=tracker)  # grandchild: not ours to excuse
    leaks = native.scan_leaks(proc, self_pid=100, uid=me, markers=[marker], root_pids=[250])
    assert sorted(pid for pid, _ in leaks) == [101, 102, 103, 107, 201, 250, 251, 300]
    # A plain run (no sandbox markers) sees only its own descendants.
    plain = native.scan_leaks(proc, self_pid=100, uid=me, markers=[])
    assert sorted(pid for pid, _ in plain) == [101, 102, 103, 107]
    assert dict(leaks)[102].startswith("/usr/lib/WebKitWebProcess")


def test_coverage_entry_not_supported_on_linux_is_at_most_route_exercised() -> None:
    badge = _entry("window.setBadge")
    badge["os"] = ["windows", "darwin"]  # silent no-op on Linux (window.cpp:1023-1024)
    title = _entry("window.getTitle")
    title["os"] = ["linux", "windows", "darwin", "freebsd"]
    no_os = _entry("window.show")  # older inventories without "os": no restriction
    inv = {"entries": [badge, title, no_os]}
    run = {
        "recorded_at": "t",
        "exit_status": 0,
        "results": [_result("window.setBadge"), _result("window.getTitle"), _result("window.show")],
    }
    doc = coverage_report.build(inv, {"items": []}, run)
    by = {e["id"]: e for e in doc["entries"]}
    assert by["window.setBadge"]["verdict"] == "native-route-exercised"
    assert by["window.setBadge"]["route_only_reasons"] == [
        "no-op on Linux (inventory os excludes linux)"
    ]
    assert by["window.getTitle"]["verdict"] == "native-verified"
    assert by["window.show"]["verdict"] == "native-verified"


SIGTERM_PROBE = """
import os, time
from pathlib import Path
import pytest

@pytest.fixture
def guarded():
    yield
    Path(os.environ["PROBE_DIR"], "finalizer-ran").write_text("yes")

def test_sleeps(guarded):
    Path(os.environ["PROBE_DIR"], "started").write_text("yes")
    time.sleep(60)
"""


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gate recorder records Linux runs (/proc, POSIX uid and signals, .venv/bin)",
)
def test_sigterm_runs_fixture_finalizers(tmp_path: Path) -> None:
    """EVIDENCE-1: a terminated pytest still stops runtimes/Xvfb in finalizers."""
    import os
    import signal
    import subprocess
    import sys
    import time

    probe = tmp_path / "test_sigterm_probe.py"
    probe.write_text(SIGTERM_PROBE)
    # The child must never write the outer run's result file (it would
    # overwrite reports/test-results/*.json mid-run).
    skip = (
        "PYTEST_ADDOPTS",
        "PYTEST_PLUGINS",
        "NEUTRALINO_RECORD_RESULTS",
        "NEUTRALINO_TEST_WAYLAND",
    )
    env = {k: v for k, v in os.environ.items() if k not in skip}
    env.update(PROBE_DIR=str(tmp_path), NEUTRALINO_SKIP_NATIVE="1", PYTHONPATH=str(REPO))
    proc = subprocess.Popen(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "tests.conftest",
         "-c", os.devnull, "--rootdir", str(tmp_path), str(probe)],
        cwd=REPO, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 60
        while not (tmp_path / "started").exists():
            assert proc.poll() is None and time.monotonic() < deadline, "probe did not start"
            time.sleep(0.05)
        proc.send_signal(signal.SIGTERM)
        proc.wait(30)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(10)
    assert (tmp_path / "finalizer-ran").read_text() == "yes"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the gate recorder records Linux runs (/proc, POSIX uid and signals, .venv/bin)",
)
def test_run_metadata_paths_carry_no_user_name(tmp_path: Path) -> None:
    from tests.conftest import redact_path

    repo = tmp_path / "home" / "alice" / "proj"
    home = str(tmp_path / "home" / "alice")
    assert redact_path(str(repo / ".venv" / "bin" / "pytest"), repo, home) == "./.venv/bin/pytest"
    assert redact_path(str(repo), repo, home) == "."
    assert redact_path(home + "/.cache/x", repo, home) == "~/.cache/x"
    assert redact_path("/usr/bin/python3", repo, home) == "/usr/bin/python3"
    assert redact_path("-q", repo, home) == "-q"
    assert "alice" not in redact_path(home + "/projX/y", repo, home)
    assert redact_path("/tmp/x-home-alice-y/venv/bin/python", repo, home) == (
        "/tmp/x-home-<user>-y/venv/bin/python"
    )

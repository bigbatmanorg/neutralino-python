"""Build evidence reports from a recorded pytest run.

    NEUTRALINO_RECORD_RESULTS=reports/test-results/pytest-results.json uv run pytest
    uv run python tools/coverage_report.py
    uv run python tools/build_reports.py

Writes reports/traceability.json, reports/platform-matrix.json,
reports/test-results/summary.json and docs/manual-checklist.md. A requirement
or acceptance test is "verified" only if every listed test exists in the run
and passed; skipped or missing tests make it "partial"/"unverified", and an
acceptance test with unverified manual checklist items (T09) is at most
"partial-manual-unverified", which leaves its requirements "partial".

Only the outcome ``passed`` counts; ``failed``, ``error``, ``xpassed`` and
``incomplete`` make a test failing, ``skipped``/``xfailed`` prove nothing. A
run with a non-zero exit status verifies nothing ("unverified-run-invalid").

Further evidence rules:

* T01 follows reports/api-coverage.json (built from the same run): any
  manual-only, route-exercised, failing or run-invalid entry makes it
  "partial" and the counts are listed.
* T07 and T08 need named evidence in the run (a passing credit-cap test and a
  bounded-memory test; a passing native test that asserts focus), see
  ``NAMED_EVIDENCE``.
* T15 needs off-suite evidence for what pytest does not do (artifact install,
  docs commands as written, licenses/notes), read from
  reports/off-suite-evidence.json::

      {"schema_version": 1, "items": [
        {"id": "OSE-1", "covers": ["artifact-install"],
         "command": "uv build && python -m venv /tmp/v && /tmp/v/bin/pip install dist/*.whl ...",
         "date": "2026-12-03T19:00+0100", "commit": "<git rev-parse HEAD>",
         "result": "passed", "evidence": "free text or a file path"}]}

  ``covers`` names keys of ``OFF_SUITE_REQUIRED``; ``result`` is "passed" or
  "failed". Without a passed item for every key T15 is "partial"; a failed
  item makes it "failing". The report cites every item used.
"""

from __future__ import annotations

import json
import platform
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
RESULTS = REPO / "reports" / "test-results" / "pytest-results.json"
WAYLAND = REPO / "reports" / "test-results" / "wayland-smoke.json"
PY311 = REPO / "reports" / "test-results" / "pytest-results-py311.json"
MANUAL_FILE = REPO / "reports" / "manual-checklist.json"
COVERAGE_FILE = REPO / "reports" / "api-coverage.json"
OFF_SUITE_FILE = REPO / "reports" / "off-suite-evidence.json"

PASSED = {"passed"}
FAILING = {"failed", "error", "xpassed", "incomplete"}

# Acceptance test -> evidence that must exist in the run as a passing test
# whose function name contains one of the patterns (and, if given, whose
# category is one of the listed ones).
NAMED_EVIDENCE: dict[str, list[tuple[str, tuple[str, ...], tuple[str, ...] | None]]] = {
    "T07": [
        ("credit cap", ("credit_cap", "credit_is_capped"), None),
        ("bounded memory", ("memory_bound", "bounded_memory"), None),
    ],
    "T08": [("focus asserted", ("focus",), ("native",))],
}
# Acceptance test -> off-suite claims that need a recorded passed item.
OFF_SUITE_REQUIRED: dict[str, list[str]] = {
    "T15": ["artifact-install", "docs-commands-as-written", "licenses-and-notes"],
}
# api-coverage verdicts that leave T01 partial.
COVERAGE_GAPS = (
    "manual-only",
    "native-route-exercised",
    "native-failing",
    "native-unverified-run-invalid",
)

# Requirement / acceptance test -> test node id prefixes (file or file::test).
TESTS: dict[str, list[str]] = {
    "T01": [
        "tests/unit/test_api_mapping.py",
        "tests/integration/test_api_native_core.py",
        "tests/integration/test_api_native_io.py",
        "tests/unit/test_inventory_tools.py",
    ],
    "T02": [
        "tests/integration/test_application_native.py",
        "tests/integration/test_transport_native.py",
        "tests/integration/test_extension_window_gate.py",
    ],
    "T03": [
        "tests/protocol/test_transport.py",
        "tests/unit/test_protocol.py",
        "tests/integration/test_transport_native.py::test_concurrent_calls_with_interleaved_native_events",
    ],
    "T04": [
        "tests/integration/test_api_native_io.py::test_filesystem_files_and_directories",
        "tests/integration/test_api_native_io.py::test_filesystem_watcher_events",
        "tests/integration/test_api_native_io.py::test_filesystem_file_streams",
        "tests/integration/test_api_native_io.py::test_os_processes",
        "tests/integration/test_api_native_io.py::test_filesystem_scope_enforced_for_backend",
    ],
    "T05": ["tests/unit/test_events.py", "tests/integration/test_events_native.py"],
    "T06": [
        "tests/e2e/test_rpc_page.py",
        "tests/e2e/test_example_react.py",
        "tests/frontend/test_node_companion.py",
        "tests/e2e/test_examples.py",
    ],
    "T07": [
        "tests/e2e/test_rpc_page.py::test_stream_10000_in_order_and_other_call_responsive",
        "tests/e2e/test_rpc_page.py::test_cancel_timeout_progress",
        "tests/unit/test_rpc.py::test_streaming_credit_order_and_terminal",
        "tests/unit/test_rpc.py::test_stream_backlog_bounded_by_credit",
    ],
    "T08": [
        "tests/integration/test_windows_native.py",
        "tests/integration/test_application_native.py::test_async_spec_example_two",
    ],
    "T09": [
        "tests/integration/test_api_native_core.py::test_window_state_routes",
        "tests/integration/test_api_native_io.py::test_clipboard_contained_in_xvfb",
        "tests/integration/test_api_native_io.py::test_os_desktop_helpers_fire_through_recording_stubs",
        "tests/integration/test_api_native_io.py::test_os_set_tray_contained",
        "tests/integration/test_api_native_core.py::test_window_snapshot_writes_png",
        "tests/integration/test_api_native_core.py::test_computer_input_simulation_contained_in_xvfb",
    ],
    "T10": [
        "tests/unit/test_runtime_install.py",
        "tests/unit/test_cli.py",
        "tests/integration/test_tooling_native.py::test_built_app_runs_offline_without_node",
    ],
    "T11": [
        "tests/unit/test_protocol.py::TestCredentials",
        "tests/protocol/test_transport.py::test_token_not_in_repr_or_logs",
        "tests/integration/test_transport_native.py::test_wrong_connect_token_rejected_by_runtime",
        "tests/integration/test_transport_native.py::test_auth_file_private_and_parsed",
        "tests/integration/test_api_native_core.py::test_permission_lists_apply_to_python_backend",
        "tests/unit/test_rpc.py::test_invalid_fixtures",
        "tests/unit/test_rpc.py::test_wrong_session_recipient_and_duplicates_ignored",
        "tests/unit/test_runtime_install.py::test_malicious_archives_rejected",
        "tests/integration/test_application_native.py::test_startup_failures_clean_up",
    ],
    "T12": [
        "tests/unit/test_rpc.py::test_long_sync_call_does_not_block_second_call",
        "tests/unit/test_rpc.py::test_cancel_async_and_sync_handlers",
        "tests/unit/test_rpc.py::test_shutdown_reports_uncooperative_sync_handler",
        "tests/integration/test_events_native.py::test_sync_client_blocking_handlers",
        "tests/integration/test_events_native.py::test_sync_client_refuses_running_loop_thread",
    ],
    "T13": [
        "tests/integration/test_api_native_io.py::test_updater_with_loopback_manifest",
        "tests/integration/test_api_native_io.py::test_resources_directory_mode",
        "tests/integration/test_api_native_io.py::test_net_against_loopback",
        "tests/integration/test_resources_bundle_native.py",
    ],
    "T14": [
        "tests/integration/test_tooling_native.py::test_hot_restart_invalidates_generation_and_settles_calls",
        "tests/integration/test_tooling_native.py::test_watch_reloads_frontend_and_restarts_backend",
    ],
    "T15": [
        "tests/e2e/test_examples.py",
        "tests/e2e/test_example_explorer.py",
        "tests/unit/test_cli.py::test_build_layout",
    ],
}
REQUIREMENTS: dict[str, dict[str, Any]] = {
    "R01": {
        "tests": ["T10", "T15"],
        "text": "installable SDK, docs, reproducible build, pinned baseline",
    },
    "R02": {
        "tests": ["T01"],
        "text": "every native endpoint and client method inventoried, mapped, tested",
    },
    "R03": {
        "tests": ["T03", "T02"],
        "text": "direct authenticated IPC, raw call, upstream errors preserved",
    },
    "R04": {"tests": ["T02"], "text": "both startup modes, safe bootstrap, readiness, shutdown"},
    "R05": {
        "tests": ["T01", "T04"],
        "text": "typed wrappers, options, binary codecs, config passthrough",
    },
    "R06": {
        "tests": ["T05", "T04"],
        "text": "events: subscribe/once/dispatch/broadcast, bounded queues",
    },
    "R07": {"tests": ["T06"], "text": "bidirectional RPC, discovery, handshake, notify, errors"},
    "R08": {"tests": ["T07", "T12"], "text": "streaming, progress, cancellation, backpressure"},
    "R09": {"tests": ["T08"], "text": "multi-window process isolation and independent shutdown"},
    "R10": {
        "tests": ["T10", "T14"],
        "text": "runtime acquisition, offline, doctor, scaffold, build, reload",
    },
    "R11": {"tests": ["T06"], "text": "JS companion ESM + d.ts, plain HTML and compiled React"},
    "R12": {"tests": ["T11"], "text": "safe defaults, local IPC, no eval, allowlist, redaction"},
    "R13": {
        "tests": ["T01", "T09"],
        "text": "real runtime verification, fault tests, manual gates, matrix",
    },
    "R14": {"tests": ["T15"], "text": "examples, API Explorer, docs, CI drift guard"},
    "R15": {
        "tests": ["T04", "T13", "T09"],
        "text": "lifecycle, resources, dialogs, streams, watchers, updater",
    },
    "R16": {"tests": ["T12"], "text": "async/sync semantics, conversion, cancellation"},
}


def status_for(
    prefixes: list[str], results: list[dict[str, Any]]
) -> tuple[str, list[dict[str, Any]]]:
    rows = []
    states = []
    for pre in prefixes:
        hits = [
            r
            for r in results
            if r["nodeid"] == pre
            or (
                r["nodeid"].startswith(pre)
                and (len(r["nodeid"]) == len(pre) or r["nodeid"][len(pre)] in ":[")
            )
        ]
        if not hits:
            rows.append({"test": pre, "outcome": "missing"})
            states.append("missing")
            continue
        c = Counter(h["outcome"] for h in hits)
        passed = sum(n for o, n in c.items() if o in PASSED)
        failing = sum(n for o, n in c.items() if o in FAILING)
        not_run = sum(c.values()) - passed - failing
        rows.append(
            {
                "test": pre,
                "passed": passed,
                "failed": failing,
                "skipped": not_run,
                "outcomes": dict(sorted(c.items())),
            }
        )
        states.append(
            "failed" if failing else "skipped" if not passed else "partial" if not_run else "passed"
        )
    if "failed" in states:
        return "failing", rows
    if all(s == "passed" for s in states):
        return "verified", rows
    if any(s in ("passed", "partial") for s in states):
        return "partial", rows
    return "unverified", rows


def evaluate_acceptance(
    tid: str,
    prefixes: list[str],
    *,
    run: dict[str, Any],
    coverage: dict[str, Any] | None,
    manual: dict[str, Any],
    off_suite: dict[str, Any] | None,
) -> dict[str, Any]:
    """Status and evidence of one acceptance test (see the module docstring)."""
    results = run["results"]
    st, rows = status_for(prefixes, results)
    notes: list[str] = []
    out: dict[str, Any] = {}
    gap = False
    failing = False
    if tid == "T01":
        if coverage is None:
            notes.append("reports/api-coverage.json missing: run tools/coverage_report.py")
            gap = True
        else:
            src = coverage.get("source_run", {}).get("recorded_at")
            if src != run["recorded_at"]:
                notes.append(
                    f"api-coverage.json was built from run {src}, not {run['recorded_at']}"
                )
                gap = True
            by = coverage.get("totals", {}).get("by_verdict", {})
            gaps = {k: by[k] for k in COVERAGE_GAPS if by.get(k)}
            out["coverage_gaps"] = gaps
            if gaps:
                notes.append(
                    "inventory entries without verified behaviour: "
                    + ", ".join(f"{k} {v}" for k, v in gaps.items())
                )
                gap = True
    if tid in NAMED_EVIDENCE:
        missing: list[str] = []
        for label, patterns, categories in NAMED_EVIDENCE[tid]:
            hits = [
                r
                for r in results
                if any(p in r["nodeid"].rsplit("::", 1)[-1] for p in patterns)
                and (categories is None or r.get("category") in categories)
            ]
            ok = [r for r in hits if r["outcome"] in PASSED]
            if any(r["outcome"] in FAILING for r in hits):
                failing = True
            if ok:
                rows.extend({"test": r["nodeid"], "evidence_for": label} for r in ok)
            else:
                missing.append(label)
        out["evidence_missing"] = missing
        if missing:
            notes.append("no passing test for: " + ", ".join(missing))
            gap = True
    if tid in OFF_SUITE_REQUIRED:
        items = list((off_suite or {}).get("items", []))
        used: list[dict[str, Any]] = []
        missing_keys: list[str] = []
        for key in OFF_SUITE_REQUIRED[tid]:
            mine = [i for i in items if key in i.get("covers", [])]
            used.extend(i for i in mine if i not in used)
            if any(i.get("result") != "passed" for i in mine):
                failing = True
            if not any(i.get("result") == "passed" for i in mine):
                missing_keys.append(key)
        out["off_suite_evidence"] = [
            {k: i.get(k) for k in ("id", "covers", "command", "date", "commit", "result")}
            for i in used
        ]
        out["off_suite_missing"] = missing_keys
        for i in used:
            if i.get("commit") and run.get("git_commit") and i["commit"] != run["git_commit"]:
                notes.append(f"{i.get('id')} was recorded at commit {i['commit']}")
        if missing_keys:
            notes.append(
                "no recorded off-suite evidence (reports/off-suite-evidence.json) for: "
                + ", ".join(missing_keys)
            )
            gap = True
    manual_items = list(manual["items"]) if tid == "T09" else []
    open_items = [m["id"] for m in manual_items if m["status"] != "verified"]
    if failing:
        st = "failing"
    if st == "verified" and open_items:
        # The automated part only proves the routes fire under Xvfb/stubs;
        # the GUI behaviour is the manual part (spec 09: not exercised =
        # unverified), so the acceptance test is not verified.
        st = "partial-manual-unverified"
    elif st == "verified" and gap:
        st = "partial"
    if st == "verified" and run["exit_status"] != 0:
        st = "unverified-run-invalid"
        notes.append(f"recorded run exit status {run['exit_status']}")
    return {
        "status": st,
        "tests": rows,
        "manual_checks": [m["id"] for m in manual_items],
        "manual_checks_unverified": open_items,
        **out,
        "notes": notes,
    }


def requirement_status(statuses: list[str], run_valid: bool) -> str:
    if any(s == "failing" for s in statuses):
        return "failing"
    if not run_valid:
        return "unverified-run-invalid"
    if all(s == "verified" for s in statuses):
        return "verified-linux-x86_64"
    return "partial"


def _commit_stale(commit: str | None, main_commit: str | None) -> tuple[bool, str | None]:
    if commit is None:
        return True, "the file records no git commit"
    if main_commit is None:
        return True, "the main run records no git commit"
    if commit != main_commit:
        return True, f"recorded at commit {commit}, main run at {main_commit}"
    return False, None


def wayland_entry(w: dict[str, Any] | None, main_commit: str | None) -> dict[str, Any]:
    """Platform-matrix row of the live Wayland smoke, derived from its result file."""
    row: dict[str, Any] = {
        "platform": "linux-x86_64",
        "session": "KDE Plasma Wayland (live)",
        "evidence": "reports/test-results/wayland-smoke.json",
        "scope": "launch, title, RPC round trip, second window, clean exit",
    }
    if w is None:
        return {**row, "status": "unverified", "reason": "no wayland-smoke.json recorded"}
    outcomes = [r["outcome"] for r in w.get("results", [])]
    if w.get("exit_status") != 0 or any(o in FAILING for o in outcomes):
        status = "failing"
    elif not outcomes or not all(o in PASSED for o in outcomes):
        status = "unverified"
    else:
        status = "verified-smoke"
    stale, why = _commit_stale(w.get("git_commit"), main_commit)
    if status == "verified-smoke" and stale:
        status = "stale-smoke"
    return {
        **row,
        "status": status,
        "recorded_at": w.get("recorded_at"),
        "commit": w.get("git_commit"),
        "outcomes": dict(sorted(Counter(outcomes).items())),
        "stale": stale,
        "stale_reason": why,
    }


def py311_entry(doc: dict[str, Any] | None, main_commit: str | None) -> dict[str, Any] | None:
    """What the recorded 3.11 run file actually contains."""
    if doc is None:
        return None
    by: dict[str, dict[str, int]] = {}
    for (cat, outcome), n in sorted(
        Counter((r.get("category", "?"), r["outcome"]) for r in doc["results"]).items()
    ):
        by.setdefault(cat, {})[outcome] = n
    stale, why = _commit_stale(doc.get("git_commit"), main_commit)
    return {
        "python": (doc.get("python") or {}).get("version") or "not recorded",
        "evidence": "reports/test-results/pytest-results-py311.json",
        "recorded_at": doc.get("recorded_at"),
        "exit_status": doc.get("exit_status"),
        "commit": doc.get("git_commit"),
        "tests": len(doc["results"]),
        "by_category": by,
        "stale": stale,
        "stale_reason": why,
    }


def _load(path: Path) -> dict[str, Any] | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def main() -> int:
    RUN = json.loads(RESULTS.read_text(encoding="utf-8"))
    MANUAL = json.loads(MANUAL_FILE.read_text(encoding="utf-8"))
    coverage = _load(COVERAGE_FILE)
    off_suite = _load(OFF_SUITE_FILE)
    run_valid = RUN["exit_status"] == 0
    main_commit = RUN.get("git_commit")
    acceptance = {
        tid: evaluate_acceptance(
            tid, prefixes, run=RUN, coverage=coverage, manual=MANUAL, off_suite=off_suite
        )
        for tid, prefixes in TESTS.items()
    }
    reqs = {}
    for rid, info in REQUIREMENTS.items():
        status = requirement_status([acceptance[t]["status"] for t in info["tests"]], run_valid)
        reqs[rid] = {
            "requirement": info["text"],
            "acceptance_tests": info["tests"],
            "status": status,
        }
    trace = {
        "schema_version": 1,
        "source_run": RUN["recorded_at"],
        "run_exit_status": RUN["exit_status"],
        "run_valid": run_valid,
        "run_commit": main_commit,
        "run_command": RUN.get("command"),
        "platform": "linux-x86_64",
        "requirements": reqs,
        "acceptance_tests": acceptance,
    }
    (REPO / "reports" / "traceability.json").write_text(
        json.dumps(trace, indent=1) + "\n", encoding="utf-8", newline="\n"
    )

    cats = Counter((r["category"], r["outcome"]) for r in RUN["results"])
    summary: dict[str, Any] = {
        "recorded_at": RUN["recorded_at"],
        "exit_status": RUN["exit_status"],
        "command": RUN.get("command"),
        "git_commit": main_commit,
        "git_dirty": RUN.get("git_dirty"),
        "python": (RUN.get("python") or {}).get("version") or "not recorded",
        "platform": RUN.get("platform"),
        "by_category": {},
    }
    for (cat, outcome), n in sorted(cats.items()):
        summary["by_category"].setdefault(cat, {})[outcome] = n
    summary["skips"] = [
        {"test": r["nodeid"], "reason": r["skip_reason"]}
        for r in RUN["results"]
        if r["outcome"] == "skipped"
    ]
    wayland = _load(WAYLAND)
    if wayland is not None:
        summary["live_wayland"] = {
            "recorded_at": wayland["recorded_at"],
            "git_commit": wayland.get("git_commit"),
            "results": [(r["nodeid"], r["outcome"]) for r in wayland["results"]],
        }
    (REPO / "reports" / "test-results" / "summary.json").write_text(
        json.dumps(summary, indent=1) + "\n", encoding="utf-8", newline="\n"
    )

    webkit = RUN.get("webkitgtk") or (
        "not recorded by the run; at report time: "
        + subprocess.run(
            ["sh", "-c", "dpkg-query -W -f '${Version}' libwebkit2gtk-4.1-0"],
            capture_output=True,
            text=True,
            check=False,
        ).stdout.strip()
    )
    run_platform = RUN.get("platform") or {}
    py311 = py311_entry(_load(PY311), main_commit)
    blocked_cmd = (
        "uv sync --locked && uv run neutralino runtime install && "
        "uv run neutralino doctor --smoke && uv run pytest -q -rs"
    )
    matrix = {
        "schema_version": 1,
        "runtime": "6.11.0",
        "entries": [
            wayland_entry(wayland, main_commit),
            {
                "platform": "linux-x86_64",
                "session": "Xvfb (X11, GDK_BACKEND=x11)",
                "status": "verified" if run_valid else "failing",
                "evidence": "reports/test-results/pytest-results.json",
                "recorded_at": RUN["recorded_at"],
                "commit": main_commit,
                "git_dirty": RUN.get("git_dirty"),
                "command": RUN.get("command"),
                "os": (
                    f"{run_platform['system']} {run_platform['release']}"
                    if run_platform
                    else f"not recorded by the run; at report time: "
                    f"{platform.system()} {platform.release()}"
                ),
                "webkitgtk": webkit,
                "python": (RUN.get("python") or {}).get("version") or "not recorded",
                "python_3_11": py311,
                "note": "Xvfb proves the X11 code path, not a real X11 desktop session",
            },
            {
                "platform": "linux-x86_64",
                "session": "real X11 desktop",
                "status": "BLOCKED",
                "reason": "no X11 desktop session on this machine",
                "commands": [
                    "(in an X11 session) " + blocked_cmd,
                    "then run docs/manual-checklist.md",
                ],
            },
            {
                "platform": "linux-aarch64",
                "status": "BLOCKED",
                "reason": "no arm64 machine available; official binary neutralino-linux_arm64 exists",
                "commands": [blocked_cmd],
            },
            {
                "platform": "windows-amd64 (Windows 11, Server 2022 Desktop Experience)",
                "status": "BLOCKED",
                "reason": "no Windows machine/VM available here",
                "commands": [
                    "winget install astral-sh.uv",
                    "uv sync --locked",
                    "uv run neutralino runtime install",
                    "uv run neutralino doctor --smoke",
                    "set NEUTRALINO_SKIP_NATIVE=1 && uv run pytest -q -rs",
                    "uv run python examples\\hello_world\\app.py  (then docs/manual-checklist.md)",
                ],
                "unverified_code_paths": [
                    "icacls user-only ACL",
                    "directory junctions",
                    "CREATE_NEW_PROCESS_GROUP + app.exit shutdown",
                    "msvcrt file lock",
                    "run.bat launcher",
                ],
            },
            {
                "platform": "darwin-arm64 / darwin-x86_64",
                "status": "BLOCKED",
                "reason": "no macOS machine available here",
                "commands": [
                    blocked_cmd.replace("pytest -q -rs", "pytest -q -rs -m 'not native'"),
                    "uv run python examples/hello_world/app.py",
                ],
            },
            {
                "platform": "windows-arm64",
                "status": "UNSUPPORTED",
                "reason": "no official v6.11.0 binary",
            },
        ],
    }
    (REPO / "reports" / "platform-matrix.json").write_text(
        json.dumps(matrix, indent=1) + "\n", encoding="utf-8", newline="\n"
    )

    lines = [
        "# Manual GUI checklist",
        "",
        "Generated from `reports/manual-checklist.json` by `tools/build_reports.py`. "
        "Every item is UNVERIFIED until someone runs it and records the result in the "
        "JSON file (`status`, `observed`, `date`, `evidence`).",
        "",
    ]
    for item in MANUAL["items"]:
        lines += [
            f"## {item['id']} ({item['status']})",
            "",
            f"Covers: {', '.join(item['covers'] or item.get('events', []))}  ",
            f"Platforms: {', '.join(item['platforms'])}",
            "",
            "Steps:",
            "",
        ]
        lines += [f"{i}. {s}" for i, s in enumerate(item["steps"], 1)]
        lines += ["", f"Expected: {item['expected']}", ""]
    (REPO / "docs" / "manual-checklist.md").write_text(
        "\n".join(lines), encoding="utf-8", newline="\n"
    )
    print(json.dumps({k: v["status"] for k, v in reqs.items()}, indent=1))
    print(json.dumps({k: v["status"] for k, v in acceptance.items()}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

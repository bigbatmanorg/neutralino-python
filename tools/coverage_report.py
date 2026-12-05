"""Build reports/api-coverage.json from the inventory, recorded test results
and the manual checklist.

Record results first:
    NEUTRALINO_RECORD_RESULTS=reports/test-results/pytest-results.json uv run pytest
Then:
    uv run python tools/coverage_report.py

A capability is "native-verified" only if a test marked ``native`` that
covers it passed in the recorded run and every manual checklist item that
covers it is verified. When a native test passed but a covering manual item
is still unverified the verdict is "native-route-exercised": the route fired
on the real runtime (under Xvfb, recording stubs or a contained fixture) but
its user-visible behaviour is not verified (spec 09: a capability not
exercised is unverified). The same holds when every passing native test lists
the id in its ``route_only`` marker (the test only shows the route answers,
e.g. a Linux no-op like window.setBadge), and for every entry whose inventory
``os`` list excludes linux (the recorded run is Linux). Mapping tests alone give
"mapping-only".

Only the outcome ``passed`` is evidence. ``failed``, ``error`` (setup or
teardown), ``xpassed`` and ``incomplete`` make a covering test failing;
``skipped`` and ``xfailed`` prove nothing. A run whose recorded exit status is
not 0 is invalid: no entry is "native-verified" from it.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
INV = json.loads((REPO / "contracts" / "api-inventory.json").read_text(encoding="utf-8"))
MANUAL = json.loads((REPO / "reports" / "manual-checklist.json").read_text(encoding="utf-8"))
RESULTS = REPO / "reports" / "test-results" / "pytest-results.json"
OUT = REPO / "reports" / "api-coverage.json"

PASSED = {"passed"}
LINUX_EXCLUDED = "no-op on Linux (inventory os excludes linux)"
FAILING = {"failed", "error", "xpassed", "incomplete"}

VERDICTS = {
    "native-verified": "a native test passed and every covering manual check is verified",
    "native-route-exercised": "a native test passed (route fires under Xvfb, recording stubs or "
    "a contained fixture) but a covering manual check is unverified, or every passing test "
    "marks it route_only: behaviour unverified",
    "native-unverified-run-invalid": "a native test passed, but the recorded run exited "
    "non-zero, so nothing from it counts as verified",
    "native-failing": "a covering native test failed, errored, unexpectedly passed (xpass) "
    "or did not finish",
    "sdk-equivalent-tested": "documented SDK equivalent with passing non-native tests",
    "sdk-equivalent": "documented SDK equivalent without tests",
    "manual-only": "only a manual check covers it",
    "mapping-only": "only mapping/unit tests cover it",
    "untested": "nothing covers it",
    "js-only": "browser-only, not callable from Python",
}


def build(inv: dict[str, Any], manual: dict[str, Any], run: dict[str, Any]) -> dict[str, Any]:
    """The coverage document for an inventory, manual checklist and recorded run."""
    run_valid = run["exit_status"] == 0
    by_id: dict[str, list[dict[str, Any]]] = {}
    for r in run["results"]:
        for cid in r["covers"]:
            by_id.setdefault(cid, []).append(r)
    manual_by_id: dict[str, list[str]] = {}
    manual_open: dict[str, list[str]] = {}
    for item in manual["items"]:
        for cid in item["covers"]:
            manual_by_id.setdefault(cid, []).append(item["id"])
            if item["status"] != "verified":
                manual_open.setdefault(cid, []).append(item["id"])
    mapping_nodes = {
        r["nodeid"]
        for r in run["results"]
        if "test_api_mapping" in r["nodeid"] and r["outcome"] == "passed"
    }
    entries = []
    unknown = sorted(set(by_id) - {e["id"] for e in inv["entries"]})
    for e in inv["entries"]:
        tests = by_id.get(e["id"], [])
        native = [t for t in tests if t["category"] in ("native", "wayland")]
        native_pass = [t["nodeid"] for t in native if t["outcome"] in PASSED]
        route_only = {
            t["nodeid"]: t["route_only"][e["id"]]
            for t in native
            if t["outcome"] in PASSED and e["id"] in (t.get("route_only") or {})
        }
        if e.get("os") and "linux" not in e["os"]:
            # The recorded run is Linux-only: a route that is a no-op there
            # (e.g. window.setBadge) answers without showing any behaviour.
            route_only.update(
                {
                    t["nodeid"]: LINUX_EXCLUDED
                    for t in native
                    if t["outcome"] in PASSED and t["nodeid"] not in route_only
                }
            )
        behaviour_pass = [n for n in native_pass if n not in route_only]
        native_fail = [t["nodeid"] for t in native if t["outcome"] in FAILING]
        native_skip = [t["nodeid"] for t in native if t["outcome"] not in PASSED | FAILING]
        other_pass = [
            t["nodeid"]
            for t in tests
            if t["category"] not in ("native", "wayland") and t["outcome"] in PASSED
        ]
        mapping = any(f"[{e['id']}]" in n for n in mapping_nodes)
        if e["status"] == "js-only":
            verdict = "js-only"
        elif native_fail:
            verdict = "native-failing"
        elif native_pass and not run_valid:
            verdict = "native-unverified-run-invalid"
        elif native_pass and (manual_open.get(e["id"]) or not behaviour_pass):
            verdict = "native-route-exercised"
        elif native_pass:
            verdict = "native-verified"
        elif e["status"] == "sdk-equivalent" and other_pass:
            verdict = "sdk-equivalent-tested"
        elif e["status"] == "sdk-equivalent":
            verdict = "sdk-equivalent"
        elif manual_by_id.get(e["id"]):
            verdict = "manual-only"
        elif mapping or other_pass:
            verdict = "mapping-only"
        else:
            verdict = "untested"
        entries.append(
            {
                "id": e["id"],
                "category": e["category"],
                "status": e["status"],
                "python": (
                    f"{e['python']['namespace']}.{e['python']['name']}"
                    if e["python"]["name"]
                    else None
                ),
                "verdict": verdict,
                "native_tests_passed": native_pass,
                "native_tests_failed": native_fail,
                "native_tests_skipped": native_skip,
                "native_tests_route_only": sorted(route_only),
                "route_only_reasons": sorted(set(route_only.values())),
                "other_tests_passed": other_pass,
                "mapping_test": mapping,
                "manual_checks": manual_by_id.get(e["id"], []),
                "manual_checks_unverified": manual_open.get(e["id"], []),
            }
        )
    counts = Counter(x["verdict"] for x in entries)
    native_routes = [
        x
        for x, e in zip(entries, inv["entries"], strict=True)
        if e["native_route"] and e["category"] == "native"
    ]
    return {
        "schema_version": 2,
        "source_run": {
            "recorded_at": run["recorded_at"],
            "exit_status": run["exit_status"],
            "git_commit": run.get("git_commit"),
        },
        "run_valid": run_valid,
        "totals": {
            "inventory_entries": len(entries),
            "native_routes_in_core": len(
                {e["native_route"] for e in inv["entries"] if e["native_route"]}
            ),
            "client_exports": len(
                {e["client_export"] for e in inv["entries"] if e["client_export"]}
            ),
            "wrapped": sum(1 for e in inv["entries"] if e["status"] == "wrapped"),
            "by_verdict": dict(sorted(counts.items())),
            "native_category_entries_verified": sum(
                1 for x in native_routes if x["verdict"] == "native-verified"
            ),
            "native_category_entries_route_exercised": sum(
                1 for x in native_routes if x["verdict"] == "native-route-exercised"
            ),
            "native_category_entries": len(native_routes),
        },
        "verdicts": VERDICTS,
        "unknown_cover_ids": unknown,
        "entries": entries,
    }


def main() -> int:
    if not RESULTS.exists():
        print(
            f"missing {RESULTS}; run pytest with NEUTRALINO_RECORD_RESULTS first", file=sys.stderr
        )
        return 1
    doc = build(INV, MANUAL, json.loads(RESULTS.read_text(encoding="utf-8")))
    unknown = doc["unknown_cover_ids"]
    OUT.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(json.dumps(doc["totals"], indent=1))
    if unknown:
        print("unknown covers ids: " + ", ".join(unknown), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

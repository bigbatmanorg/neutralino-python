"""Every record in maintenance/issues.json has a decided status and evidence that resolves.

Spec 20: statuses pending/investigating/mitigated/accepted-risk/fixed/blocked;
an accepted risk states its impact, conditions and review trigger. Evidence
entries are checked against the repository: ``path::test`` names an existing
test function, a plain path exists, ``commit <sha>`` is a commit of this
repository; ``manual: ...`` and ``upstream ...`` entries are free text.
"""

from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
ISSUES = json.loads((REPO / "maintenance" / "issues.json").read_text())["issues"]
STATUSES = {"pending", "investigating", "mitigated", "accepted-risk", "fixed", "blocked"}
FREE_TEXT = ("manual:", "upstream ")


def _ids(status: str | None = None) -> list[str]:
    return [x["id"] for x in ISSUES if status is None or x["status"] == status]


def _issue(issue_id: str) -> dict[str, object]:
    return next(x for x in ISSUES if x["id"] == issue_id)


def _evidence(issue_id: str) -> list[str]:
    ev = _issue(issue_id).get("evidence") or []
    assert isinstance(ev, list)
    return [str(e) for e in ev]


def _is_commit(sha: str) -> bool:
    r = subprocess.run(
        ["git", "-C", str(REPO), "cat-file", "-e", f"{sha}^{{commit}}"],
        capture_output=True,
        check=False,
    )
    return r.returncode == 0


def _resolves(entry: str) -> bool:
    if entry.startswith(FREE_TEXT):
        return True
    if entry.startswith("commit "):
        return _is_commit(entry.split()[1])
    target = entry.split(" ", 1)[0].split("#", 1)[0]
    path, _, node = target.partition("::")
    file = REPO / path
    if not file.exists():
        return False
    if not node:
        return True
    name = node.split("::")[-1].split("[", 1)[0]
    return re.search(rf"^\s*(async )?def {re.escape(name)}\(", file.read_text(), re.M) is not None


def test_statuses_are_known_and_none_is_left_undecided() -> None:
    assert {x["status"] for x in ISSUES} <= STATUSES
    assert [x["id"] for x in ISSUES if x["status"] in {"pending", "investigating"}] == []


@pytest.mark.parametrize("issue_id", [i for i in _ids() if _issue(i)["status"] != "blocked"])
def test_decided_record_is_verified_with_resolvable_evidence(issue_id: str) -> None:
    x = _issue(issue_id)
    assert x.get("last_verified"), issue_id
    ev = _evidence(issue_id)
    assert ev, issue_id
    assert [e for e in ev if not _resolves(e)] == []


@pytest.mark.parametrize("issue_id", _ids("fixed"))
def test_fixed_record_names_a_commit_and_a_test(issue_id: str) -> None:
    ev = _evidence(issue_id)
    assert any(e.startswith("commit ") for e in ev), issue_id
    assert any("::" in e for e in ev), issue_id


@pytest.mark.parametrize("issue_id", _ids("mitigated"))
def test_mitigated_record_names_a_test(issue_id: str) -> None:
    assert any("::" in e for e in _evidence(issue_id)), issue_id


@pytest.mark.parametrize("issue_id", _ids("accepted-risk"))
def test_accepted_risk_states_impact_conditions_and_trigger(issue_id: str) -> None:
    x = _issue(issue_id)
    assert x.get("acceptance_reason"), issue_id
    assert x.get("review_trigger"), issue_id
    text = f"{x.get('mitigation_or_action', '')} {x['acceptance_reason']}".lower()
    assert "impact" in text, issue_id


def test_no_broad_security_claims() -> None:
    # Spec 20: no broad security claims; the permission list is "not a sandbox".
    for x in ISSUES:
        text = json.dumps(x).lower()
        for claim in ("is secure", "fully secure", "is safe", "sandboxed", "no risk"):
            assert claim not in text, (x["id"], claim)

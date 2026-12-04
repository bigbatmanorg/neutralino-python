"""maintenance/issues.json stays well-formed (a duplicate id slipped in once)."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

REGISTER = Path(__file__).resolve().parents[2] / "maintenance" / "issues.json"


def test_issue_ids_are_unique_and_entries_complete() -> None:
    issues = json.loads(REGISTER.read_text())["issues"]
    dupes = [i for i, n in Counter(x["id"] for x in issues).items() if n > 1]
    assert not dupes, dupes
    for x in issues:
        missing = {"id", "title", "severity", "status", "last_verified"} - set(x)
        assert not missing, (x["id"], missing)
        if x["status"] == "accepted-risk":
            assert x.get("acceptance_reason"), x["id"]

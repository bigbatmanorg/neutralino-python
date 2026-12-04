"""Examples ship copies of the frontend companion; they must be the current one."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "neutralino" / "frontend"


def _tracked_copies() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "examples"], cwd=REPO, capture_output=True, text=True, check=False
    )
    if out.returncode != 0:
        pytest.skip("not a git checkout")
    return [
        REPO / line
        for line in out.stdout.splitlines()
        if line.endswith(("python-bridge.mjs", "python-bridge.d.ts"))
    ]


def test_example_companion_copies_match_the_sdk() -> None:
    copies = _tracked_copies()
    assert copies
    stale = [
        str(p.relative_to(REPO)) for p in copies if p.read_bytes() != (SRC / p.name).read_bytes()
    ]
    assert stale == [], "refresh with `neutralino frontend export --force` into each example"

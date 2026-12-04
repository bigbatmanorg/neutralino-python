"""Runs the React example's call-helper tests (calls.test.ts) with Node's own runner."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

SRC = Path(__file__).parents[2] / "examples" / "react" / "frontend" / "src"


@pytest.mark.frontend
def test_react_call_helpers() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed (the .ts tests need Node >= 22.18)")
    proc = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(SRC / "calls.test.ts")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    print(proc.stdout[-4000:])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert "tests 11" in proc.stdout and "fail 0" in proc.stdout, proc.stdout[-2000:]

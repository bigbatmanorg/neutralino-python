"""Runs form_enter.test.ts (Enter in an open dropdown does not submit the form)
with Node's own runner."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.frontend
def test_form_enter() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed (the .ts tests need Node >= 22.18)")
    proc = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(HERE / "form_enter.test.ts")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert "tests 3" in proc.stdout and "fail 0" in proc.stdout, proc.stdout[-2000:]

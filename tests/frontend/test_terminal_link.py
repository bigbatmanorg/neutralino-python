"""Runs terminal_link.test.ts (page side of the terminal wire format v1) with
Node's own runner against a fake xterm and a mocked backend."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.frontend
def test_terminal_link() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed (the .ts tests need Node >= 22.18)")
    proc = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(HERE / "terminal_link.test.ts")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert "tests 19" in proc.stdout and "fail 0" in proc.stdout, proc.stdout[-2000:]

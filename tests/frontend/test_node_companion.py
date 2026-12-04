"""Runs the JS companion's Node test suite from pytest (marker ``frontend``)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.frontend
def test_node_companion_suite() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed (frontend tests need Node >= 18)")
    proc = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(HERE / "bridge.test.mjs")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    print(proc.stdout[-4000:])
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert "# fail 0" in proc.stdout or "✖" not in proc.stdout

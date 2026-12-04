"""Runs vite_bundled_packages.test.ts (the renderer's licence-attribution plugin)
with Node's own runner."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.frontend
def test_bundled_packages_plugin() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node not installed (the .ts tests need Node >= 22.18)")
    if not (HERE.parents[1] / "node_modules" / "vite").is_dir():
        pytest.skip("node_modules missing: run npm ci (tools/build_dist.py --prepare-only)")
    proc = subprocess.run(
        [node, "--test", "--test-reporter=spec", str(HERE / "vite_bundled_packages.test.ts")],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    assert "tests 2" in proc.stdout and "fail 0" in proc.stdout, proc.stdout[-2000:]

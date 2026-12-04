"""P05.05: the renderer build is deterministic. Two fresh builds (npm/Vite from
the pinned node_modules, no network) staged into separate directories have
byte-identical manifests (every file's SHA-256, build id, licence manifest),
equal to the assets packaged in this checkout."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PACKAGED = REPO / "src" / "neutralino" / "_data" / "renderer" / "manifest.json"


@pytest.mark.frontend
@pytest.mark.slow
def test_two_builds_are_identical(tmp_path: Path) -> None:
    if shutil.which("npm") is None or not (REPO / "node_modules" / "vite").is_dir():
        pytest.skip("npm or the pinned node_modules (npm ci) not available")
    manifests = []
    for i in (1, 2):
        out = tmp_path / f"build{i}" / "renderer"
        proc = subprocess.run(
            [sys.executable, "tools/build_assets.py", "--out", str(out)],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=600,
        )
        assert proc.returncode == 0, proc.stderr[-3000:]
        check = subprocess.run(
            [sys.executable, "tools/build_assets.py", "--check", "--out", str(out)],
            cwd=REPO,
            capture_output=True,
            text=True,
        )
        assert check.returncode == 0, check.stderr
        manifests.append((out / "manifest.json").read_bytes())
    assert manifests[0] == manifests[1]
    if PACKAGED.is_file():
        assert PACKAGED.read_bytes() == manifests[0], "packaged renderer differs from a fresh build"

"""P05.03 typed exports: a framework-style TypeScript consumer of the canonical
bridge declarations (src/neutralino/frontend/python-bridge.d.ts) type-checks
with the repository's pinned TypeScript (node_modules, no network)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).parent
REPO = HERE.parents[1]
SRC = REPO / "src" / "neutralino" / "frontend"
# npm installs a .cmd shim on Windows; CreateProcess cannot run the sh one.
TSC = REPO / "node_modules" / ".bin" / ("tsc.cmd" if sys.platform == "win32" else "tsc")


@pytest.mark.frontend
def test_framework_consumer_type_checks(tmp_path: Path) -> None:
    if not TSC.exists():
        pytest.skip("pinned TypeScript not installed (npm ci)")
    shutil.copyfile(SRC / "python-bridge.d.ts", tmp_path / "python-bridge.d.mts")
    shutil.copyfile(HERE / "types" / "framework-consumer.mts", tmp_path / "consumer.mts")
    args = [
        "--noEmit",
        "--strict",
        "--target",
        "ES2022",
        "--lib",
        "ES2022,DOM",
        "--module",
        "nodenext",
        "--moduleResolution",
        "nodenext",
        "--noUnusedLocals",
        "consumer.mts",
        "python-bridge.d.mts",
    ]
    proc = subprocess.run(
        [str(TSC), *args], cwd=tmp_path, capture_output=True, text=True, timeout=180, check=False
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]
    # and the check is not vacuous: a wrong type is reported
    bad = tmp_path / "consumer.mts"
    bad.write_text(
        bad.read_text()
        .replace("const wrong: number", "const wrong: string")
        .replace("  // @ts-expect-error a stored user is not a number\n", "")
    )
    proc = subprocess.run(
        [str(TSC), *args], cwd=tmp_path, capture_output=True, text=True, timeout=180, check=False
    )
    assert proc.returncode != 0 and "consumer.mts" in proc.stdout

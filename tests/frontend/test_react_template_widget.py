"""The prebuilt React widget committed in the ``react`` template is exactly
what its own Vite config produces from ``widget/src/Widget.jsx`` (marker
``frontend``: needs Node and the repository's pinned node_modules)."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TEMPLATE = REPO / "src" / "neutralino" / "templates" / "react"


@pytest.mark.frontend
def test_committed_widget_matches_a_fresh_vite_build(tmp_path: Path) -> None:
    npx = shutil.which("npx")
    vite = REPO / "node_modules" / "vite" / "package.json"
    if npx is None or not vite.is_file():
        pytest.skip("node/npx or the pinned node_modules (npm ci) not available")
    proc = subprocess.run(
        [
            npx,
            "--no-install",
            "vite",
            "build",
            "--config",
            str((TEMPLATE / "widget" / "vite.config.mjs").relative_to(REPO)),
            "--outDir",
            str(tmp_path),
            "--logLevel",
            "error",
        ],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    built = (tmp_path / "widget.mjs").read_text()
    committed = (TEMPLATE / "components" / "widget.mjs").read_text()
    assert built == committed
    for shared in ('from "react"', 'from "@mantine/core"', 'from "react/jsx-runtime"'):
        assert shared in committed  # externals: the renderer's import map provides them

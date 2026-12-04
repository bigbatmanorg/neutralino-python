"""Type-checks a usage file against python-bridge.d.ts with the TypeScript compiler.

The compiler comes from the npm cache only (``npx --offline``): no network at test
time. Without Node/npx or a cached TypeScript the test is skipped with the reason.
To populate the cache once: ``npx --yes -p typescript@5.9.3 tsc --version``.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent
SRC = HERE.parents[1] / "src" / "neutralino" / "frontend"
# Pure-JS compiler (typescript 7 is a native binary whose platform package npx
# does not install offline). Same major as the strict checks used in examples/react.
TYPESCRIPT = "typescript@5.9.3"
# No skipLibCheck: the declaration file itself is checked. exactOptionalPropertyTypes
# pins that options explicitly set to undefined are accepted, as the runtime does.
TSC_ARGS = (
    "--noEmit --strict --target ES2022 --lib ES2022,DOM --module nodenext"
    " --moduleResolution nodenext --noUnusedLocals --exactOptionalPropertyTypes"
    " usage.mts python-bridge.d.mts"
)


@pytest.mark.frontend
def test_declarations_compile_with_strict_tsc(tmp_path: Path) -> None:
    npx = shutil.which("npx")
    if npx is None:
        pytest.skip("npx not installed (needs Node >= 18)")
    # The .d.ts describes python-bridge.mjs; TypeScript resolves an .mjs import
    # to a sibling .d.mts (examples/react copies it the same way).
    shutil.copyfile(SRC / "python-bridge.d.ts", tmp_path / "python-bridge.d.mts")
    shutil.copyfile(HERE / "types" / "usage.mts", tmp_path / "usage.mts")
    probe = subprocess.run(
        [npx, "--offline", "--yes", "-p", TYPESCRIPT, "tsc", "--version"],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=tmp_path,
    )
    if probe.returncode != 0:
        pytest.skip(f"{TYPESCRIPT} not in the npm cache (offline): {probe.stderr.strip()[-300:]}")
    proc = subprocess.run(
        [npx, "--offline", "--yes", "-p", TYPESCRIPT, "tsc", *TSC_ARGS.split()],
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
        cwd=tmp_path,
    )
    assert proc.returncode == 0, proc.stdout[-4000:] + proc.stderr[-2000:]

"""Copy the canonical page bridge (``src/neutralino/frontend``) to every consumer.

The SDK copy is the single source; examples and the Explorer hold exported
copies. ``--check`` fails when any copy drifted (P01.03).

    uv run python tools/sync_bridge.py [--check]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src" / "neutralino" / "frontend"
JS = SRC / "python-bridge.mjs"
DTS = SRC / "python-bridge.d.ts"

# destination directory -> declaration file name used there
TARGETS: dict[str, str] = {
    "examples/api_explorer/frontend": "",
    "examples/extension_mode/resources": "python-bridge.d.ts",
    "examples/file_manager/frontend": "python-bridge.d.ts",
    "examples/hello_world/frontend/dist": "python-bridge.d.ts",
    "examples/long_task/frontend": "python-bridge.d.ts",
    "examples/monitor/frontend": "python-bridge.d.ts",
    "examples/multi_window/frontend/dist": "python-bridge.d.ts",
    "examples/react/frontend/src/bridge": "python-bridge.d.mts",
}


def pairs() -> list[tuple[Path, Path]]:
    out: list[tuple[Path, Path]] = []
    for d, dts in TARGETS.items():
        out.append((JS, REPO / d / "python-bridge.mjs"))
        if dts:
            out.append((DTS, REPO / d / dts))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args(argv)
    drift = [
        dst for src, dst in pairs() if not dst.is_file() or dst.read_bytes() != src.read_bytes()
    ]
    if a.check:
        for d in drift:
            print(f"bridge copy differs from canonical: {d.relative_to(REPO)}", file=sys.stderr)
        if not drift:
            print(f"bridge copies OK ({len(pairs())} files)")
        return 1 if drift else 0
    for src, dst in pairs():
        if dst in drift:
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(src.read_bytes())
            print(f"updated {dst.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Build examples/hello_world into a temp dir, verify its checksums, remove it."""

from __future__ import annotations

import hashlib
import sys
import tempfile
from pathlib import Path

from neutralino.devtools import build

HERE = Path(__file__).resolve().parent


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="portable-") as tmp:  # removed when done
        out = Path(tmp) / "hello_world"
        result = build(HERE.parent / "hello_world", out=out, frontend_dir="frontend")
        bad: list[str] = []
        for line in (out / "checksums.txt").read_text().splitlines():
            digest, name = line.split("  ", 1)
            if hashlib.sha256((out / name).read_bytes()).hexdigest() != digest:
                bad.append(name)
        print(f"built {result.out}: {result.files} files, runtime {result.manifest['runtime']}")
    print("checksums OK" if not bad else f"checksum mismatch: {bad}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())

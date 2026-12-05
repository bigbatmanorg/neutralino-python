"""Proves run_decoder_tests.py can fail: applies one spec-relevant mutation at a
time to a temporary copy of decoders.py and expects at least one FAIL.

Run: uv run --no-project python mutation_check.py   |   python -I mutation_check.py
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
FILES = ["decoders.py", "corpus.py", "sse_cases.py", "sse_reference.py", "run_decoder_tests.py"]
MUTATIONS = [
    ("retry accepts non-digits", "and value and value.isdigit():", "and value:"),
    ("dispatch without data", "if not self._data:  # data", "if False:  # data"),
    ("CRLF split across chunks", 'if m.group() == b"\\r" and pos == len(chunk):', "if False:"),
    ("BOM kept", "chunk = head[3:] if head.startswith(_BOM) else head", "chunk = head"),
    ("NUL id accepted", 'if b"\\0" not in value:', "if True:"),
    ("line limit not checked", 'raise FrameTooLarge("SSE line"', 'print("SSE line"'),
]


def main() -> int:
    src = (HERE / "decoders.py").read_text(encoding="utf-8")
    missed = 0
    for name, old, new in MUTATIONS:
        assert src.count(old) >= 1, f"mutation anchor not found: {old!r}"
        with tempfile.TemporaryDirectory() as tmp:
            for f in FILES:
                shutil.copy(HERE / f, Path(tmp) / f)
            (Path(tmp) / "decoders.py").write_text(src.replace(old, new), encoding="utf-8")
            r = subprocess.run(
                [sys.executable, "-I", str(Path(tmp) / "run_decoder_tests.py")],
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=300,
                check=False,
            )
            fails = [ln[:110] for ln in r.stdout.splitlines() if ln.startswith("FAIL")]
            caught = r.returncode != 0 and bool(fails)
            missed += not caught
            print(f"{'CAUGHT' if caught else 'MISSED'} {name}: {len(fails)} failing checks")
            for ln in fails:
                print("   ", ln)
    print(f"SUMMARY {len(MUTATIONS) - missed} of {len(MUTATIONS)} mutations caught")
    return 1 if missed else 0


if __name__ == "__main__":
    raise SystemExit(main())

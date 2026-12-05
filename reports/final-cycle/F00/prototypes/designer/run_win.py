"""Run the F00-02 renderer probe on Windows (WebView2) in the interactive desktop session.

python -I run_win.py DIST OUT   (DIST: the prototype build from run.py, copied over)
NEUTRALINO_RUNTIME must name the pinned neutralino-win_x64.exe.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from parity import compare  # noqa: E402

DIST, OUT = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
for argv in (
    [sys.executable, str(HERE / "runtime_app.py"), str(OUT)],
    [sys.executable, str(HERE / "design_app.py"), str(DIST), str(OUT)],
):
    p = subprocess.run(argv, cwd=HERE, capture_output=True, text=True, timeout=600)
    name = Path(argv[1]).stem
    (OUT / f"{name}.log").write_text(p.stdout + p.stderr, "utf-8")
    if p.returncode:
        sys.exit(f"{name} failed ({p.returncode}), see {OUT / (name + '.log')}")
runtime = json.loads((OUT / "runtime.json").read_text("utf-8"))
design = json.loads((OUT / "design.json").read_text("utf-8"))
for phase in ("initial", "policy"):
    parity = compare(runtime, design, phase)
    (OUT / f"parity-{phase}.json").write_text(json.dumps(parity, indent=1), "utf-8")
    print(phase, json.dumps({k: (len(v) if isinstance(v, list) else v) for k, v in parity.items()}))

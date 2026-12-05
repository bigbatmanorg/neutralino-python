"""Run the F00-02 renderer probe end to end on a private Xvfb display.

uv run python reports/final-cycle/F00/prototypes/designer/run.py OUT_DIR
Builds the prototype entry (Node at build time only), captures the stock
runtime rendering, drives the design host with real X11 input, compares.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from parity import compare  # noqa: E402

from xdisplay import REPO, private_display  # noqa: E402

OUT = Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
DIST = REPO / "build" / "f00-designer"


build = subprocess.run(
    ["npx", "vite", "build", "--config", str(HERE / "vite.config.ts")],
    cwd=REPO,
    capture_output=True,
    text=True,
)
(OUT / "build.log").write_text(build.stdout + build.stderr, "utf-8")
if build.returncode:
    sys.exit(f"vite build failed, see {OUT / 'build.log'}")

with private_display() as env:
    for argv in (
        [sys.executable, str(HERE / "runtime_app.py"), str(OUT)],
        [sys.executable, str(HERE / "design_app.py"), str(DIST), str(OUT)],
    ):
        p = subprocess.run(argv, env=env, cwd=HERE, capture_output=True, text=True, timeout=600)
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

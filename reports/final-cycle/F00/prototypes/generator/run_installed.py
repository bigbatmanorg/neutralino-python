"""Run check_installed.py with a consumer venv on a private display, from an empty cwd.

python run_installed.py VENV OUT_DIR TITLE CONSOLE_SCRIPT_NAME EMPTY_CWD
PATH holds only the venv's bin and /usr/bin:/bin (no Node, uv or checkout venv).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from xdisplay import private_display  # noqa: E402

venv, out, title, script, cwd = (Path(a) if i != 2 else a for i, a in enumerate(sys.argv[1:6]))  # type: ignore[misc]
out = Path(out)
out.mkdir(parents=True, exist_ok=True)
with private_display() as env:
    env["PATH"] = f"{venv}/bin:/usr/bin:/bin"
    p = subprocess.run(
        [
            f"{venv}/bin/python",
            "-I",
            str(HERE / "check_installed.py"),
            str(out),
            str(title),
            f"{venv}/bin/{script}",
        ],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=300,
    )
(out / "check_installed.log").write_text(p.stdout + p.stderr, "utf-8")
print("exit", p.returncode)
print((p.stdout + p.stderr)[-1500:])

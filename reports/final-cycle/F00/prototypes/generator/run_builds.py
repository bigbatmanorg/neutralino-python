"""F00-03: run a portable build and install+run a managed build on a private display.

python run_builds.py PORTABLE_DIR MANAGED_DIR OUT_DIR TITLE PYTHON
Network is not needed by either (asserted by the managed installer's manifest);
HOME is private, so the managed install goes into a throwaway XDG tree.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from xdisplay import private_display  # noqa: E402

portable, managed, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
title, python = sys.argv[4], sys.argv[5]
out.mkdir(parents=True, exist_ok=True)
res: dict[str, object] = {}


def window(env: dict[str, str], timeout: float = 40) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        r = subprocess.run(
            ["xdotool", "search", "--name", f"^{title}$"], env=env, capture_output=True, text=True
        )
        if r.stdout.split():
            return True
        time.sleep(0.1)
    return False


def launch(argv: list[str], env: dict[str, str], shot: str) -> dict[str, object]:
    p = subprocess.Popen(argv, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    ok = window(env)
    if ok:
        time.sleep(1.5)  # paint; evidence only
        subprocess.run(["import", "-window", "root", str(out / shot)], env=env, check=True)
    p.terminate()
    try:
        rc = p.wait(timeout=20)
    except subprocess.TimeoutExpired:
        p.kill()
        rc = p.wait()
    tail = (p.stdout.read() if p.stdout else b"").decode(errors="replace")[-600:]
    return {"window": ok, "exit": rc, "output_tail": tail}


with private_display() as env:
    env["PATH"] = f"{Path(python).parent}:/usr/bin:/bin"
    env["PYTHON"] = python
    env.pop("NEUTRALINO_RUNTIME", None)  # builds ship their own pinned runtime
    res["portable"] = launch([str(portable / "run.sh")], env, "portable.png")
    inst = subprocess.run(
        [str(managed / "install.sh"), "--no-desktop"],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    res["managed_install"] = {"exit": inst.returncode, "tail": (inst.stdout + inst.stderr)[-1200:]}
    home = Path(env["HOME"])
    launchers = sorted(str(p) for p in (home / ".local" / "bin").glob("*"))
    res["managed_launchers"] = [str(Path(p).relative_to(home)) for p in launchers]
    if launchers:
        res["managed_run"] = launch([launchers[0]], env, "managed.png")
    share = home / ".local" / "share"
    res["installed_tree"] = sorted(
        str(p.relative_to(home)) for p in share.rglob("*") if len(p.relative_to(share).parts) <= 3
    )
(out / "builds.json").write_text(json.dumps(res, indent=1), "utf-8")
print(json.dumps(res, indent=1)[-3000:])

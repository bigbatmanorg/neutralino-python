"""Spec 24 M0 probe: the Wayland app id of the stock runtime.

Runs inside a private `kwin_wayland --virtual` session (see wl_run.sh) and
starts the runtime as a native Wayland client with argv[0] set to the binary
or to a per-app symlink. KWin's scripting API reports each window's
resourceClass and desktopFileName (the xdg_toplevel app id). Stdlib only.

    python3 -I wl_probe.py --runtime BIN --kwin-log FILE
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import icon_probe

SCRIPT = """
const tag = "%s";
for (const w of workspace.windowList()) {
  print(tag + JSON.stringify({caption: w.caption, resourceClass: w.resourceClass,
    resourceName: w.resourceName, desktopFileName: w.desktopFileName, pid: w.pid}));
}
"""


def kwin_windows(log: Path, tag: str, tmp: Path) -> list[dict]:
    js = tmp / f"{tag}.js"
    js.write_text(SCRIPT % tag, "utf-8")
    q = ["qdbus6", "org.kde.KWin", "/Scripting"]
    sid = subprocess.run(
        [*q, "org.kde.kwin.Scripting.loadScript", str(js), tag],
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()
    subprocess.run([*q, "org.kde.kwin.Scripting.start"], capture_output=True, timeout=10)
    deadline = time.monotonic() + 5
    rows: list[dict] = []
    while time.monotonic() < deadline and not rows:
        for line in log.read_text("utf-8", "replace").splitlines():
            if tag in line:
                rows.append(json.loads(line.split(tag, 1)[1]))
        time.sleep(0.1)
    subprocess.run(
        [*q, "org.kde.kwin.Scripting.unloadScript", tag], capture_output=True, timeout=10
    )
    del sid
    return rows


def run(kind: str, runtime: str, log: Path) -> dict:
    root = Path(tempfile.mkdtemp(prefix="wl-probe-"))
    case = dict(icon=("flat", 64, 4096), where="config", argv0=kind)
    argv, _ = icon_probe.build(case, root, runtime)
    (root / "home").mkdir()
    env = dict(os.environ, GDK_BACKEND="wayland", HOME=str(root / "home"))
    env.pop("DISPLAY", None)
    proc = subprocess.Popen(
        argv, executable=argv[0], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE
    )
    out: dict = {"case": f"wayland-{kind}", "argv0": Path(argv[0]).name}
    try:
        deadline = time.monotonic() + 20
        n = 0
        while time.monotonic() < deadline:
            n += 1
            wins = [
                w for w in kwin_windows(log, f"PROBE{kind}{n}:", root) if w["caption"] == "probe"
            ]
            if wins:
                out.update(wins[0])
                break
            time.sleep(0.3)
        out.setdefault("caption", None)
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        out["stderr_tail"] = [
            ln for ln in err.splitlines() if "a11y" not in ln and "accessibility" not in ln
        ][-3:]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runtime", required=True)
    ap.add_argument("--kwin-log", type=Path, required=True)
    a = ap.parse_args()
    if not os.environ.get("WAYLAND_DISPLAY"):
        sys.exit("needs the private kwin_wayland session (WAYLAND_DISPLAY)")
    for kind in ("plain", "symlink"):
        print(
            json.dumps(
                run(kind if kind == "symlink" else "", a.runtime, a.kwin_log)
                | {"case": f"wayland-{kind}"}
            ),
            flush=True,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

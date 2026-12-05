"""Installed-wheel consumer check (P00.06, reused by P11).

Builds the wheel, installs it into a fresh venv OUTSIDE the repository from a
local wheelhouse with the network disabled (user+net namespace, loopback
only), pre-installs the pinned runtime from the verified archive, and runs a
real UI app under a private Xvfb with Node/npm absent from PATH. The app
drives its own page through a test module it ships as an app asset and
writes a JSON result. Records every command and outcome.

    uv run python tools/consumer_check.py [--keep] [--report reports/consolidation/p00/wheel_offline.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
ARCHIVE = REPO / ".upstream" / "dl" / "neutralinojs-v6.11.0.zip"
DRIVER = REPO / "tests" / "ui" / "driver.mjs"

APP = r'''
"""Consumer app: uses only the installed neutralino package."""
import asyncio, json, os, sys, threading
from pathlib import Path
from neutralino import ui

here = Path(__file__).parent
result = {"ok": False, "steps": []}
app = ui.AsyncApplication(title="Consumer ✓", width=800, height=600)
app.add_js_module(here / "driver.mjs")
app.add_css_file(here / "app.css")
saved = []
with app.page("/"):
    with ui.Form(on_submit=lambda ev: saved.append(ev.values)) as form:
        name = ui.TextInput(label="Name", name="name", value="", debounce=2000)
        status = ui.Text("Ready", classes="consumer-text")
        ui.Button("Save", type="submit")
    table = ui.DataTable(columns=[{"key": "id"}, {"key": "n"}], rows=[{"id": i, "n": i * i} for i in range(30)], page_size=10)

async def drive(s, op, **kw):
    return await s.endpoint.invoke("uitest." + op, kw, peer=s.peer, timeout=20)

async def main():
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        for _ in range(400):
            try:
                await drive(s, "state"); break
            except Exception:
                await asyncio.sleep(0.05)
        await drive(s, "type", id=name.id, text="offline")
        await drive(s, "submitForm", id=form.id)
        for _ in range(200):
            if saved: break
            await asyncio.sleep(0.05)
        result["steps"].append({"submit": saved})
        rows = await drive(s, "tableRows", id=table.id)
        result["steps"].append({"rows": len(rows)})
        color = await drive(s, "computedColor", id=status.id)
        result["steps"].append({"color": color})
        st = await drive(s, "state")
        result["errors"] = st["errors"]
        import neutralino
        result["package_file"] = neutralino.__file__
        result["ok"] = saved == [{"name": "offline"}] and len(rows) == 10 and color == "rgb(0, 128, 0)" and st["errors"] == []
    finally:
        await app.shutdown()
    Path(sys.argv[1]).write_text(json.dumps(result), encoding="utf-8")

asyncio.run(main())
'''


def run(cmd: list[str], log: list[dict[str, Any]], **kw: Any) -> subprocess.CompletedProcess[str]:
    t0 = time.time()
    p = subprocess.run(cmd, text=True, capture_output=True, **kw)
    log.append(
        {
            "cmd": [str(c) for c in cmd],
            "exit": p.returncode,
            "seconds": round(time.time() - t0, 2),
            "stdout_tail": p.stdout[-1500:],
            "stderr_tail": p.stderr[-1500:],
        }
    )
    if p.returncode != 0:
        raise SystemExit(
            f"command failed ({p.returncode}): {' '.join(map(str, cmd))}\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}"
        )
    return p


def tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(
                p.relative_to(root).as_posix().encode() + hashlib.sha256(p.read_bytes()).digest()
            )
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--report", default="reports/consolidation/p00/wheel_offline.json")
    ap.add_argument("--python", default=shutil.which("python3.11") or sys.executable)
    ap.add_argument("--wheel", help="use this wheel instead of building")
    a = ap.parse_args()
    log: list[dict[str, Any]] = []
    tmp = Path(tempfile.mkdtemp(prefix="neu-consumer-"))
    assert not str(tmp).startswith(str(REPO))
    report: dict[str, Any] = {
        "date": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "tmp": str(tmp),
        "python": a.python,
        "platform": platform.platform(),
        "commands": log,
    }
    xvfb = None
    try:
        if a.wheel:
            wheel = Path(a.wheel).resolve()
        else:
            dist = tmp / "dist"
            run(["uv", "build", "--wheel", "--out-dir", str(dist)], log, cwd=REPO)
            wheel = next(dist.glob("*.whl"))
        report["wheel"] = {
            "name": wheel.name,
            "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
            "bytes": wheel.stat().st_size,
        }
        house = tmp / "wheelhouse"
        venv = tmp / "venv"
        run([a.python, "-m", "venv", str(venv)], log)
        vpy = venv / "bin" / "python"
        run(
            [str(vpy), "-m", "pip", "download", "--quiet", "--dest", str(house), str(wheel)], log
        )  # online pre-cache
        # PATH without Node/npm: links to every system program except them.
        sysbin = tmp / "sysbin"
        sysbin.mkdir()
        for d in ("/usr/bin", "/bin"):
            for prog in Path(d).iterdir():
                if (
                    prog.name in ("node", "nodejs", "npm", "npx", "corepack")
                    or (sysbin / prog.name).exists()
                ):
                    continue
                (sysbin / prog.name).symlink_to(prog)
        home = tmp / "home"
        for sub in (".cache", ".config", ".local/share", ".local/state", "run"):
            (home / sub).mkdir(parents=True, mode=0o700)
        env = {
            "HOME": str(home),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_DATA_HOME": str(home / ".local/share"),
            "XDG_STATE_HOME": str(home / ".local/state"),
            "XDG_RUNTIME_DIR": str(home / "run"),
            "PATH": f"{venv / 'bin'}:{sysbin}",
            "LANG": "C.UTF-8",
            "DBUS_SESSION_BUS_ADDRESS": "disabled:",
            "NO_AT_BRIDGE": "1",
            "GDK_BACKEND": "x11",
        }
        offline = ["unshare", "-rn", "sh", "-c", 'ip link set lo up && exec "$@"', "offline"]
        run(
            [
                *offline,
                "env",
                "-i",
                *[f"{k}={v}" for k, v in env.items()],
                str(vpy),
                "-m",
                "pip",
                "install",
                "--quiet",
                "--no-index",
                "--find-links",
                str(house),
                str(wheel),
            ],
            log,
        )
        site = Path(
            run(
                [
                    str(vpy),
                    "-c",
                    "import neutralino,os;print(os.path.dirname(neutralino.__file__))",
                ],
                log,
                cwd=tmp,
            ).stdout.strip()
        )
        before = tree_digest(site)
        run(
            [
                *offline,
                "env",
                "-i",
                *[f"{k}={v}" for k, v in env.items()],
                str(venv / "bin" / "neutralino"),
                "runtime",
                "install",
                "--archive",
                str(ARCHIVE),
                "--offline",
            ],
            log,
        )
        node_check = run(
            [
                *offline,
                "env",
                "-i",
                *[f"{k}={v}" for k, v in env.items()],
                "sh",
                "-c",
                "command -v node || echo NO_NODE; command -v npm || echo NO_NPM",
            ],
            log,
        )
        report["node_absent"] = "NO_NODE" in node_check.stdout and "NO_NPM" in node_check.stdout
        appdir = tmp / "my app ✓"
        appdir.mkdir()
        (appdir / "app.py").write_text(APP, encoding="utf-8", newline="\n")
        shutil.copyfile(DRIVER, appdir / "driver.mjs")
        (appdir / "app.css").write_text(
            ".consumer-text { color: rgb(0, 128, 0); }\n", encoding="utf-8", newline="\n"
        )
        r, w = os.pipe()
        xvfb = subprocess.Popen(
            ["Xvfb", "-displayfd", str(w), "-screen", "0", "1280x1024x24", "-nolisten", "tcp"],
            pass_fds=(w,),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.close(w)
        with os.fdopen(r) as f:
            display = ":" + f.readline().strip()
        env["DISPLAY"] = display
        out = tmp / "result.json"
        run(
            [
                *offline,
                "env",
                "-i",
                *[f"{k}={v}" for k, v in env.items()],
                str(vpy),
                str(appdir / "app.py"),
                str(out),
            ],
            log,
            cwd=appdir,
            timeout=180,
        )
        result = json.loads(out.read_text(encoding="utf-8"))
        after = tree_digest(site)
        stage = home / ".cache" / "neutralino-python" / "ui-stage"
        report.update(
            result=result,
            installed_package_unchanged=before == after,
            package_outside_repo=not result.get("package_file", "").startswith(str(REPO)),
            staging_dirs=[p.name for p in stage.iterdir()] if stage.is_dir() else [],
        )
        report["passed"] = bool(
            result["ok"]
            and report["node_absent"]
            and report["installed_package_unchanged"]
            and report["package_outside_repo"]
            and report["staging_dirs"]
        )
    finally:
        if xvfb is not None:
            xvfb.terminate()
            xvfb.wait(5)
        rep = REPO / a.report
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text(
            json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n"
        )
        if not a.keep:
            shutil.rmtree(tmp, ignore_errors=True)
    print(
        json.dumps(
            {
                k: report.get(k)
                for k in (
                    "passed",
                    "node_absent",
                    "installed_package_unchanged",
                    "package_outside_repo",
                    "staging_dirs",
                    "result",
                )
            },
            indent=1,
            ensure_ascii=False,
        )
    )
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())

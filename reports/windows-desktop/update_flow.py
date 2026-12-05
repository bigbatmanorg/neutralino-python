"""Windows: the update flow of tests/e2e/test_updates_e2e.py with the real runtime.

The shell installer does not run on Windows, so the install step is its Python
half: unpack the release zip and run the release's own launcher with
``--install``. Everything else (launcher, background check, staging, trial,
confirm, rollback, quarantine) is the shipped code. Loopback server only.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

REPO = Path(sys.argv[1])
WORK = Path(sys.argv[2])
RUNTIME = Path(sys.argv[3])
sys.path.insert(0, str(REPO))

from neutralino.updates._layout import Layout  # noqa: E402
from neutralino.updates.release import build_release  # noqa: E402
from tests.support.release_server import FakeServer  # noqa: E402
from tests.support.update_apps import make_project  # noqa: E402

shutil.rmtree(WORK, ignore_errors=True)
WORK.mkdir(parents=True)
status = WORK / "status"
status.mkdir()
root = WORK / "home" / "app-root"
root.mkdir(parents=True)
env = dict(os.environ, UPDATES_E2E_STATUS=str(status))
checks: list[tuple[str, bool, object]] = []


def check(name: str, cond: bool, detail: object = "") -> None:
    checks.append((name, bool(cond), detail))
    print(("PASS " if cond else "FAIL ") + name, detail if not cond else "")


def runs() -> list[dict]:
    found = sorted(status.glob("run-*.json"), key=lambda p: p.stat().st_mtime_ns)
    return [json.loads(p.read_text()) for p in found]


def launch() -> int:
    r = subprocess.run([sys.executable, "-I", str(root / "launcher.py"), "--app-dir", str(root)],
                       env=env, capture_output=True, text=True, timeout=180)
    if r.returncode not in (0, 3):
        print(r.stdout[-2000:], r.stderr[-2000:])
    return r.returncode


with FakeServer("release") as server:
    url = f"{server.url}/rel/manifest.json"

    def build(version: str, behaviour: str = "good"):
        project = make_project(WORK / f"src-{version}", version, url, behaviour)
        rel = build_release(project, WORK / f"out-{version}", runtime_path=RUNTIME)
        for p in rel.files:
            server.add(f"/rel/{p.name}", p.read_bytes())
        return rel

    v100 = build("1.0.0")
    check("release archive is a zip", v100.archive.suffix == ".zip", v100.archive.name)
    stage = root / "staging" / "1.0.0.install"
    stage.mkdir(parents=True)
    with zipfile.ZipFile(v100.archive) as z:
        z.extractall(stage)
    r = subprocess.run([sys.executable, "-I", str(stage / "vendor" / "neutralino" / "updates" / "_layout.py"),
                        "--app-dir", str(root), "--install", "1.0.0", "--from", str(stage)],
                       capture_output=True, text=True)
    check("install 1.0.0", r.returncode == 0, r.stderr + r.stdout)
    lay = Layout(root)
    check("pointer current 1.0.0", lay.read_pointer().current == "1.0.0")

    build("1.1.0")
    rc = launch()
    run = runs()[-1] if runs() else {}
    check("1.0.0 runs and stages 1.1.0", rc == 0 and run.get("version") == "1.0.0"
          and run.get("page_title") == "Updates E2E" and run.get("check") == "staged"
          and run.get("latest") == "1.1.0", (rc, run))
    check("pending 1.1.0", lay.read_pointer().pending == "1.1.0")

    rc = launch()
    run = runs()[-1]
    p = lay.read_pointer()
    check("1.1.0 trial confirmed", rc == 0 and run["version"] == "1.1.0" and run["confirmed"] is True
          and run["check"] == "no-update", (rc, run))
    check("pointer 1.1.0 / previous 1.0.0", (p.current, p.previous, p.trial, p.pending) == ("1.1.0", "1.0.0", None, None), p)

    build("1.2.0", behaviour="broken")
    rc = launch()
    run = runs()[-1]
    check("1.1.0 stages broken 1.2.0", rc == 0 and run["version"] == "1.1.0" and run["check"] == "staged", (rc, run))
    rc = launch()
    check("1.2.0 trial exits 3 without confirming", rc == 3 and bool(list(status.glob("broken-1.2.0-*")))
          and lay.read_pointer().trial == "1.2.0", rc)
    n = len(runs())
    rc = launch()
    run = runs()[-1]
    p = lay.read_pointer()
    check("rollback to 1.1.0 and quarantine 1.2.0", rc == 0 and len(runs()) == n + 1 and run["version"] == "1.1.0"
          and run["check"] == "quarantined" and (p.current, p.trial, p.pending, p.quarantined) == ("1.1.0", None, None, ["1.2.0"])
          and not (root / "versions" / "1.2.0").exists(), (rc, run, p))
    check("launcher log names the rollback", "rolling back to 1.1.0" in (root / "launcher.log").read_text())

failed = [c for c in checks if not c[1]]
print(f"{len(checks) - len(failed)} passed, {len(failed)} failed")
sys.exit(1 if failed else 0)

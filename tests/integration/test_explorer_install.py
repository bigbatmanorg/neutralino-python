"""P06.05 Explorer from the installed wheel (real runtime, private Xvfb, offline).

The freshly built wheel is installed into a new venv outside the repository
with the network disabled (``unshare -rn``; dependencies from the uv cache) and
a PATH without Node/npm. Then, from the installed package only:

* the Explorer, its catalogue and its example sources are inside the venv and
  the catalogue names no development path;
* a consumer script loads the installed Explorer (``_catalog.explorer_entry()``,
  as the CLI does), opens every route (home, groups, 449 rows, 9 additions) and
  finds no error boundary, console error or CSP violation;
* ``neutralino explorer`` starts offline and shows its window, and stops on
  Ctrl-C.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

from tests.integration.test_packaging_native import (
    UNSHARE,
    _node_free_bin,
    _offline_ok,
    _run_until_result,
)
from tests.support import native
from tests.ui.support import DRIVER

pytestmark = [pytest.mark.native, pytest.mark.e2e, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
TITLE = "neutralino-python Explorer"

INSPECT = textwrap.dedent("""
    import json
    from neutralino.development import catalogue as _catalog
    entry = _catalog.explorer_entry()
    root = entry.parent
    cat = json.loads((root / "catalogue.json").read_text("utf-8"))
    sources = sorted(p.relative_to(root).as_posix() for p in (root / "sources").rglob("*")
                     if p.is_file())
    print(json.dumps({"entry": str(entry), "count": cat["count"],
                      "ids": [e["id"] for e in cat["entries"]],
                      "referenced": sorted({f for e in cat["entries"] if e["example"]
                                            for f in e["example"]["files"]}),
                      "sources": sources, "text": (root / "catalogue.json").read_text("utf-8")}))
""")

SMOKE = textwrap.dedent('''
    """Consumer: open every Explorer route from the installed package."""
    import asyncio, importlib.util, json, os, sys
    from pathlib import Path

    from neutralino import ui
    from neutralino.development import catalogue as _catalog

    HERE = Path(__file__).resolve().parent
    result = {"ok": False, "visited": 0, "failures": [], "errors": []}
    spec = importlib.util.spec_from_file_location("explorer_app", _catalog.explorer_entry())
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    result["module"] = mod.__file__
    app = ui.AsyncApplication(title="explorer smoke", width=1200, height=820,
                              runtime=os.environ["APP_RUNTIME"], profile="restricted")
    app.add_js_module("driver.mjs")
    ex = mod.build(app)
    cat = ex.catalogue
    routes = [("/", "Catalogue overview")]
    routes += [("/group/" + g["id"], g["title"]) for g in cat.groups]
    routes += [(mod.entry_route(i), e["title"]) for i, e in cat.entries.items()]


    async def main():
        await app.start()
        try:
            w = await app.wait_for_window(timeout=60)
            s = w.session

            async def drive(op, timeout=20, **kw):
                return await s.endpoint.invoke("uitest." + op, kw, peer=s.peer, timeout=timeout)

            loop = asyncio.get_running_loop()
            end = loop.time() + 60
            while True:
                try:
                    await drive("state", timeout=2)
                    break
                except Exception:
                    if loop.time() > end:
                        raise
                    await asyncio.sleep(0.05)
            for route, title in routes:
                ex.show(w, route)
                await s.drain()
                tid = ex.pages[route]["title"].id
                await drive("waitText", id=tid, text=title, timeout=15000)
                r = await drive("smoke", ids=[tid])
                result["visited"] += 1
                if r["uiErrors"] or r["errors"] or r["inDom"] != [tid]:
                    result["failures"].append([route, r["uiErrors"], r["errors"]])
                    break
            result["errors"] = (await drive("state"))["errors"]
            result["ok"] = True
        finally:
            await app.shutdown()
            Path(os.environ["RESULT_FILE"]).write_text(json.dumps(result))


    asyncio.run(main())
''')


@pytest.fixture(scope="module")
def wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("BLOCKED: uv is needed to build the wheel")
    dist = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(dist)],
        cwd=REPO,
        check=True,
        capture_output=True,
        timeout=600,
    )
    return next(dist.glob("*.whl"))


def _install(wheel: Path, root: Path, sandbox: native.Sandbox) -> tuple[Path, Path]:
    uv = shutil.which("uv")
    assert uv is not None
    bindir = _node_free_bin(root)
    venv = root / "venv"
    # The interpreter whose dependencies are in the uv cache (offline install).
    subprocess.run(
        [uv, "venv", "--quiet", "--python", sys.executable, str(venv)],
        check=True,
        capture_output=True,
    )
    py = venv / "bin" / "python"
    env = {
        "HOME": str(sandbox.home),
        "PATH": f"{venv / 'bin'}:{bindir}",
        "LANG": "C.UTF-8",
        "UV_OFFLINE": "1",
        "UV_CACHE_DIR": subprocess.run(
            [uv, "cache", "dir"], capture_output=True, text=True, check=True
        ).stdout.strip(),
    }
    r = subprocess.run(
        [UNSHARE, "-rn", uv, "pip", "install", "--quiet", "--offline", "--python", str(py), wheel],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: dependencies not in the uv cache ({r.stderr.strip()[-300:]})")
    assert r.returncode == 0, r.stderr
    probe = subprocess.run(
        ["sh", "-c", "command -v node || command -v npm || echo NO_NODE"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert probe.stdout.strip() == "NO_NODE"
    return venv, bindir


def _x11_windows(sandbox: native.Sandbox, title: str) -> list[str]:
    out = subprocess.run(
        ["xdotool", "search", "--name", f"^{re.escape(title)}$"],
        env=sandbox.env(),
        capture_output=True,
        text=True,
        timeout=10,
    )
    return out.stdout.split()


def test_installed_explorer_all_routes_and_cli_offline(
    wheel: Path, sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    _offline_ok()
    root = tmp_path / "explorer install ✓"
    root.mkdir()
    venv, bindir = _install(wheel, root, sandbox)
    py = venv / "bin" / "python"

    # 1. the installed files: inside the venv, complete, no development paths
    info: dict[str, Any] = json.loads(
        subprocess.run(
            [str(py), "-c", INSPECT], cwd=root, capture_output=True, text=True, check=True
        ).stdout
    )
    assert info["entry"].startswith(str(venv)) and str(REPO) not in info["entry"]
    assert info["count"] == 449 + 12 and len(set(info["ids"])) == 449 + 12  # rows + additions
    assert info["referenced"] == info["sources"] and info["sources"]
    assert str(REPO) not in info["text"] and "/home/" not in info["text"]

    # 2. every route of the installed Explorer, offline, from a consumer directory
    app = root / "consumer"
    app.mkdir()
    (app / "smoke.py").write_text(SMOKE)
    shutil.copyfile(DRIVER, app / "driver.mjs")
    result_file = root / "result.json"
    env = sandbox.env(
        {
            "PATH": f"{venv / 'bin'}:{bindir}",
            "RESULT_FILE": str(result_file),
            "APP_RUNTIME": str(runtime_bin),
        }
    )
    env.pop("PYTHONPATH", None)
    data, code, log = _run_until_result(
        ["sh", "-c", 'cd "$1" && exec "$2" smoke.py', "sh", str(app), str(py)],
        env,
        result_file,
        900,
    )
    assert data["ok"], (data, log[-3000:])
    assert code == 0, log[-3000:]
    assert data["module"].startswith(str(venv))
    assert data["failures"] == [] and data["errors"] == [], data
    assert data["visited"] == 1 + 8 + 449 + 12

    # 3. `neutralino explorer` starts offline and shows its window; Ctrl-C stops it
    assert _x11_windows(sandbox, TITLE) == []
    cli_env = sandbox.env(
        {"PATH": f"{venv / 'bin'}:{bindir}", "NEUTRALINO_RUNTIME": str(runtime_bin)}
    )
    cli_env.pop("PYTHONPATH", None)
    proc = subprocess.Popen(
        [
            UNSHARE,
            "-rn",
            "sh",
            "-c",
            'ip link set lo up && exec "$0" "$@"',
            str(venv / "bin" / "neutralino"),
            "explorer",
        ],
        env=cli_env,
        cwd=root,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 120
        while not _x11_windows(sandbox, TITLE):
            assert proc.poll() is None, (proc.stdout.read() or b"").decode()[-3000:]  # type: ignore[union-attr]
            assert time.monotonic() < deadline, "no Explorer window"
            time.sleep(0.1)  # polling an external X11 state; no event to wait on
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(60)
        deadline = time.monotonic() + 30
        while _x11_windows(sandbox, TITLE):
            assert time.monotonic() < deadline, "the Explorer window stayed open"
            time.sleep(0.1)
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(10)

"""P05.01 + P05.05 on installed artifacts (real runtime, private Xvfb).

For the freshly built wheel and the freshly built sdist: install into a new
venv outside the repository with the network disabled (``unshare -rn``,
dependencies and the build backend from the uv cache) and a PATH without
Node/npm; check the installed renderer (every file against manifest.json,
licence manifest and texts present); then run an application from its own
directory (spaces, non-ASCII) that adds its own CSS, plain JS and compiled
React components, an asset and an HtmlFile, drives its page, and shows that
unsafe paths are refused inside the installed package: ``..``, an absolute
path outside the app directory, a symlink escaping it and a file of the
installed package. The installed package is unchanged afterwards and the
resources are staged into the per-user cache.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import textwrap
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
FIX = REPO / "tests" / "ui" / "fixtures"

APP = textwrap.dedent('''
    """Consumer app: only the installed neutralino package and its own files."""
    import asyncio, hashlib, json, os, sys
    from pathlib import Path

    import neutralino
    from neutralino import ui
    from neutralino.errors import ValidationError

    HERE = Path(__file__).resolve().parent
    result = {"ok": False, "rejected": {}, "accepted": []}
    app = ui.AsyncApplication(
        title="Assets ✓", runtime=os.environ["APP_RUNTIME"], theme={"primaryColor": "grape"}
    )

    def attempt(label, fn):
        try:
            fn()
        except ValidationError as err:
            result["rejected"][label] = str(err)
        else:
            result["accepted"].append(label)

    # unsafe paths: refused before anything starts
    pkg = Path(neutralino.__file__).resolve().parent
    attempt("dotdot", lambda: app.add_css_file("../outside.css"))
    attempt("absolute", lambda: app.add_css_file(Path(os.environ["OUTSIDE"]) / "outside.css"))
    attempt("symlink", lambda: app.add_css_file("escape.css"))
    attempt("package", lambda: app.add_css_file(next(pkg.rglob("*.css"))))
    attempt("package_js", lambda: app.add_js_module(pkg / "frontend" / "python-bridge.mjs"))
    attempt("html_outside", lambda: ui.HtmlFile(Path(os.environ["OUTSIDE"]) / "outside.html"))

    # the application's own files, relative to its directory
    app.add_js_module("driver.mjs")
    app.add_js_module("web/counter.mjs")
    app.add_js_module("web/widget.mjs")
    app.add_css_file("web/app.css")
    logo = app.add_asset("web/logo.svg")
    events = []
    with app.page("/"):
        text = ui.Text("styled", classes="consumer-text")
        js = ui.CustomComponent("js-counter", props={"label": "clicks"},
                                on_event=lambda ev: events.append(("js", ev.payload)))
        react = ui.CustomComponent("react-widget", props={"label": "R", "start": 1},
                                   on_event=lambda ev: events.append(("react", ev.payload)))
        html = ui.HtmlFile("web/part.html")
        img = ui.Image(src=logo)


    async def main():
        await app.start()
        try:
            s = (await app.wait_for_window(timeout=60)).session

            async def drive(op, **kw):
                return await s.endpoint.invoke("uitest." + op, kw, peer=s.peer, timeout=20)

            async def until(fn, timeout=20):
                loop = asyncio.get_running_loop()
                end = loop.time() + timeout
                while loop.time() < end:
                    v = await fn()
                    if v:
                        return v
                    await asyncio.sleep(0.05)
                raise TimeoutError("condition not met")

            async def ready():
                try:
                    return await drive("state")
                except Exception:
                    return None

            await until(ready, 60)
            result["color"] = await drive("computedColor", id=text.id)
            await until(lambda: drive("selector", selector=".js-counter-btn"))
            await drive("clickSelector", selector=".js-counter-btn")
            await until(lambda: drive("selAttr", selector=".react-widget", name="data-primary"))
            result["react_primary"] = await drive("selAttr", selector=".react-widget", name="data-primary")
            await drive("clickSelector", selector=".react-widget-btn")

            async def two_events():
                return len(events) >= 2

            await until(two_events)
            result["events"] = events
            result["html"] = await drive("innerHTML", id=html.id)
            result["img_src"] = logo
            result["errors"] = (await drive("state"))["errors"]
            result["package_file"] = neutralino.__file__
            result["ok"] = True
        finally:
            Path(os.environ["RESULT_FILE"]).write_text(json.dumps(result))
            await app.shutdown()


    asyncio.run(main())
''')

VERIFY = textwrap.dedent("""
    import hashlib, json, sys
    from neutralino.ui._assets import renderer_dir, renderer_manifest
    base = renderer_dir()
    mf = renderer_manifest()
    bad = [r for r, d in mf["files"].items()
           if hashlib.sha256((base / r).read_bytes()).hexdigest() != d]
    lic = json.loads((base / "LICENSES" / "packages.json").read_text())
    missing = [f for e in lic["packages"] for f in e["files"] if not (base / f).is_file()]
    print(json.dumps({"files": len(mf["files"]), "bad": bad, "build": mf["build"],
                      "packages": len(lic["packages"]), "missing_texts": missing,
                      "licences": sorted({e["license"] for e in lic["packages"]}),
                      "dir": str(base)}))
""")


def _tree_digest(root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(root.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            h.update(
                p.relative_to(root).as_posix().encode() + hashlib.sha256(p.read_bytes()).digest()
            )
    return h.hexdigest()


@pytest.fixture(scope="module")
def artifacts(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("BLOCKED: uv is needed to build the artifacts")
    check = subprocess.run(
        ["uv", "run", "python", "tools/build_assets.py", "--check"],
        cwd=REPO,
        capture_output=True,
        text=True,
    )
    assert check.returncode == 0, check.stderr  # no release artifact from stale assets
    dist = tmp_path_factory.mktemp("dist")
    subprocess.run(
        [uv, "build", "--out-dir", str(dist)],
        cwd=REPO,
        check=True,
        capture_output=True,
        timeout=600,
    )
    return {"wheel": next(dist.glob("*.whl")), "sdist": next(dist.glob("*.tar.gz"))}


@pytest.mark.parametrize("kind", ["wheel", "sdist"])
def test_installed_artifact_assets_and_local_customization_offline(
    kind: str,
    artifacts: dict[str, Path],
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
) -> None:
    _offline_ok()
    uv = shutil.which("uv")
    assert uv is not None
    root = tmp_path / f"{kind} install ✓"
    root.mkdir()
    bindir = _node_free_bin(root)
    venv = root / "venv"
    # The interpreter whose dependencies are in the uv cache (offline install).
    subprocess.run(
        [uv, "venv", "--quiet", "--python", sys.executable, str(venv)],
        check=True,
        capture_output=True,
    )
    py = venv / "bin" / "python"
    install_env = {
        "HOME": str(sandbox.home),
        "PATH": f"{venv / 'bin'}:{bindir}",
        "LANG": "C.UTF-8",
        "UV_OFFLINE": "1",
        "UV_CACHE_DIR": subprocess.run(
            [uv, "cache", "dir"], capture_output=True, text=True, check=True
        ).stdout.strip(),
    }
    r = subprocess.run(
        [
            UNSHARE,
            "-rn",
            uv,
            "pip",
            "install",
            "--quiet",
            "--offline",
            "--python",
            str(py),
            str(artifacts[kind]),
        ],
        env=install_env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: dependencies not in the uv cache ({r.stderr.strip()[-300:]})")
    assert r.returncode == 0, r.stderr
    probe = subprocess.run(
        ["sh", "-c", "command -v node || command -v npm || echo NO_NODE"],
        env=install_env,
        capture_output=True,
        text=True,
    )
    assert probe.stdout.strip() == "NO_NODE"

    v = subprocess.run(
        [str(py), "-c", VERIFY], cwd=root, capture_output=True, text=True, check=True
    )
    info: dict[str, Any] = json.loads(v.stdout)
    assert info["bad"] == [] and info["files"] > 50, info
    assert info["packages"] >= 100 and info["missing_texts"] == [], info
    assert str(venv) in info["dir"] and str(REPO) not in info["dir"]
    site = Path(info["dir"]).parent.parent
    before = _tree_digest(site)

    # the application's own directory
    app = root / "my app é"
    (app / "web").mkdir(parents=True)
    (app / "app.py").write_text(APP)
    shutil.copyfile(DRIVER, app / "driver.mjs")
    shutil.copyfile(FIX / "hybrid" / "counter.mjs", app / "web" / "counter.mjs")
    shutil.copyfile(
        FIX / "hybrid" / "react-widget" / "dist" / "widget.mjs", app / "web" / "widget.mjs"
    )
    (app / "web" / "app.css").write_text(".consumer-text { color: rgb(0, 128, 0); }\n")
    (app / "web" / "part.html").write_text("<p class='part'>from the app's own file</p>")
    (app / "web" / "logo.svg").write_text(
        "<svg xmlns='http://www.w3.org/2000/svg' width='4' height='4'/>"
    )
    outside = root / "outside"
    outside.mkdir()
    (outside / "outside.css").write_text("body{}")
    (outside / "outside.html").write_text("<b>no</b>")
    (root / "outside.css").write_text("body{}")
    (app / "escape.css").symlink_to(outside / "outside.css")

    result_file = root / "result.json"
    env = sandbox.env(
        {
            "PATH": f"{venv / 'bin'}:{bindir}",
            "RESULT_FILE": str(result_file),
            "APP_RUNTIME": str(runtime_bin),
            "OUTSIDE": str(outside),
        }
    )
    env.pop("PYTHONPATH", None)
    data, code, log = _run_until_result(
        ["sh", "-c", 'cd "$1" && exec "$2" app.py', "sh", str(app), str(py)],
        env,
        result_file,
        180,
    )
    assert data["ok"], (data, log[-3000:])
    assert code == 0, log[-3000:]
    assert data["accepted"] == [], data
    rej = data["rejected"]
    assert "'..' is not allowed" in rej["dotdot"]
    assert "outside the application directory" in rej["absolute"]
    assert "outside the application directory" in rej["symlink"]
    assert "inside the installed neutralino package" in rej["package"]
    assert "inside the installed neutralino package" in rej["package_js"]
    assert "outside the application directory" in rej["html_outside"]
    assert data["color"] == "rgb(0, 128, 0)"
    assert data["react_primary"] == "grape"
    assert ["js", {"name": "clicked", "data": {"count": 1}}] in data["events"]
    assert ["react", {"name": "inc", "data": {"n": 2}}] in data["events"]
    assert "from the app's own file" in data["html"]
    assert data["img_src"] == "custom/files/logo.svg"
    assert data["errors"] == []
    assert data["package_file"].startswith(str(venv))
    assert _tree_digest(site) == before, "the installed package was modified"
    stages = list((sandbox.home / ".cache" / "neutralino-python" / "ui-stage").iterdir())
    staged = [p for p in stages if (p / ".complete").is_file()]
    assert staged and all(not (p / "LICENSES").exists() for p in staged)
    assert any((p / "custom" / "js" / "widget.mjs").is_file() for p in staged)

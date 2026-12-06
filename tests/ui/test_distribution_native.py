"""F07 distribution on the real runtime (Linux, private Xvfb, offline).

* A-F07-01: a generated designer project's own wheel, installed with the SDK wheel
  (built by ``tools/build_dist.py``) into a fresh venv outside the checkout, runs from
  an empty directory with the network off: package only (no ``design/``), one console
  script, one version, no development module loaded.
* A-F07-01 / F03 review item 5: ``neutralino designer`` from the installed SDK wheel
  opens its window and closes cleanly (no Node on PATH, network off).
* F03 review item 4: the Designer's actual preview (``AppRun``, interpreter ``uv``)
  runs ``uv run --project ROOT app.py`` for a generated project offline (the SDK wheel
  built from this checkout through a test-only ``[tool.uv.sources]`` path, packages from
  the uv cache);
  the child's window appears, is captured, and stop ends the whole group.

Screenshots go to ``reports/final-cycle/F07/evidence/linux/`` when
``NEUTRALINO_F07_EVIDENCE=1``, otherwise to the test's temporary directory.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli
from neutralino.designer._run import AppRun
from neutralino.errors import RpcError
from tests.integration.test_packaging_native import UNSHARE, _node_free_bin, _offline_ok
from tests.support import native
from tests.ui.test_designer_native import (
    alive,
    descendants,
    group_members,
    settled,
    toplevel,
    until,
    x11_delete_window,
    x_screenshot,
)
from tests.unit.test_apptemplates import _uv_env  # pyright: ignore[reportPrivateUsage]

pytestmark = [pytest.mark.native, pytest.mark.e2e, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "reports" / "final-cycle" / "F07" / "evidence" / "linux"
NAME = "Wheel App"  # the window title (xwininfo escapes non-ASCII names); paths keep "✓"
DEV_MODULES = ("neutralino.development", "neutralino.designer", "neutralino.mcp", "neutralino.cli")
DEV_PREFIXES = tuple(m + "." for m in DEV_MODULES)

PROBE = """
import importlib.metadata as md, json, sys
import wheel_app.app as a
print(json.dumps({
    "file": a.__file__,
    "meta": [a.META.id, a.META.name, a.META.version],
    "dist": md.version("wheel-app"),
    "scripts": sorted(e.name for e in md.distribution("wheel-app").entry_points
                      if e.group == "console_scripts"),
    "modules": sorted(m for m in sys.modules if m.startswith("neutralino.")),
}))
"""


SDK_PROBE = """
import hashlib, importlib.metadata as md, json, pathlib, neutralino
pkg = pathlib.Path(neutralino.__file__).parent
print(json.dumps({
    "file": neutralino.__file__,
    "direct_url": md.distribution("neutralino-python").read_text("direct_url.json"),
    "sha": {r: hashlib.sha256((pkg / r).read_bytes()).hexdigest() for r in RELS},
}))
"""
# Files that differ from every released 0.3.0: equal hashes prove the SDK in the
# venv was built from this checkout, not taken from a cached PyPI release.
CHECKOUT_FILES = ("development/packaging.py", "development/managed.py", "mcp/server.py")


def assert_checkout_sdk(python: Path, env: dict[str, str], cwd: Path, origin: str) -> None:
    import hashlib

    code = f"RELS = {CHECKOUT_FILES!r}\n" + SDK_PROBE
    r = subprocess.run([str(python), "-c", code], env=env, cwd=cwd, capture_output=True,
                       text=True, encoding="utf-8", timeout=120, check=False)  # fmt: skip
    assert r.returncode == 0, r.stderr
    info = json.loads(r.stdout)
    assert info["file"].startswith(str(python.parent.parent)), info["file"]
    assert origin in (info["direct_url"] or ""), info["direct_url"]
    src = REPO / "src" / "neutralino"
    want = {rel: hashlib.sha256((src / rel).read_bytes()).hexdigest() for rel in CHECKOUT_FILES}
    assert info["sha"] == want


def designed_project(dest: Path, name: str) -> Path:
    """A designer-template project whose page shows a title and a button
    (the generated ui/main.py comes from the design)."""
    from neutralino.development.design_project import DesignProject

    assert cli.main(["init", str(dest), "--template", "designer", "--name", name]) == 0
    dp = DesignProject(dest)
    nodes = [
        {"id": "heading", "type": "Title", "props": {"text": f"{name} page", "order": 2}},
        {"id": "press", "type": "Button", "props": {"label": "Press"}},
    ]
    request = {
        "project_id": dp.load()["project_id"],
        "expected_revision": 1,
        "transaction_id": "f07",
        "commands": [
            {"op": "insert_node", "page": "main", "parent": "root", "slot": "children",
             "index": i, "node": n}
            for i, n in enumerate(nodes)
        ],
    }  # fmt: skip
    assert dp.apply(request)["revision"] == 2
    assert f"{name} page" in next(dest.glob("*/ui/main.py")).read_text(encoding="utf-8")
    return dest


def painted(display: str, wid: str, path: Path) -> bool:
    """Capture ``wid``; true once the capture is not blank (an app page with a
    focused, blinking input never gives two equal frames)."""
    x_screenshot(display, wid, path, blank_ok=True)
    return path.stat().st_size > 2000


def project_open(display: str, wid: str, path: Path) -> bool:
    """Capture the Designer; true once it shows an open project: its "Run app"
    button (top right, enabled only with a project) is green."""
    x_screenshot(display, wid, path, blank_ok=True)
    pixel = subprocess.run(
        ["convert", str(path), "-format", "%[fx:int(255*r)],%[fx:int(255*g)],%[fx:int(255*b)]",
         "-crop", "1x1+1213+20", "info:"],
        capture_output=True, text=True, encoding="utf-8", timeout=30, check=True,
    ).stdout  # fmt: skip
    r, g, b = (int(v) for v in pixel.strip().split(","))
    return g > 150 and r < 120 and b < 140


def out_dir(tmp_path: Path) -> Path:
    if os.environ.get("NEUTRALINO_F07_EVIDENCE") == "1":
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        return EVIDENCE
    return tmp_path


def _uv() -> str:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("BLOCKED: uv is not installed")
    return uv


@pytest.fixture(scope="module")
def sdk_wheel(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The SDK wheel from the canonical release build (verified, summed)."""
    _uv()
    if shutil.which("node") is None or not (REPO / "node_modules").is_dir():
        pytest.skip("BLOCKED: tools/build_dist.py needs Node and node_modules")
    out = tmp_path_factory.mktemp("sdk-dist")
    r = subprocess.run(
        [
            sys.executable,
            "-I",
            str(REPO / "tools" / "build_dist.py"),
            "--no-prepare",  # other tests read the staged renderer meanwhile
            "--out",
            str(out),
        ],
        cwd=REPO,
        env={**os.environ, "UV_OFFLINE": "1"},  # the build backend from the uv cache only
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=900,
        check=False,
    )
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: uv_build not in the uv cache ({r.stderr.strip()[-300:]})")
    assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
    assert "build_dist: OK" in r.stdout
    (wheel,) = out.glob("*.whl")
    return wheel


def install(root: Path, *wheels: Path) -> Path:
    """A fresh venv outside the checkout with ``wheels``, installed with the
    network off (dependencies from the uv cache)."""
    uv = _uv()
    venv = root / "venv"
    subprocess.run(
        [uv, "venv", "--quiet", "--python", sys.executable, str(venv)],
        check=True,
        capture_output=True,
    )
    env = {
        k: v
        for k, v in os.environ.items()
        if k == "UV_CACHE_DIR" or not k.startswith(("UV_", "VIRTUAL_ENV"))
    }  # offline: the packages come from the uv cache this session uses (CI sets UV_CACHE_DIR)
    env["PYTHONPATH"] = ""
    r = subprocess.run(
        [UNSHARE, "-rn", uv, "pip", "install", "--quiet", "--offline", "--python",
         str(venv / "bin" / "python"), *map(str, wheels)],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=600, check=False,
    )  # fmt: skip
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: dependencies not in the uv cache ({r.stderr.strip()[-300:]})")
    assert r.returncode == 0, r.stderr
    return venv


def offline_popen(
    argv: list[str], env: dict[str, str], cwd: Path, log: Path
) -> subprocess.Popen[bytes]:
    with log.open("wb") as f:
        return subprocess.Popen(
            [UNSHARE, "-rn", "sh", "-c", 'ip link set lo up && exec "$0" "$@"', *argv],
            env=env,
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=f,
            stderr=f,
            start_new_session=True,
            preexec_fn=native.child_preexec(),
        )


def stop_group(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait(10)


def installed_env(
    sandbox: native.Sandbox, venv: Path, bindir: Path, runtime_bin: Path
) -> dict[str, str]:
    env = sandbox.env(
        {
            "PATH": f"{venv / 'bin'}:{bindir}",
            "NEUTRALINO_RUNTIME": str(runtime_bin),
            "NEUTRALINO_PYTHON_CACHE": os.environ["NEUTRALINO_PYTHON_CACHE"],
        }
    )
    env.pop("PYTHONPATH", None)
    return env


async def test_generated_app_wheel_runs_installed_outside_the_checkout(
    sdk_wheel: Path, sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    _offline_ok()
    uv = _uv()
    proj = tmp_path / "proj"
    designed_project(proj, NAME)
    assert (proj / "design" / "project.json").is_file()
    dist = tmp_path / "app-dist"
    env = {
        k: v
        for k, v in os.environ.items()
        if k == "UV_CACHE_DIR" or not k.startswith(("UV_", "VIRTUAL_ENV"))
    }  # offline: the packages come from the uv cache this session uses (CI sets UV_CACHE_DIR)
    env.update(UV_OFFLINE="1", UV_NO_CONFIG="1", UV_PYTHON=sys.executable)
    r = subprocess.run(
        [UNSHARE, "-rn", uv, "build", "--wheel", "--out-dir", str(dist), str(proj)],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=600, check=False,
    )  # fmt: skip
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: uv_build not in the uv cache ({r.stderr.strip()[-300:]})")
    assert r.returncode == 0, r.stderr[-3000:]
    (app_wheel,) = dist.glob("*.whl")

    # the wheel: the package and its metadata only, one console script
    with zipfile.ZipFile(app_wheel) as z:
        names = z.namelist()
        entry_points = z.read("wheel_app-0.1.0.dist-info/entry_points.txt").decode("utf-8")
    assert {n.split("/")[0] for n in names} == {"wheel_app", "wheel_app-0.1.0.dist-info"}
    assert "wheel_app/_app_metadata.json" in names and "wheel_app/assets/icon.png" in names
    assert "wheel_app/ui/main.py" in names
    assert not any("design/" in n or n.endswith("project.json") for n in names), names
    assert entry_points.strip().splitlines() == [
        "[console_scripts]",
        "wheel-app = wheel_app.app:main",
    ]

    root = tmp_path / "installed ✓"
    root.mkdir()
    venv = install(root, sdk_wheel, app_wheel)
    bindir = _node_free_bin(root)
    empty = root / "empty"
    empty.mkdir()
    run_env = installed_env(sandbox, venv, bindir, runtime_bin)
    probe = subprocess.run(
        [UNSHARE, "-rn", str(venv / "bin" / "python"), "-c", PROBE],
        env=run_env, cwd=empty, capture_output=True, text=True, encoding="utf-8", timeout=120,
        check=False,
    )  # fmt: skip
    assert probe.returncode == 0, probe.stderr
    info = json.loads(probe.stdout)
    assert info["file"].startswith(str(venv)) and str(REPO) not in info["file"]
    assert info["meta"] == ["org.example.wheelapp", NAME, "0.1.0"] and info["dist"] == "0.1.0"
    assert info["scripts"] == ["wheel-app"]
    loaded_dev = [m for m in info["modules"] if m in DEV_MODULES or m.startswith(DEV_PREFIXES)]
    assert loaded_dev == [], loaded_dev
    assert_checkout_sdk(venv / "bin" / "python", run_env, empty, sdk_wheel.name)

    # the console script, offline, from an empty directory: the window opens, SIGINT ends it
    log = root / "app.log"
    proc = offline_popen([str(venv / "bin" / "wheel-app")], run_env, empty, log)
    try:
        wid = await until(lambda: toplevel(sandbox.display, NAME), 90, "the app window")
        shot = out_dir(tmp_path) / "f07-01-installed-app.png"
        await until(lambda: painted(sandbox.display, wid, shot), 30, "a painted frame", 0.5)
        started = descendants(proc.pid)
        os.killpg(proc.pid, signal.SIGINT)
        await until(lambda: proc.poll() is not None, 30, "the app to exit")
        await until(lambda: alive(started) == [], 10, "no process of the app left")
        assert toplevel(sandbox.display, NAME) is None
    finally:
        stop_group(proc)
    assert "Traceback" not in log.read_text(encoding="utf-8", errors="replace")


async def test_designer_from_the_installed_wheel_opens_and_closes(
    sdk_wheel: Path, sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    _offline_ok()
    root = tmp_path / "designer install ✓"
    root.mkdir()
    venv = install(root, sdk_wheel)
    bindir = _node_free_bin(root)
    env = installed_env(sandbox, venv, bindir, runtime_bin)
    probe = subprocess.run(
        ["sh", "-c", "command -v node || command -v npm || echo NO_NODE"],
        env=env, capture_output=True, text=True, encoding="utf-8", check=False,
    )  # fmt: skip
    assert probe.stdout.strip() == "NO_NODE"
    where = subprocess.run(
        [str(venv / "bin" / "python"), "-c",
         "import neutralino.designer.app as a; print(a.__file__); print(a.designer_assets())"],
        env=env, cwd=root, capture_output=True, text=True, encoding="utf-8", check=True,
    ).stdout.splitlines()  # fmt: skip
    assert all(p.startswith(str(venv)) for p in where), where
    assert_checkout_sdk(venv / "bin" / "python", env, root, sdk_wheel.name)
    proj = root / "project"
    r = subprocess.run(
        [UNSHARE, "-rn", str(venv / "bin" / "neutralino"), "init", str(proj), "--template",
         "designer", "--name", "Designer Wheel"],
        env=env, cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=120,
        check=False,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr

    log = root / "designer.log"
    proc = offline_popen([str(venv / "bin" / "neutralino"), "designer", str(proj)], env, root, log)
    try:
        wid = await until(
            lambda: toplevel(sandbox.display, "Neutralino Designer"), 90, "the Designer window"
        )
        shot = out_dir(tmp_path) / "f07-01-installed-designer.png"
        await until(lambda: settled(sandbox.display, wid, shot), 60, "a settled frame", 0.5)
        await until(
            lambda: project_open(sandbox.display, wid, shot), 60, "the project in the Designer", 0.5
        )
        assert proc.poll() is None
        started = descendants(proc.pid)
        assert len(started) >= 2, started  # Python and its runtime
        x11_delete_window(sandbox.display, wid)
        await until(lambda: proc.poll() is not None, 30, "the Designer to exit")
        assert proc.returncode == 0, log.read_text(encoding="utf-8", errors="replace")[-3000:]
        await until(lambda: alive(started) == [], 10, "no process of the Designer left")
        assert group_members(proc.pid) == []
        assert toplevel(sandbox.display, "Neutralino Designer") is None
    finally:
        stop_group(proc)
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "Traceback" not in text, text[-3000:]


async def test_designer_preview_runs_a_generated_project_with_uv_offline(
    sdk_wheel: Path,
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _uv()
    proj = tmp_path / "preview app"
    designed_project(proj, "Preview App")
    wheel = tmp_path / "sdk" / sdk_wheel.name
    wheel.parent.mkdir()
    shutil.copyfile(sdk_wheel, wheel)
    with (proj / "pyproject.toml").open("a", encoding="utf-8") as f:
        # The SDK wheel built from this checkout, at a path new to uv. (A path
        # source naming the checkout itself is not rebuilt when sources change:
        # uv reused an older build; assert_checkout_sdk caught it.)
        f.write(f'\n[tool.uv.sources]\nneutralino-python = {{ path = "{wheel.as_posix()}" }}\n')
    # The preview child inherits this process's environment (as in the Designer):
    # replace it whole, so nothing of the user's session (DISPLAY, WAYLAND_DISPLAY,
    # D-Bus) reaches the app; only the private display and the test profile do.
    shots = out_dir(tmp_path)  # before the environment is replaced
    uv_vars = {k: v for k, v in _uv_env(tmp_path).items() if k.startswith("UV_")}
    env = sandbox.env(
        {
            "NEUTRALINO_RUNTIME": str(runtime_bin),
            "NEUTRALINO_PYTHON_CACHE": os.environ["NEUTRALINO_PYTHON_CACHE"],
            **uv_vars,
        }
    )
    for k in list(os.environ):
        if k not in env:
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert os.environ["DISPLAY"] == sandbox.display and "WAYLAND_DISPLAY" not in os.environ

    run = AppRun()  # the Designer's default: interpreter "uv"
    assert run.interpreter == "uv"
    pgid = run.start(proj, approved=True)["pid"]
    job = run.jobs.get(run.job_id or "")
    assert job["argv"] == ["uv", "run", "--project", str(proj.resolve()), "app.py"]
    try:
        wid = await until(
            lambda: run.state()["exit_code"] is None and toplevel(sandbox.display, "Preview App"),
            300,
            "the preview window (uv sync offline, then the app)",
            interval=0.2,
        )
        assert run.state()["running"], run.state()["log_tail"]
        await until(
            lambda: painted(sandbox.display, wid, shots / "f07-preview-uv.png"),
            30,
            "a painted frame",
            0.5,
        )
        # The Designer's capture of the child's own window. CONFLICT says "another
        # window covers the app window; bring the app to the front and try again": the
        # worker's Xvfb has no window manager, so a window of an earlier test can lie
        # on top (seen on CI). Do what the message says, as a user would, then retry.
        shots_taken: list[dict[str, Any]] = []

        def captured() -> bool:
            try:
                shots_taken.append(run.screenshot())
            except RpcError as e:
                if e.code != "CONFLICT":
                    raise
                conflicts.append(e.details)
                subprocess.run(
                    ["xdotool", "windowraise", str(wid)],
                    env={**os.environ, "DISPLAY": sandbox.display},
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
                return False
            return True

        conflicts: list[Any] = []
        try:
            await until(captured, 30, "the app window uncovered for a screenshot", 0.5)
        except AssertionError:
            # name what covers it: title, owning pid and its command line
            seen: list[str] = []
            for wid_ in (conflicts[-1] or {}).get("covering", []) if conflicts else []:
                info = subprocess.run(
                    ["xprop", "-id", wid_, "WM_NAME", "_NET_WM_PID", "WM_CLASS"],
                    env={**os.environ, "DISPLAY": sandbox.display},
                    capture_output=True, text=True, timeout=10, check=False,
                ).stdout  # fmt: skip
                m = re.search(r"_NET_WM_PID\(CARDINAL\) = (\d+)", info)
                cmd = ""
                if m:
                    with contextlib.suppress(OSError):
                        cmd = (
                            Path(f"/proc/{m.group(1)}/cmdline")
                            .read_bytes()
                            .replace(b"\0", b" ")[:300]
                            .decode(errors="replace")
                        )
                seen.append(f"{wid_}: {info.strip()!r} cmd={cmd!r}")
            raise AssertionError(
                f"app window {conflicts[-1] if conflicts else None} covered by {seen}"
            ) from None
        shot = shots_taken[-1]
        png = base64.b64decode(shot["png_base64"])
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and shot["width"] > 100 and shot["height"] > 100
        members = descendants(pgid)
        assert len(members) >= 3, members  # uv, python, the runtime
        result = run.stop()
        assert result["exit_code"] is not None
        await until(lambda: alive(members) == [], 15, "no process of the preview left")
        assert group_members(pgid) == []
        assert toplevel(sandbox.display, "Preview App") is None
        # the preview's environment has the SDK built from this checkout
        child_py = tmp_path / "venv" / "bin" / "python"
        assert_checkout_sdk(child_py, dict(os.environ), tmp_path, sdk_wheel.name)
    finally:
        run.close()
        run.jobs.close()


async def test_managed_build_of_a_generated_project_installs_and_runs_offline(
    sdk_wheel: Path,
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A-F07-03 (Linux installer): ``neutralino init``, ``uv lock`` (the SDK from
    the wheel built here), ``build --mode managed``, ``install.sh`` into a private
    HOME, then the installed launcher starts the app offline; the installed
    version holds the runtime-only payload."""
    _offline_ok()
    uv = _uv()
    proj = tmp_path / "managed app"
    assert cli.main(["init", str(proj), "--name", "Managed App"]) == 0
    wheel = tmp_path / "sdk" / sdk_wheel.name
    wheel.parent.mkdir()
    shutil.copyfile(sdk_wheel, wheel)
    with (proj / "pyproject.toml").open("a", encoding="utf-8") as f:
        f.write(f'\n[tool.uv.sources]\nneutralino-python = {{ path = "{wheel.as_posix()}" }}\n')
    r = subprocess.run([uv, "lock"], cwd=proj, env=_uv_env(tmp_path), capture_output=True,
                       text=True, encoding="utf-8", timeout=300, check=False)  # fmt: skip
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: the lock's packages are not in the uv cache ({r.stderr[-200:]})")
    assert r.returncode == 0, r.stderr
    house = tmp_path / "wheelhouse"
    house.mkdir()
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(runtime_bin))
    argv = ["build", "--project", str(proj), "--mode", "managed", "--wheelhouse", str(house)]
    assert cli.main(argv) == 0
    bundle = proj / "dist" / "managed-app-managed"
    manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["mode"] == "managed" and manifest["app"]["version"] == "0.1.0"
    assert {e["path"] for e in manifest["sdk_excluded"]} >= {"development", "designer", "mcp"}

    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    env = sandbox.env(
        {
            "HOME": str(home),
            "XDG_DATA_HOME": str(home / ".local" / "share"),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "XDG_CACHE_HOME": str(home / ".cache"),
            "XDG_STATE_HOME": str(home / ".local" / "state"),
            "PYTHON": sys.executable,
            "NEUTRALINO_PYTHON_CACHE": os.environ["NEUTRALINO_PYTHON_CACHE"],
        }
    )
    env.pop("PYTHONPATH", None)
    r = subprocess.run(
        [UNSHARE, "-rn", "sh", str(bundle / "install.sh"), "--no-desktop"],
        env=env, capture_output=True, text=True, encoding="utf-8", timeout=300, check=False,
    )  # fmt: skip
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr[-2000:]
    (version_dir,) = home.glob("**/versions/0.1.0")
    sdk = version_dir / "vendor" / "neutralino"
    assert (sdk / "ui").is_dir() and not (sdk / "development").exists()
    assert not (sdk / "designer").exists() and not (sdk / "_data" / "designer").exists()
    launcher = home / ".local" / "bin" / "org.example.managedapp"
    assert launcher.is_file()

    log = tmp_path / "managed.log"
    proc = offline_popen([str(launcher)], env, tmp_path, log)
    try:
        wid = await until(lambda: toplevel(sandbox.display, "Managed App"), 90, "the app window")
        shot = out_dir(tmp_path) / "f07-03-managed-installed.png"
        await until(lambda: painted(sandbox.display, wid, shot), 30, "a painted frame", 0.5)
        started = descendants(proc.pid)
        os.killpg(proc.pid, signal.SIGINT)
        await until(lambda: proc.poll() is not None, 30, "the app to exit")
        await until(lambda: alive(started) == [], 10, "no process of the app left")
        assert toplevel(sandbox.display, "Managed App") is None
    finally:
        stop_group(proc)
    text = log.read_text(encoding="utf-8", errors="replace")
    assert "Traceback" not in text, text[-3000:]

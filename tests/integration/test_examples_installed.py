"""P08.03/P08.04: the packaged example applications from a freshly installed wheel.

The wheel is built from the checkout and installed offline (``unshare -rn``,
dependencies from the uv cache) into a new venv outside the repository, with a
PATH without Node/npm. From the installed package only:

* ``neutralino examples list --json`` names every example of
  ``examples/packaged.txt`` with its README's first line, and
  ``neutralino examples export`` writes each one; no export names a path of
  this checkout or imports ``tests``;
* each exported Python example runs offline on the private Xvfb: as documented
  (``python app.py`` opens its window, Ctrl-C stops it) and through a small
  harness that runs the example's own ``main()`` (UI examples, with the test
  page driver added) or its module (custom frontends, with the RPC traffic
  logged) and checks the documented text, the calls the page makes to Python
  and, for the file manager, a second window in its own session;
* ``neutralino build`` turns each Node-free example into a portable app, and
  the built hybrid app starts from its ``run.sh``;
* the React example is built from the export with ``npm ci --offline`` and
  ``npm run build`` (the SDK files come from the installed package), then runs
  with no Node on PATH.

Screenshots go to ``$EXAMPLES_SCREENS_DIR`` when it is set (P08 evidence).
The updater example has its own test (``test_example_updater.py``).
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import signal
import subprocess
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

from tests.integration.test_explorer_install import (  # wheel: the module fixture
    _install,
    _x11_windows,
    wheel,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from tests.integration.test_packaging_native import UNSHARE, _offline_ok, _run_until_result
from tests.support import native
from tests.ui.support import DRIVER

pytestmark = [pytest.mark.native, pytest.mark.e2e, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
SETTINGS_FILE = {
    "profile": {"name": "Robin Quinn", "email": "robin.quinn@example.com"},
    "appearance": {"color_scheme": "dark", "primary": "teal", "accent": "#7950f2"},
}

# UI examples: run through their own main(); the texts must appear in the page.
UI: dict[str, dict[str, Any]] = {
    "settings": {
        "title": "Settings",
        "argv": ["settings.json"],
        "texts": [
            "Settings",
            "Profile",
            "Security",
            "Notifications",
            "Appearance",
            "Advanced",
            "Save profile",
            "RQ",
        ],  # RQ: the avatar of the name in settings.json
    },
    "crud": {
        "title": "Inventory",
        "texts": ["Inventory", "Add item", "100,000 items", "item 000000", "hardware"],
    },
    "monitor": {
        "title": "System",
        "texts": ["System", "Live", "Runtime", "Jobs", "Python log", "sample 2"],
    },
    "editor": {
        "title": "Editor",
        "texts": ["Editor", "Open file", "New file", "No file open"],
        "steps": [
            {"op": "chooseOption", "key": "files", "label": "notes.md"},
            {"op": "waitSelector", "selector": "body *", "text": "notes.md (markdown)"},
            {"op": "waitSelector", "selector": "h1", "text": "Release notes"},
        ],
    },
    "dashboard": {
        "title": "Dashboard",
        "texts": [
            "Dashboard",
            "Overview",
            "Sales",
            "Orders",
            "Revenue per day",
            "Orders by status",
            "Live orders",
            "Start live orders",
        ],
    },
    "hybrid": {
        "title": "Hybrid components",
        "texts": [
            "Hybrid components",
            "Plain JavaScript component",
            "Compiled React component",
            "Clicks",
            "Increment",
            "Python saw 0 plain click(s) and React value 0.",
        ],
        "steps": [
            {"op": "clickSelector", "selector": ".plain-counter-button"},
            {"op": "clickSelector", "selector": ".plain-counter-button"},
            {"op": "clickSelector", "selector": ".react-counter-button"},
            {
                "op": "waitSelector",
                "selector": "body *",
                "text": "Python saw 2 plain click(s) and React value 1.",
            },
            {"op": "click", "key": "reset"},
            {
                "op": "waitSelector",
                "selector": "body *",
                "text": "Python saw 0 plain click(s) and React value 1.",
            },
        ],
    },
}
# Custom frontends: run as a module; the page's calls must reach Python.
RPC: dict[str, dict[str, Any]] = {
    "file-manager": {
        "titles": ["File manager", "File manager: docs"],
        "expect": [{"method": "list_dir", "params": {"path": "."}}],
        "calls": [
            {
                "fn": "open_window",
                "args": ["docs"],
                "expect": [
                    {"method": "list_dir", "params": {"path": "docs"}, "in_new_window": True}
                ],
            },
        ],
    },
    "vanilla": {"titles": ["Long task"], "expect": [{"method": "ping", "params": None}]},
}
NODE_FREE = ["settings", "file-manager", "crud", "monitor", "editor", "dashboard", "hybrid",
             "vanilla", "updater"]  # fmt: skip

RUNNER = textwrap.dedent('''
    """Runs one exported example from the installed package and records what it shows."""
    import asyncio, importlib.util, json, os, re, runpy, subprocess, sys, time
    from pathlib import Path

    SPEC = json.loads(os.environ["EXAMPLE_SPEC"])
    APP = Path(SPEC["app"])
    RESULT = Path(os.environ["RESULT_FILE"])
    result = {"ok": False, "texts": [], "steps": 0, "windows": {}, "calls": [], "seen": []}


    def x11(title, deadline=30.0):
        end = time.monotonic() + deadline
        while True:
            out = subprocess.run(["xdotool", "search", "--name", "^" + re.escape(title) + "$"],
                                 capture_output=True, text=True).stdout.split()
            if out or time.monotonic() > end:
                return len(out)
            time.sleep(0.1)  # external X11 state: no event to wait on


    def screenshot():
        # Evidence only (nothing is asserted on it): WebKit paints lazily-loaded editors
        # and charts a moment after the DOM is complete, and paint has no page event.
        if SPEC.get("screenshot"):
            time.sleep(2.0)
            subprocess.run(["import", "-window", "root", SPEC["screenshot"]], check=True)


    def run_ui():
        from neutralino import ui

        spec = importlib.util.spec_from_file_location("example_app", APP)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = mod
        spec.loader.exec_module(mod)
        built = {}
        original = mod.build

        def build(app, *args, **kwargs):
            built.update(original(app, *args, **kwargs))
            return built

        mod.build = build

        async def run(self):
            self.add_js_module(APP.parent / "_test_driver.mjs")
            await self.start()
            try:
                w = await self.wait_for_window(timeout=60)
                s = w.session

                async def drive(op, **kw):
                    return await s.endpoint.invoke("uitest." + op, kw, peer=s.peer, timeout=40)

                end = time.monotonic() + 60
                while True:
                    try:
                        await drive("state")
                        break
                    except Exception:
                        if time.monotonic() > end:
                            raise
                        await asyncio.sleep(0.05)
                for text in SPEC["texts"]:
                    await drive("waitSelector", selector="body *", text=text, timeout=30000)
                    result["texts"].append(text)
                for step in SPEC.get("steps", []):
                    step = dict(step)
                    op = step.pop("op")
                    if "key" in step:
                        step["id"] = built[step.pop("key")].id
                    if op == "waitSelector":
                        step.setdefault("timeout", 30000)
                    await drive(op, **step)
                    result["steps"] += 1
                result["windows"] = {SPEC["title"]: x11(SPEC["title"])}
                screenshot()
                r = await drive("smoke", ids=[])
                result["uiErrors"], result["errors"] = r["uiErrors"], r["errors"]
                result["ok"] = True
            finally:
                RESULT.write_text(json.dumps(result))
                await self.shutdown()
            return 0

        ui.AsyncApplication.run = run
        sys.argv = [str(APP), *SPEC.get("argv", [])]
        mod.main()


    def run_rpc():
        import neutralino
        from neutralino.rpc import RPC_EVENT, RpcEndpoint

        incoming, outgoing = [], []
        enqueue, on_event = RpcEndpoint._enqueue, RpcEndpoint._on_event

        def log_out(ep, peer, kind, rid, fields, **kw):
            outgoing.append({"kind": kind, "id": rid})
            enqueue(ep, peer, kind, rid, fields, **kw)

        async def log_in(ep, ev):
            if ev.name == RPC_EVENT and isinstance(ev.data, dict):
                incoming.append({"window": ep.client.extension_id, **ev.data})
            await on_event(ep, ev)

        RpcEndpoint._enqueue, RpcEndpoint._on_event = log_out, log_in

        def answered(exp, main, new):
            for m in list(incoming):
                if m.get("kind") != "request" or m.get("method") != exp["method"]:
                    continue
                if exp.get("params") is not None and m.get("params") != exp["params"]:
                    continue
                if exp.get("in_new_window") and m["window"] != new:
                    continue
                if not exp.get("in_new_window") and main is not None and m["window"] != main:
                    continue
                if any(o["id"] == m["id"] and o["kind"] == "result" for o in list(outgoing)):
                    return m
            return None

        def wait_for(exp, main=None, new=None):
            end = time.monotonic() + 60
            while (m := answered(exp, main, new)) is None:
                if time.monotonic() > end:
                    raise TimeoutError(f"no answered {exp} in {incoming[-10:]}")
                time.sleep(0.05)  # the log is filled by the SDK's loop thread
            result["seen"].append([m["method"], m["params"], m["window"]])
            return m

        def run(self, *args, **kwargs):
            self.start()
            try:
                main = None
                for exp in SPEC["expect"]:
                    main = wait_for(exp)["window"]
                for call in SPEC.get("calls", []):
                    value = getattr(sys.modules["__main__"], call["fn"])(*call["args"])
                    result["calls"].append(value)
                    for exp in call.get("expect", []):
                        wait_for(exp, main, value)
                result["windows"] = {t: x11(t) for t in SPEC["titles"]}
                screenshot()
                result["main_window"] = main
                result["ok"] = True
            finally:
                RESULT.write_text(json.dumps(result))
                self.shutdown()
            return 0

        neutralino.Application.run = run
        sys.argv = [str(APP)]
        runpy.run_path(str(APP), run_name="__main__")


    run_ui() if SPEC["kind"] == "ui" else run_rpc()
''')


@pytest.fixture(scope="module")
def installed(
    wheel: Path,  # noqa: F811
    sandbox: native.Sandbox,
    tmp_path_factory: pytest.TempPathFactory,
) -> tuple[Path, Path, Path]:
    _offline_ok()
    root = tmp_path_factory.mktemp("examples install ✓")
    venv, bindir = _install(wheel, root, sandbox)
    return root, venv, bindir


def _env(
    sandbox: native.Sandbox, venv: Path, bindir: Path, runtime: Path, **extra: str
) -> dict[str, str]:
    tools = bindir / "x11"
    if not tools.exists():  # xdotool and import for the window checks and screenshots
        tools.mkdir()
        for tool in ("xdotool", "import"):
            src = shutil.which(tool, path="/usr/bin:/bin")
            assert src, f"{tool} is needed for the window checks"
            (tools / tool).symlink_to(src)
    tmp = bindir.parent / "tmp"  # the examples' temporary data folders
    tmp.mkdir(exist_ok=True)
    env = sandbox.env(
        {"PATH": f"{venv / 'bin'}:{bindir}:{tools}", "NEUTRALINO_RUNTIME": str(runtime),
         "TMPDIR": str(tmp), **extra}
    )  # fmt: skip
    env.pop("PYTHONPATH", None)
    return env


@pytest.fixture(scope="module")
def exports(installed: tuple[Path, Path, Path]) -> dict[str, Path]:
    root, venv, _ = installed
    neutralino = str(venv / "bin" / "neutralino")
    listed = json.loads(
        subprocess.run(
            [neutralino, "examples", "list", "--json"],
            cwd=root, capture_output=True, text=True, check=True,
        ).stdout
    )  # fmt: skip
    packaged = [
        ln.split("#", 1)[0].split()
        for ln in (REPO / "examples" / "packaged.txt").read_text().splitlines()
    ]
    wanted = {w[-1]: w[0] for w in packaged if w}
    assert sorted(e["name"] for e in listed) == sorted(wanted)
    out: dict[str, Path] = {}
    for entry in listed:
        name = entry["name"]
        readme = (REPO / "examples" / wanted[name] / "README.md").read_text("utf-8")
        assert entry["description"] == readme.splitlines()[0].lstrip("#").strip()
        dest = root / "exports" / name
        r = subprocess.run([neutralino, "examples", "export", name, str(dest)],
                           cwd=root, capture_output=True, text=True)  # fmt: skip
        assert r.returncode == 0, r.stderr
        files = [p for p in dest.rglob("*") if p.is_file()]
        assert (dest / "README.md") in files and files
        for p in files:
            text = p.read_bytes().decode("utf-8", errors="replace")
            assert str(REPO) not in text and "/home/" not in text, p
            if p.suffix == ".py":
                assert not re.search(r"^\s*(from|import)\s+tests\b", text, re.M), p
        out[name] = dest
    return out


def _run_harness(
    name: str, spec: dict[str, Any], dest: Path, env: dict[str, str], venv: Path, root: Path
) -> dict[str, Any]:
    shutil.copyfile(DRIVER, dest / "_test_driver.mjs")
    runner = root / "runner.py"
    runner.write_text(RUNNER)
    screens = os.environ.get("EXAMPLES_SCREENS_DIR")
    result_file = root / f"result-{name}.json"
    result_file.unlink(missing_ok=True)
    spec = {**spec, "app": str(dest / "app.py")}
    if screens:
        spec["screenshot"] = str(Path(screens) / f"{name}.png")
    env = {**env, "EXAMPLE_SPEC": json.dumps(spec), "RESULT_FILE": str(result_file)}
    try:
        data, code, log = _run_until_result(
            ["sh", "-c", 'cd "$1" && exec "$2" "$3"', "sh", str(dest), str(venv / "bin" / "python"),
             str(runner)],
            env, result_file, 300,
        )  # fmt: skip
    finally:
        (dest / "_test_driver.mjs").unlink()
    assert data["ok"], (data, log[-3000:])
    assert code == 0, log[-3000:]
    return data


def _documented_run(
    dest: Path, argv: list[str], title: str, env: dict[str, str], sandbox: native.Sandbox
) -> str:
    """``python app.py ARGS`` in the example folder: its window appears; Ctrl-C stops it."""
    assert _x11_windows(sandbox, title) == []
    proc = subprocess.Popen(
        [UNSHARE, "-rn", "sh", "-c", 'ip link set lo up && exec "$0" "$@"', "python", "app.py",
         *argv],
        cwd=dest, env=env, start_new_session=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 120
        while not _x11_windows(sandbox, title):
            assert proc.poll() is None, (proc.stdout.read() or b"").decode()[-3000:]  # type: ignore[union-attr]
            assert time.monotonic() < deadline, f"no window {title!r}"
            time.sleep(0.1)  # external X11 state: no event to wait on
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(60)
        deadline = time.monotonic() + 30
        while _x11_windows(sandbox, title):
            assert time.monotonic() < deadline, f"window {title!r} stayed open"
            time.sleep(0.1)
        return (proc.stdout.read() or b"").decode()  # type: ignore[union-attr]
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(10)


@pytest.mark.parametrize("name", sorted(UI))
def test_ui_example_from_wheel(
    name: str,
    installed: tuple[Path, Path, Path],
    exports: dict[str, Path],
    sandbox: native.Sandbox,
    runtime_bin: Path,
) -> None:
    root, venv, bindir = installed
    spec = UI[name]
    dest = exports[name]
    if name == "settings":
        (dest / "settings.json").write_text(json.dumps(SETTINGS_FILE))
    env = _env(sandbox, venv, bindir, runtime_bin)
    data = _run_harness(name, {"kind": "ui", **spec}, dest, env, venv, root)
    assert data["texts"] == spec["texts"] and data["steps"] == len(spec.get("steps", []))
    assert data["windows"] == {spec["title"]: 1}
    assert data["uiErrors"] == [] and data["errors"] == [], data
    _documented_run(dest, spec.get("argv", []), spec["title"], env, sandbox)
    if name == "settings":  # the file was read, never rewritten by merely viewing it
        assert json.loads((dest / "settings.json").read_text()) == SETTINGS_FILE


@pytest.mark.parametrize("name", sorted(RPC))
def test_custom_frontend_example_from_wheel(
    name: str,
    installed: tuple[Path, Path, Path],
    exports: dict[str, Path],
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
) -> None:
    root, venv, bindir = installed
    spec = RPC[name]
    dest = exports[name]
    extra: dict[str, str] = {}
    if name == "file-manager":
        fm = tmp_path / "fm root"
        (fm / "docs").mkdir(parents=True)
        (fm / "docs" / "readme.txt").write_text("synthetic\n")
        (fm / "notes.txt").write_text("synthetic\n")
        extra["FILE_MANAGER_ROOT"] = str(fm)
    env = _env(sandbox, venv, bindir, runtime_bin, **extra)
    data = _run_harness(name, {"kind": "rpc", **spec}, dest, env, venv, root)
    assert data["windows"] == {t: 1 for t in spec["titles"]}, data
    if name == "file-manager":
        new = data["calls"][0]
        assert isinstance(new, str) and new != data["main_window"]
        assert data["seen"][-1] == ["list_dir", {"path": "docs"}, new]
    out = _documented_run(dest, [], spec["titles"][0], env, sandbox)
    if name == "file-manager":
        assert f"managing {extra['FILE_MANAGER_ROOT']}" in out


def test_node_free_examples_build_portable(
    installed: tuple[Path, Path, Path],
    exports: dict[str, Path],
    sandbox: native.Sandbox,
    runtime_bin: Path,
) -> None:
    """``neutralino build`` (the documented build step) for every Node-free example;
    the built hybrid app starts from its run.sh."""
    root, venv, bindir = installed
    env = _env(sandbox, venv, bindir, runtime_bin)
    for name in NODE_FREE:
        if name == "updater":  # built with demo.py release (test_example_updater.py)
            continue
        dest = exports[name]
        r = subprocess.run(
            [UNSHARE, "-rn", str(venv / "bin" / "neutralino"), "build"],
            cwd=dest, env=env, capture_output=True, text=True, timeout=600,
        )  # fmt: skip
        assert r.returncode == 0, (name, r.stdout[-2000:], r.stderr[-2000:])
        built = dest / "dist" / name
        assert (built / "run.sh").is_file() and (built / "manifest.json").is_file(), name
        assert (built / "app" / "app.py").is_file(), name
    hybrid = exports["hybrid"] / "dist" / "hybrid"
    assert (hybrid / "app" / "components" / "widget.mjs").is_file()
    assert _x11_windows(sandbox, "Hybrid components") == []
    proc = subprocess.Popen(
        [UNSHARE, "-rn", "sh", "-c", 'ip link set lo up && exec "$0"', str(hybrid / "run.sh")],
        cwd=root, env=env, start_new_session=True,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 120
        while not _x11_windows(sandbox, "Hybrid components"):
            assert proc.poll() is None, (proc.stdout.read() or b"").decode()[-3000:]  # type: ignore[union-attr]
            assert time.monotonic() < deadline, "the built hybrid app showed no window"
            time.sleep(0.1)  # external X11 state: no event to wait on
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(60)
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(10)


def test_react_example_from_wheel(
    installed: tuple[Path, Path, Path],
    exports: dict[str, Path],
    sandbox: native.Sandbox,
    runtime_bin: Path,
) -> None:
    root, venv, bindir = installed
    dest = exports["react"]
    env = _env(sandbox, venv, bindir, runtime_bin)
    # without a build: the documented refusal
    r = subprocess.run([str(venv / "bin" / "python"), "app.py"], cwd=dest, env=env,
                       capture_output=True, text=True, timeout=60)  # fmt: skip
    assert r.returncode == 1 and "Build the frontend first" in r.stderr, r
    # the documented build (Node only here), with the SDK files from the installed package
    npm = shutil.which("npm")
    if npm is None:
        pytest.skip("BLOCKED: npm is needed to build the React frontend")
    # HOME is private here; npm still reads the machine's package cache (offline).
    cache = subprocess.run([npm, "config", "get", "cache"], capture_output=True, text=True,
                           timeout=60).stdout.strip()  # fmt: skip
    build_env = {
        **env,
        "PATH": f"{venv / 'bin'}:{Path(npm).parent}:/usr/bin:/bin",
        "npm_config_cache": cache,
    }
    ci = subprocess.run([npm, "ci", "--offline", "--no-audit", "--no-fund"], cwd=dest / "frontend",
                        env=build_env, capture_output=True, text=True, timeout=600)  # fmt: skip
    if ci.returncode != 0:
        pytest.skip(f"BLOCKED: npm ci --offline needs a filled npm cache ({ci.stderr[-300:]})")
    b = subprocess.run([npm, "run", "build"], cwd=dest / "frontend", env=build_env,
                       capture_output=True, text=True, timeout=600)  # fmt: skip
    assert b.returncode == 0, b.stdout[-2000:] + b.stderr[-2000:]
    assert "neutralino-bridge-" in b.stdout  # copied from the installed package
    assert (dest / "frontend" / "dist" / "index.html").is_file()
    shutil.rmtree(dest / "frontend" / "node_modules")
    spec = {"titles": ["React + Python"], "expect": [{"method": "memory", "params": None}]}
    data = _run_harness("react", {"kind": "rpc", **spec}, dest, env, venv, root)
    assert data["windows"] == {"React + Python": 1}
    _documented_run(dest, [], "React + Python", env, sandbox)

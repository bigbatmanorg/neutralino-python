"""P07.01-P07.03 on the real runtime under a private Xvfb.

* Every UI template (python-ui, hybrid, react), unchanged, built with
  ``neutralino build`` into a portable directory and started through its
  ``run.sh`` inside ``unshare -rn`` with a PATH that has no Node/npm: the
  page renders and its controls work (driven through tests/ui/driver.mjs).
* ``--mode managed`` with a real compiled dependency (NumPy): the wheel is
  downloaded at build time (the only step allowed network; skipped with a
  reason when offline), installed offline inside ``unshare -rn`` into an
  app-specific venv, and the installed launcher runs the app, whose page shows
  a value computed with NumPy. A wheelhouse for the wrong ABI is rejected.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli
from neutralino.development.templates import render_app_toml
from neutralino.devtools import build
from tests.support import native
from tests.ui.support import DRIVER

pytestmark = [pytest.mark.native, pytest.mark.e2e]
UNSHARE = shutil.which("unshare") or "unshare"

SMOKE_ENTRY = textwrap.dedent('''
    """Test entry shipped next to the unchanged template package: imports its
    app module, adds the test page driver, drives the page and writes a JSON result."""
    import json, os, time
    from pathlib import Path

    import native_smoke.app as template
    from neutralino import ui

    HERE = Path(template.__file__).resolve().parent  # the app's directory: its package
    MODE = os.environ["SMOKE_MODE"]
    result = {"ok": False, "mode": MODE}
    app = template.app
    app.add_js_module(HERE / "driver.mjs")


    def find(node, cls):
        found = [node] if isinstance(node, cls) else []
        for child in getattr(node, "children", ()) or ():
            found += find(child, cls)
        return found


    app.start()
    try:
        session = app.wait_for_window(timeout=60).session
        runner = app.native._runner

        async def drive(op, **kw):
            return await session.endpoint.invoke(
                "uitest." + op, kw, peer=session.peer, timeout=20
            )

        def call(op, **kw):
            return runner.run(drive(op, **kw), 30)

        def until(fn, timeout=20):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                value = fn()
                if value:
                    return value
                time.sleep(0.05)
            raise TimeoutError("condition not met")

        for _ in range(600):
            try:
                call("state")
                break
            except Exception:
                time.sleep(0.05)
        page = session.pages["/"]
        title = find(page, ui.Title)[0]
        text = find(page, ui.Text)[0]
        result["title"] = call("text", id=title.id)
        if MODE in ("python-ui", "designer"):
            name = find(page, ui.TextInput)[0]
            button = find(page, ui.Button)[0]
            call("type", id=name.id, text="Ada")
            call("click", id=button.id)
            want = "Hello, Ada!"
        elif MODE == "hybrid":
            until(lambda: call("selector", selector=".plain-counter-button"))
            call("clickSelector", selector=".plain-counter-button")
            call("clickSelector", selector=".plain-counter-button")
            want = "Counter clicked 2 time(s)."
            result["label"] = call("selector", selector=".plain-counter-label")
        else:
            until(lambda: call("selector", selector=".react-counter-button"))
            call("clickSelector", selector=".react-counter-button")
            want = "React widget value: 1"
            result["react_value"] = until(
                lambda: call("selector", selector=".react-counter-value") == ["1"]
            )
        result["text"] = until(lambda: (t := call("text", id=text.id)) == want and t)
        result["errors"] = call("state")["errors"]
        import neutralino

        result["sdk"] = neutralino.__file__
        result["ok"] = result["title"] == "Native Smoke ✓" and result["errors"] == []
    finally:
        Path(os.environ["RESULT_FILE"]).write_text(json.dumps(result))
        app.shutdown()
''')


def _offline_ok() -> None:
    if shutil.which("unshare") is None:
        pytest.skip("BLOCKED: unshare(1) not available")
    probe = subprocess.run(["unshare", "-rn", "true"], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip(f"BLOCKED: unshare -rn not permitted here ({probe.stderr.strip()[:120]})")


def _node_free_bin(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    """A PATH directory with only the tools the launchers need (no node/npm)."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    for tool in ("sh", "dirname", "ip", "python3"):
        src = shutil.which(tool, path="/usr/sbin:/usr/bin:/sbin:/bin")
        assert src, tool
        (bindir / tool).symlink_to(src)
    for name, target in (extra or {}).items():
        (bindir / name).symlink_to(target)
    for forbidden in ("node", "npm", "npx"):
        assert not (bindir / forbidden).exists()
    return bindir


def _run_until_result(argv: list[str], env: dict[str, str], result: Path, timeout: float) -> Any:
    proc = subprocess.Popen(
        [UNSHARE, "-rn", "sh", "-c", 'ip link set lo up && exec "$0" "$@"', *argv],
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline and proc.poll() is None:
            if result.exists():
                break
            time.sleep(0.1)
        with contextlib.suppress(subprocess.TimeoutExpired):
            proc.wait(30)
        log = (proc.stdout.read() or b"").decode() if proc.poll() is not None else ""  # type: ignore[union-attr]
        assert result.exists(), f"no result; exit={proc.poll()} log={log[-4000:]}"
        return json.loads(result.read_text()), proc.returncode, log
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(5)


@pytest.mark.parametrize("template", ["python-ui", "hybrid", "react"])
def test_template_portable_build_renders_without_node_or_network(
    template: str, sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    _offline_ok()
    proj = tmp_path / f"{template} app"
    assert cli.main(["init", str(proj), "--template", template, "--name", "Native Smoke ✓"]) == 0
    _build_and_drive(proj, template, sandbox, runtime_bin, tmp_path)


def test_designer_project_portable_build_runs_its_binding(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """A-F02-03: a designer project whose UI is generated from its design (a
    button bound to the user's function) builds and works in the runtime."""
    from neutralino.development.design_project import DesignProject

    _offline_ok()
    proj = tmp_path / "designer app"
    assert cli.main(["init", str(proj), "--template", "designer", "--name", "Native Smoke ✓"]) == 0
    dp = DesignProject(proj)

    def node(nid: str, ctype: str, **props: Any) -> dict[str, Any]:
        return {"id": nid, "type": ctype, "props": props}

    add = [
        node("heading", "Title", text="Native Smoke ✓", order=2),
        node("name", "TextInput", label="Your name", value=""),
        node("greet", "Button", label="Greet"),
        node("greeting", "Text", text="Type a name and press Greet."),
    ]
    commands: list[dict[str, Any]] = [
        {
            "op": "insert_node",
            "page": "main",
            "parent": "root",
            "slot": "children",
            "index": i,
            "node": n,
        }
        for i, n in enumerate(add)
    ]
    commands += [
        {
            "op": "set_function",
            "function": {
                "id": "say_hello",
                "module": "native_smoke.functions.hello",
                "callable": "say_hello",
                "execution": "sync",
                "parameters": [
                    {
                        "name": "name",
                        "kind": "positional_or_keyword",
                        "type": "str",
                        "required": True,
                    }
                ],
                "returns": "str",
            },
        },
        {
            "op": "set_binding",
            "binding": {
                "id": "greet_click",
                "page": "main",
                "trigger": {"node": "greet", "event": "click"},
                "function": "say_hello",
                "arguments": {"name": {"kind": "component", "node": "name", "property": "value"}},
                "result": {"node": "greeting", "property": "text"},
            },
        },
    ]
    request = {
        "project_id": dp.load()["project_id"],
        "expected_revision": 1,
        "transaction_id": "native-smoke",
        "commands": commands,
    }
    assert dp.apply(request)["revision"] == 2
    starter = proj / "native_smoke" / "functions" / "hello.py"
    assert "NotImplementedError" in starter.read_text("utf-8")  # the generated stub
    starter.write_text(  # the user's code
        "def say_hello(name: str) -> str:\n    return f\"Hello, {name or 'world'}!\"\n"
    )
    assert dp.validate() == []
    _build_and_drive(proj, "designer", sandbox, runtime_bin, tmp_path)


def _build_and_drive(
    proj: Path, mode: str, sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    template = mode
    (proj / "smoke_entry.py").write_text(SMOKE_ENTRY)
    shutil.copyfile(DRIVER, proj / "native_smoke" / "driver.mjs")
    out = build(proj, entry="smoke_entry.py", runtime_path=runtime_bin).out
    manifest = json.loads((out / "manifest.json").read_text())
    assert manifest["ui"]["files"] >= 10 and manifest["app"]["name"] == "Native Smoke ✓"
    system_python = shutil.which("python3", path="/usr/bin:/bin")
    assert system_python is not None
    result = tmp_path / "result.json"
    env = sandbox.env(
        {
            "RESULT_FILE": str(result),
            "SMOKE_MODE": template,
            "PYTHON": system_python,
            "PATH": str(_node_free_bin(tmp_path)),
        }
    )
    env.pop("PYTHONPATH", None)
    data, code, log = _run_until_result([str(out / "run.sh")], env, result, 120)
    assert data["ok"], (data, log[-3000:])
    assert data["sdk"].startswith(str(out / "vendor")), data
    assert data["text"], data
    assert code == 0, log[-3000:]
    stages = (sandbox.home / ".cache" / "neutralino-python" / "ui-stage").iterdir()
    staged = [p for p in stages if (p / ".complete").is_file()]
    assert staged, "the renderer is staged into the per-user cache at run time"


# ------------------------------------------------------------------ managed
NUMPY_APP = textwrap.dedent('''
    """Managed-install test app: NumPy from the app's venv, value shown on the page."""
    import asyncio, json, os, sys, tomllib
    from pathlib import Path

    import numpy
    from neutralino import ui

    HERE = Path(__file__).resolve().parent
    META = tomllib.loads((HERE / "app.toml").read_text())["app"]
    value = int(numpy.arange(1, 11).prod() // numpy.int64(1000))  # 10! // 1000 = 3628
    app = ui.AsyncApplication(title=META["name"], app_id=META["id"])
    app.add_js_module(HERE / "driver.mjs")
    with app.page("/"):
        label = ui.Text(f"numpy says {value}")


    async def main():
        result = {"ok": False}
        await app.start()
        try:
            s = (await app.wait_for_window(timeout=60)).session
            for _ in range(600):
                try:
                    await s.endpoint.invoke("uitest.state", {}, peer=s.peer, timeout=2)
                    break
                except Exception:
                    await asyncio.sleep(0.05)
            shown = await s.endpoint.invoke("uitest.text", {"id": label.id}, peer=s.peer, timeout=20)
            (app.paths.data_dir / "user-notes.txt").write_text("keep me")
            result.update(
                shown=shown,
                numpy=numpy.__version__,
                numpy_file=numpy.__file__,
                python=sys.executable,
                prefix=sys.prefix,
                data_dir=str(app.paths.data_dir),
                ok=shown == "numpy says 3628",
            )
        finally:
            Path(os.environ["RESULT_FILE"]).write_text(json.dumps(result))
            await app.shutdown()


    asyncio.run(main())
''')


def _online() -> bool:
    try:
        with socket.create_connection(("pypi.org", 443), timeout=5):
            return True
    except OSError:
        return False


def _ensurepip_python(version: str) -> str | None:
    exe = shutil.which(f"python{version}")
    if exe is None:
        return None
    probe = subprocess.run([exe, "-c", "import ensurepip, venv"], capture_output=True)
    return exe if probe.returncode == 0 else None


@pytest.mark.network
@pytest.mark.slow
def test_managed_numpy_install_offline_and_run(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _offline_ok()
    if not _online():
        pytest.skip("offline: this test downloads a NumPy wheel at build time")
    target = "3.12"
    py = _ensurepip_python(target)
    if py is None:
        pytest.skip(f"BLOCKED: no python{target} with venv/ensurepip on PATH")
    # Pin numpy with the hash of the wheel for the target (build-time network only).
    dl = tmp_path / "dl"
    helper = tmp_path / "pipvenv"
    subprocess.run([py, "-m", "venv", str(helper)], check=True, capture_output=True)
    subprocess.run(
        [
            str(helper / "bin" / "python"),
            "-m",
            "pip",
            "download",
            "--quiet",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--no-deps",
            "--dest",
            str(dl),
            "numpy",
        ],
        check=True,
        capture_output=True,
        timeout=600,
    )
    wheel = next(dl.glob("numpy-*.whl"))
    import hashlib

    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    version = wheel.name.split("-")[1]
    proj = tmp_path / "numpy app"
    # a flat project (app.py at the root, [package] requirements.txt)
    proj.mkdir()
    (proj / "app.toml").write_text(
        render_app_toml(app_id="org.example.numpydemo", name="NumPy Demo"), "utf-8"
    )
    (proj / "app.py").write_text(NUMPY_APP)
    shutil.copyfile(DRIVER, proj / "driver.mjs")
    (proj / "requirements.txt").write_text(f"numpy=={version} --hash=sha256:{digest}\n")
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(runtime_bin))
    # pip download for the target (the managed build's own download path)
    bundle = tmp_path / "bundle"
    assert (
        cli.main(
            [
                "build",
                "--project",
                str(proj),
                "--mode",
                "managed",
                "--python-version",
                target,
                "--out",
                str(bundle),
            ]
        )
        == 0
    )
    manifest = json.loads((bundle / "manifest.json").read_text())
    assert manifest["wheel_source"] == "pip download"
    assert [w["name"] for w in manifest["wheels"]] == ["numpy"]
    assert manifest["wheels"][0]["sha256"] == digest
    assert "numpy" in manifest["wheels"][0]["modules"]
    # the same wheel is refused for another ABI (wrong-ABI wheelhouse, exit 3)
    assert (
        cli.main(
            [
                "build",
                "--project",
                str(proj),
                "--mode",
                "managed",
                "--python-version",
                "3.11" if target != "3.11" else "3.13",
                "--wheelhouse",
                str(dl),
                "--out",
                str(tmp_path / "wrong"),
            ]
        )
        == cli.EXIT_VALIDATION
    )
    assert not (tmp_path / "wrong").exists()
    # offline install: no network namespace interfaces but loopback, no node on PATH;
    # python3 is the system interpreter, install.py switches to python3.12 on PATH
    bindir = _node_free_bin(tmp_path, {f"python{target}": str(Path(py).resolve())})
    env = sandbox.env({"PATH": str(bindir)})
    env.pop("PYTHONPATH", None)
    r = subprocess.run(
        [UNSHARE, "-rn", "sh", str(bundle / "install.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert r.returncode == 0, r.stderr + r.stdout
    data_dir = sandbox.home / ".local" / "share" / "org.example.numpydemo"
    pointer = json.loads((data_dir / "current.json").read_text())
    assert (pointer["current"], pointer["previous"], pointer["pending"], pointer["trial"]) == (
        "0.1.0",
        None,
        None,
        None,
    )
    assert (data_dir / "launcher.py").is_file()  # the command starts the update launcher
    venv = data_dir / "versions" / "0.1.0" / "venv"
    launcher = sandbox.home / ".local" / "bin" / "org.example.numpydemo"
    assert launcher.is_file()
    # run the installed app through its launcher, offline, on the real runtime
    result = tmp_path / "result.json"
    env["RESULT_FILE"] = str(result)
    out, code, log = _run_until_result([str(launcher)], env, result, 180)
    assert out["ok"], (out, log[-3000:])
    assert out["numpy"] == version
    assert out["numpy_file"].startswith(str(venv)), out
    assert out["prefix"] == str(venv)
    assert code == 0, log[-3000:]
    # uninstall keeps the data the app wrote; --purge removes it
    r = subprocess.run(
        [sys.executable, str(data_dir / "uninstall.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    assert not launcher.exists() and not (data_dir / "versions").exists()
    assert (data_dir / "user-notes.txt").read_text() == "keep me"
    r = subprocess.run(
        ["sh", str(bundle / "uninstall.sh"), "--purge"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0 and not data_dir.exists(), r.stderr

"""Hot restart, watch mode and the built portable app on the real runtime (T10, T14)."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from neutralino import AsyncApplication, RpcError
from neutralino._icon import RUNTIME_MIN_BYTES, png_size
from neutralino.bundle import read_bundle_config, read_bundle_file
from neutralino.devtools import Watcher, build, scaffold
from tests.support import native
from tests.support.apps import wait_x11_icon, x11_tools_available
from tests.support.rpc_page import COMPANION, PAGE

pytestmark = pytest.mark.native


async def test_hot_restart_invalidates_generation_and_settles_calls(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    fe = tmp_path / "fe"
    fe.mkdir()
    (fe / "index.html").write_text(PAGE)
    (fe / "neutralino.js").write_text(native.client_js_path().read_text())
    (fe / "python-bridge.mjs").write_text(COMPANION.read_text())
    app = AsyncApplication(fe, runtime=runtime_bin, env=sandbox.env(), native_allow_list="*")

    async def count(n: int):  # type: ignore[no-untyped-def]
        for i in range(n):
            yield i

    app.register("count", count, stream=True)
    app.register("ping", lambda: "pong")
    app.register("get_users", lambda department: [])
    async with app:
        await app.events.wait_for("pageReady", timeout=20)
        old_session = app.endpoint.session
        old_pid = app.process.pid if app.process else None
        slow = asyncio.create_task(app.frontend.invoke("page.slow", timeout=60))
        streaming = asyncio.create_task(
            app.frontend.invoke("page.run", {"scenario": "stream10k"}, timeout=120)
        )
        await asyncio.sleep(1.0)  # the page is mid-stream now
        await app.restart()
        for task in (slow, streaming):
            with pytest.raises(RpcError) as ei:
                await asyncio.wait_for(task, 10)
            assert ei.value.code == "DISCONNECTED"
        assert app.endpoint.session != old_session
        assert old_pid is not None and not Path(f"/proc/{old_pid}").exists()
        await app.events.wait_for("pageReady", timeout=20)  # a fresh page handshake
        assert await app.frontend.invoke("page.add", {"a": 20, "b": 22}) == 42
    assert await app.shutdown() == 143  # repeated shutdown is a no-op


WATCH_APP = textwrap.dedent("""
    import os
    from pathlib import Path
    from neutralino import Application

    LOG = Path(os.environ["WATCH_LOG"])
    app = Application(resources="frontend", runtime=os.environ["NEU_RT"], native_allow_list="*")
    app.start()
    with LOG.open("a") as f:
        f.write(f"start {os.getpid()}\\n")

    def loaded(ev):
        with LOG.open("a") as f:
            f.write(f"load {os.getpid()}\\n")

    app.events.on("pageLoaded", loaded)
    app.run()
""")

WATCH_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script src="/neutralino.js"></script></head><body>v1
<script>Neutralino.init(); Neutralino.events.on('ready', () =>
  Neutralino.events.broadcast('pageLoaded', Date.now()));</script></body></html>"""


def _wait_lines(log: Path, pred, timeout: float = 30) -> list[str]:  # type: ignore[no-untyped-def]
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        lines = log.read_text().splitlines() if log.exists() else []
        if pred(lines):
            return lines
        time.sleep(0.1)
    raise AssertionError(f"condition not met; log={log.read_text() if log.exists() else ''}")


def test_watch_reloads_frontend_and_restarts_backend(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    proj = tmp_path / "watched app"
    (proj / "frontend").mkdir(parents=True)
    (proj / "app.py").write_text(WATCH_APP)
    (proj / "frontend" / "index.html").write_text(WATCH_PAGE)
    (proj / "frontend" / "neutralino.js").write_text(native.client_js_path().read_text())
    log = tmp_path / "watch.log"
    env = sandbox.env({"WATCH_LOG": str(log), "NEU_RT": str(runtime_bin)})
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "src")
    w = Watcher(proj, "app.py", env=env, debounce=0.25, log=lambda m: None)
    import threading

    t = threading.Thread(target=w.run, kwargs={"max_seconds": 40}, daemon=True)
    t.start()
    try:
        lines = _wait_lines(log, lambda ls: any(x.startswith("load") for x in ls))
        first_pid = lines[0].split()[1]
        (proj / "frontend" / "index.html").write_text(WATCH_PAGE.replace("v1", "v2"))
        _wait_lines(log, lambda ls: sum(x.startswith("load") for x in ls) >= 2)
        assert w.reloads == 1 and w.restarts == 0
        (proj / "app.py").write_text(WATCH_APP + "\n# changed\n")
        lines = _wait_lines(log, lambda ls: sum(x.startswith("start") for x in ls) >= 2)
        second_pid = [x for x in lines if x.startswith("start")][-1].split()[1]
        assert second_pid != first_pid and w.restarts == 1
        assert not Path(f"/proc/{first_pid}").exists()
    finally:
        w.stop_app()
        t.join(5)


BUILT_APP = textwrap.dedent("""
    import json, os, sys
    from pathlib import Path
    import neutralino
    from neutralino import Application

    app = Application(resources="frontend", config="neutralino.config.json")

    @app.expose()
    def greet(name: str) -> str:
        Path(os.environ["RESULT_FILE"]).write_text(json.dumps({
            "name": name, "python": sys.executable, "sdk": neutralino.__file__}))
        return "hi " + name

    app.run()
""")

BUILT_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<script src="neutralino.js"></script></head><body>built
<script type="module">
import { PythonBackend } from './python-bridge.mjs';
Neutralino.init();
const b = new PythonBackend(NL_PYTHON_EXTENSION_ID);
b.ready().then(() => b.invoke('greet', { name: 'offline ✓' }));
</script></body></html>"""


@pytest.mark.skipif(shutil.which("unshare") is None, reason="unshare(1) not available")
def test_built_app_runs_offline_without_node(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    probe = subprocess.run(["unshare", "-rn", "true"], capture_output=True, text=True)
    if probe.returncode != 0:
        # e.g. GitHub's ubuntu-24.04 runners restrict unprivileged user namespaces.
        pytest.skip(f"BLOCKED: unshare -rn not permitted here ({probe.stderr.strip()[:120]})")
    proj = tmp_path / "proj"
    assert not scaffold(proj, name="Offline").conflicts
    (proj / "app.py").write_text(BUILT_APP)
    (proj / "frontend" / "index.html").write_text(BUILT_PAGE)
    out = build(proj, runtime_path=runtime_bin).out
    system_python = shutil.which("python3", path="/usr/bin:/bin")
    assert system_python is not None
    # Minimal PATH without node/npm: only what run.sh itself needs.
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("sh", "dirname", "ip"):
        src = shutil.which(tool, path="/usr/sbin:/usr/bin:/sbin:/bin")
        assert src, tool
        (bindir / tool).symlink_to(src)
    result = tmp_path / "result.json"
    env = sandbox.env({"RESULT_FILE": str(result), "PYTHON": system_python, "PATH": str(bindir)})
    env.pop("PYTHONPATH", None)
    proc = subprocess.Popen(
        [
            str(shutil.which("unshare")),
            "-rn",
            "sh",
            "-c",
            'ip link set lo up && exec "$0"',
            str(out / "run.sh"),
        ],
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and not result.exists():
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        log = "" if proc.poll() is None else (proc.stdout.read() or b"").decode()  # type: ignore[union-attr]
        assert result.exists(), f"built app did not answer; exit={proc.poll()} log={log[-3000:]}"
        data = json.loads(result.read_text())
        assert data["name"] == "offline ✓"
        assert data["python"] == system_python
        assert data["sdk"].startswith(str(out / "vendor"))
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(5)
    assert proc.returncode == 0, (proc.stdout.read() or b"").decode()[-3000:]  # type: ignore[union-attr]


def test_doctor_smoke_uses_loopback_hidden_window(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    env = sandbox.env({"NEUTRALINO_RUNTIME": str(runtime_bin)})
    out = subprocess.run(
        [sys.executable, "-m", "neutralino.cli", "doctor", "--smoke", "--json"],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    data = json.loads(out.stdout)
    smoke = next(c for c in data["checks"] if c["check"] == "smoke")
    assert smoke["status"] == "ok" and "hidden window, 127.0.0.1" in smoke["detail"], smoke


def test_bundle_build_runs_the_verified_neu_and_the_built_app(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """A22: the real --bundle path, strictly offline from the npm cache. The
    pinned neu tarball is verified against the lock before it runs; the built
    app (fixed launcher -> boot.py -> NEUTRALINO_RESOURCES) answers from the bundle."""
    from neutralino.errors import ValidationError
    from neutralino.runtime import LOCK

    if shutil.which("npx") is None or shutil.which("npm") is None:
        pytest.skip("BLOCKED: npm/npx not installed (needed at build time for --bundle)")
    proj = tmp_path / "proj"
    assert not scaffold(proj, name="Bundled").conflicts
    # A config that names no icon (as before 0.2.0): the build packs the app's
    # icon itself. (The new scaffold names its frontend/icon.png, which the
    # bundle carries like any frontend file.)
    config_file = proj / "neutralino.config.json"
    config = json.loads(config_file.read_text("utf-8"))
    del config["modes"]["window"]["icon"]
    config_file.write_text(json.dumps(config), "utf-8")
    (proj / "app.py").write_text(BUILT_APP)
    (proj / "frontend" / "index.html").write_text(BUILT_PAGE)
    (proj / "frontend" / ".env").write_text("SECRET=1")
    try:
        result = build(proj, runtime_path=runtime_bin, bundle=True, offline=True)
    except ValidationError as e:
        if "ENOTCACHED" in str(e):
            pytest.skip(
                "BLOCKED: the pinned neu or its dependencies are not in the npm cache; run "
                "`uv run neutralino build --bundle` once online, then rerun this test"
            )
        raise
    out = result.out
    neu = LOCK["build_tools"]["neu"]
    tools = result.manifest["build_tools"]
    assert tools["neu"]["integrity"] == neu["integrity"]
    assert tools["neu"]["version"] == neu["version"] and tools["npm"] != "unknown"
    assert (out / "app" / "resources.neu").is_file() and not (out / "app" / "frontend").exists()
    assert b"SECRET=1" not in (out / "app" / "resources.neu").read_bytes()
    neu_file = out / "app" / "resources.neu"
    assert read_bundle_config(neu_file)["modes"]["window"]["icon"] == "/frontend/app-icon.png"
    packed_icon = read_bundle_file(neu_file, "/frontend/app-icon.png", max_bytes=1 << 22)
    assert png_size(packed_icon) == (256, 256) and len(packed_icon) >= RUNTIME_MIN_BYTES
    result_file = tmp_path / "result.json"
    env = sandbox.env({"RESULT_FILE": str(result_file), "PYTHON": sys.executable})
    env.pop("PYTHONPATH", None)
    proc = subprocess.Popen(
        ["sh", str(out / "run.sh")],
        cwd=tmp_path,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 40
        while time.monotonic() < deadline and not result_file.exists() and proc.poll() is None:
            time.sleep(0.1)
        log = "" if proc.poll() is None else (proc.stdout.read() or b"").decode()  # type: ignore[union-attr]
        assert result_file.exists(), f"bundled app did not answer; log={log[-3000:]}"
        assert json.loads(result_file.read_text())["name"] == "offline ✓"
        # Spec 24 D2/I7: the runtime reads the icon only from the bundle, so the
        # build packs it (256 px, padded) and names it in the packed config.
        if x11_tools_available():
            assert asyncio.run(wait_x11_icon(sandbox.display, "Bundled")) == [(256, 256)]
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(20)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(5)

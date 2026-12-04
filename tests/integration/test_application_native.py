"""Application supervisor and launch modes against the real runtime (T02, T11, P06)."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import stat
import sys
import textwrap
from pathlib import Path

import pytest

from neutralino import AppState, AsyncApplication, StartupError
from neutralino.client import AsyncClient
from neutralino.errors import RuntimeIntegrityError, ValidationError
from neutralino.runtime import RuntimeInfo
from tests.support import native
from tests.support.rpc_page import COMPANION

pytestmark = pytest.mark.native

REPO = Path(__file__).resolve().parents[2]

CALL_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>app</title>
<script src="/neutralino.js"></script></head><body>app
<script type="module">
import { PythonBackend } from '/python-bridge.mjs';
Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
backend.ready().then(async () => {
  const r = await backend.invoke('%(method)s', %(params)s);
  await Neutralino.events.broadcast('pageResult', r);
}).catch((e) => Neutralino.events.broadcast('pageResult', {error: e.code || String(e)}));
</script></body></html>"""


def make_frontend(where: Path, method: str = "greet", params: str = "{name: 'ž world'}") -> Path:
    where.mkdir(parents=True, exist_ok=True)
    (where / "index.html").write_text(CALL_PAGE % {"method": method, "params": params})
    (where / "neutralino.js").write_text(native.client_js_path().read_text())
    (where / "python-bridge.mjs").write_text(COMPANION.read_text())
    return where


def descendants(pid: int) -> dict[int, int | None]:
    """All live descendants of ``pid`` (by PPID) with their start times."""
    parent: dict[int, int] = {}
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
                if fields[0] != "Z":
                    parent[int(d.name)] = int(fields[1])
            except (OSError, IndexError, ValueError):
                pass
    found: set[int] = set()
    frontier = {pid}
    while frontier:
        nxt = {c for c, p in parent.items() if p in frontier and c not in found}
        found |= nxt
        frontier = nxt
    return {p: native.proc_start_time(p) for p in found}


def still_alive(procs: dict[int, int | None]) -> list[int]:
    """Which of ``procs`` (pid -> start time) are the same live, non-zombie process."""
    out = []
    for pid, start in procs.items():
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
        except (OSError, IndexError):
            continue
        if state != "Z" and native.proc_start_time(pid) == start:
            out.append(pid)
    return out


def pgroup_members(pgid: int) -> list[int]:
    out = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
                if int(fields[2]) == pgid:
                    out.append(int(d.name))
            except (OSError, IndexError, ValueError):
                pass
    return out


async def test_backend_owned_window_lifecycle(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    fe = make_frontend(tmp_path / "frontend")
    app = AsyncApplication(
        fe,
        title="Hello ✓",
        width=500,
        height=400,
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
        config={"futureKey": 1, "applicationId": "org.np.lifecycle"},
    )
    calls: list[str] = []

    @app.expose()
    def greet(name: str) -> str:
        calls.append(name)
        return f"Hello {name}"

    assert app.state is AppState.CREATED
    await app.start()
    try:
        assert app.state is AppState.RUNNING
        proc = app.process
        assert proc is not None and proc.root is not None
        root = proc.root
        assert stat.S_IMODE(root.stat().st_mode) == 0o700
        assert not proc.auth_file.exists(), "credentials removed after connecting"
        written = json.loads((root / "neutralino.config.json").read_text())
        assert written["futureKey"] == 1 and written["extensions"][-1]["id"] == app.extension_id
        assert await app.window.get_title() == "Hello ✓"
        ev = await app.events.wait_for("pageResult", timeout=20)
        assert ev.data == "Hello ž world" and calls == ["ž world"]
        assert app.frontend.peers  # the page completed the handshake
        assert await app.computer.get_arch() in ("x64", "arm64", "arm", "ia32")
        pid = proc.pid
        assert pid is not None
        # Everything the runtime started (WebKit web/network processes, ...).
        tree = {pid: native.proc_start_time(pid), **descendants(pid)}
        assert len(tree) > 1, "a window-mode runtime has WebKit helper processes"
    finally:
        code = await app.shutdown()
    assert app.state is AppState.STOPPED
    assert code == 143  # SIGTERM -> upstream handler -> _Exit(128+15)
    assert not root.exists()
    for _ in range(50):
        if not still_alive(tree):
            break
        await asyncio.sleep(0.1)
    assert still_alive(tree) == [], "no runtime/WebKit process of ours survives"
    assert pgroup_members(pid) == []
    assert await app.shutdown() == 143  # idempotent


async def test_spawned_process_outlives_shutdown(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Documented upstream semantics (SECURITY-8): os.spawnProcess children get
    their own process group (tinyprocess setpgid) and the runtime does not stop
    them on exit, so they survive Application.shutdown(); everything else the
    runtime started is gone. The test then stops the process it started."""
    app = AsyncApplication(
        make_frontend(tmp_path / "fe"),
        mode="browser",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    )
    await app.start()
    spawned: dict[int, int | None] = {}
    try:
        assert app.process is not None and app.process.pid is not None
        runtime_pid = app.process.pid
        child = await app.os.spawn_process("exec sleep 61.7")
        # Wait for the exec itself: before it, the cmdline is
        # "/bin/sh -c exec sleep 61.7", which also contains "sleep".
        for _ in range(100):
            if Path(f"/proc/{child['pid']}/cmdline").read_bytes() == b"sleep\x0061.7\x00":
                break
            await asyncio.sleep(0.02)
        spawned = {child["pid"]: native.proc_start_time(child["pid"])}
        assert Path(f"/proc/{child['pid']}/cmdline").read_bytes() == b"sleep\x0061.7\x00"
        tree = {runtime_pid: native.proc_start_time(runtime_pid), **descendants(runtime_pid)}
        others = {p: t for p, t in tree.items() if p not in spawned}
        assert set(spawned) <= set(tree)
        await app.shutdown()
        for _ in range(50):
            if not still_alive(others):
                break
            await asyncio.sleep(0.1)
        assert still_alive(others) == [], "everything but the spawned process stopped"
        assert still_alive(spawned) == list(spawned), "spawned process survives shutdown"
    finally:
        await app.shutdown()
        for pid in still_alive(spawned):  # same pid and start time: the one we started
            os.kill(pid, signal.SIGKILL)
        for _ in range(50):
            if not still_alive(spawned):
                break
            await asyncio.sleep(0.05)
    assert still_alive(spawned) == []


async def test_parallel_instances_with_unicode_and_space_paths(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    base = tmp_path / "dir with spaces ž"
    fe = make_frontend(base / "front end ü")
    cwd = base / "work dir ✓"
    cwd.mkdir()
    apps = [
        AsyncApplication(
            fe,
            mode="browser",
            runtime=runtime_bin,
            env=sandbox.env(),
            native_allow_list="*",
            cwd=cwd,
        )
        for _ in range(3)
    ]
    for a in apps:
        a.register("greet", lambda name: name)
    await asyncio.gather(*(a.start() for a in apps))
    try:
        ports = {a.client.transport.port for a in apps}
        ids = {a.extension_id for a in apps}
        assert len(ports) == 3 and len(ids) == 3
        cwds = await asyncio.gather(*(a.filesystem.get_absolute_path(".") for a in apps))
        assert set(cwds) == {f"{cwd}/."}  # native getAbsolutePath does not normalise
        for a in apps:  # credentials are not mixed: each sees only its own extension
            stats = await a.extensions.get_stats()
            assert stats["connected"] == [a.extension_id]
    finally:
        await asyncio.gather(*(a.shutdown() for a in apps))
    assert all(a.state is AppState.STOPPED for a in apps)


async def test_startup_failures_clean_up(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    fe = make_frontend(tmp_path / "fe")
    blocked = AsyncApplication(
        fe, runtime=runtime_bin, env=sandbox.env(), config={"nativeAllowList": ["computer.*"]}
    )
    with pytest.raises(ValidationError, match="ADR-006"):
        await blocked.start()
    assert blocked.state is AppState.STOPPED
    with pytest.raises(RuntimeIntegrityError):
        await AsyncApplication(fe, runtime=tmp_path / "missing", env=sandbox.env()).start()
    fake = tmp_path / "fake-runtime"
    fake.write_text("#!/bin/sh\necho 'boom on stdout'\nexit 3\n")
    fake.chmod(0o700)
    crashing = AsyncApplication(
        fe, runtime=RuntimeInfo(fake, "6.11.0", "linux-x86_64", "x", "explicit"), env=sandbox.env()
    )
    with pytest.raises(StartupError) as ei:
        await crashing.start()
    assert ei.value.exit_code == 3 and "boom on stdout" in ei.value.log_tail
    assert crashing.process is not None and crashing.process.root is None
    with pytest.raises(Exception, match="does not exist"):
        await AsyncApplication(
            tmp_path / "no-such-dir", runtime=runtime_bin, env=sandbox.env()
        ).start()


async def test_runtime_death_stops_application(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    app = AsyncApplication(
        make_frontend(tmp_path / "fe"),
        mode="browser",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    )
    await app.start()
    assert app.process is not None and app.process.proc is not None
    run = asyncio.create_task(app.run())
    await asyncio.sleep(0.2)
    app.process.proc.send_signal(signal.SIGKILL)  # through the handle we hold
    code = await asyncio.wait_for(run, 15)
    assert code == -9 and app.exit_cause == "runtime exited"
    assert app.state is AppState.STOPPED


SYNC_SCRIPT = textwrap.dedent("""
    import os, sys, threading, time
    from neutralino import Application, AppState
    app = Application(sys.argv[1], mode="browser", runtime=sys.argv[2], native_allow_list="*")

    @app.expose()
    def ping():
        return "pong"

    # READY comes from a helper thread once the app is RUNNING, while the main
    # thread is inside run(). Printed between start() and run(), the signal
    # could land outside run() (CI, 2026-12-04).
    def announce():
        while app.async_app.state is not AppState.RUNNING:
            time.sleep(0.01)
        print("READY", app.async_app.process.pid, flush=True)

    threading.Thread(target=announce, daemon=True).start()
    sys.exit(0 if app.run() in (143, None) else 1)
""")


async def test_sync_application_ctrl_c_shuts_down_cleanly(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    fe = make_frontend(tmp_path / "fe")
    script = tmp_path / "app.py"
    script.write_text(SYNC_SCRIPT)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        str(fe),
        str(runtime_bin),
        env=sandbox.env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None
    line = (await asyncio.wait_for(proc.stdout.readline(), 30)).decode()
    assert line.startswith("READY"), line + (await proc.stderr.read()).decode()  # type: ignore[union-attr]
    runtime_pid = int(line.split()[1])
    proc.send_signal(signal.SIGINT)  # what a terminal Ctrl-C delivers to Python
    rc = await asyncio.wait_for(proc.wait(), 30)
    err = (await proc.stderr.read()).decode()  # type: ignore[union-attr]
    assert rc == 0, err
    assert "Traceback" not in err
    assert not Path(f"/proc/{runtime_pid}").exists()


def test_sync_run_ctrl_c_right_after_startup_still_shuts_down(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """A Ctrl-C that lands after start() succeeded but before run() waits is a
    Ctrl-C during run(): the runtime is shut down, not left running."""
    from neutralino import Application

    app = Application(
        make_frontend(tmp_path / "fe"),
        mode="browser",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list="*",
    )
    started: list[int] = []
    real_start = app.start

    def start_then_interrupt() -> Application:
        real_start()
        assert app.async_app.process is not None and app.async_app.process.pid is not None
        started.append(app.async_app.process.pid)
        raise KeyboardInterrupt  # what a SIGINT at this point delivers

    app.start = start_then_interrupt  # type: ignore[method-assign]
    try:
        app.run()
        assert started and app.async_app.state is AppState.STOPPED
        assert not Path(f"/proc/{started[0]}").exists()
    finally:
        app.shutdown()


EXT_SCRIPT = textwrap.dedent("""
    import os, sys
    from pathlib import Path
    from neutralino import Extension
    Path(sys.argv[1]).write_text(str(os.getpid()))
    ext = Extension.from_stdin()

    @ext.expose()
    def calculate(a: int, b: int):
        return a + b

    ext.run()
    Path(sys.argv[1] + ".done").write_text("clean exit")
""")


async def test_extension_hosted_mode_spec_example(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """The runtime spawns a Python extension (spec example 3); a page calls it."""
    script = tmp_path / "backend ü.py"
    script.write_text(EXT_SCRIPT)
    pidfile = tmp_path / "ext.pid"
    cfg = native.default_config("window", globalVariables={"PYTHON_EXTENSION_ID": "org.np.ext"})
    cfg["extensions"] = [
        {"id": "org.np.ext", "command": f'"{sys.executable}" "{script}" "{pidfile}"'},
        {"id": native.EXT_ID},  # the test observes events through this one
    ]
    page = CALL_PAGE % {"method": "calculate", "params": "{a: 2, b: 40}"}
    async with native.runtime(
        sandbox,
        config=cfg,
        index_html=page,
        extra_files={"resources/python-bridge.mjs": COMPANION.read_text()},
    ) as rt:
        observer = await AsyncClient.connect(rt.credentials())
        try:
            ev = await observer.events.wait_for("pageResult", timeout=30)
            assert ev.data == 42
            ext_pid = int(pidfile.read_text())
            stats = await observer.extensions.get_stats()
            assert "org.np.ext" in stats["connected"]
        finally:
            await observer.close()
        rt.stop()  # runtime exits -> extension sees the socket close and returns
        for _ in range(100):
            if Path(str(pidfile) + ".done").exists():
                break
            await asyncio.sleep(0.05)
        assert Path(str(pidfile) + ".done").read_text() == "clean exit"
        for _ in range(100):
            if not Path(f"/proc/{ext_pid}").exists():
                break
            await asyncio.sleep(0.05)
        assert not Path(f"/proc/{ext_pid}").exists()


async def test_async_spec_example_two(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """specs/12 example 2 (window calls, memory info, managed secondary window)."""
    fe = make_frontend(tmp_path / "fe")
    (fe / "settings.html").write_text((fe / "index.html").read_text())
    async with AsyncApplication(
        fe, runtime=runtime_bin, env=sandbox.env(), native_allow_list="*"
    ) as app:
        await app.window.set_title("Async app")
        memory = await app.computer.get_memory_info()
        assert memory["physical"]["total"] > 0
        secondary = await app.windows.create(url="/settings.html", title="Settings")
        await secondary.focus()
        assert await secondary.window.get_title() == "Settings"
        assert await app.window.get_title() == "Async app"
        await secondary.close()
        assert secondary.closed and len(app.windows) == 0
        assert await app.window.get_title() == "Async app"

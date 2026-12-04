"""Regression tests for the final-audit lifecycle findings (reports/audit-final.md).

A stand-in runtime (a shell script that exports credentials for the fake
protocol server and then sleeps) is enough here: what is tested is the SDK's
supervisor/application/window state machines and process ownership, not the
runtime. Native counterparts are in tests/integration/test_lifecycle_native.py.
POSIX only.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from neutralino import Application, AppState, AsyncApplication, RpcContext, StartupError, supervisor
from neutralino import config as config_mod
from neutralino.errors import ValidationError
from neutralino.rpc import RPC_EVENT
from neutralino.runtime import RuntimeInfo
from neutralino.supervisor import RuntimeProcess
from neutralino.types import Limits
from tests.support.fake_runtime import FakeRuntime, ok

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX stand-in runtime")

EXT = "org.test.ext"
REPO = Path(__file__).resolve().parents[2]
STAND_IN = textwrap.dedent("""\
    #!/bin/sh
    for a in "$@"; do case "$a" in --path=*) P="${a#--path=}";; esac; done
    [ -n "$IGNORE_TERM" ] && trap '' TERM
    sleep "${FAKE_DELAY:-0}"
    [ -n "$NO_AUTH" ] && exec sleep 60
    printf '{"nlPort":%s,"nlToken":"%s","nlConnectToken":"%s"}' \\
        "${FAKE_PORT:-4321}" "${FAKE_TOKEN:-t.c}" "${FAKE_CT:-c}" > "$P/.tmp/auth_info.json"
    [ -n "$IGNORE_TERM" ] && while :; do sleep 1; done
    exec sleep "${FAKE_LIFETIME:-60}"
""")


@pytest.fixture
def stand_in(tmp_path: Path) -> RuntimeInfo:
    path = tmp_path / "stand-in"
    path.write_text(STAND_IN)
    path.chmod(0o700)
    return RuntimeInfo(path, "6.11.0", "test", "x", "explicit")


class AnyIdRuntime(FakeRuntime):
    """Admits any extension id (managed windows use their own ids)."""

    def _admit(self, conn: Any, request: Any) -> Any:
        q = parse_qs(urlparse(request.path).query)
        self.extension_ids.add(q.get("extensionId", [""])[0])
        return super()._admit(conn, request)


@pytest.fixture
async def rt() -> AsyncIterator[AnyIdRuntime]:
    server = AnyIdRuntime()
    async with server:
        yield server


def env_for(rt: FakeRuntime | None, **extra: str) -> dict[str, str]:
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **extra}
    if rt is not None:
        env.update(FAKE_PORT=str(rt.port), FAKE_TOKEN=rt.token, FAKE_CT=rt.connect_token)
    return env


def make(rt: FakeRuntime, stand_in: RuntimeInfo, **env: str) -> AsyncApplication:
    return AsyncApplication(
        None,
        mode="browser",
        runtime=stand_in,
        extension_id=EXT,
        env=env_for(rt, **env),
        limits=Limits(startup_timeout=3, shutdown_grace=1),
    )


def alive(pid: int) -> bool:
    """Running and not a zombie. /proc on Linux; ps elsewhere (macOS has no
    /proc, and reading it there made every process look gone)."""
    if sys.platform.startswith("linux"):
        try:
            return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
        except OSError:
            return False
    r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return r.returncode == 0 and bool(r.stdout.strip()) and not r.stdout.strip().startswith("Z")


def wait_gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while alive(pid):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def kill_quietly(pid: int | None) -> None:
    if pid is not None and alive(pid):
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, signal.SIGKILL)


class FakePage:
    """Speaks RPC v1 as a page on one runtime connection of the fake server."""

    def __init__(self, rt: FakeRuntime, conn_index: int, to: str, peer: str = "ui-1") -> None:
        self.rt, self.ws, self.to, self.peer = rt, rt.connections[conn_index], to, peer
        self.inbox: list[dict[str, Any]] = []
        rt.handlers["app.broadcast"] = self._on_broadcast

    def _on_broadcast(self, data: Any, request: Any, ws: Any) -> Any:
        if isinstance(data, dict) and data.get("event") == RPC_EVENT:
            self.inbox.append(data["data"])
        return ok(None)

    async def send(self, kind: str, rid: str, **fields: Any) -> None:
        msg = {"v": 1, "kind": kind, "session": fields.pop("session", None)}
        msg.update({"from": self.peer, "to": self.to, "id": rid, **fields})
        await self.ws.send(json.dumps({"event": RPC_EVENT, "data": msg}))

    async def handshake(self) -> dict[str, Any]:
        await self.send("hello", "h1", capabilities=["rpc"])
        for _ in range(250):
            for m in self.inbox:
                if m.get("kind") == "welcome" and m.get("to") == self.peer:
                    return m
            await asyncio.sleep(0.02)
        raise AssertionError("no welcome")

    async def call(self, method: str, welcome: dict[str, Any], rid: str = "c1") -> None:
        await self.send(
            "request",
            rid,
            session=welcome["session"],
            generation=welcome["generation"],
            method=method,
            params={},
            stream=False,
        )


async def eventually(pred: Callable[[], bool], timeout: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout
    while not pred():
        if time.monotonic() > deadline:
            return False
        await asyncio.sleep(0.05)
    return True


# ----------------------------------------------------------------------- LIFECYCLE-4
async def test_window_closed_from_its_own_handler_stops_its_runtime(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)

    @app.expose()
    async def close_me(ctx: RpcContext) -> str:
        win = app.windows.get(str(ctx.window))
        assert win is not None
        await win.close()
        return "closed"

    await app.start()
    win = await app.windows.create("/second.html")
    assert win.process.pid is not None
    wpid = win.process.pid
    try:
        page = FakePage(rt, len(rt.connections) - 1, win.id)
        welcome = await page.handshake()
        await page.call("close_me", welcome)
        assert await eventually(lambda: not alive(wpid)), "window runtime left running"
        assert win.closed and len(app.windows) == 0
        await app.shutdown()
        assert not any(p.pid == wpid for p in supervisor._LIVE)
    finally:
        await app.shutdown()
        kill_quietly(wpid)


# ----------------------------------------------------------------------- LIFECYCLE-3
async def test_shutdown_from_an_async_handler_completes(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)

    @app.expose()
    async def quit() -> str:
        await app.shutdown()
        return "bye"

    await app.start()
    runner = asyncio.create_task(app.run())
    assert app.process is not None and app.process.pid is not None
    pid = app.process.pid
    try:
        page = FakePage(rt, 0, EXT)
        welcome = await page.handshake()
        await page.call("quit", welcome)
        await asyncio.wait_for(runner, 8)
        assert app.state is AppState.STOPPED
        assert wait_gone(pid, 3), "runtime left running"
    finally:
        await app.shutdown()
        kill_quietly(pid)


async def test_restart_from_an_async_handler_completes(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)

    @app.expose()
    async def reload_backend() -> str:
        await app.restart()
        return "restarted"

    await app.start()
    runner = asyncio.create_task(app.run())
    assert app.process is not None and app.process.pid is not None
    first = app.process.pid
    try:
        page = FakePage(rt, 0, EXT)
        welcome = await page.handshake()
        await page.call("reload_backend", welcome)
        assert await eventually(
            lambda: (
                app.state is AppState.RUNNING
                and app.process is not None
                and app.process.pid != first
            )
        ), f"restart did not finish: {app.state}"
        assert wait_gone(first, 3)
        assert not runner.done()
    finally:
        await app.shutdown()
        await asyncio.wait_for(runner, 8)
        kill_quietly(first)


# ----------------------------------------------------------------------- LIFECYCLE-5
def test_sync_restart_rebinds_the_blocking_namespaces(stand_in: RuntimeInfo) -> None:
    async def serve(started: threading.Event, stop: threading.Event, box: list[Any]) -> None:
        async with FakeRuntime() as srv:
            srv.extension_ids.add(EXT)
            box.append(srv)
            started.set()
            while not stop.is_set():
                await asyncio.sleep(0.05)

    started, stop, box = threading.Event(), threading.Event(), []
    server = threading.Thread(target=asyncio.run, args=(serve(started, stop, box),), daemon=True)
    server.start()
    assert started.wait(5)
    srv = box[0]
    app = Application(None, mode="browser", runtime=stand_in, extension_id=EXT, env=env_for(srv))
    try:
        app.start()
        assert EXT in app.extensions.get_stats()["connected"]
        app.restart()
        # not the closed session's facade (that raises NotReadyError)
        assert EXT in app.extensions.get_stats()["connected"]
        assert app.async_app.client.closed is False
    finally:
        app.shutdown()
        stop.set()
        server.join(5)


# ----------------------------------------------------------------------- LIFECYCLE-6
async def test_shutdown_during_spawn_makes_start_fail_cleanly(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in, FAKE_DELAY="0.3")
    start = asyncio.create_task(app.start())
    while app.process is None:
        await asyncio.sleep(0)
    await app.shutdown()
    with pytest.raises(StartupError):
        await start
    assert app.state is AppState.STOPPED
    assert app.process.proc is None or app.process.proc.poll() is not None
    assert not supervisor._ROOTS


async def test_concurrent_restarts_leave_the_app_running(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in, FAKE_DELAY="0.2")
    await app.start()
    runner = asyncio.create_task(app.run())
    try:
        results = await asyncio.gather(app.restart(), app.restart(), return_exceptions=True)
        assert not [r for r in results if isinstance(r, BaseException)], results
        await asyncio.sleep(0.3)
        assert app.state is AppState.RUNNING and not runner.done()
        assert len([p for p in supervisor._LIVE if p.poll() is None]) == 1
    finally:
        await app.shutdown()
        await asyncio.wait_for(runner, 8)
    assert not supervisor._ROOTS


# ----------------------------------------------------------------------- LIFECYCLE-7
def test_mode_level_extensions_and_globals_get_the_sdk_entries() -> None:
    cfg = config_mod.build_instance_config(
        {
            "modes": {
                "window": {
                    "extensions": [{"id": "user.ext"}],
                    "globalVariables": {"THEME": "dark"},
                }
            }
        },
        extension_id=EXT,
        resources_mount="/app/",
        global_variables={"PYTHON_EXTENSION_ID": EXT},
    )
    wmode = cfg["modes"]["window"]
    assert {"id": "user.ext"} in wmode["extensions"] and {"id": EXT} in wmode["extensions"]
    assert wmode["globalVariables"] == {"THEME": "dark", "PYTHON_EXTENSION_ID": EXT}
    assert {"id": EXT} in cfg["extensions"]


async def test_managed_windows_never_reuse_a_fixed_port(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = AsyncApplication(
        None,
        mode="browser",
        runtime=stand_in,
        extension_id=EXT,
        env=env_for(rt),
        config={"port": 8123, "modes": {"window": {"port": 8124}}},
    )
    await app.start()
    try:
        assert app.process is not None and app.process.config["port"] == 8123
        win = await app.windows.create("/w.html")
        assert win.process.config["port"] == 0
        assert win.process.config["modes"]["window"]["port"] == 0
    finally:
        await app.shutdown()


# ---------------------------------------------------------------------- SECURITY-3
@pytest.mark.parametrize(
    "cfg",
    [
        {"tokenSecurity": "none"},
        {"tokenSecurity": "One-Time"},  # upstream: anything but "one-time" is "none"
        {"modes": {"window": {"tokenSecurity": "none"}}},
    ],
)
def test_token_exposing_settings_are_refused(cfg: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="tokenSecurity"):
        config_mod.build_instance_config(cfg, extension_id=EXT, resources_mount=None)


@pytest.mark.parametrize(
    "arg",
    [
        "--config-file=other.json",
        "--path=/tmp/x",
        "--export-auth-info=false",
        "--enable-extensions=false",
        "--enable-server=false",
        "--enable-native-api=false",
        "--document-root=/x/",
        "--res-mode=directory",
        "--mode=cloud",
    ],
)
async def test_runtime_args_that_bypass_the_config_rules_are_refused(
    stand_in: RuntimeInfo, arg: str
) -> None:
    app = AsyncApplication(None, runtime=stand_in, extension_id=EXT, args=[arg])
    with pytest.raises(ValidationError, match=arg.split("=", 1)[0]):
        await app.start()
    assert app.state is AppState.STOPPED


def test_cloud_mode_is_allowed_but_warned(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level("WARNING", logger="neutralino.config"):
        config_mod.build_instance_config({}, extension_id=EXT, resources_mount=None, mode="cloud")
    assert "0.0.0.0" in caplog.text


# --------------------------------------------------------- LIFECYCLE-9 / SECURITY-7
async def test_sdk_launch_makes_auth_export_private(stand_in: RuntimeInfo) -> None:
    old = os.umask(0o002)  # a permissive parent umask must not leak into the runtime
    try:
        p = RuntimeProcess(stand_in, {}, extension_id=EXT, resources=None, env=env_for(None))
        await p.start()
        try:
            assert p.root is not None
            assert stat.S_IMODE(p.root.stat().st_mode) == 0o700
            assert stat.S_IMODE((p.root / ".tmp").stat().st_mode) == 0o700
            assert stat.S_IMODE(p.auth_file.stat().st_mode) == 0o600
        finally:
            await p.stop()
    finally:
        os.umask(old)


async def test_runtime_runs_in_its_own_session(stand_in: RuntimeInfo) -> None:
    p = RuntimeProcess(stand_in, {}, extension_id=EXT, resources=None, env=env_for(None))
    await p.start()
    try:
        assert p.pid is not None
        assert os.getsid(p.pid) == p.pid != os.getsid(0)
    finally:
        await p.stop()


async def test_runtime_ignoring_sigterm_is_killed_after_the_grace(stand_in: RuntimeInfo) -> None:
    p = RuntimeProcess(
        stand_in,
        {},
        extension_id=EXT,
        resources=None,
        env=env_for(None, IGNORE_TERM="1"),
        limits=Limits(shutdown_grace=0.5),
    )
    await p.start()
    pid = p.pid
    assert pid is not None
    started = time.monotonic()
    code = await asyncio.wait_for(p.stop(), 5)
    assert code == -signal.SIGKILL
    assert time.monotonic() - started < 3
    assert not alive(pid)


async def test_missing_auth_export_fails_at_the_startup_deadline(stand_in: RuntimeInfo) -> None:
    p = RuntimeProcess(
        stand_in,
        {},
        extension_id=EXT,
        resources=None,
        env=env_for(None, NO_AUTH="1"),
        limits=Limits(startup_timeout=0.6),
    )
    started = time.monotonic()
    with pytest.raises(StartupError, match="did not export credentials"):
        await p.start()
    assert time.monotonic() - started < 3
    assert p.proc is not None and p.proc.poll() is not None
    assert not supervisor._ROOTS


@pytest.mark.parametrize("problem", ["symlink", "stale"])
async def test_untrusted_auth_exports_are_not_accepted(
    stand_in: RuntimeInfo, tmp_path: Path, problem: str
) -> None:
    p = RuntimeProcess(
        stand_in,
        {},
        extension_id=EXT,
        resources=None,
        env=env_for(None, NO_AUTH="1"),
        limits=Limits(startup_timeout=1.0),
    )
    p.root = p._stage()
    try:
        target = tmp_path / "planted.json"
        target.write_text('{"nlPort":1,"nlToken":"x.y","nlConnectToken":"y"}')
        if problem == "symlink":
            p.auth_file.symlink_to(target)
            with pytest.raises(StartupError, match="symlink"):
                p._read_auth(time.time())
        else:
            p.auth_file.write_text(target.read_text())
            old = time.time() - 3600
            os.utime(p.auth_file, (old, old))
            assert p._read_auth(time.time()) is None
    finally:
        await p._cleanup_root()


def test_auth_export_owned_by_another_user_is_refused(
    stand_in: RuntimeInfo, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = RuntimeProcess(stand_in, {}, extension_id=EXT, resources=None)
    p.root = p._stage()
    try:
        p.auth_file.write_text('{"nlPort":1,"nlToken":"x.y","nlConnectToken":"y"}')
        monkeypatch.setattr(os, "getuid", lambda: os.stat(p.auth_file).st_uid + 1)
        with pytest.raises(StartupError, match="another user"):
            p._read_auth(time.time())
    finally:
        monkeypatch.undo()
        asyncio.run(p._cleanup_root())


async def test_close_all_waits_for_windows_still_being_created(
    rt: AnyIdRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)
    await app.start()
    app._env = env_for(rt, FAKE_DELAY="0.4")  # the window's runtime exports late
    creating = asyncio.create_task(app.windows.create("/w.html"))
    await asyncio.sleep(0.1)
    await app.shutdown()
    with pytest.raises(StartupError):
        await creating
    assert not [p for p in supervisor._LIVE if p.poll() is None], "window runtime orphaned"
    assert not supervisor._ROOTS


# ---------------------------------------------------------------------- LIFECYCLE-10
async def test_staging_failure_removes_the_root(stand_in: RuntimeInfo) -> None:
    p = RuntimeProcess(stand_in, {"bad": {1, 2}}, extension_id=EXT, resources=None)
    before = set(Path(tempfile.gettempdir()).glob("neutralino-py-*"))
    with pytest.raises((StartupError, TypeError, ValueError)):
        await p.start()
    after = set(Path(tempfile.gettempdir()).glob("neutralino-py-*"))
    assert after <= before, f"root left behind: {after - before}"
    assert not supervisor._ROOTS


# ------------------------------------------------- LIFECYCLE-1, -2, -8 (subprocesses)
CHILD = textwrap.dedent("""\
    import asyncio, os, sys, time
    from pathlib import Path
    from neutralino.runtime import RuntimeInfo
    from neutralino.supervisor import RuntimeProcess

    async def start():
        info = RuntimeInfo(Path(sys.argv[1]), "6.11.0", "test", "x", "explicit")
        p = RuntimeProcess(info, {}, extension_id="org.test.ext", resources=None)
        await p.start()
        print("STARTED", p.pid, p.root, flush=True)
        return p

    mode = sys.argv[2]
    if mode == "exit-without-shutdown":
        async def main():
            await start()
            raise SystemExit(3)  # a bug after start(): no shutdown()
        asyncio.run(main())
    elif mode == "sigkill-me":
        async def main():
            await start()
            await asyncio.sleep(60)
        asyncio.run(main())
    elif mode == "fork":
        from neutralino.sync_client import LoopThread
        lt = LoopThread()
        p = lt.run(start())
        pid = os.fork()
        if pid == 0:
            sys.exit(0)  # a forked child that exits normally (atexit runs)
        os.waitpid(pid, 0)
        time.sleep(0.5)
        print("PARENT", p.exit_code, p.root is not None and p.root.exists(), flush=True)
        lt.run(p.stop())
        lt.stop()
    elif mode == "spawning-thread-exits":
        import threading
        box = []
        t = threading.Thread(target=lambda: box.append(asyncio.run(start())))
        t.start(); t.join()  # the loop and its executor are gone
        time.sleep(1.0)
        import subprocess  # ps, not /proc: portable, and a zombie is not alive
        st = subprocess.run(["ps", "-o", "stat=", "-p", str(box[0].pid)],
                            capture_output=True, text=True).stdout.strip()
        print("ALIVE", bool(st) and not st.startswith("Z"), flush=True)
        os.kill(box[0].pid, 9)
""")


def run_child(stand_in: RuntimeInfo, tmp_path: Path, mode: str) -> subprocess.Popen[str]:
    script = tmp_path / "child.py"
    script.write_text(CHILD)
    env = dict(os.environ, PYTHONPATH=str(REPO / "src"), PYTHONWARNINGS="ignore")
    return subprocess.Popen(
        [sys.executable, str(script), str(stand_in.path), mode],
        stdout=subprocess.PIPE,
        text=True,
        env=env,
        start_new_session=True,
    )


def started(child: subprocess.Popen[str]) -> tuple[int, Path]:
    assert child.stdout is not None
    line = child.stdout.readline().split()
    assert line and line[0] == "STARTED", line
    return int(line[1]), Path(line[2])


def test_exit_without_shutdown_does_not_hang_and_stops_the_runtime(
    stand_in: RuntimeInfo, tmp_path: Path
) -> None:
    child = run_child(stand_in, tmp_path, "exit-without-shutdown")
    rpid = None
    try:
        rpid, root = started(child)
        assert child.wait(10) == 3, "interpreter exit waited for the runtime"
        assert wait_gone(rpid, 3), "runtime survived its owner"
        assert not root.exists()
    finally:
        if child.poll() is None:
            child.kill()
        kill_quietly(rpid)


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="PR_SET_PDEATHSIG and the stale-root sweep are Linux-only (supervisor docstrings)",
)
def test_sigkilled_owner_takes_its_runtime_down(stand_in: RuntimeInfo, tmp_path: Path) -> None:
    child = run_child(stand_in, tmp_path, "sigkill-me")
    rpid = None
    try:
        rpid, root = started(child)
        child.kill()
        child.wait(5)
        assert wait_gone(rpid, 3), "runtime orphaned by SIGKILL of its owner"
        # Nothing could clean the root up; the next SDK process sweeps it.
        assert root in supervisor.sweep_stale_roots(root.parent)
    finally:
        kill_quietly(rpid)


def test_runtime_survives_the_exit_of_the_thread_that_started_it(
    stand_in: RuntimeInfo, tmp_path: Path
) -> None:
    child = run_child(stand_in, tmp_path, "spawning-thread-exits")
    rpid = None
    try:
        rpid, _ = started(child)
        assert child.stdout is not None
        assert child.stdout.readline().split() == ["ALIVE", "True"]
        child.wait(10)
    finally:
        if child.poll() is None:
            child.kill()
        kill_quietly(rpid)


def test_forked_child_does_not_stop_the_parents_runtime(
    stand_in: RuntimeInfo, tmp_path: Path
) -> None:
    child = run_child(stand_in, tmp_path, "fork")
    rpid = None
    try:
        rpid, _ = started(child)
        assert child.stdout is not None
        assert child.stdout.readline().split() == ["PARENT", "None", "True"]
        child.wait(10)
    finally:
        if child.poll() is None:
            child.kill()
        kill_quietly(rpid)


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="sweep_stale_roots is Linux-only: it proves owners gone through /proc",
)
def test_stale_roots_of_dead_owners_are_swept(tmp_path: Path) -> None:
    dead = subprocess.Popen(["true"])
    dead.wait()
    stale = tmp_path / "neutralino-py-stale"
    stale.mkdir(mode=0o700)
    (stale / ".tmp").mkdir()
    (stale / ".tmp" / "auth_info.json").write_text("{}")
    supervisor._write_owner(stale, pid=dead.pid)
    live = tmp_path / "neutralino-py-live"
    live.mkdir(mode=0o700)
    supervisor._write_owner(live, pid=os.getpid())
    foreign = tmp_path / "neutralino-py-noowner"  # no proof of ownership: kept
    foreign.mkdir(mode=0o700)
    supervisor.sweep_stale_roots(tmp_path)
    assert not stale.exists()
    assert live.exists() and foreign.exists()

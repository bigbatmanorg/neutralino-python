"""Application lifecycle edge cases with a stand-in runtime (not native evidence).

The stand-in is a shell script that exports credentials for a fake protocol
server (tests/support/fake_runtime.py) and then sleeps or exits; what is under
test is the SDK's state machine, not the runtime.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import Application, AppState, AsyncApplication, StartupError
from neutralino.errors import ValidationError
from neutralino.runtime import RuntimeInfo
from tests.support.fake_runtime import FakeRuntime

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX stand-in runtime")

EXT = "org.test.ext"
STAND_IN = textwrap.dedent("""\
    #!/bin/sh
    for a in "$@"; do case "$a" in --path=*) P="${a#--path=}";; esac; done
    sleep "${FAKE_DELAY:-0}"
    printf '{"nlPort":%s,"nlToken":"%s","nlConnectToken":"%s"}' \\
        "$FAKE_PORT" "$FAKE_TOKEN" "$FAKE_CT" > "$P/.tmp/auth_info.json"
    exec sleep "${FAKE_LIFETIME:-60}"
""")


@pytest.fixture
def stand_in(tmp_path: Path) -> RuntimeInfo:
    path = tmp_path / "stand-in"
    path.write_text(STAND_IN)
    path.chmod(0o700)
    return RuntimeInfo(path, "6.11.0", "test", "x", "explicit")


@pytest.fixture
async def rt() -> AsyncIterator[FakeRuntime]:
    async with FakeRuntime() as server:
        yield server


def env_for(rt: FakeRuntime, **extra: str) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "FAKE_PORT": str(rt.port),
        "FAKE_TOKEN": rt.token,
        "FAKE_CT": rt.connect_token,
        **extra,
    }


def make(rt: FakeRuntime, stand_in: RuntimeInfo, mode: str = "browser", **env: str) -> Any:
    return AsyncApplication(
        None, mode=mode, runtime=stand_in, extension_id=EXT, env=env_for(rt, **env)
    )


async def test_restart_while_run_is_waiting_keeps_running(
    rt: FakeRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)
    await app.start()
    runner = asyncio.create_task(app.run())
    await asyncio.sleep(0.1)
    first = app.process.pid if app.process else None
    await app.restart()
    await asyncio.sleep(0.2)
    assert app.state is AppState.RUNNING and not runner.done()
    assert app.process is not None and app.process.pid != first
    await app.shutdown()
    await asyncio.wait_for(runner, 5)
    assert app.state is AppState.STOPPED


async def test_windows_cannot_be_created_after_shutdown(
    rt: FakeRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)
    await app.start()
    manager = app.windows
    await app.shutdown()
    with pytest.raises(StartupError, match="not running"):
        await manager.create("/")


async def test_window_mode_start_fails_if_the_runtime_dies_before_its_window(
    rt: FakeRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in, mode="window", FAKE_LIFETIME="0.5")
    started = time.monotonic()
    with pytest.raises(StartupError, match="before its window"):
        await app.start()
    assert time.monotonic() - started < 5  # not the full startup timeout
    assert app.state is AppState.STOPPED


async def test_request_stop_from_another_thread_wakes_run_promptly(
    rt: FakeRuntime, stand_in: RuntimeInfo
) -> None:
    app = make(rt, stand_in)
    await app.start()
    runner = asyncio.create_task(app.run())
    await asyncio.sleep(0.1)
    started = time.monotonic()
    threading.Thread(target=app.request_stop).start()
    await asyncio.wait_for(runner, 5)
    assert time.monotonic() - started < 2


def test_sync_start_twice_and_with_keep_the_app_running(
    stand_in: RuntimeInfo,
) -> None:
    async def serve(ready: Any, stop: asyncio.Event) -> None:
        async with FakeRuntime() as server:
            ready.append(server)
            await stop.wait()

    box: list[Any] = []
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()
    t = threading.Thread(target=loop.run_until_complete, args=(serve(box, stop),), daemon=True)
    t.start()
    while not box:
        time.sleep(0.01)
    server: FakeRuntime = box[0]
    app = Application(None, mode="browser", runtime=stand_in, extension_id=EXT, env=env_for(server))
    try:
        app.start()
        with pytest.raises(StartupError, match="already RUNNING"):
            app.start()
        assert app.state is AppState.RUNNING

        async def from_loop_thread() -> None:
            app.shutdown()

        with pytest.raises(RuntimeError, match="deadlock"):
            app.client._runner.run(from_loop_thread(), timeout=5)  # pyright: ignore[reportPrivateUsage]
        assert app.state is AppState.RUNNING
        with app:  # entering a running app neither restarts nor stops it...
            assert app.state is AppState.RUNNING
        assert app.state is AppState.STOPPED  # ...leaving it closes it, like async with
    finally:
        app.shutdown()
        loop.call_soon_threadsafe(stop.set)
        t.join(5)
    assert app.state is AppState.STOPPED


def test_ctrl_c_during_sync_startup_stops_and_exits(tmp_path: Path, stand_in: RuntimeInfo) -> None:
    script = tmp_path / "app.py"
    script.write_text(
        textwrap.dedent(f"""
        import sys
        from pathlib import Path
        from neutralino import Application
        from neutralino.runtime import RuntimeInfo
        info = RuntimeInfo(Path({str(stand_in.path)!r}), "6.11.0", "test", "x", "explicit")
        app = Application(None, mode="browser", runtime=info, extension_id="org.test.ext",
                          env={{"PATH": "/usr/bin:/bin", "FAKE_DELAY": "30", "FAKE_PORT": "1",
                               "FAKE_TOKEN": "t.c", "FAKE_CT": "c"}})
        print("STARTING", flush=True)
        code = app.run()
        print("RETURNED", app.state.value, flush=True)
    """)
    )
    proc = subprocess.Popen(
        [sys.executable, str(script)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        assert proc.stdout is not None
        assert proc.stdout.readline().strip() == "STARTING"
        time.sleep(0.5)  # inside start(): the stand-in is still "starting"
        proc.send_signal(signal.SIGINT)
        out, err = proc.communicate(timeout=20)
        assert proc.returncode == 0, err
        assert "RETURNED STOPPED" in out
        assert "Traceback" not in err
    finally:
        if proc.poll() is None:
            proc.kill()
    out = subprocess.run(["pgrep", "-f", str(stand_in.path)], capture_output=True, text=True)
    assert out.stdout.strip() == "", "stand-in runtime left running"


@pytest.mark.parametrize(
    ("config", "args", "match"),
    [
        ({"dataLocation": "system"}, [], "dataLocation"),
        ({"modes": {"window": {"dataLocation": "system"}}}, [], "dataLocation"),
        ({"storageLocation": "app"}, [], "storageLocation"),
        ({"logging": None}, [], "logging"),
        ({}, ["--data-location=system"], "--data-location"),
    ],
)
async def test_isolation_breaking_settings_are_refused(
    rt: FakeRuntime, stand_in: RuntimeInfo, config: dict[str, Any], args: list[str], match: str
) -> None:
    app = AsyncApplication(
        None, mode="browser", runtime=stand_in, config=config, args=args, env=env_for(rt)
    )
    with pytest.raises(ValidationError, match=match):
        await app.start()
    assert app.state is AppState.STOPPED

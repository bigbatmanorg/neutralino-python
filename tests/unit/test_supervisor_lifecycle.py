"""Supervisor lifecycle and global effects (audit A20). POSIX; stand-in runtime.

What is tested is the supervisor's own process, thread and signal handling,
not the runtime (native coverage: tests/integration/test_lifecycle_native.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import textwrap
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import supervisor
from neutralino.errors import StartupError
from neutralino.runtime import RuntimeInfo
from neutralino.supervisor import RuntimeProcess
from neutralino.types import Limits

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals and pipes")

FAKE_RUNTIME = textwrap.dedent("""\
    #!/bin/sh
    for a in "$@"; do case "$a" in --path=*) P="${a#--path=}";; esac; done
    if [ -n "$NEU_TEST_GRANDCHILD" ]; then
        sleep 30 &
        echo $! > "$NEU_TEST_GRANDCHILD"
    fi
    echo "runtime up"
    printf '{"nlPort":4321,"nlToken":"t.c","nlConnectToken":"c"}' > "$P/.tmp/auth_info.json"
    exec sleep 60
""")

# The fatal signal is directed at a *non-main* thread while the main thread is
# blocked in a syscall: Python runs the handler only in the main thread, so the
# SDK must wake it (the kernel may pick any thread for a process signal).
CHILD_OTHER_THREAD = textwrap.dedent("""\
    import asyncio, signal, sys, threading, time
    from pathlib import Path
    from neutralino.runtime import RuntimeInfo
    from neutralino.supervisor import RuntimeProcess

    async def main():
        info = RuntimeInfo(Path(sys.argv[1]), "6.11.0", "test", "x", "explicit")
        p = RuntimeProcess(info, {}, extension_id="org.test.ext", resources=None)
        await p.start()
        print("STARTED", p.pid, p.root, flush=True)
        sig = getattr(signal, sys.argv[2])

        def hit_me() -> None:
            time.sleep(0.3)
            signal.pthread_kill(threading.get_ident(), sig)
            time.sleep(30)

        threading.Thread(target=hit_me, daemon=True).start()
        if sys.argv[3] == "asyncio":
            await asyncio.sleep(60)
        else:
            time.sleep(60)  # a blocking main thread, as in a sync app's user code

    asyncio.run(main())
""")


@pytest.fixture
def fake_runtime(tmp_path: Path) -> Path:
    path = tmp_path / "fake-runtime"
    path.write_text(FAKE_RUNTIME)
    path.chmod(0o700)
    return path


@pytest.fixture(autouse=True)
def _no_leftovers() -> Iterator[None]:
    yield
    deadline = time.monotonic() + 10
    while (supervisor._LIVE or supervisor._ROOTS) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not supervisor._LIVE and not supervisor._ROOTS


def _info(path: Path) -> RuntimeInfo:
    return RuntimeInfo(path, "6.11.0", "test", "x", "explicit")


def _gone(pid: int, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


# ------------------------------------------------------------------ signals
@pytest.mark.parametrize("sig_name", ["SIGTERM", "SIGHUP"])
@pytest.mark.parametrize("main_blocks_in", ["asyncio", "sleep"])
def test_fatal_signal_handled_when_delivered_to_another_thread(
    fake_runtime: Path, tmp_path: Path, sig_name: str, main_blocks_in: str
) -> None:
    sig = getattr(signal, sig_name)
    script = tmp_path / "child.py"
    script.write_text(CHILD_OTHER_THREAD)
    child = subprocess.Popen(
        [sys.executable, str(script), str(fake_runtime), sig_name, main_blocks_in],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    runtime_pid = None
    try:
        assert child.stdout is not None
        _, pid, root = child.stdout.readline().split()
        runtime_pid = int(pid)
        assert child.wait(10) == -sig
        assert _gone(runtime_pid), "owned runtime survived its owner"
        assert not Path(root).exists()
    finally:
        if child.poll() is None:
            child.kill()
        if runtime_pid is not None and not _gone(runtime_pid, 0):
            with contextlib.suppress(ProcessLookupError):
                os.kill(runtime_pid, signal.SIGKILL)


def _fatal_handlers() -> dict[int, Any]:
    return {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}


async def test_signal_handlers_installed_once_and_restored_after_last_stop(
    fake_runtime: Path,
) -> None:
    # Earlier tests may have left them installed (stopped off the main thread).
    assert supervisor.restore_signal_handlers()
    # Only threads started during this test are checked: a daemon thread left
    # by an unrelated earlier test (e.g. an event pool) is not ours to judge.
    threads_before = set(threading.enumerate())
    before = _fatal_handlers()
    wakeup_before = signal.set_wakeup_fd(-1)
    signal.set_wakeup_fd(wakeup_before)
    for _ in range(3):  # repeated start/stop: nothing stacks or leaks
        a = RuntimeProcess(_info(fake_runtime), {}, extension_id="org.test.ext", resources=None)
        b = RuntimeProcess(_info(fake_runtime), {}, extension_id="org.test.ext", resources=None)
        await a.start()
        await b.start()
        installed = _fatal_handlers()
        for s, prev in before.items():
            if prev is signal.SIG_DFL:
                assert installed[s] is supervisor._on_fatal_signal
        await a.stop()
        assert _fatal_handlers() == installed, "restored while another runtime is owned"
        await b.stop()
        assert _fatal_handlers() == before
        current = signal.set_wakeup_fd(-1)
        signal.set_wakeup_fd(current)
        assert current == wakeup_before
    ours = [
        t
        for t in threading.enumerate()
        if t not in threads_before
        and t.name.startswith("neutralino-")
        and t.name != "neutralino-spawner"
    ]
    # Readers, waiters and the relay exit on their own once their pipes close:
    # wait for that (bounded) instead of a fixed sleep.
    deadline = time.monotonic() + 5
    for t in ours:
        await asyncio.to_thread(t.join, max(0.0, deadline - time.monotonic()))
    leaked = [t.name for t in ours if t.is_alive()]
    assert leaked == [], "reader, waiter or relay threads leaked"


async def test_restore_keeps_a_handler_the_application_installed_later(
    fake_runtime: Path,
) -> None:
    before = signal.getsignal(signal.SIGHUP)
    p = RuntimeProcess(_info(fake_runtime), {}, extension_id="org.test.ext", resources=None)
    await p.start()

    def mine(signum: int, frame: Any) -> None:
        pass

    signal.signal(signal.SIGHUP, mine)
    try:
        await p.stop()
        assert signal.getsignal(signal.SIGHUP) is mine
    finally:
        signal.signal(signal.SIGHUP, before)


# ---------------------------------------------------------- spawn deadline
@pytest.fixture
def slow_popen(monkeypatch: pytest.MonkeyPatch) -> list[subprocess.Popen[bytes]]:
    """Make every Popen take 1.5 s (a slow disk, an overloaded host)."""
    real = supervisor._popen
    spawned: list[subprocess.Popen[bytes]] = []

    def slow(*args: Any) -> subprocess.Popen[bytes]:
        time.sleep(1.5)
        proc = real(*args)
        spawned.append(proc)
        return proc

    monkeypatch.setattr(supervisor, "_popen", slow)
    return spawned


async def _wait_reaped(spawned: list[subprocess.Popen[bytes]], timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reaped = spawned and all(p.poll() is not None for p in spawned)
        if reaped and not supervisor._LIVE and not supervisor._ROOTS:
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"late child not stopped: {spawned} live={supervisor._LIVE}")


async def test_cancel_during_slow_spawn_returns_promptly_and_leaves_no_orphan(
    fake_runtime: Path, slow_popen: list[subprocess.Popen[bytes]]
) -> None:
    p = RuntimeProcess(_info(fake_runtime), {}, extension_id="org.test.ext", resources=None)
    task = asyncio.create_task(p.start())
    await asyncio.sleep(0.1)
    t0 = time.monotonic()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert time.monotonic() - t0 < 0.5, "cancellation waited for the spawn"
    await _wait_reaped(slow_popen)
    assert p.root is None


async def test_startup_deadline_includes_spawn(
    fake_runtime: Path, slow_popen: list[subprocess.Popen[bytes]]
) -> None:
    p = RuntimeProcess(
        _info(fake_runtime),
        {},
        extension_id="org.test.ext",
        resources=None,
        limits=Limits(startup_timeout=0.3),
    )
    t0 = time.monotonic()
    with pytest.raises(StartupError, match="start"):
        await p.start()
    assert time.monotonic() - t0 < 1.0, "the startup deadline did not cover the spawn"
    await _wait_reaped(slow_popen)


async def test_cancel_while_queued_behind_another_spawn_never_spawns(
    fake_runtime: Path, slow_popen: list[subprocess.Popen[bytes]]
) -> None:
    first = RuntimeProcess(_info(fake_runtime), {}, extension_id="org.test.ext", resources=None)
    second = RuntimeProcess(_info(fake_runtime), {}, extension_id="org.test.ext", resources=None)
    t1 = asyncio.create_task(first.start())
    await asyncio.sleep(0.05)
    t2 = asyncio.create_task(second.start())
    await asyncio.sleep(0.05)
    t2.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t2
    await t1
    await first.stop()
    await asyncio.sleep(1.7)  # past the point where a queued second spawn would have run
    assert len(slow_popen) == 1


# ------------------------------------------------------------ child setup
def test_child_does_not_run_python_after_fork(
    fake_runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No preexec_fn on CPython: Python code between fork and exec in a
    threaded process can deadlock (subprocess docs). Death-signal setup runs
    in a freshly exec'd trampoline instead."""
    seen: dict[str, Any] = {}
    real = subprocess.Popen

    def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs)
        seen["argv"] = args[0]
        return real(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", spy)
    proc = supervisor._popen([str(fake_runtime), "--path=/nonexistent"], "/", None, {})
    try:
        assert seen.get("preexec_fn") is None
        if sys.platform.startswith("linux"):
            assert seen["argv"][0] == sys.executable
    finally:
        proc.kill()
        proc.wait()


POPEN_THEN_WAIT = textwrap.dedent("""\
    import sys, time
    from neutralino import supervisor
    proc = supervisor._popen([sys.argv[1], "--path=" + sys.argv[2]], "/", None, {})
    print(proc.pid, flush=True)
    time.sleep(60)
""")


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux")
def test_runtime_dies_with_a_sigkilled_owner(fake_runtime: Path, tmp_path: Path) -> None:
    root = tmp_path / "r"
    (root / ".tmp").mkdir(parents=True)
    script = tmp_path / "owner.py"
    script.write_text(POPEN_THEN_WAIT)
    owner = subprocess.Popen(
        [sys.executable, str(script), str(fake_runtime), str(root)],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    runtime_pid = None
    try:
        assert owner.stdout is not None
        runtime_pid = int(owner.stdout.readline())
        deadline = time.monotonic() + 5
        while not (root / ".tmp" / "auth_info.json").exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not _gone(runtime_pid, 0)
        owner.kill()  # SIGKILL: no atexit, no handler
        owner.wait()
        assert _gone(runtime_pid), "runtime orphaned by SIGKILL of its owner"
    finally:
        if owner.poll() is None:
            owner.kill()
        if runtime_pid is not None and not _gone(runtime_pid, 0):
            with contextlib.suppress(ProcessLookupError):
                os.kill(runtime_pid, signal.SIGKILL)


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the PR_SET_PDEATHSIG trampoline is used on Linux only (supervisor._trampoline_prefix)",
)
def test_trampoline_refuses_to_exec_when_parent_already_gone(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    proc = subprocess.Popen(
        [
            *supervisor._trampoline_prefix(parent_pid=1),  # "parent" is not ours
            "/bin/sh",
            "-c",
            f"touch {marker}",
        ],
    )
    assert proc.wait(10) == supervisor._TRAMPOLINE_EXIT
    assert not marker.exists()


# ------------------------------------------------------------ output pumps
async def test_output_readers_end_when_runtime_exits_despite_grandchild(
    fake_runtime: Path, tmp_path: Path
) -> None:
    gc_file = tmp_path / "grandchild.pid"
    env = dict(os.environ, NEU_TEST_GRANDCHILD=str(gc_file))
    p = RuntimeProcess(
        _info(fake_runtime), {}, extension_id="org.test.ext", resources=None, env=env
    )
    await p.start()
    gc_pid = None
    try:
        deadline = time.monotonic() + 5
        while not gc_file.exists() and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        gc_pid = int(gc_file.read_text())
        readers = list(p._readers)
        assert readers and all(t.is_alive() for t in readers)
        await p.stop()
        await asyncio.sleep(0.2)
        assert not any(t.is_alive() for t in readers), "reader threads outlived the runtime"
        assert "runtime up" in p.log_tail()
    finally:
        if gc_pid is not None:  # the test's own grandchild (the SDK never kills it)
            with contextlib.suppress(ProcessLookupError):
                os.kill(gc_pid, signal.SIGKILL)


# ----------------------------------------------- application-level handlers
STAND_IN = textwrap.dedent("""\
    #!/bin/sh
    for a in "$@"; do case "$a" in --path=*) P="${a#--path=}";; esac; done
    printf '{"nlPort":%s,"nlToken":"%s","nlConnectToken":"%s"}' \\
        "$FAKE_PORT" "$FAKE_TOKEN" "$FAKE_CT" > "$P/.tmp/auth_info.json"
    exec sleep 60
""")


def _handlers() -> dict[int, Any]:
    return {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGUSR1)}


def _stand_in(tmp_path: Path, rt: Any) -> tuple[RuntimeInfo, dict[str, str]]:
    path = tmp_path / "stand-in"
    path.write_text(STAND_IN)
    path.chmod(0o700)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "FAKE_PORT": str(rt.port),
        "FAKE_TOKEN": rt.token,
        "FAKE_CT": rt.connect_token,
    }
    return _info(path), env


async def test_async_app_restores_process_signal_handlers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neutralino import AsyncApplication
    from tests.support.fake_runtime import FakeRuntime

    monkeypatch.setenv("NEUTRALINO_DEV_RELOAD", "1")
    assert supervisor.restore_signal_handlers()
    before = _handlers()
    async with FakeRuntime() as rt:
        info, env = _stand_in(tmp_path, rt)
        for _ in range(2):  # start, restart, stop: nothing stacks, everything restored
            app = AsyncApplication(
                None, mode="browser", runtime=info, extension_id="org.test.ext", env=env
            )
            await app.start()
            assert _handlers() != before
            await app.restart()
            await app.shutdown()
            assert _handlers() == before


def test_sync_app_restores_process_signal_handlers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neutralino import Application
    from tests.support.fake_runtime import FakeRuntime

    monkeypatch.setenv("NEUTRALINO_DEV_RELOAD", "1")
    box: list[Any] = []
    loop = asyncio.new_event_loop()
    stop = asyncio.Event()

    async def serve() -> None:
        async with FakeRuntime() as server:
            box.append(server)
            await stop.wait()

    t = threading.Thread(target=loop.run_until_complete, args=(serve(),), daemon=True)
    t.start()
    try:
        while not box:
            time.sleep(0.01)
        info, env = _stand_in(tmp_path, box[0])
        assert supervisor.restore_signal_handlers()
        before = _handlers()
        for _ in range(2):
            app = Application(
                None, mode="browser", runtime=info, extension_id="org.test.ext", env=env
            )
            app.start()
            assert signal.getsignal(signal.SIGUSR1) is not before[signal.SIGUSR1]
            app.restart()
            app.shutdown()
            assert _handlers() == before
    finally:
        loop.call_soon_threadsafe(stop.set)
        t.join(5)

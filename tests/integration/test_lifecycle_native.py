"""Process ownership on the real runtime (final audit LIFECYCLE-2, LIFECYCLE-8).

A Python process owning a real runtime (hidden window under the private Xvfb)
is SIGKILLed, or exits with an exception without calling shutdown(): its
runtime and the runtime's own children must not outlive it. The stand-in
versions of these tests are in tests/unit/test_lifecycle_regressions.py.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from neutralino import AsyncApplication, supervisor
from tests.support import native

pytestmark = [
    pytest.mark.native,
    pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux"),
]

SCRIPT = textwrap.dedent("""
    import asyncio, sys
    from neutralino import AsyncApplication

    async def main():
        app = AsyncApplication(sys.argv[1], runtime=sys.argv[2], window_options={"hidden": True})
        await app.start()
        print("READY", app.process.pid, app.process.root, flush=True)
        if sys.argv[3] == "raise":
            raise SystemExit(7)  # a bug after start(): shutdown() is never called
        await asyncio.sleep(120)

    asyncio.run(main())
""")


def tree(pid: int) -> set[int]:
    """``pid`` and its live descendants."""
    children: dict[int, list[int]] = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        with contextlib.suppress(OSError, IndexError, ValueError):
            ppid = int(d.joinpath("stat").read_text().rsplit(")", 1)[1].split()[1])
            children.setdefault(ppid, []).append(int(d.name))
    out, todo = set[int](), [pid]
    while todo:
        p = todo.pop()
        if Path(f"/proc/{p}").exists():
            out.add(p)
            todo.extend(children.get(p, []))
    return out


def alive(pid: int) -> bool:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


async def wait_dead(pids: set[int], timeout: float) -> set[int]:
    deadline = time.monotonic() + timeout
    while True:
        left = {p for p in pids if alive(p)}
        if not left or time.monotonic() > deadline:
            return left
        await asyncio.sleep(0.1)


async def start(sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, how: str):
    fe = tmp_path / "fe"
    fe.mkdir()
    (fe / "index.html").write_text("<!doctype html><title>t</title><p>ok</p>")
    script = tmp_path / "app.py"
    script.write_text(SCRIPT)
    proc = await asyncio.create_subprocess_exec(
        sys.executable,
        str(script),
        str(fe),
        str(runtime_bin),
        how,
        env=sandbox.env(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    assert proc.stdout is not None and proc.stderr is not None
    line = (await asyncio.wait_for(proc.stdout.readline(), 30)).decode()
    assert line.startswith("READY"), line + (await proc.stderr.read()).decode()
    _, pid, root = line.split()
    return proc, int(pid), Path(root)


async def test_sigkilled_owner_takes_its_runtime_down(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    proc, rpid, root = await start(sandbox, runtime_bin, tmp_path, "sleep")
    owned = tree(rpid)
    try:
        assert len(owned) >= 1
        proc.kill()  # SIGKILL: no atexit, no signal handler, no finally
        await proc.wait()
        left = await wait_dead(owned, 10)
        assert not left, f"runtime processes orphaned by SIGKILL of their owner: {left}"
        # The root of a SIGKILLed owner stays until another SDK process sweeps it.
        assert root.exists()
        assert root in supervisor.sweep_stale_roots(root.parent)
        assert not root.exists()
    finally:
        for p in owned:
            if alive(p):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(p, signal.SIGKILL)


async def test_exit_without_shutdown_stops_the_runtime_promptly(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    proc, rpid, root = await start(sandbox, runtime_bin, tmp_path, "raise")
    owned = tree(rpid)
    try:
        rc = await asyncio.wait_for(proc.wait(), 20)  # used to hang until the runtime exited
        assert rc == 7
        left = await wait_dead(owned, 10)
        assert not left, f"runtime processes left after the owner exited: {left}"
        assert not root.exists(), "instance root left behind"
    finally:
        if proc.returncode is None:
            proc.kill()
        for p in owned:
            if alive(p):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(p, signal.SIGKILL)


@pytest.mark.parametrize("sig_name", ["SIGTERM", "SIGHUP"])
async def test_fatal_signal_to_the_owner_stops_its_runtime(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, sig_name: str
) -> None:
    sig = getattr(signal, sig_name)
    proc, rpid, root = await start(sandbox, runtime_bin, tmp_path, "sleep")
    owned = tree(rpid)
    try:
        proc.send_signal(sig)
        assert await asyncio.wait_for(proc.wait(), 20) == -sig  # dies from its signal
        left = await wait_dead(owned, 10)
        assert not left, f"runtime processes left after {sig_name}: {left}"
        assert not root.exists(), "instance root left behind"
    finally:
        if proc.returncode is None:
            proc.kill()
        for p in owned:
            if alive(p):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(p, signal.SIGKILL)


def _sdk_threads() -> list[str]:
    return sorted(
        t.name
        for t in threading.enumerate()
        if t.name.startswith("neutralino-") and t.name != "neutralino-spawner"
    )


def _hidden_app(sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path) -> AsyncApplication:
    fe = tmp_path / "fe"
    fe.mkdir(exist_ok=True)
    (fe / "index.html").write_text("<!doctype html><title>t</title><p>ok</p>")
    return AsyncApplication(
        fe,
        runtime=runtime_bin,
        env=sandbox.env(),
        window_options={"hidden": True},
        native_allow_list=["computer.getArch"],
    )


async def test_repeated_restart_hidden_leaves_no_process_thread_or_handler(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    assert supervisor.restore_signal_handlers()
    handlers = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    app = _hidden_app(sandbox, runtime_bin, tmp_path)
    await app.start()
    trees: list[set[int]] = []
    try:
        for _ in range(3):
            assert app.process is not None and app.process.pid is not None
            trees.append(tree(app.process.pid))
            await app.restart()
            assert await app.computer.get_arch()
            left = await wait_dead(trees[-1], 10)
            assert not left, f"previous runtime survived a restart: {left}"
        assert app.process is not None and app.process.pid is not None
        trees.append(tree(app.process.pid))
    finally:
        await app.shutdown()
    left = await wait_dead(set().union(*trees), 10)
    assert not left
    await asyncio.sleep(0.5)
    assert _sdk_threads() == [], "reader/waiter/relay threads leaked across restarts"
    assert {s: signal.getsignal(s) for s in handlers} == handlers, "handlers not restored"
    assert not supervisor._LIVE and not supervisor._ROOTS


async def test_cancel_after_spawn_leaves_no_orphan(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    app = _hidden_app(sandbox, runtime_bin, tmp_path)
    task = asyncio.create_task(app.start())
    deadline = time.monotonic() + 20
    while not supervisor._LIVE and time.monotonic() < deadline:
        await asyncio.sleep(0.005)
    (runtime,) = list(supervisor._LIVE)
    owned = tree(runtime.pid)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    try:
        left = await wait_dead(owned | tree(runtime.pid), 10)
        assert not left, f"runtime processes left after cancelled startup: {left}"
        assert not supervisor._LIVE and not supervisor._ROOTS
    finally:
        for p in owned:
            if alive(p):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(p, signal.SIGKILL)

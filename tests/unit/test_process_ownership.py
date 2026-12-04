"""Owned runtime processes are never orphaned (spec 02 launch B, spec 08).

A stand-in runtime (a shell script that exports credentials and sleeps) is
enough here: what is tested is the supervisor's process handling, not the
runtime. POSIX only.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

from neutralino import supervisor
from neutralino.runtime import RuntimeInfo
from neutralino.supervisor import RuntimeProcess

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")

FAKE_RUNTIME = textwrap.dedent("""\
    #!/bin/sh
    for a in "$@"; do case "$a" in --path=*) P="${a#--path=}";; esac; done
    printf '{"nlPort":4321,"nlToken":"t.c","nlConnectToken":"c"}' > "$P/.tmp/auth_info.json"
    exec sleep 60
""")

CHILD = textwrap.dedent("""\
    import asyncio, sys
    from pathlib import Path
    from neutralino.runtime import RuntimeInfo
    from neutralino.supervisor import RuntimeProcess

    async def main():
        info = RuntimeInfo(Path(sys.argv[1]), "6.11.0", "test", "x", "explicit")
        p = RuntimeProcess(info, {}, extension_id="org.test.ext", resources=None)
        await p.start()
        print("STARTED", p.pid, p.root, flush=True)
        await asyncio.sleep(60)

    asyncio.run(main())
""")


@pytest.fixture
def fake_runtime(tmp_path: Path) -> Path:
    path = tmp_path / "fake-runtime"
    path.write_text(FAKE_RUNTIME)
    path.chmod(0o700)
    return path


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


@pytest.mark.parametrize("sig_name", ["SIGTERM", "SIGHUP"])  # names: no SIGHUP on Windows
def test_fatal_signal_stops_owned_runtime_and_removes_root(
    fake_runtime: Path, tmp_path: Path, sig_name: str
) -> None:
    sig = getattr(signal, sig_name)
    script = tmp_path / "child.py"
    script.write_text(CHILD)
    child = subprocess.Popen(
        [sys.executable, str(script), str(fake_runtime)],
        stdout=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    runtime_pid = None
    try:
        assert child.stdout is not None
        _, pid, root = child.stdout.readline().split()
        runtime_pid = int(pid)
        child.send_signal(sig)
        assert child.wait(10) == -sig  # still dies from the signal it received
        assert _gone(runtime_pid), "owned runtime survived its owner"
        assert not Path(root).exists(), "instance root (with the auth export) left behind"
    finally:
        if child.poll() is None:
            child.kill()
        if runtime_pid is not None and not _gone(runtime_pid, 0):
            with contextlib.suppress(ProcessLookupError):
                os.kill(runtime_pid, signal.SIGKILL)


async def test_cancel_during_spawn_keeps_and_stops_the_child(fake_runtime: Path) -> None:
    """Cancellation does not wait for Popen; a child that still starts is
    stopped through its own handle and its root removed (in the background)."""
    info = RuntimeInfo(fake_runtime, "6.11.0", "test", "x", "explicit")
    p = RuntimeProcess(info, {}, extension_id="org.test.ext", resources=None)
    task = asyncio.create_task(p.start())
    await asyncio.sleep(0)  # start() is now waiting for Popen on the spawner thread
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert p.root is None
    deadline = time.monotonic() + 10
    while (supervisor._LIVE or supervisor._ROOTS) and time.monotonic() < deadline:
        await asyncio.sleep(0.05)
    assert not supervisor._LIVE, "the runtime was left running"
    assert not supervisor._ROOTS

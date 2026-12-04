"""Transport against the real pinned runtime (T02/T03 native part)."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import stat
from pathlib import Path

import pytest

from neutralino import protocol
from neutralino.errors import ConnectionLostError, NativeError, NotReadyError
from neutralino.protocol import NativeEvent
from neutralino.transport import SessionState, Transport
from tests.support import native

pytestmark = pytest.mark.native


async def test_auth_file_private_and_parsed(sandbox: native.Sandbox) -> None:
    async with native.runtime(sandbox, mode="browser") as rt:
        auth_file = rt.root / ".tmp" / "auth_info.json"
        assert stat.S_IMODE(auth_file.stat().st_mode) == 0o600
        creds = protocol.parse_auth_file(auth_file.read_bytes(), native.EXT_ID)
        assert creds.port == rt.auth["nlPort"]


async def test_connect_ready_and_value_shapes(sandbox: native.Sandbox) -> None:
    async with native.runtime(sandbox, mode="window") as rt:
        page = asyncio.Event()

        def sink(e: NativeEvent) -> None:
            if e.event == "appClientConnect":
                page.set()

        t = Transport(rt.credentials(), rt.extension_id, event_sink=sink)
        await t.open()
        assert t.state is SessionState.READY
        # ADR-011: window.* before the window exists crashes the runtime
        await asyncio.wait_for(page.wait(), 15)
        assert await t.call("computer.getArch") == "x64"
        assert await t.call("window.setTitle", {"title": "ž ✓"}) is None
        assert await t.call("window.getTitle") == "ž ✓"
        assert isinstance(await t.call("window.isVisible"), bool)
        assert await t.call("clipboard.readImage") is None
        assert await t.call("filesystem.getWatchers") == []
        assert await t.call("app.getProcessId") == rt.proc.pid
        with pytest.raises(NativeError) as ei:
            await t.call("storage.getData", {"key": "missing"})
        assert ei.value.code == "NE_ST_NOSTKEX"
        with pytest.raises(NativeError) as ei2:
            await t.call("nosuch.method")
        assert ei2.value.code == "NE_RT_NATNTIM"
        await t.close()


async def test_concurrent_calls_with_interleaved_native_events(sandbox: native.Sandbox) -> None:
    events: list[NativeEvent] = []
    async with native.runtime(sandbox, mode="browser") as rt:
        t = Transport(rt.credentials(), rt.extension_id, event_sink=events.append)
        await t.open()

        async def one(i: int) -> object:
            if i % 4 == 0:
                await t.call("events.broadcast", {"event": "nativeTick", "data": {"n": i}})
                return i
            if i % 4 == 1:
                return await t.call("filesystem.getNormalizedPath", {"path": f"/a/./b{i}"})
            if i % 4 == 2:
                try:
                    await t.call("storage.getData", {"key": f"none{i}"})
                except NativeError as e:
                    return e.code
            return await t.call("computer.getArch")

        results = await asyncio.gather(*(one(i) for i in range(120)))
        for i, r in enumerate(results):
            expect = [i, f"/a/./b{i}", "NE_ST_NOSTKEX", "x64"][i % 4]
            assert r == expect, (i, r)
        await asyncio.sleep(0.2)
        ticks = sorted(e.data["n"] for e in events if e.event == "nativeTick")
        assert ticks == list(range(0, 120, 4))
        assert t.stats.late_or_unknown_responses == 0
        await t.close()


def _sandbox_pids(sb: native.Sandbox, argv: list[str]) -> list[int]:
    """Pids of processes with exactly ``argv`` (or ``sh -c`` of it) that carry
    the sandbox HOME, i.e. were started by one of our runtimes."""
    home = f"HOME={sb.home}".encode()
    wanted = {"\0".join(argv), "\0".join(["/bin/sh", "-c", " ".join(argv)])}
    out = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().rstrip(b"\0").decode(errors="replace")
            env = (d / "environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if cmd in wanted and home in env:
            out.append(int(d.name))
    return out


async def test_runtime_death_fails_pending_and_closes(sandbox: native.Sandbox) -> None:
    argv = ["sleep", "7.31"]  # unique: identifies the runtime's child below
    async with native.runtime(sandbox, mode="browser") as rt:
        t = Transport(rt.credentials(), rt.extension_id)
        await t.open()
        # A synchronous execCommand keeps this call unanswered for 7 s.
        pending = asyncio.create_task(
            t.call("os.execCommand", {"command": " ".join(argv)}, timeout=60)
        )
        try:
            for _ in range(200):
                if _sandbox_pids(sandbox, argv):
                    break
                await asyncio.sleep(0.02)
            assert _sandbox_pids(sandbox, argv), "the runtime never started the command"
            assert not pending.done(), "the call must still be in flight"
            os.killpg(rt.proc.pid, signal.SIGKILL)
            with pytest.raises(ConnectionLostError):
                await asyncio.wait_for(pending, 10)
            # A call on the failed session is refused locally (nothing is sent).
            with pytest.raises(NotReadyError, match="FAILED"):
                await t.call("computer.getArch", timeout=5)
            await asyncio.wait_for(t.wait_closed(), 5)
            assert t.state in (SessionState.FAILED, SessionState.CLOSED)
        finally:
            pending.cancel()
            # The command runs in its own process group (upstream tinyprocess
            # setpgid) and outlives the killed runtime: stop what we started.
            for pid in _sandbox_pids(sandbox, argv):
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)


async def test_wrong_connect_token_rejected_by_runtime(sandbox: native.Sandbox) -> None:
    from neutralino.types import Credentials

    async with native.runtime(sandbox, mode="browser") as rt:
        c = rt.credentials()
        bad = Credentials(c.port, c.token, "x" * len(c.connect_token), c.extension_id)
        with pytest.raises(ConnectionLostError, match="HTTP 400"):
            await Transport(bad, rt.extension_id).open()
        with pytest.raises(ConnectionLostError, match="HTTP 400"):
            await Transport(c, "org.not.configured").open()


async def test_wrong_access_token_is_native_error(sandbox: native.Sandbox) -> None:
    from neutralino.types import Credentials

    async with native.runtime(sandbox, mode="browser") as rt:
        c = rt.credentials()
        bad = Credentials(c.port, "wrong.token", c.connect_token, c.extension_id)
        t = Transport(bad, rt.extension_id)
        with pytest.raises(Exception) as ei:
            await t.open()
        assert "NE_RT_INVTOKN" in repr(ei.value.__cause__) or "NE_RT_INVTOKN" in str(ei.value)

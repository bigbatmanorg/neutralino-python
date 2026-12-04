"""Event subsystem against the real runtime (T05 native part, R06)."""

from __future__ import annotations

import asyncio

import pytest

from neutralino.events import Event
from neutralino.sync_client import Client
from tests.support import native
from tests.support.apps import connected

pytestmark = pytest.mark.native


@pytest.mark.covers("events.on", "events.broadcast")
async def test_handler_calls_native_without_deadlock(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        results: list[str] = []
        done = asyncio.Event()

        async def on_ping(ev: Event) -> None:
            # A native call from inside a handler must not deadlock the reader.
            arch = await c.computer.get_arch()
            await c.events.broadcast("pong", {"n": ev.data["n"], "arch": arch})

        async def on_pong(ev: Event) -> None:
            results.append(ev.data["arch"])
            if len(results) == 20:
                done.set()

        c.events.on("ping", on_ping)
        c.events.on("pong", on_pong)
        for i in range(20):
            await c.events.broadcast("ping", {"n": i})
        await asyncio.wait_for(done.wait(), 10)
        assert results == ["x64"] * 20


async def test_multiple_subscribers_and_isolation(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        a: list[int] = []
        b: list[int] = []

        def bad(ev: Event) -> None:
            raise RuntimeError("handler failure")

        c.events.on("multi", lambda ev: a.append(ev.data))
        c.events.on("multi", bad)
        sub_b = c.events.on("multi", lambda ev: b.append(ev.data))
        for i in range(30):
            await c.events.broadcast("multi", i)
        await asyncio.sleep(0.3)
        assert a == list(range(30)) and b == list(range(30))
        sub_b.unsubscribe()
        await c.events.broadcast("multi", 99)
        await asyncio.sleep(0.2)
        assert a[-1] == 99 and b[-1] == 29


async def test_event_queue_overflow_reported_not_silent(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        gate = asyncio.Event()

        async def stuck(ev: Event) -> None:
            await gate.wait()

        sub = c.events.on("flood", stuck, queue_size=5)
        for i in range(20):
            await c.events.broadcast("flood", i)
        await asyncio.sleep(0.3)
        assert sub.failure is not None and not sub.active
        gate.set()
        # the session itself is unaffected
        assert await c.computer.get_arch() == "x64"


async def test_events_from_native_sources_in_order(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        stream = c.events.stream("spawnedProcess")
        p = await c.os.spawn_process("for i in 1 2 3 4 5; do echo $i; done")
        out = ""
        async for ev in stream:
            if ev.data["id"] != p["id"]:
                continue
            if ev.data["action"] == "stdOut":
                out += ev.data["data"]
            if ev.data["action"] == "exit":
                break
        stream.close()
        assert out == "1\n2\n3\n4\n5\n"


async def test_sync_client_blocking_handlers(sandbox: native.Sandbox) -> None:
    async with native.runtime(sandbox, mode="browser") as rt:

        def body() -> list[str]:
            got: list[str] = []
            done = __import__("threading").Event()
            with Client.connect(rt.credentials()) as client:

                def handler(ev: Event) -> None:
                    # plain handlers run on worker threads: blocking calls are allowed
                    got.append(client.computer.get_arch())
                    done.set()

                client.events.on("syncPing", handler)
                client.events.broadcast("syncPing", 1)
                assert done.wait(10)
                assert client.os.get_env("NEU_NOT_SET") == ""
                with pytest.raises(RuntimeError, match="event-loop thread"):
                    # calling the blocking API on the facade's own loop thread
                    client._runner.run(_call_blocking_inside_loop(client))
            return got

        assert await asyncio.to_thread(body) == ["x64"]


async def _call_blocking_inside_loop(client: Client) -> None:
    client.computer.get_arch()


async def test_sync_client_refuses_running_loop_thread(sandbox: native.Sandbox) -> None:
    async with native.runtime(sandbox, mode="browser") as rt:
        client = await asyncio.to_thread(Client.connect, rt.credentials())
        try:
            with pytest.raises(RuntimeError, match="freeze"):
                client.computer.get_arch()  # called from this running loop's thread
        finally:
            await asyncio.to_thread(client.close)

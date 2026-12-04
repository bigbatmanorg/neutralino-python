"""Helpers for real-runtime UI tests (driver module + RPC to the page)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from neutralino.ui._session import WindowSession

DRIVER = Path(__file__).with_name("driver.mjs")


async def drive(session: WindowSession, _op: str, /, _timeout: float = 20.0, **params: Any) -> Any:
    assert session.endpoint is not None and session.peer is not None, "window not mounted"
    return await session.endpoint.invoke(
        f"uitest.{_op}", params, peer=session.peer, timeout=_timeout
    )


async def wait_driver(session: WindowSession, timeout: float = 20.0) -> None:
    """The driver registers after the custom module loads (after hello)."""
    deadline = asyncio.get_running_loop().time() + timeout
    last: Exception | None = None
    while asyncio.get_running_loop().time() < deadline:
        if session.live:
            try:
                await drive(session, "state", _timeout=2)
                return
            except Exception as err:  # METHOD_NOT_FOUND until the module ran
                last = err
        await asyncio.sleep(0.05)
    raise TimeoutError(f"page driver not ready: {last!r}")


async def until(fn: Any, timeout: float = 10.0, interval: float = 0.02) -> Any:
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        v = fn()
        if asyncio.iscoroutine(v):
            v = await v
        if v:
            return v
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError("condition not met")
        await asyncio.sleep(interval)

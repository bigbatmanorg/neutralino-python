"""System monitor: Python reads native metrics and streams them to the page.

Run: uv run python examples/monitor/app.py
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from neutralino import Application, RpcContext

app = Application(
    resources="frontend",
    title="System monitor",
    width=720,
    height=520,
    # Least privilege (ADR-017): only the native routes this backend uses.
    native_allow_list=[
        "computer.getCPUInfo",
        "computer.getDisplays",
        "computer.getMemoryInfo",
        "computer.getOSInfo",
    ],
)


@app.expose()
async def snapshot(ctx: RpcContext) -> dict[str, Any]:
    """One reading of static and dynamic facts, all through native routes."""
    c = ctx.client
    mem = await c.computer.get_memory_info()
    cpu = await c.computer.get_cpu_info()
    os_info = await c.computer.get_os_info()
    displays = await c.computer.get_displays()
    return {
        # Only physical memory: on some Linux hosts memory.virtual.total exceeds
        # JavaScript's safe integer range, which RPC refuses to send to a page.
        "memory": {"physical": mem["physical"]},
        "cpu": cpu,
        "os": os_info,
        "displays": len(displays),
        "time": time.time(),
    }


@app.expose(stream=True)
async def watch(interval_ms: int, ctx: RpcContext):
    """Memory usage every ``interval_ms`` until the page cancels the stream."""
    interval = max(0.2, interval_ms / 1000)
    while not ctx.cancelled:
        mem = await ctx.client.computer.get_memory_info()
        total = mem["physical"]["total"] or 1
        used = total - mem["physical"]["available"]
        yield {
            "used": used,
            "total": total,
            "percent": round(100 * used / total, 1),
            "time": time.time(),
        }
        await asyncio.sleep(interval)


if __name__ == "__main__":
    app.run()

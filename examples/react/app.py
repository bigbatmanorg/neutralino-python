"""React example: a compiled Vite + React + TypeScript page calling Python.

Build the frontend once (Node is needed only for this step)::

    cd frontend && npm ci && npm run build

Then run::

    uv run python examples/react/app.py
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path

from neutralino import Application, RpcContext
from neutralino.application import Exposer

DIST = Path(__file__).resolve().parent / "frontend" / "dist"
# Least privilege (ADR-017): the page reports with events.broadcast; the
# backend reads memory info.
NATIVE_ALLOW_LIST = ["computer.getMemoryInfo", "events.broadcast"]


def register(app: Exposer) -> None:
    """Expose this example's Python functions on ``app``."""

    @app.expose()
    def greet(name: str) -> str:
        """Return a greeting."""
        return f"Hello, {name}! (from Python)"

    @app.expose(stream=True)
    async def count(n: int, ctx: RpcContext) -> AsyncIterator[int]:
        """Stream 0..n-1 slowly enough to watch (and cancel)."""
        for i in range(n):
            if ctx.cancelled:
                return
            await asyncio.sleep(0.05)
            yield i

    @app.expose()
    async def memory(ctx: RpcContext) -> dict[str, int]:
        """Physical memory in bytes, read through the native API."""
        info = await ctx.client.computer.get_memory_info()
        return {"total": info["physical"]["total"], "available": info["physical"]["available"]}


def main() -> None:
    if not (DIST / "index.html").exists():
        raise SystemExit(
            "Build the frontend first: cd examples/react/frontend && npm ci && npm run build"
        )
    app = Application(
        resources=DIST,
        title="React + Python",
        width=720,
        height=640,
        native_allow_list=NATIVE_ALLOW_LIST,
    )
    register(app)
    app.run()


if __name__ == "__main__":
    main()

"""Long task: blocking work on a worker thread with progress and cancellation,
while other calls stay responsive.

Run: uv run python examples/long_task/app.py
"""

from __future__ import annotations

import hashlib
import time

from neutralino import Application, RpcContext, RpcError

app = Application(resources="frontend", title="Long task", width=640, height=420)


@app.expose(timeout=600)
def crunch(seconds: float, ctx: RpcContext) -> dict[str, object]:
    """CPU-bound loop for ``seconds``; reports progress; stops when cancelled.

    Plain functions run on the SDK's bounded thread pool, never on the event
    loop, so ``ping`` keeps answering meanwhile. Cancellation is cooperative:
    the thread checks ``ctx.cancelled`` (threads are never killed).
    """
    if not 0 < seconds <= 300:
        raise RpcError("INVALID_PARAMS", "seconds must be in (0, 300]")
    start = time.monotonic()
    digest = b""
    rounds = 0
    while (elapsed := time.monotonic() - start) < seconds:
        if ctx.cancelled:
            raise RpcError("CANCELLED", f"stopped after {rounds} rounds")
        for _ in range(2000):
            digest = hashlib.sha256(digest).digest()
        rounds += 1
        ctx.progress(current=round(elapsed, 2), total=seconds, unit="s", message="hashing")
    return {"rounds": rounds, "digest": digest.hex()[:16]}


@app.expose()
async def ping() -> str:
    return "pong"


if __name__ == "__main__":
    app.run()

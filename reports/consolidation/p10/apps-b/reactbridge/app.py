"""React Bridge: an independent Vite + React page whose logic lives in Python.

The page (web/, built to web/dist/) talks to Python only through the canonical
``python-bridge.mjs``: one call (``greet``), one stream (``numbers``, stopped
early by the page) and one long call with progress that the page cancels
(``crunch``). ``report`` lets the page tell Python what it observed.

Set ``REACTBRIDGE_EVENTS=/path/file.jsonl`` to append what Python sees to a file.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

from neutralino import Application, RpcContext, RpcError

HERE = Path(__file__).resolve().parent
DIST = HERE / "web" / "dist"
_lock = threading.Lock()


def record(kind: str, data: object) -> None:
    path = os.environ.get("REACTBRIDGE_EVENTS")
    if path:
        with _lock, open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"kind": kind, "data": data}) + "\n")


def register(app: Application) -> None:
    @app.expose()
    def greet(name: str) -> str:
        record("greet-called", {"name": name})
        return f"Hello, {name}! (from Python {sys.version_info[0]}.{sys.version_info[1]})"

    @app.expose(stream=True)
    def numbers(n: int, delay_ms: int, ctx: RpcContext):
        sent = 0
        record("stream-started", {"n": n})
        try:
            for i in range(n):
                if ctx.cancelled:
                    return sent
                yield i * i
                sent += 1
                record("stream-item", {"i": i})
                time.sleep(delay_ms / 1000)
            return sent
        finally:
            record("stream-closed", {"sent": sent, "cancelled": ctx.cancelled, "n": n})

    @app.expose(timeout=120)
    def crunch(steps: int, ctx: RpcContext) -> int:
        record("job-started", {"steps": steps})
        for i in range(steps):
            if ctx.cancelled:
                record("job-cancelled", {"at": i})
                raise RpcError("CANCELLED", f"stopped after {i} of {steps}")
            ctx.progress(current=i + 1, total=steps, message="crunching")
            if (i + 1) % 50 == 0:
                record("job-step", {"done": i + 1})
            time.sleep(0.02)
        record("job-finished", {"steps": steps})
        return steps

    @app.expose()
    def report(kind: str, data: dict) -> None:
        record("page:" + kind, data)


def main() -> None:
    if not (DIST / "index.html").is_file():
        sys.exit("Build the frontend first: cd web && npm ci && npm run build")
    app = Application(resources=DIST, title="React Bridge", width=760, height=560)
    register(app)
    app.run()


if __name__ == "__main__":
    main()

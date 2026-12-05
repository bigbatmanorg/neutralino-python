"""F00-02 runtime side: render fixture.json with the stock SDK runtime renderer.

Writes OUT/runtime.json (wire tree + DOM semantics) and OUT/runtime.png.
Usage (inside a private display env): python runtime_app.py OUT
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from neutralino import ui

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from osinput import Window  # noqa: E402

OUT = Path(sys.argv[1])


async def main() -> None:
    app = ui.AsyncApplication(title="F00 runtime", width=1000, height=720)
    spec = json.loads((HERE / "fixture.json").read_text("utf-8"))

    @app.page("/")
    def home() -> None:
        ui.schema.build(spec)

    app.add_js_module("capture.mjs")
    await app.start()
    try:
        w = await app.wait_for_window(timeout=60)
        s = w.session
        assert s is not None
        end = time.monotonic() + 30
        while True:
            try:
                res = await s.endpoint.invoke("f00.capture", {}, peer=s.peer, timeout=10)
                break
            except Exception:
                if time.monotonic() > end:
                    raise
                await asyncio.sleep(0.1)
        win = Window("F00 runtime")
        win.fit_css(1000, 720)  # Windows: same CSS viewport as WebKitGTK; no-op on Linux
        win.activate()  # Windows: topmost, so the screenshot shows this window
        await asyncio.sleep(2.0)  # charts paint after the DOM is complete; evidence only
        res = await s.endpoint.invoke("f00.capture", {}, peer=s.peer, timeout=10)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / "runtime.json").write_text(json.dumps(res, indent=1), "utf-8")
        win.screenshot(OUT / "runtime.png")
        print("runtime nodes:", len(res["semantics"]), "errors:", res["errors"])
    finally:
        await app.shutdown()


asyncio.run(main())

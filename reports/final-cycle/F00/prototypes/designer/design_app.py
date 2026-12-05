"""F00-02 design side: the design-host prototype as an SDK custom-frontend app.

Loads OUT/runtime.json (captured from the stock runtime), mounts the same wire
tree in two canvases, then drives it with REAL OS input (osinput: xdotool on
the private X11 display, SendInput in the Windows desktop session):
selection, design-mode click blocking, simulate mode, keyboard drag in the
outline, pointer resize. Writes OUT/design.json and screenshots.
Usage: python design_app.py DIST OUT
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from neutralino import AsyncApplication

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from osinput import Window

DIST = Path(sys.argv[1])
OUT = Path(sys.argv[2])
TITLE = "F00 designer"


async def main() -> None:
    runtime = json.loads((OUT / "runtime.json").read_text("utf-8"))
    ready = asyncio.Event()
    app = AsyncApplication(resources=DIST, title=TITLE, width=1560, height=980)

    @app.expose()
    def f00_ready() -> bool:
        ready.set()
        return True

    async def call(op: str, **params: Any) -> Any:
        return await app.frontend.invoke(f"f00.{op}", params)

    await app.start()
    res: dict[str, Any] = {}
    try:
        await asyncio.wait_for(ready.wait(), 60)
        win = Window(TITLE)
        win.move(0, 0)
        win.fit_css(1560, 980)  # Windows: CSS size at the window's DPI; no-op on Linux
        win.activate()

        def shot(name: str) -> None:
            win.screenshot(OUT / name)

        vp = runtime["viewport"]
        res["mount"] = await call(
            "mount", wire=runtime["wire"], route="/", theme={}, w=vp["w"], h=vp["h"]
        )
        await asyncio.sleep(2.0)  # charts paint after DOM completion; evidence screenshots only
        res["initial"] = await call("inspect")
        shot("design-initial.png")
        # same tree with the design-time overlay policy (no scroll lock / focus trap)
        res["mount_policy"] = await call(
            "mount", wire=runtime["wire"], route="/", theme={}, w=vp["w"], h=vp["h"], policy=True
        )
        await asyncio.sleep(2.0)
        res["policy"] = await call("inspect")
        shot("design-policy.png")

        async def click(canvas: str, node: str, **kw: Any) -> None:
            r = await call("rect", canvas=canvas, id=node, **kw)
            assert r, f"no rect for {canvas}/{node}"
            win.click(r["x"], r["y"])
            await asyncio.sleep(0.2)

        # 1) design mode: real clicks select, never reach adapters (no events logged)
        submit_id = runtime_id(runtime, "Button", "Save")
        tab_table = runtime_id(runtime, "TabsTab", "Table")
        await click("A", submit_id)
        await click("A", tab_table)
        win.type("xyz")
        res["design_mode"] = await call("inspect")
        # 2) simulate mode: the same clicks reach adapters and are logged locally only
        await call("mode", canvas="A", mode="simulate")
        await click("A", tab_table)
        await click("A", submit_id)
        await asyncio.sleep(0.3)
        res["simulate_mode"] = await call("inspect")
        shot("design-simulate.png")
        await call("mode", canvas="A", mode="design")
        # 3) scoped notifications
        await call("notify", canvas="B", message="only in B")
        await asyncio.sleep(0.5)
        res["notify"] = await call("inspect")
        shot("design-notify.png")
        # 4) keyboard drag in the outline: Space, ArrowDown, Space as real key events
        # to the focused window (on X11 xdotool --window would send synthetic
        # XSendEvent events, which GTK ignores; osinput uses XTEST / SendInput)
        main_id = res["mount_policy"]["mainId"]
        before = await call("children", canvas="A", id=main_id)
        first = before[0]
        focused = await call("focusOutline", id=first)
        for key in ("space", "Down", "space"):
            win.key(key)
            await asyncio.sleep(0.4)  # dnd-kit animates between keyboard steps
        after = await call("children", canvas="A", id=main_id)
        insp = await call("inspect")
        res["keyboard_move"] = {
            "focused": focused,
            "before": before,
            "after": after,
            "commits": insp["commits"],
            "rendered_order": [k for k in insp["semanticsA"] if k in before],
        }
        # 5) pointer resize of the selected Card: one commit on release
        card = runtime_id(runtime, "Card", "Second card")
        await click("A", card)
        w0 = await call("width", canvas="A", id=card)
        h = await call("rect", canvas="A", id="__handle")
        win.mouse_move(h["x"], h["y"])
        win.mouse_down()
        for dx in range(10, 130, 10):
            win.mouse_move(h["x"] - dx, h["y"])
            await asyncio.sleep(0.03)
        win.mouse_up()
        await asyncio.sleep(0.3)
        res["resize"] = {
            "before": w0,
            "after": await call("width", canvas="A", id=card),
            "props": await call("props", canvas="A", id=card),
            "inspect": await call("inspect"),
        }
        shot("design-after-edits.png")
        # 6) scale: 1000+ node design
        res["perf_1000"] = await call("perf", cards=250)
        res["perf_2000"] = await call("perf", cards=500)
        shot("design-perf.png")
    finally:
        (OUT / "design.json").write_text(json.dumps(res, indent=1), "utf-8")
        await app.shutdown()


def runtime_id(runtime: dict[str, Any], type_: str, text: str) -> str:
    for nid, s in runtime["semantics"].items():
        if s["type"] == type_ and text in s["text"]:
            return nid
    raise KeyError(f"{type_} {text!r} not in runtime capture")


asyncio.run(main())

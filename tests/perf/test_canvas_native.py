"""F09-03: Designer canvas with a large project, real X11 input on the private
Xvfb (spec 11 "Canvas": 1,000-node project, p95 interaction frame <= 33 ms, no
RPC per pointer move, commit p95 <= 250 ms; 2,000 nodes as the upper bound).

Budgets and the measured baseline are in reports/final-cycle/F09/README-platform.md.
Latency bounds: the gate runs these in its serial phase (``serial``), so the
numbers are not taken under the parallel test load.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any

import pytest

import tests.ui.test_designer_native as tdn
from tests.perf.support import big_nodes, pct, perf_designer
from tests.support import native

pytestmark = [pytest.mark.native, pytest.mark.e2e, pytest.mark.serial, pytest.mark.slow]

REPO = Path(__file__).resolve().parents[2]
EVIDENCE = REPO / "reports" / "final-cycle" / "F09" / "evidence" / "platform"

# Budgets (ms unless named otherwise). Spec 11 targets where it names one; the
# open time is the measured baseline with headroom (README-platform.md).
# Pointer moves over the canvas: frame interval p95. A click on a canvas node
# until the page shows it selected: p95. 1,000 nodes: the spec targets; 2,000
# nodes (the documented upper bound) measured p95 30-33 ms and 189-242 ms, so
# the bounds there are regression guards with headroom.
FRAME_P95_MS = {1000: 33.0, 2000: 50.0}
SELECT_P95_MS = {1000: 250.0, 2000: 400.0}
# Ctrl+D / Ctrl+Z until the Designer call returned in Python. 1,000 nodes: the
# spec target. 2,000 nodes miss it (measured p95 327 ms; one DesignerService.edit
# alone grows with the document, about 87 ms at 2,000 nodes); the bound there
# is a regression guard only (README-platform.md).
COMMIT_P95_MS = {1000: 250.0, 2000: 500.0}
OPEN_S = {1000: 15.0, 2000: 20.0}  # runtime start until the canvas shows every node (3.0-4.4 s)


def record(name: str, values: dict[str, Any]) -> None:
    """With NEUTRALINO_RECORD_PERF=1, merge the numbers into the F09 evidence."""
    print(json.dumps({name: values}, indent=1))
    if os.environ.get("NEUTRALINO_RECORD_PERF") != "1":
        return
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / "canvas.json"
    data: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.exists() else {}
    data[name] = values
    path.write_text(json.dumps(data, indent=1) + "\n", "utf-8")


@pytest.mark.parametrize("total", [1000, 2000])
async def test_large_canvas_hover_select_and_commit(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    total: int,
) -> None:
    project = tdn.make_project(tmp_path / "big", big_nodes(total), title="Big")
    t0 = time.monotonic()
    async with perf_designer(sandbox, runtime_bin, project, tmp_path, monkeypatch) as (d, p):
        ids = await d.op("canvasIds")
        open_s = time.monotonic() - t0
        assert len(ids) >= total + 1, len(ids)  # every node and the root on the canvas
        assert await d.op("errors") == []

        # nodes in view: the canvas starts at the top of the page
        targets: list[tuple[str, tuple[int, int]]] = []
        for nid in [f"n{g}_{k}" for g in range(4) for k in range(9)]:
            sel = f'[data-testid="canvas"] .dz-content [data-ui-id="{nid}"]'
            r = await d.op("rect", selector=sel)
            if r and r["w"] > 0 and r["y"] >= 0 and r["y"] + r["h"] <= d.height:
                targets.append((nid, (int(r["x"] + r["w"] / 2), int(r["y"] + r["h"] / 2))))
        assert len(targets) >= 8, targets

        # 1. hover: real pointer moves over the nodes, frames sampled on the page
        await d.quiet()
        calls0 = len(d.calls)
        await asyncio.to_thread(d.x, "windowfocus", "--sync", d.wid)
        await p.op("framesStart")
        h0 = time.monotonic()
        for _ in range(3):
            for _, (x, y) in targets:
                await asyncio.to_thread(d.x, "mousemove", "--window", d.wid, str(x), str(y))
                await d.op("frames", n=1)  # the page rendered after this move
        hover_s = time.monotonic() - h0
        frames = await p.op("framesStop")
        await d.quiet()
        hover_calls = [c.name for c in d.calls[calls0:]]
        assert len(frames) >= 3 * len(targets), (hover_s, frames)
        assert hover_calls == [], hover_calls  # no RPC per pointer move

        # 2. select: a real click on a node until its outline row shows it
        # selected (a small probe: ``state()`` would send the whole document)
        async def select(nid: str) -> float:
            # measure where the node is only once the page settled: right after an
            # undo returned in Python the canvas may still be re-rendering (CI saw
            # a click land on stale coordinates); the timing starts at the click
            await d.idle()
            await d.quiet()
            x, y = await d.center(f'[data-testid="canvas"] .dz-content [data-ui-id="{nid}"]')
            c0 = time.monotonic()
            await asyncio.to_thread(d.click_at, x, y)
            row = f'[data-testid="outline-item-{nid}"]'

            async def picked() -> bool:
                return await d.op("attr", selector=row, name="data-selected") == ""

            await tdn.until(picked, 10, f"{nid} selected", interval=0.005)
            return (time.monotonic() - c0) * 1000

        select_ms = [await select(nid) for nid, _ in targets[:12]]

        # 3. commit: Ctrl+D then Ctrl+Z on a selected node: from the key press
        # until the Designer call it made returned in Python (``commit``) and
        # until the call arrived in Python (``to_python``)
        commit_ms: list[float] = []
        to_python_ms: list[float] = []
        for i in range(8):
            await select(targets[i % len(targets)][0])  # the undo left the removed copy selected
            for keys in ("ctrl+d", "ctrl+z"):
                await d.idle()
                n0 = len(d.calls)
                c0 = time.monotonic()
                await asyncio.to_thread(d.x, "key", keys)  # XTEST, to the focused window

                def returned(n0: int = n0) -> tdn.Call | None:
                    return next((c for c in d.calls[n0:] if c.result is not None or not c.ok), None)

                call = await tdn.until(returned, 20, f"{keys} returned ({i})", interval=0.002)
                commit_ms.append((time.monotonic() - c0) * 1000)
                to_python_ms.append((call.t - c0) * 1000)
                assert call.ok, call
        st = await d.idle()
        assert len(tdn.design_ids(tdn.page_root(st["doc"]))) == total + 1  # every Ctrl+D undone
        assert await d.op("errors") == []

    values = {
        "nodes": total,
        "open_s": round(open_s, 2),
        "frame_ms": {"n": len(frames), "p50": pct(frames, 50), "p95": pct(frames, 95)},
        "pointer_moves": 3 * len(targets),
        "hover_s": round(hover_s, 2),
        "rpc_during_hover": len(hover_calls),
        "select_ms": {"p50": round(pct(select_ms, 50)), "p95": round(pct(select_ms, 95))},
        "commit_ms": {"p50": round(pct(commit_ms, 50)), "p95": round(pct(commit_ms, 95))},
        "key_to_python_ms": {
            "p50": round(pct(to_python_ms, 50)),
            "p95": round(pct(to_python_ms, 95)),
        },
        "commit_calls": sorted({c.name for c in d.calls if c.name.startswith("designer_")}),
        "display": "private Xvfb, xdotool (XTEST) input",
        "cpus": os.cpu_count(),
    }
    record(f"canvas_{total}", values)
    assert open_s < OPEN_S[total], values
    assert pct(frames, 95) <= FRAME_P95_MS[total], values
    assert pct(select_ms, 95) <= SELECT_P95_MS[total], values
    assert pct(commit_ms, 95) <= COMMIT_P95_MS[total], values

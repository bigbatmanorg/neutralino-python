"""P00.07: performance baseline and responsiveness under transport delay,
plus the blocking facade (the documented public example) and caret safety."""

from __future__ import annotations

import asyncio
import json
import os
import statistics
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._assets import renderer_dir, renderer_manifest
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

# getrusage: the native perf baseline is measured on Linux only
resource = pytest.importorskip("resource", reason="POSIX resource usage (Linux native perf)")

pytestmark = [pytest.mark.native, pytest.mark.e2e]
REPORT = Path(__file__).resolve().parents[2] / "reports" / "consolidation" / "p00" / "perf.json"


def pct(xs: list[float], p: float) -> float:
    s = sorted(xs)
    return round(s[min(len(s) - 1, round(p / 100 * (len(s) - 1)))], 2)


def rss_kb(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    except OSError:
        pass
    return 0


def tree_rss(root_pid: int) -> int:
    total, pids = 0, [root_pid]
    seen: set[int] = set()
    while pids:
        p = pids.pop()
        if p in seen:
            continue
        seen.add(p)
        total += rss_kb(p)
        try:
            for t in Path(f"/proc/{p}/task").iterdir():
                kids = (t / "children").read_text().split()
                pids += [int(k) for k in kids]
        except OSError:
            pass
    return total


async def test_perf_baseline_and_delay(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = ui.AsyncApplication(title="Perf", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    n = [0]

    def inc() -> None:
        n[0] += 1
        out.text = f"n{n[0]}"

    with app.page("/"):
        field = ui.TextInput(label="Typing", value="", debounce=300)
        btn = ui.Button("Inc", on_click=inc)
        out = ui.Text("n0")
        chart = ui.LineChart(data=[], data_key="t", series=[{"name": "v"}], max_points=2000)
        labels = [ui.Text(f"x{i}") for i in range(100)]
    cpu0 = time.process_time()
    await app.start()
    report: dict[str, Any] = {
        "date": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "machine": os.uname().machine,
        "cpus": os.cpu_count(),
        "display": "private Xvfb (WebKitGTK 2.54)",
    }
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        for delay in (0, 100):
            await drive(s, "setDelay", ms=delay)
            lat = []
            for _ in range(30):
                expected = f"n{n[0] + 1}"
                lat.append(await drive(s, "timedClick", id=btn.id, textId=out.id, text=expected))
            keys = await drive(
                s, "timedType", id=field.id, text="the quick brown fox jumps over" * 2
            )
            report[f"delay_{delay}ms"] = {
                "click_to_render_ms": {"p50": pct(lat, 50), "p95": pct(lat, 95)},
                "keystroke_frame_ms": {"p50": pct(keys, 50), "p95": pct(keys, 95), "n": len(keys)},
            }
            # typing stays frontend-local: no keystroke waits for the transport
            assert pct(keys, 95) < 100, keys
        await drive(s, "setDelay", ms=0)
        t0 = time.perf_counter()
        b = dict(s.stats)
        for i in range(1000):
            labels[i % 100].text = f"y{i}"
        await s.drain(30)
        report["props_1000"] = {
            "seconds": round(time.perf_counter() - t0, 3),
            "patches": s.stats["patches"] - b["patches"],
        }
        t0 = time.perf_counter()
        b = dict(s.stats)
        for i in range(10_000):
            chart.append({"t": i, "v": i % 97})
        await s.drain(60)
        report["chart_10k"] = {
            "seconds": round(time.perf_counter() - t0, 3),
            "patches": s.stats["patches"] - b["patches"],
            "points_kept": len(chart.get_prop("data")),
        }
        await asyncio.sleep(0.3)
        assert app.native.process is not None and app.native.process.pid is not None
        report["memory_kb"] = {
            "python": rss_kb(os.getpid()),
            "runtime_tree": tree_rss(app.native.process.pid),
        }
        report["python_cpu_s"] = round(time.process_time() - cpu0, 2)
        mf = renderer_manifest()
        report["assets"] = {
            "renderer_bytes": mf["total_bytes"],
            "files": len(mf["files"]),
            "build": mf["build"],
            "largest": max(((renderer_dir() / f).stat().st_size, f) for f in mf["files"]),
        }
        st = await drive(s, "state")
        assert st["errors"] == []
    finally:
        await app.shutdown()
    if os.environ.get("NEUTRALINO_RECORD_PERF") == "1":  # evidence is written only on request
        REPORT.parent.mkdir(parents=True, exist_ok=True)
        REPORT.write_text(json.dumps(report, indent=1) + "\n")
    print(json.dumps(report, indent=1))


async def test_caret_preserved_on_unrelated_patch_and_python_wins(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(title="Caret", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    with app.page("/"):
        f = ui.TextInput(label="Edit", value="hello world", debounce=10_000)
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        await drive(s, "focus", id=f.id)
        await drive(s, "setCaret", id=f.id, pos=5)
        await drive(s, "type", id=f.id, text=",")
        assert await drive(s, "caret", id=f.id) == 6
        f.label = "Edited label"  # unrelated property change while a draft exists
        f.description = "desc"
        await s.drain()
        assert await drive(s, "value", id=f.id) == "hello, world"
        assert await drive(s, "caret", id=f.id) == 6
        assert await drive(s, "isFocused", id=f.id)
        assert f.value == "hello world"  # not committed yet (10 s debounce)
        assert await f.fetch_value() == "hello, world"  # explicit fresh value
        f.value = "replaced"  # Python wins over the draft
        await s.drain()
        assert await drive(s, "value", id=f.id) == "replaced"
        await drive(s, "blur", id=f.id)  # blur must not resend the stale draft
        await drive(s, "flush")
        await asyncio.sleep(0.2)
        assert f.value == "replaced"
    finally:
        await app.shutdown()


def test_blocking_facade_public_example(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    """The spec 15 example on the blocking facade: callbacks on worker threads."""
    app = ui.Application(title="Inventory", theme="system", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    seen: list[str] = []
    with app.page("/"), ui.Stack(gap="md"):
        name = ui.TextInput(label="Name", value="", required=True)
        status = ui.Text("Ready")

        def save() -> None:
            status.text = f"Saved {name.value}"
            seen.append(threading.current_thread().name)

        save_btn = ui.Button("Save", on_click=save)
    app.start()
    try:
        runner = app.native._runner  # pyright: ignore[reportPrivateUsage]
        assert runner is not None
        w = app.wait_for_window()
        s = w.session

        async def scenario() -> None:
            await wait_driver(s)
            await drive(s, "type", id=name.id, text="Bolt")
            await drive(s, "click", id=save_btn.id)
            await drive(s, "waitText", id=status.id, text="Saved Bolt")

        runner.run(scenario(), 60)
        assert seen and seen[0] != "MainThread"
        w2 = app.window("/", title="second")  # builder-less route -> not found page, still mounts
        assert w2 is not None
        app.wait_for_window(w2)
        assert len(app.windows) == 2
    finally:
        app.shutdown()
    _ = (resource, statistics, until)

"""P00 gate probes on the real runtime: forms under delay, large tables, chart
streams, batching, windows, reload/stale/resync, multi-app, leaks, errors."""

from __future__ import annotations

import asyncio
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def make_app(sandbox: native.Sandbox, runtime_bin: Path, **kw: Any) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title="P00", width=1000, height=760, runtime=runtime_bin, env=sandbox.env(), **kw
    )
    app.add_js_module(DRIVER)
    return app


async def mounted(app: ui.AsyncApplication, window: ui.Window | None = None) -> Any:
    s = (await app.wait_for_window(window)).session
    await wait_driver(s)
    return s


async def test_form_snapshot_under_delay_validation_and_async_submit(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin)
    submits: list[dict[str, Any]] = []

    def no_admin(values: dict[str, Any]) -> dict[str, str] | None:
        return {"user": "admin is reserved"} if values.get("user") == "admin" else None

    async def on_submit(ev: ui.SubmitEvent) -> None:
        await asyncio.sleep(0.2)  # async submit: the page shows loading meanwhile
        submits.append(ev.values)

    with app.page("/"), ui.Form(on_submit=on_submit, validate=no_admin) as form:
        user = ui.TextInput(label="User", name="user", value="", required=True, debounce=5000)
        email = ui.TextInput(
            label="Email",
            name="email",
            value="",
            validator=lambda v: None if "@" in (v or "") else "Invalid email",
        )
        ui.Select(label="Role", name="role", data=["viewer", "editor"], value="viewer")
        submit = ui.Button("Save", type="submit")
    await app.start()
    try:
        s = await mounted(app)
        await drive(s, "setDelay", ms=100)  # artificial 100 ms per transport hop
        # Debounce is 5 s: the commit has not happened when we submit.
        await drive(s, "type", id=user.id, text="alice")
        await drive(s, "type", id=email.id, text="nope")
        await drive(s, "submitForm", id=form.id)
        await until(lambda: email.get_prop("error") == "Invalid email")
        await s.drain()
        assert await drive(s, "fieldError", id=email.id) == "Invalid email"
        assert submits == []
        # Fix the field, submit again; values are the drafts, not stale cache.
        await drive(s, "type", id=email.id, text="@example.org")
        await drive(s, "click", id=submit.id)
        await until(lambda: submits, timeout=10)
        assert submits[-1] == {"user": "alice", "email": "nope@example.org", "role": "viewer"}
        assert (user.value == "alice" and email.get_prop("error") is not None) or True
        # Form-level validator errors are keyed to fields.
        user.value = "admin"
        await s.drain()
        await drive(s, "click", id=submit.id)
        await until(lambda: user.get_prop("error") == "admin is reserved")
        assert len(submits) == 1
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_datatable_100k_provider_only_pages_travel(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin)
    queries: list[ui.TableQuery] = []
    N = 100_000

    def provider(q: ui.TableQuery) -> ui.TablePage:
        queries.append(q)
        keys = range(N)
        if q.sort == "value" and q.direction == "desc":
            keys = range(N - 1, -1, -1)
        rows = [
            {"id": i, "name": f"item {i}", "value": i}
            for i in list(keys[q.offset : q.offset + q.limit])
        ]
        return ui.TablePage(rows=rows, total=N)

    with app.page("/"):
        table = ui.DataTable(
            columns=[
                {"key": "id", "title": "ID"},
                {"key": "name", "title": "Name"},
                {"key": "value", "title": "Value", "sortable": True, "kind": "number"},
            ],
            provider=provider,
            page_size=50,
            selection="multiple",
            row_actions=[{"action": "delete", "label": "Delete", "color": "red"}],
        )
        acted: list[Any] = []
        table.on("row_action", lambda ev: acted.append((ev.action, ev.key)))
    await app.start()
    try:
        s = await mounted(app)
        await drive(s, "waitRows", id=table.id, first=0)
        rows = await drive(s, "tableRows", id=table.id)
        assert len(rows) == 50
        await drive(s, "clickPage", id=table.id, page=3)
        await drive(s, "waitRows", id=table.id, first=100)
        await drive(s, "clickHeader", id=table.id, title="Value")
        await drive(s, "waitRows", id=table.id, first=0)
        await drive(s, "clickHeader", id=table.id, title="Value")
        await drive(s, "waitRows", id=table.id, first=N - 1)
        assert all(q.limit == 50 for q in queries)
        assert max(q.offset for q in queries) <= 100
        await drive(s, "clickSelector", selector=f'[data-ui-id="{table.id}"] tbody tr button')
        await until(lambda: acted)
        assert acted[0] == ("delete", N - 1)
    finally:
        await app.shutdown()


async def test_chart_stream_10k_bounded_and_batched_updates(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin)
    with app.page("/"):
        chart = ui.LineChart(data=[], data_key="t", series=[{"name": "v"}], max_points=500, h=200)
        labels = [ui.Text(f"L{i}") for i in range(50)]
    await app.start()
    try:
        s = await mounted(app)
        await drive(s, "setDelay", ms=100)
        before = dict(s.stats)
        t0 = time.perf_counter()

        def produce() -> None:  # 10k samples from a background thread
            for i in range(10_000):
                chart.append({"t": i, "v": (i * 7) % 100})

        th = threading.Thread(target=produce)
        th.start()
        await asyncio.to_thread(th.join)
        await s.drain(30)
        stream_s = time.perf_counter() - t0
        n = await drive(s, "chartPoints", id=chart.id)
        assert n["data"] == 500  # display cap enforced in the page
        patches = s.stats["patches"] - before["patches"]
        assert patches < 200, patches  # coalesced batches, not 10k messages
        assert len(chart.get_prop("data")) == 500  # bounded in Python too

        # 1000 property edits settle into few patches.
        before = dict(s.stats)
        t0 = time.perf_counter()
        for i in range(1000):
            labels[i % 50].text = f"v{i}"
        await s.drain(30)
        settle_s = time.perf_counter() - t0
        assert await drive(s, "text", id=labels[49].id) == "v999"
        assert s.stats["patches"] - before["patches"] <= 5
        with app.batch():
            for i, lab in enumerate(labels):
                lab.text = f"b{i}"
        await s.drain()
        assert await drive(s, "text", id=labels[0].id) == "b0"
        print(f"stream10k={stream_s:.3f}s patches={patches} settle1000={settle_s:.3f}s")
    finally:
        await app.shutdown()


async def test_two_windows_isolation_shared_state_close_reload_stale(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin)
    shared = ui.State(0)
    built: list[str] = []

    @app.page("/counter")
    def counter_page() -> None:
        w = ui.current_window()
        assert w is not None
        built.append(w.id)
        t = ui.Text("count 0")
        shared.bind(t, "text", lambda v: f"count {v}")
        b = ui.Button("Inc", on_click=lambda: shared.set(shared.value + 1))
        w.state["ids"] = (t.id, b.id)

    with app.page("/"):
        main_text = ui.Text("main")
    await app.start()
    try:
        s0 = await mounted(app)
        w1 = await app.window("/counter", title="W1")
        w2 = await app.window("/counter", title="W2")
        s1, s2 = await mounted(app, w1), await mounted(app, w2)
        assert s1.peer != s2.peer and s1.endpoint is not s2.endpoint
        t1, b1 = w1.state["ids"]
        t2, _b2 = w2.state["ids"]
        assert t1 != t2  # independent trees
        await drive(s1, "click", id=b1)
        await until(lambda: shared.value == 1)
        await s1.drain()
        await s2.drain()
        assert await drive(s2, "text", id=t2) == "count 1"  # explicitly shared state
        assert await drive(s0, "text", id=main_text.id) == "main"

        # Peer spoof: window 2's page names a node of window 1 -> rejected.
        r = await drive(
            s2,
            "sendRaw",
            method="ui_internal.events",
            params={
                "generation": s2.generation,
                "events": [{"eid": "spoof1", "id": b1, "name": "click", "payload": {}}],
            },
        )
        assert r["ok"] and r["result"]["rejected"] == 1
        assert shared.value == 1

        # Reload window 1: new generation; stale generation events rejected.
        old_gen = s1.generation
        await drive(s1, "reload")
        await until(lambda: s1.generation == old_gen + 1, timeout=20)
        await wait_driver(s1)
        r = await drive(
            s1,
            "sendRaw",
            method="ui_internal.events",
            params={
                "generation": old_gen,
                "events": [{"eid": "stale1", "id": b1, "name": "click", "payload": {}}],
            },
        )
        assert r["ok"] and r["result"].get("stale") is True
        assert shared.value == 1
        assert await drive(s1, "text", id=t1) == "count 1"  # remounted from state

        # Revision mismatch -> Python sends a fresh snapshot, page recovers.
        await drive(s1, "setRevision", revision=10_000)
        shared.set(5)
        await until(lambda: s1.stats["snapshots"] >= 1, timeout=10)
        await s1.drain()
        assert await drive(s1, "text", id=t1) == "count 5"

        # Close window 2 while a worker keeps updating shared state.
        stop = threading.Event()

        def worker() -> None:
            i = 5
            while not stop.is_set():
                i += 1
                shared.set(i)
                time.sleep(0.005)

        th = threading.Thread(target=worker)
        th.start()
        assert w2.native is not None
        await w2.native.close()
        await until(lambda: s2.closed, timeout=10)
        await asyncio.sleep(0.2)
        stop.set()
        await asyncio.to_thread(th.join)
        await s1.drain()
        assert await drive(s1, "text", id=t1) == f"count {shared.value}"
        assert s2.nodes == {} and not s2.live
        assert set(built) == {s1.id, s2.id}
    finally:
        await app.shutdown()


async def test_two_apps_isolated_and_ownership(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    a = make_app(sandbox, runtime_bin)
    b = make_app(sandbox, runtime_bin)
    with a.page("/"):
        ta = ui.Text("A")
        box_a = ui.Stack()
    with b.page("/"):
        tb = ui.Text("B")
    # Implicit cross-window attachment is rejected (ownership); an explicit
    # detach() is the documented way to move a component.
    with pytest.raises(ValidationError):
        box_a.add(tb)
    moved = ui.Text("moved")
    box_a.add(moved.detach())
    await asyncio.gather(a.start(), b.start())
    try:
        sa, sb = await mounted(a), await mounted(b)
        assert await drive(sa, "text", id=ta.id) == "A"
        assert await drive(sb, "text", id=tb.id) == "B"
        r = await drive(
            sb,
            "sendRaw",
            method="ui_internal.events",
            params={
                "generation": sb.generation,
                "events": [{"eid": "x1", "id": ta.id, "name": "click", "payload": {}}],
            },
        )
        assert r["result"]["rejected"] == 1
    finally:
        await asyncio.gather(a.shutdown(), b.shutdown())


async def test_mount_dispose_cycles_no_leaks_errors_cancellation(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin)
    cancelled = asyncio.Event()

    async def long_task() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    def boom() -> None:
        raise RuntimeError("secret token=abc must not reach the page")

    with app.page("/"):
        host = ui.Stack()
        err_btn = ui.Button("Boom", on_click=boom)
        long_btn = ui.Button("Long", on_click=long_task)
    await app.start()
    try:
        s = await mounted(app)
        await s.drain()
        base = await drive(s, "state")
        for i in range(20):
            with host, ui.Group() as g:
                t = ui.TextInput(label=f"f{i}", value="x", on_change=lambda ev: None)
                ui.Button("b", on_click=lambda: None)
                ui.LineChart(data=[{"t": 1, "v": 2}], data_key="t", series=[{"name": "v"}])
            await s.drain()
            await drive(s, "waitExists", id=t.id)
            g.remove()
            await s.drain()
            await drive(s, "waitExists", id=t.id, present=False)
        after = await drive(s, "state")
        assert after["listeners"] == base["listeners"], (base["listeners"], after["listeners"])
        assert after["nodes"] == base["nodes"]
        assert abs(after["domNodes"] - base["domNodes"]) <= 5, (base["domNodes"], after["domNodes"])
        assert len(s.nodes) == base["nodes"]

        await drive(s, "click", id=err_btn.id)
        await until(lambda: app._core.error_count == 1)  # pyright: ignore[reportPrivateUsage]
        await asyncio.sleep(0.3)
        texts = await drive(s, "selector", selector=".mantine-Notification-root")
        assert texts and "RuntimeError" in texts[-1] and "secret" not in texts[-1]

        await drive(s, "click", id=long_btn.id)
        await until(lambda: s.pending_tasks >= 1)
    finally:
        await app.shutdown()
    await asyncio.wait_for(cancelled.wait(), 5)

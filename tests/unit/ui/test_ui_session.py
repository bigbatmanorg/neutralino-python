"""WindowSession: patch queue, handshake, event intake (no runtime started)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast

import pytest

from neutralino import ui
from neutralino.errors import RpcError, ValidationError
from neutralino.ui._protocol import M_PATCH, UiLimits
from neutralino.ui._session import BatchScope, WindowSession  # pyright: ignore[reportPrivateUsage]

ENDPOINT = object()


class Built:
    def __init__(self, app: ui.AsyncApplication) -> None:
        self.app = app
        self.session: WindowSession = app._core.main  # pyright: ignore[reportPrivateUsage]
        with app.page("/") as self.page:
            with ui.Stack() as self.stack:
                self.text = ui.Text("t")
                self.input = ui.TextInput(value="a", name="n")
                self.button = ui.Button("b", on_click=lambda: None)
        with app.page("/b"):
            ui.Text("second page")


def build(limits: UiLimits | None = None) -> Built:
    return Built(ui.AsyncApplication(title="t", ui_limits=limits))


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


@pytest.fixture
def b(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> Built:
    built = build()
    monkeypatch.setattr(built.session, "_kick", lambda: None)
    built.session.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
    return built


def ops(b: Built) -> list[dict[str, Any]]:
    return b.session._take_ops()  # pyright: ignore[reportPrivateUsage]


def ev(eid: str, nid: str, name: str, **extra: Any) -> dict[str, Any]:
    return {"eid": eid, "id": nid, "name": name, **extra}


# --------------------------------------------------------------- mounting
def test_unmounted_session_is_not_live_and_queues_nothing() -> None:
    b = build()
    assert not b.session.live
    b.text.text = "x"
    assert b.session._take_ops() == []  # pyright: ignore[reportPrivateUsage]


def test_mount_returns_snapshot_and_goes_live(b: Built) -> None:
    assert b.session.live
    assert (b.session.generation, b.session.revision) == (1, 1)
    snap = b.session.mount(ENDPOINT, "p1", b.session.loop)  # type: ignore[arg-type]
    assert snap["generation"] == 2 and snap["route"] == "/"
    assert snap["root"]["id"] == b.page.id
    assert snap["window"] == "main"


def test_second_mount_clears_pending_and_dedupe(b: Built) -> None:
    b.text.text = "x"
    b.session.handle_events([ev("e1", b.button.id, "click")])
    b.session.mount(ENDPOINT, "p2", b.session.loop)  # type: ignore[arg-type]
    assert ops(b) == []
    assert b.session.handle_events([ev("e1", b.button.id, "click")])["accepted"] == 1


def test_resync_clears_queue_and_bumps_revision(b: Built) -> None:
    b.text.text = "x"
    rev = b.session.revision
    snap = b.session.resync("because")
    assert snap["generation"] == 1 and snap["revision"] == rev + 1
    assert ops(b) == []
    assert snap["root"]["slots"]["children"][0]["slots"]["children"][0]["props"]["text"] == "x"


def test_unmount_makes_session_not_live(b: Built) -> None:
    b.session.unmount()
    assert not b.session.live
    b.text.text = "late"
    assert ops(b) == []


# ------------------------------------------------------------- accepts()
def test_accepts_checks_endpoint_peer_generation(b: Built) -> None:
    s = b.session
    assert s.accepts(ENDPOINT, "p1", 1)
    assert not s.accepts(object(), "p1", 1)
    assert not s.accepts(ENDPOINT, "other", 1)
    assert not s.accepts(ENDPOINT, "p1", 2)
    assert not s.accepts(ENDPOINT, "p1", "1")
    assert not s.accepts(ENDPOINT, "p1", None)


def test_accepts_rejects_old_generation_after_remount(b: Built) -> None:
    b.session.mount(ENDPOINT, "p1", b.session.loop)  # type: ignore[arg-type]
    assert not b.session.accepts(ENDPOINT, "p1", 1)
    assert b.session.accepts(ENDPOINT, "p1", 2)


def test_accepts_rejects_bool_generation(b: Built) -> None:
    assert not b.session.accepts(ENDPOINT, "p1", True)


# ------------------------------------------------------- queue coalescing
def test_many_sets_on_one_node_make_one_op(b: Built) -> None:
    for i in range(20):
        b.text.text = f"v{i}"
    b.text.dimmed = True
    result = ops(b)
    assert result == [{"op": "set", "id": b.text.id, "props": {"text": "v19", "dimmed": True}}]


def test_sets_for_different_nodes_make_one_op_each(b: Built) -> None:
    b.text.text = "x"
    b.button.label = "y"
    assert {o["id"] for o in ops(b)} == {b.text.id, b.button.id}


def test_take_ops_drains(b: Built) -> None:
    b.text.text = "x"
    assert len(ops(b)) == 1
    assert ops(b) == []


def test_unset_marker_flows_into_set_op(b: Built) -> None:
    b.text.dimmed = True
    ops(b)
    b.text.update(dimmed=ui.Text().dimmed)  # UNSET
    assert ops(b) == [{"op": "set", "id": b.text.id, "props": {"__unset": ["dimmed"]}}]


def test_structural_op_order_insert_move_remove(b: Built) -> None:
    n1 = b.stack.add(ui.Text("n1"))
    n2 = b.stack.add(ui.Text("n2"))
    n2.move_to(b.stack, index=0)
    n1.remove()
    result = ops(b)
    assert [o["op"] for o in result] == ["insert", "insert", "move", "remove"]
    assert result[0]["node"]["id"] == n1.id and result[0]["parent"] == b.stack.id
    assert result[2] == {
        "op": "move",
        "id": n2.id,
        "parent": b.stack.id,
        "slot": "children",
        "index": 0,
    }
    assert result[3] == {"op": "remove", "id": n1.id}


def test_structural_ops_precede_sets(b: Built) -> None:
    b.text.text = "first-in-time"
    b.stack.add(ui.Text("n"))
    assert [o["op"] for o in ops(b)] == ["insert", "set"]


def test_set_for_removed_node_is_dropped(b: Built) -> None:
    b.text.text = "doomed"
    b.text.remove()
    assert ops(b) == [{"op": "remove", "id": b.text.id}]
    assert b.text.id not in b.session.nodes


def test_insert_carries_current_state_of_subtree(b: Built) -> None:
    g = ui.Group(children=[ui.Text("inner")])
    b.stack.add(g)
    (op,) = ops(b)
    assert op["node"]["slots"]["children"][0]["props"]["text"] == "inner"


def test_detaching_registers_and_releases_nodes(b: Built) -> None:
    t = b.stack.add(ui.Text("n"))
    assert t.id in b.session.nodes
    t.detach()
    assert t.id not in b.session.nodes


def test_changes_in_non_displayed_page_are_not_queued(b: Built) -> None:
    other = b.session.page("/b")
    other.children[0].update(text="hidden")  # type: ignore[attr-defined]
    assert ops(b) == []


def test_events_changed_queues_special_set(b: Built) -> None:
    b.text.update()  # no-op
    ops(b)
    b.input.on("blur", lambda: None)
    assert ops(b) == [{"op": "set", "id": b.input.id, "props": {"__events": ["blur", "change"]}}]


def test_python_value_assignment_queues_vrev(b: Built) -> None:
    b.input.value = "new"
    assert ops(b) == [{"op": "set", "id": b.input.id, "props": {"value": "new", "__vrev": 1}}]


# ---------------------------------------------------------- append merging
def chart_page() -> tuple[Built, ui.LineChart]:
    built = build()
    with built.app.page("/c"):
        chart = ui.LineChart(max_points=3, data=[])
    built.session.navigate("/c")
    return built, chart


def test_appends_merge_and_cap(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    b, chart = chart_page()
    monkeypatch.setattr(b.session, "_kick", lambda: None)
    b.session.mount(ENDPOINT, "p", loop)  # type: ignore[arg-type]
    chart.append({"x": 1}, {"x": 2})
    chart.append({"x": 3}, {"x": 4})
    result = ops(b)
    assert result == [
        {
            "op": "append",
            "id": chart.id,
            "key": "data",
            "items": [{"x": 2}, {"x": 3}, {"x": 4}],
            "max": 3,
        }
    ]
    assert chart.data == [{"x": 2}, {"x": 3}, {"x": 4}]


# ------------------------------------------------------------ backpressure
def test_backpressure_falls_back_to_one_snapshot(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = build(UiLimits(max_pending_ops=5))
    monkeypatch.setattr(b.session, "_kick", lambda: None)
    b.session.mount(ENDPOINT, "p", loop)  # type: ignore[arg-type]
    for i in range(5):
        b.stack.add(ui.Text(str(i)))
    assert len(b.session._struct) == 5  # pyright: ignore[reportPrivateUsage]
    b.text.text = "pending set"
    b.stack.add(ui.Text("overflow"))
    result = ops(b)
    assert [o["op"] for o in result] == ["snapshot"]
    assert result[0]["root"]["id"] == b.page.id
    assert b.session.stats["snapshots"] == 1
    assert ops(b) == []


def test_further_ops_after_overflow_are_swallowed_until_taken(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = build(UiLimits(max_pending_ops=2))
    monkeypatch.setattr(b.session, "_kick", lambda: None)
    b.session.mount(ENDPOINT, "p", loop)  # type: ignore[arg-type]
    for i in range(6):
        b.stack.add(ui.Text(str(i)))
    assert [o["op"] for o in ops(b)] == ["snapshot"]


# ---------------------------------------------------------------- navigate
def test_navigate_queues_route_op_and_drops_sets(b: Built) -> None:
    b.text.text = "pending"
    b.session.navigate("/b")
    result = ops(b)
    assert [o["op"] for o in result] == ["route"]
    assert result[0]["route"] == "/b"
    assert result[0]["root"]["type"] == "Page"
    assert "theme" in result[0]
    assert b.session.route == "/b"


def test_navigate_to_same_route_is_noop(b: Built) -> None:
    b.session.navigate("/")
    assert ops(b) == []


def test_navigate_unknown_route_shows_not_found_page(b: Built) -> None:
    b.session.navigate("/missing")
    (op,) = ops(b)
    texts = [n["props"].get("text") for n in _flatten(op["root"])]
    assert any("No page is registered" in (t or "") for t in texts)


def test_navigate_rejects_invalid_route(b: Built) -> None:
    with pytest.raises(ValidationError, match="invalid route"):
        b.session.navigate("no-slash")


def _flatten(node: dict[str, Any]) -> list[dict[str, Any]]:
    out = [node]
    for lst in node.get("slots", {}).values():
        for c in lst:
            out.extend(_flatten(c))
    return out


def test_set_theme_queues_theme_op(b: Built) -> None:
    b.session.set_theme(colorScheme="dark")
    (op,) = ops(b)
    assert op["op"] == "theme" and op["theme"]["colorScheme"] == "dark"
    with pytest.raises(ValidationError):
        b.session.set_theme(bogus=1)


# --------------------------------------------------------- kick scheduling
def test_kick_schedules_exactly_one_flush() -> None:
    calls: list[Any] = []

    class SpyLoop:
        def call_soon_threadsafe(self, fn: Any) -> None:
            calls.append(fn)

    b = build()
    b.session.mount(ENDPOINT, "p1", SpyLoop())  # type: ignore[arg-type]
    for i in range(10):
        b.text.text = str(i)
    assert len(calls) == 1


def test_kick_survives_closed_loop() -> None:
    class DeadLoop:
        def call_soon_threadsafe(self, fn: Any) -> None:
            raise RuntimeError("closed")

    b = build()
    b.session.mount(ENDPOINT, "p1", DeadLoop())  # type: ignore[arg-type]
    b.text.text = "x"
    assert b.session._scheduled is False  # pyright: ignore[reportPrivateUsage]


# ------------------------------------------------------------ handle_events
@pytest.fixture
def dispatched(b: Built, monkeypatch: pytest.MonkeyPatch) -> list[tuple[ui.Component, ui.Event]]:
    calls: list[tuple[ui.Component, ui.Event]] = []
    monkeypatch.setattr(b.session, "dispatch", lambda c, e: calls.append((c, e)))
    return calls


def test_valid_event_is_accepted_and_dispatched(
    b: Built, dispatched: list[tuple[ui.Component, ui.Event]]
) -> None:
    res = b.session.handle_events([ev("e1", b.button.id, "click", payload={"k": 1})])
    assert res == {"accepted": 1, "rejected": 0}
    ((comp, event),) = dispatched
    assert comp is b.button and event.name == "click" and event.payload == {"k": 1}
    assert event.window is b.session
    assert b.session.stats["events"] == 1


def test_events_dispatch_in_order(
    b: Built, dispatched: list[tuple[ui.Component, ui.Event]]
) -> None:
    b.session.handle_events([ev(f"e{i}", b.button.id, "click", payload={"i": i}) for i in range(5)])
    assert [e.payload["i"] for _, e in dispatched] == list(range(5))


def test_duplicate_eid_is_rejected_once(
    b: Built, dispatched: list[tuple[ui.Component, ui.Event]]
) -> None:
    e = ev("dup", b.button.id, "click")
    res = b.session.handle_events([e, e])
    assert res == {"accepted": 1, "rejected": 1}
    assert len(dispatched) == 1


def test_dedupe_window_is_bounded(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = build(UiLimits(event_dedupe=2))
    monkeypatch.setattr(b.session, "_kick", lambda: None)
    monkeypatch.setattr(b.session, "dispatch", lambda c, e: None)
    b.session.mount(ENDPOINT, "p", loop)  # type: ignore[arg-type]
    b.session.handle_events([ev(x, b.button.id, "click") for x in ("a", "b", "c")])
    assert len(b.session._seen) == 2  # pyright: ignore[reportPrivateUsage]
    assert b.session.handle_events([ev("a", b.button.id, "click")])["accepted"] == 1


def test_unknown_node_and_event_are_rejected(
    b: Built, dispatched: list[tuple[ui.Component, ui.Event]]
) -> None:
    res = b.session.handle_events(
        [ev("e1", "n999999", "click"), ev("e2", b.button.id, "hover"), ev("e3", b.text.id, "click")]
    )
    assert res == {"accepted": 0, "rejected": 3}
    assert dispatched == []


def test_event_for_removed_node_rejected(b: Built) -> None:
    bid = b.button.id
    b.button.remove()
    assert b.session.handle_events([ev("e1", bid, "click")])["rejected"] == 1


@pytest.mark.parametrize(
    "bad",
    [
        "not-an-object",
        None,
        [],
        {"eid": "e", "id": "n1"},  # no name
        {"eid": "", "id": "n1", "name": "click"},
        {"eid": "bad id!", "id": "n1", "name": "click"},
        {"eid": 5, "id": "n1", "name": "click"},
        {"eid": "e", "id": "x" * 65, "name": "click"},
        {"eid": "e", "id": "n1", "name": "Click"},
        {"eid": "e", "id": "n1", "name": "click", "extra": 1},
        {"eid": "e", "id": "n1", "name": "click", "payload": [1]},
        {"eid": "e", "id": "n1", "name": "click", "payload": "x"},
    ],
)
def test_malformed_events_are_rejected(b: Built, bad: Any) -> None:
    res = b.session.handle_events([bad])
    assert res == {"accepted": 0, "rejected": 1}


def test_malformed_event_with_real_ids_rejected(b: Built) -> None:
    res = b.session.handle_events([ev("e1", b.button.id, "click", payload=[1, 2])])
    assert res["rejected"] == 1


def test_batch_must_be_a_list(b: Built) -> None:
    for bad in ({"a": 1}, "x", None, 5):
        with pytest.raises(ValidationError, match="must be a list"):
            b.session.handle_events(bad)


def test_too_many_events_raises(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = build(UiLimits(max_events=3))
    monkeypatch.setattr(b.session, "_kick", lambda: None)
    b.session.mount(ENDPOINT, "p", loop)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="more than 3 events"):
        b.session.handle_events([ev(f"e{i}", b.button.id, "click") for i in range(4)])


def test_invalid_value_payload_rejected_and_not_committed(b: Built) -> None:
    res = b.session.handle_events([ev("e1", b.input.id, "change", payload={"value": 5})])
    assert res["rejected"] == 1
    assert b.input.value == "a"


def test_value_commit_updates_value_without_echo(
    b: Built, dispatched: list[tuple[ui.Component, ui.Event]]
) -> None:
    res = b.session.handle_events(
        [ev("e1", b.input.id, "change", payload={"value": "typed"}, vrev=0)]
    )
    assert res["accepted"] == 1
    assert b.input.value == "typed"
    assert ops(b) == []  # nothing queued back to the page
    ((_, event),) = dispatched
    assert isinstance(event, ui.ChangeEvent) and event.value == "typed"


def test_stale_vrev_is_rejected(b: Built, dispatched: list[tuple[ui.Component, ui.Event]]) -> None:
    b.input.value = "from python"  # vrev 1
    ops(b)
    res = b.session.handle_events(
        [ev("e1", b.input.id, "change", payload={"value": "old edit"}, vrev=0)]
    )
    assert res == {"accepted": 0, "rejected": 1}
    assert b.input.value == "from python"
    res = b.session.handle_events(
        [ev("e2", b.input.id, "change", payload={"value": "fresh"}, vrev=1)]
    )
    assert res["accepted"] == 1 and b.input.value == "fresh"
    assert dispatched


def test_bool_vrev_is_rejected(b: Built) -> None:
    b.input.value = "from python"  # vrev 1
    res = b.session.handle_events(
        [ev("e1", b.input.id, "change", payload={"value": "x"}, vrev=True)]
    )
    assert res["rejected"] == 1


def test_non_int_vrev_rejected(b: Built) -> None:
    res = b.session.handle_events(
        [ev("e1", b.input.id, "change", payload={"value": "x"}, vrev="0")]
    )
    assert res["rejected"] == 1


def test_rejected_counter(b: Built) -> None:
    b.session.handle_events(["junk", "junk"])
    assert b.session.stats["rejected"] == 2


# ---------------------------------------------------------- call_soon etc.
def test_call_soon_without_loop_raises() -> None:
    b = build()
    with pytest.raises(ValidationError, match="not running"):
        b.session.call_soon(lambda: None)


def test_command_nowait_is_noop_when_not_live() -> None:
    b = build()
    b.session.command_nowait(None, "notify", {})
    assert b.session.pending_tasks == 0


async def test_command_raises_disconnected_when_not_mounted() -> None:
    b = build()
    with pytest.raises(RpcError) as ei:
        await b.session.command(b.text, "focus")
    assert ei.value.code == "DISCONNECTED"


# --------------------------------------------------------------- flushing
class FakeEndpoint:
    def __init__(self, replies: list[Any] | None = None) -> None:
        self.calls: list[tuple[str, dict[str, Any], str]] = []
        self.replies = replies or []

    async def invoke(
        self, method: str, params: dict[str, Any], *, peer: str, timeout: float
    ) -> Any:
        self.calls.append((method, params, peer))
        r = self.replies.pop(0) if self.replies else {"ok": True}
        if isinstance(r, Exception):
            raise r
        return r


async def test_flush_sends_one_patch_and_advances_revision() -> None:
    b = build()
    ep = FakeEndpoint()
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    for i in range(5):
        b.text.text = f"v{i}"
    await b.session.drain()
    ((method, params, peer),) = ep.calls
    assert method == M_PATCH and peer == "p1"
    assert params["generation"] == 1 and params["base"] == 1 and params["revision"] == 2
    assert params["ops"] == [{"op": "set", "id": b.text.id, "props": {"text": "v4"}}]
    assert b.session.revision == 2
    assert b.session.stats["patches"] == 1


async def test_failed_patch_is_followed_by_snapshot() -> None:
    b = build()
    ep = FakeEndpoint([RpcError("INTERNAL_ERROR", "boom")])
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    b.text.text = "x"
    await b.session.drain()
    assert [o["op"] for o in ep.calls[1][1]["ops"]] == ["snapshot"]


async def test_page_rejecting_patch_triggers_snapshot() -> None:
    b = build()
    ep = FakeEndpoint([{"ok": False, "reason": "base"}])
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    b.text.text = "x"
    await b.session.drain()
    assert len(ep.calls) == 2
    assert ep.calls[1][1]["ops"][0]["op"] == "snapshot"


async def test_disconnect_marks_session_not_live() -> None:
    b = build()
    ep = FakeEndpoint([RpcError("DISCONNECTED", "gone")])
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    b.text.text = "x"
    await b.session.drain()
    assert not b.session.live and len(ep.calls) == 1


# ------------------------------------------------------------------ close
async def test_close_session_disposes_everything() -> None:
    b = build()
    b.session.mount(FakeEndpoint(), "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    comps = list(b.page.walk())
    await b.session.close_session()
    assert b.session.closed and not b.session.live
    assert all(c.disposed for c in comps)
    assert b.session.nodes == {} and b.session.pages == {}
    assert not b.session.accepts(b.session.endpoint, "p1", b.session.generation)
    with pytest.raises(ValidationError, match="disposed"):
        b.text.update(text="x")
    await b.session.close_session()  # idempotent


async def test_close_session_cancels_running_callbacks() -> None:
    b = build()
    b.session.mount(FakeEndpoint(), "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    started = asyncio.Event()
    cancelled: list[bool] = []

    async def slow() -> None:
        started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    b.session.call_soon(slow)
    await started.wait()
    await b.session.close_session()
    assert cancelled == [True]
    assert b.session.pending_tasks == 0


async def test_sync_callback_error_is_reported_not_raised() -> None:
    from neutralino.ui._app import UiCore  # pyright: ignore[reportPrivateUsage]

    b = build()
    core: UiCore = b.app._core  # pyright: ignore[reportPrivateUsage]
    errors: list[BaseException] = []
    core.on_error = lambda w, e: errors.append(e)
    b.session.mount(FakeEndpoint(), "p1", asyncio.get_running_loop())  # type: ignore[arg-type]

    def bad() -> None:
        raise RuntimeError("callback boom")

    b.session.call_soon(bad)
    for _ in range(200):
        if errors:
            break
        await asyncio.sleep(0.01)
    assert [str(e) for e in errors] == ["callback boom"]
    await b.session.close_session()


class _RecordingEndpoint:
    def __init__(self) -> None:
        self.patches: list[list[dict[str, Any]]] = []

    async def invoke(self, method: str, payload: Any, peer: Any = None, timeout: Any = None) -> Any:
        if method == M_PATCH:
            self.patches.append(list(payload["ops"]))
        return {"ok": True}


async def test_batch_does_not_block_the_loop_and_sends_one_patch() -> None:
    """P11-A02: ``batch()`` held TREE_LOCK across its body. A change inside it
    scheduled a flush that then blocked the loop on the lock, so a blocking
    call in the same body (a native call, ``get_value()``) waited forever."""
    from neutralino.ui._app import _batch  # pyright: ignore[reportPrivateUsage]

    loop = asyncio.get_running_loop()
    core = cast("Any", SimpleNamespace(builders={}, limits=UiLimits(), theme={}))
    core.batches = BatchScope()
    w = WindowSession(core, main=True)
    with w.current_page():
        a, c = ui.Text("a"), ui.Text("c")
    ep = _RecordingEndpoint()
    w.mount(cast("Any", ep), "peer-1", loop)
    await w.drain()
    sent = len(ep.patches)

    def handler() -> str:  # a sync handler on a worker thread
        with _batch(core):
            a.text = "b"
            # stands in for a blocking native call that needs the loop
            asyncio.run_coroutine_threadsafe(asyncio.sleep(0), loop).result(timeout=5)
            c.text = "d"
        return "done"

    assert await asyncio.wait_for(asyncio.to_thread(handler), 10) == "done"
    await w.drain()
    assert len(ep.patches) == sent + 1  # both changes in one patch


# ------------------------------------------------- R3: bounded patch recovery
class _FailingEndpoint:
    """Fails the first ``fail`` patches (then acks); records call times.
    Each call yields to the loop, and the cap keeps a retry loop finite."""

    def __init__(self, fail: int, code: str = "INTERNAL_ERROR") -> None:
        self.fail, self.code = fail, code
        self.calls: list[tuple[float, dict[str, Any], str]] = []
        self.called = asyncio.Event()

    async def invoke(
        self, method: str, params: dict[str, Any], *, peer: str, timeout: float
    ) -> Any:
        await asyncio.sleep(0)
        self.calls.append((asyncio.get_running_loop().time(), params, peer))
        self.called.set()
        if len(self.calls) <= self.fail:
            raise RpcError(self.code, "boom")
        return {"ok": True}


def _fast(**kw: Any) -> UiLimits:
    return UiLimits(**{"patch_retries": 2, "patch_backoff": 0.01, "patch_backoff_max": 0.02, **kw})


async def test_failed_patches_back_off_then_stall_once(caplog: pytest.LogCaptureFixture) -> None:
    """R3: any non-DISCONNECTED patch error re-sent a snapshot at once, in an
    unbounded loop without backoff."""
    b = build(_fast())
    ep = _FailingEndpoint(fail=50)
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    with caplog.at_level("WARNING", logger="neutralino.ui"):
        b.text.text = "x"
        # drain() never reports undelivered changes as settled
        with pytest.raises(TimeoutError, match="stalled"):
            await b.session.drain(timeout=5)
    assert len(ep.calls) == 3  # the first attempt + patch_retries
    t = [c[0] for c in ep.calls]
    # exponential backoff (10 ms, 20 ms), measured with the loop clock: it ticks
    # in 15.6 ms steps on Windows and asyncio may wake one tick early
    res = time.get_clock_info("monotonic").resolution
    assert t[1] - t[0] >= 0.01 - res - 0.001 and t[2] - t[1] >= 0.02 - res - 0.001
    assert [o["op"] for o in ep.calls[1][1]["ops"]] == ["snapshot"]
    assert b.session.stalled and b.session.patch_state == "stalled"
    assert b.session.stats["stalls"] == 1 and b.session.stats["patch_failures"] == 3
    stalls = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(stalls) == 1 and "INTERNAL_ERROR" in stalls[0].getMessage()
    # Stalled: further changes neither send nor accumulate; one snapshot is due.
    for i in range(100):
        b.text.text = f"v{i}"
    with pytest.raises(TimeoutError, match="stalled"):
        await b.session.drain(timeout=5)
    assert len(ep.calls) == 3
    assert b.session._sets == {} and b.session._need_snapshot  # pyright: ignore[reportPrivateUsage]
    # A new page load recovers.
    ep.fail = 0
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    assert not b.session.stalled and b.session.patch_state == "ok"
    b.text.text = "after"
    await b.session.drain(timeout=5)
    assert ep.calls[-1][1]["generation"] == 2
    assert ep.calls[-1][1]["ops"] == [{"op": "set", "id": b.text.id, "props": {"text": "after"}}]
    assert len([r for r in caplog.records if r.levelname == "ERROR"]) == 1


async def test_resync_recovers_a_stalled_window() -> None:
    b = build(_fast(patch_retries=0))
    ep = _FailingEndpoint(fail=1)
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    b.text.text = "x"
    with pytest.raises(TimeoutError, match="stalled"):
        await b.session.drain(timeout=5)
    assert b.session.stalled and len(ep.calls) == 1
    b.session.resync("page asked")
    assert not b.session.stalled
    b.text.text = "y"
    await b.session.drain(timeout=5)
    assert ep.calls[-1][1]["ops"][0]["op"] == "set"


async def test_close_cancels_a_waiting_retry_promptly() -> None:
    b = build(_fast(patch_backoff=30.0, patch_backoff_max=30.0))
    ep = _FailingEndpoint(fail=50)
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    b.text.text = "x"
    await ep.called.wait()  # the flush is now waiting out its backoff
    assert b.session.patch_state == "retrying"
    await asyncio.wait_for(b.session.close_session(), 2)
    assert b.session.pending_tasks == 0 and len(ep.calls) == 1


async def test_page_reload_during_backoff_resets_retry_for_new_generation() -> None:
    b = build(_fast(patch_backoff=30.0, patch_backoff_max=30.0))
    ep = _FailingEndpoint(fail=1)
    b.session.mount(ep, "p1", asyncio.get_running_loop())  # type: ignore[arg-type]
    b.text.text = "x"
    await ep.called.wait()
    b.session.mount(ep, "p2", asyncio.get_running_loop())  # type: ignore[arg-type]  # reload
    assert b.session.patch_state == "ok"
    b.text.text = "new"
    await b.session.drain(timeout=2)  # not held up by the old 30 s backoff
    assert [c[1]["generation"] for c in ep.calls] == [1, 2]  # no stale gen-1 retry
    assert ep.calls[1][2] == "p2"
    assert ep.calls[1][1]["ops"] == [{"op": "set", "id": b.text.id, "props": {"text": "new"}}]
    await b.session.close_session()


def test_patch_retry_limits_are_validated() -> None:
    for bad in ({"patch_retries": -1}, {"patch_backoff": 0}, {"patch_backoff_max": -1.0}):
        with pytest.raises(ValidationError):
            UiLimits(**bad)  # type: ignore[arg-type]
    assert UiLimits(patch_retries=0).patch_retries == 0


# --------------------------------------------- R3: batching per application
async def test_batch_defers_only_its_own_application() -> None:
    """R3: the batch state was process-global, so ``app.batch()`` in one
    application held back the patches of every other application."""
    loop = asyncio.get_running_loop()
    one, two = build(), build()
    ep1, ep2, ep3 = _RecordingEndpoint(), _RecordingEndpoint(), _RecordingEndpoint()
    one.session.mount(cast("Any", ep1), "p1", loop)
    two.session.mount(cast("Any", ep2), "p2", loop)
    core = one.app._core  # pyright: ignore[reportPrivateUsage]
    other = core.new_window("/b")  # a second window of the same application
    other.mount(cast("Any", ep3), "p3", loop)
    with other.current_page():
        extra = ui.Text("e")
    await other.drain()
    sent3 = len(ep3.patches)
    with one.app.batch():
        one.text.text = "batched"
        extra.text = "batched too"
        two.text.text = "free"
        await two.session.drain(timeout=2)  # the other app is not deferred
        assert ep1.patches == [] and len(ep3.patches) == sent3
    await one.session.drain(timeout=2)
    await other.drain(timeout=2)
    assert len(ep2.patches) == 1
    assert len(ep1.patches) == 1 and len(ep3.patches) == sent3 + 1
    await other.close_session()

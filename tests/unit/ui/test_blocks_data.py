"""P04.07 data/card blocks (ui.blocks.*): typed compositions, no runtime.

StatsCard, StatsGrid, InfoCard, UserCard, UsersTable, TableBlock,
DashboardGrid, EmptyState and FilterPanel (the catalogue alias): construction
per variant, validation, Python updates, typed events dispatched from
Python, bounded table providers. Real-runtime behaviour is covered by
tests/ui/test_blocks_data_native.py.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._component import Component

blocks = ui.blocks


class FakeWindow:
    live = True

    def __init__(self) -> None:
        self.events: list[Any] = []

    def __getattr__(self, name: str) -> Callable[..., None]:
        if name.startswith("__"):
            raise AttributeError(name)
        return lambda *a, **k: None  # page operations (queue_set, adopt ...) are not under test

    def dispatch(self, comp: Any, event: Any) -> None:
        self.events.append(event)
        for h in comp.handlers(event.name):
            h.fn(event) if h.arity else h.fn()


def mounted(block: Component) -> FakeWindow:
    w = FakeWindow()
    block._window = w  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return w


def fire(comp: Component, name: str, payload: dict[str, Any] | None = None) -> None:
    """Deliver a page event through the component's own validation to its handlers."""
    ev = comp._on_client_event(name, payload or {})  # pyright: ignore[reportPrivateUsage]
    for h in comp.handlers(name):
        h.fn(ev) if h.arity else h.fn()


def texts(c: Component) -> list[str]:
    return [str(x.get_prop("text")) for x in c.walk() if x.TYPE == "Text"]


def users(n: int = 25) -> list[dict[str, Any]]:
    return [
        {
            "id": i,
            "name": f"User {i:02d}",
            "email": f"u{i}@example.org",
            "role": ("admin", "user", "guest")[i % 3],
            "status": "active" if i % 2 else "inactive",
            "job": "dev",
            "rate": float(i),
        }
        for i in range(1, n + 1)
    ]


def query(**kw: Any) -> ui.TableQuery:
    return ui.TableQuery(**kw)


# ------------------------------------------------------------------ catalogue
def test_catalogue_names_and_filter_panel_alias() -> None:
    for name in (
        "StatsCard",
        "StatsGrid",
        "InfoCard",
        "UserCard",
        "UsersTable",
        "DashboardGrid",
        "TableBlock",
        "EmptyState",
        "FilterPanel",
    ):
        assert name in blocks.__all__ and hasattr(blocks, name)
    assert blocks.FilterPanel is ui.FilterPanel  # alias, no duplication


def test_blocks_hold_no_shared_state_and_serialise() -> None:
    a, b = blocks.StatsCard(title="a", value=1), blocks.StatsCard(title="b", value=2)
    a.set_stats(value=9)
    assert b.value == 2 and a.value == 9
    for block in (
        a,
        blocks.StatsGrid([blocks.StatItem("x", "X", 1)]),
        blocks.InfoCard(title="t"),
        blocks.UserCard(name="Ada"),
        blocks.UsersTable(users=users(3)),
        blocks.TableBlock([ui.Column("id")], rows=users(3)),
        blocks.DashboardGrid([ui.Text("t")]),
        blocks.EmptyState("none"),
    ):
        json.dumps([c.to_node() for c in block.walk()])  # plain JSON only
        assert block.wire_events() == []  # events are Python-side only
        with pytest.raises(ValidationError):
            block._on_client_event("action", {})  # pyright: ignore[reportPrivateUsage]


# ------------------------------------------------------------------ StatsCard
def test_stats_card_plain_values_and_trend_update() -> None:
    c = blocks.StatsCard(
        title="Users", value=1234.5, delta=4.2, caption="vs last month", decimals=1
    )
    assert c.value_text is not None and c.value_text.text == "1,234.5"
    assert c.delta_text is not None and c.delta_text.text == "+4.2%"
    assert c.delta_icon is not None and c.delta_icon.get_prop("name") == "arrow-up"
    c.set_stats(value=10, delta=-3, caption="down")
    assert c.value_text.text == "10.0" and c.delta_text.text == "-3%"
    assert c.delta_icon.get_prop("name") == "arrow-down" and c.delta_icon.get_prop("color") == "red"
    assert c.caption_text is not None and c.caption_text.text == "down"
    for bad in (float("nan"), float("inf"), True, "3"):
        with pytest.raises(ValidationError):
            c.set_stats(value=bad)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        blocks.StatsCard(variant="nope")  # type: ignore[arg-type]


def test_stats_card_progress_goal_validation_and_event() -> None:
    seen: list[ui.blocks.StatsEvent] = []
    c = blocks.StatsCard(
        variant="progress",
        title="Revenue goal",
        value=25,
        goal=100,
        prefix="$",
        validate_goal=lambda g: "Too ambitious" if g > 1000 else None,
        on_goal_change=seen.append,
    )
    w = mounted(c)
    assert c.progress is not None and c.progress.get_prop("value") == 25.0
    assert c.value_text is not None and c.value_text.text == "$25 / $100"
    assert c.goal_input is not None and c.save_button is not None
    fire(c.save_button, "click")  # nothing typed
    assert c.goal_input.get_prop("error") == "Enter a goal" and not w.events
    for text, message in ((-5, "at least 0"), (5000, "Too ambitious")):
        c.goal_input.update(value=text)  # (the input itself also refuses below min)
        fire(c.save_button, "click")
        assert message in c.goal_input.get_prop("error") and c.goal == 100 and not w.events
    with pytest.raises(ValidationError):
        fire(c.goal_input, "change", {"value": -1})
    fire(c.goal_input, "change", {"value": 50})
    fire(c.save_button, "click")
    assert c.goal == 50 and c.percent == 50.0
    assert c.progress.get_prop("value") == 50.0 and c.value_text.text == "$25 / $50"
    assert c.goal_input.get_prop("error") == ""
    assert [(e.name, e.goal) for e in seen] == [("goal_change", 50.0)]


def test_stats_card_progress_colored_selectors() -> None:
    seen: list[tuple[str, str | None]] = []
    c = blocks.StatsCard(
        variant="progress-colored",
        title="Goal",
        value=3,
        goal=12,
        metrics=["orders", "customers"],
        periods=["7 days", "30 days"],
        on_metric_change=lambda e: seen.append(("metric", e.metric)),
        on_period_change=lambda e: seen.append(("period", e.period)),
    )
    mounted(c)
    assert c.metric == "orders" and c.period == "7 days" and c.get_prop("bg") == "blue.7"
    assert c.metric_control is not None and c.period_control is not None
    fire(c.metric_control, "change", {"value": "customers"})
    fire(c.period_control, "change", {"value": "30 days"})
    assert seen == [("metric", "customers"), ("period", "30 days")]
    c.set_stats(value=6, goal=12)  # the application's Python rule
    assert c.percent == 50.0
    c.select_metric("orders")
    assert c.metric == "orders" and len(seen) == 2  # Python-side select: no event
    with pytest.raises(ValidationError):
        c.select_period("1 year")


def test_stats_card_challenge_stepper_and_ring() -> None:
    ch = blocks.StatsCard(
        variant="challenge",
        title="Delivery challenge",
        value=18,
        goal=24,
        days_left=5,
        periods=["7 days", "30 days"],
    )
    w = mounted(ch)
    assert ch.days_badge is not None and ch.days_badge.text == "5 days left"
    assert ch.percent_text is not None and ch.percent_text.text == "75%"
    assert ch.caption_text is not None and "30" not in str(ch.caption_text.text)
    ch.select_period("30 days")
    assert ch.caption_text.text.endswith("/ 30 days")
    assert ch.refresh_button is not None
    ch.on("action", lambda: None)
    fire(ch.refresh_button, "click")
    assert [e.action for e in w.events] == ["refresh"]

    steps: list[str | None] = []
    st = blocks.StatsCard(
        variant="stepper",
        date="2026-12-03",
        max_date="2026-12-04",
        items=[blocks.StatItem("orders", "Orders", 12, goal=20, icon="receipt")],
        on_step=lambda e: steps.append(e.date),
    )
    mounted(st)
    assert st.day_text is not None and st.day_text.text == "03"
    assert st.month_text is not None and st.month_text.text == "December 2026"
    assert st.next_button is not None and st.prev_button is not None
    fire(st.next_button, "click")
    assert st.date == dt.date(2026, 12, 4) and st.next_button.get_prop("disabled") is True
    fire(st.next_button, "click")  # never past max_date
    fire(st.prev_button, "click")
    assert steps == ["2026-12-04", "2026-12-03"]
    st.set_items([blocks.StatItem("items", "Items", 7, goal=9)], date="2026-11-30")
    assert "7" in texts(st) and "of 9" in texts(st) and st.month_text.text == "November 2026"
    with pytest.raises(ValidationError):
        blocks.StatsCard(variant="stepper")

    clicks: list[str] = []
    ring = blocks.StatsCard(
        variant="ring",
        title="Storage",
        value=30,
        goal=120,
        button_label="Upgrade",
        on_action=lambda e: clicks.append(e.action),
    )
    mounted(ring)
    assert ring.ring is not None and ring.ring.get_prop("sections") == [
        {"value": 25.0, "color": "blue"}
    ]
    assert ring.ring.get_prop("label") == "25%"
    ring.set_stats(value=60)
    assert ring.ring.get_prop("label") == "50%"
    assert ring.action_button is not None
    fire(ring.action_button, "click")
    assert clicks == ["primary"]


# ------------------------------------------------------------------ StatsGrid
ITEMS = [
    blocks.StatItem("rev", "Revenue", 13456, delta=13.5, prefix="$", goal=20000),
    blocks.StatItem("diff", "Diff", 4145, delta=-30.1, caption="vs 2025", color="red", share=40),
    blocks.StatItem("coup", "Coupons", 745, delta=18, color="teal", share=60),
]


@pytest.mark.parametrize("variant", ["plain", "icons", "group", "ring", "segments"])
def test_stats_grid_variants_render_items(variant: str) -> None:
    g = blocks.StatsGrid(ITEMS, variant=variant, total=100, delta=2.5, caption="Orders")  # type: ignore[arg-type]
    t = texts(g)
    assert "$13,456" in t and "4,145" in t and "745" in t
    if variant in ("plain", "icons"):
        assert "+13.5%" in t and "-30.1%" in t
        arrows = [c.get_prop("name") for c in g.walk() if c.TYPE == "Icon"]
        assert arrows[:2] == ["arrow-up", "arrow-down"]
    if variant == "ring":
        rings = [c for c in g.walk() if c.TYPE == "RingProgress"]
        assert rings[0].get_prop("label") == "67%" and "of $20,000" in t
    if variant == "segments":
        assert g.bar is not None and [s["value"] for s in g.bar.get_prop("sections")] == [0, 40, 60]
        assert "100" in t and "+2.5%" in t and "40%" in t


def test_stats_grid_updates_in_place_and_rebuilds_on_new_keys() -> None:
    g = blocks.StatsGrid(ITEMS[:2])
    value_ids = [c.id for c in g.walk() if c.TYPE == "Text" and c.get_prop("text") == "745"]
    assert value_ids == []
    ids_before = [c.id for c in g.walk()]
    g.update_item("rev", value=15000, delta=-1)
    assert "$15,000" in texts(g) and "-1%" in texts(g)
    assert [c.id for c in g.walk()] == ids_before  # same components: updated in place
    g.set_items(ITEMS)  # new key set: rebuilt
    assert "745" in texts(g) and [c.id for c in g.walk()] != ids_before
    with pytest.raises(ValidationError):
        g.update_item("nope", value=1)
    with pytest.raises(ValidationError):
        blocks.StatsGrid([ITEMS[0], ITEMS[0]])
    with pytest.raises(ValidationError):
        blocks.StatItem("k", "K", float("nan"))
    with pytest.raises(ValidationError):
        blocks.StatsGrid(ITEMS, variant="bars")  # type: ignore[arg-type]


def test_stats_grid_period_event() -> None:
    seen: list[str | None] = []
    g = blocks.StatsGrid(
        ITEMS, periods=["7 days", "30 days"], on_period_change=lambda e: seen.append(e.period)
    )
    mounted(g)
    assert g.period_control is not None and g.period == "7 days"
    fire(g.period_control, "change", {"value": "30 days"})
    assert seen == ["30 days"] and g.period == "30 days"
    with pytest.raises(ValidationError):
        fire(g.period_control, "change", {"value": 5})


# ------------------------------------------------------------------- InfoCard
def test_info_card_variants_and_favourite_event() -> None:
    events: list[tuple[str, Any]] = []
    c = blocks.InfoCard(
        variant="badge",
        title="Verudela",
        description="Beach",
        badge="Croatia",
        badges=["Beach", "Sun"],
        favourite=False,
        action_label="Show details",
        on_action=lambda e: events.append((e.action, e.value)),
    )
    mounted(c)
    assert "Verudela" in texts(c) and [
        b.get_prop("text") for b in c.walk() if b.TYPE == "Badge"
    ] == ["Croatia", "Beach", "Sun"]
    assert c.favourite_button is not None and c.action_button is not None
    fire(c.favourite_button, "click")
    assert c.favourite and c.favourite_button.get_prop("icon") == "heart-filled"
    fire(c.favourite_button, "click")
    fire(c.action_button, "click")
    assert events == [("favourite", True), ("favourite", False), ("primary", None)]

    stats = blocks.InfoCard(
        variant="stats", title="Chart", stats=[("Comments", "12"), ("Views", "3k")], progress=40
    )
    assert stats.ring is not None and stats.ring.get_prop("label") == "40%"
    stats.set_progress(80)
    assert stats.ring.get_prop("label") == "80%"
    with pytest.raises(ValidationError):
        stats.set_progress(101)

    task = blocks.InfoCard(
        variant="task", title="Write", assignee="Ada L", due="2026-12-24", progress=10
    )
    assert task.progress_bar is not None and task.due_badge is not None
    task.set_progress(55.5)
    assert task.progress_bar.get_prop("value") == 55.5 and task.due_badge.text == "Due 2026-12-24"
    assert not [x for x in task.walk() if x.TYPE == "ActionIcon"]  # no favourite on task
    feat = blocks.InfoCard(variant="features", title="Hotel", badges=["Wifi"], action_label="Book")
    assert [b.get_prop("text") for b in feat.walk() if b.TYPE == "Badge"] == ["Wifi"]
    with pytest.raises(ValidationError):
        blocks.InfoCard(variant="x", title="t")  # type: ignore[arg-type]


# ------------------------------------------------------------------- UserCard
def test_user_card_follow_note_and_icons() -> None:
    events: list[tuple[str, Any]] = []
    img = blocks.UserCard(
        variant="image",
        name="Robert Wolfkisser",
        role="Engineer",
        stats=[("Followers", "34K"), ("Follows", "187")],
        on_action=lambda e: events.append((e.action, e.value)),
    )
    mounted(img)
    assert img.follow_button is not None and img.follow_button.label == "Follow"
    fire(img.follow_button, "click")
    assert img.following and img.follow_button.label == "Unfollow"
    img.set_stat(0, "35K")
    assert "35K" in texts(img)
    fire(img.follow_button, "click")
    assert events == [("follow", True), ("follow", False)]

    seen: list[tuple[str, Any]] = []
    act = blocks.UserCard(
        variant="action",
        name="Jane",
        role="Designer",
        action_label="Message",
        note=True,
        on_action=lambda e: seen.append((e.action, e.value)),
    )
    mounted(act)
    assert act.note_collapse is not None and act.note_input is not None
    assert act.action_button is not None and act.send_button is not None
    assert act.note_collapse.expanded is False
    fire(act.action_button, "click")
    assert act.note_collapse.expanded is True
    fire(act.send_button, "click")  # empty text rejected
    assert act.note_input.get_prop("error") == "Write something first" and seen == [
        ("primary", None)
    ]
    fire(act.note_input, "change", {"value": "  hello  "})
    fire(act.send_button, "click")
    assert seen[-1] == ("note", "hello") and act.note_collapse.expanded is False
    assert act.note_input.get_prop("error") == ""

    icons = blocks.UserCard(
        variant="icons", name="Jane", role="CEO", phone="+49 1", email="j@x.org"
    )
    assert {"+49 1", "j@x.org"} <= set(texts(icons))
    assert [i.get_prop("name") for i in icons.walk() if i.TYPE == "Icon"] == ["phone", "mail"]


# ----------------------------------------------------------------- UsersTable
def test_users_table_is_bounded_sorted_searchable_and_filtered() -> None:
    t = blocks.UsersTable(users=users(250), page_size=20)
    prov = t.table.provider
    assert prov is not None
    p = prov(query(offset=0, limit=20))
    assert isinstance(p, ui.TablePage) and len(p.rows) == 20 and p.total == 250  # one page only
    p = prov(query(offset=240, limit=20, sort="name", direction="desc"))
    assert [r["id"] for r in p.rows][:2] == [10, 9]
    assert prov(query(search="user 07")).total == 1  # type: ignore[union-attr]
    assert prov(query(filters={"role": "admin"})).total == 83  # type: ignore[union-attr]
    assert prov(query(filters={"name": "User 1"})).total == 110  # type: ignore[union-attr]
    cols = {c["key"] for c in t.table.get_prop("columns")}
    assert cols == {"name", "email", "role", "status"}
    with pytest.raises(ValidationError):
        blocks.UsersTable()
    with pytest.raises(ValidationError):
        blocks.UsersTable(users=users(2), provider=lambda q: [])
    with pytest.raises(ValidationError):
        blocks.UsersTable(users=[{"id": 1}, {"id": 1}])


def test_users_table_edit_add_delete_with_validation() -> None:
    t = blocks.UsersTable(users=users(3))
    w = mounted(t)
    t.table.provider(query())  # type: ignore[misc]  # a page was served
    fire(t.table, "row_action", {"action": "edit", "key": 2})
    assert t.edit_modal is not None and t.edit_modal.opened is True
    assert (
        t.fields["name"].get_prop("value") == "User 02"
        and t.fields["role"].get_prop("value") == "guest"
    )
    t.fields["email"].update(value="not-an-email")
    fire(t.save_button, "click")  # type: ignore[arg-type]
    assert t.fields["email"].get_prop("error") and not w.events and t.edit_modal.opened
    t.fields["email"].update(value="new@example.org")
    t.fields["name"].update(value="Renamed")
    fire(t.save_button, "click")  # type: ignore[arg-type]
    assert t.edit_modal.opened is False
    ev = w.events[-1]
    assert (ev.name, ev.action, ev.key, ev.values["name"]) == ("save", "edit", 2, "Renamed")
    assert next(u for u in t.users if u["id"] == 2)["email"] == "new@example.org"

    t.open_edit(None)  # add
    assert t.fields["name"].get_prop("value") == "" and t.fields["role"].get_prop("value") is None
    t.fields["name"].update(value="Newbie")
    t.fields["email"].update(value="n@example.org")
    t.fields["role"].update(value="vip")
    fire(t.save_button, "click")  # type: ignore[arg-type]
    assert "Choose one of" in t.fields["role"].get_prop("error")
    t.fields["role"].update(value="user")
    fire(t.save_button, "click")  # type: ignore[arg-type]
    assert w.events[-1].action == "add" and w.events[-1].key == 4 and len(t.users) == 4

    fire(t.table, "row_action", {"action": "delete", "key": 1})
    assert [u["id"] for u in t.users] == [2, 3, 4] and w.events[-1].action == "delete"
    with pytest.raises(ValidationError):  # undeclared actions are refused
        fire(t.table, "row_action", {"action": "fly", "key": 1})
    with pytest.raises(ValidationError):
        t.open_edit(99)


def test_users_table_roles_variant_validates_inline_role_edit() -> None:
    t = blocks.UsersTable(users=users(5), variant="roles", roles=["admin", "user", "guest"])
    w = mounted(t)
    assert t.edit_modal is None and t.add_button is None
    fire(t.table, "cell_edit", {"keys": [1], "column": "role", "value": "admin"})
    assert w.events[-1].name == "role_change" and w.events[-1].values == {"role": "admin"}
    assert next(u for u in t.users if u["id"] == 1)["role"] == "admin"
    n = len(w.events)
    fire(t.table, "cell_edit", {"keys": [2], "column": "role", "value": "root"})  # not allowed
    assert len(w.events) == n and next(u for u in t.users if u["id"] == 2)["role"] != "root"
    assert t.table.provider(query(filters={"role": "admin"})).total >= 1  # type: ignore[union-attr]


def test_users_table_stack_notes_terminate_and_provider_mode() -> None:
    calls: list[ui.TableQuery] = []
    data = users(40)

    def provider(q: ui.TableQuery) -> ui.TablePage:
        calls.append(q)
        return ui.TablePage(rows=data[q.offset : q.offset + q.limit], total=len(data))

    t = blocks.UsersTable(provider=provider, variant="stack", page_size=5)
    w = mounted(t)
    assert t.users == []  # provider mode keeps no list
    t.table.provider(query(limit=5))  # type: ignore[misc]
    assert calls[-1].limit == 5
    fire(t.table, "row_action", {"action": "note", "key": 3})
    assert t.note_modal is not None and t.note_modal.opened and "User 03" in str(t.note_modal.title)
    fire(t.note_button, "click")  # type: ignore[arg-type]
    assert t.note_input is not None and t.note_input.get_prop("error") == "Text is required"
    fire(t.note_input, "change", {"value": "call back"})
    fire(t.note_button, "click")  # type: ignore[arg-type]
    assert (w.events[-1].action, w.events[-1].key, w.events[-1].values) == (
        "note",
        3,
        {"text": "call back"},
    )
    fire(t.table, "row_action", {"action": "terminate", "key": 4})
    assert w.events[-1].action == "terminate" and len(data) == 40  # the application decides
    assert [a["action"] for a in t.table.get_prop("row_actions")] == [
        "edit",
        "message",
        "note",
        "terminate",
    ]
    with pytest.raises(ValidationError):
        t.set_users([])


# ----------------------------------------------------------------- TableBlock
COLS = [
    ui.Column("id", "ID", kind="number", sortable=True),
    ui.Column("name", "Name", sortable=True),
]


def test_table_block_reviews_pages_and_rating_bar() -> None:
    rows = [
        {"id": i, "title": f"Book {i}", "year": 2000 + i, "positive": 30, "negative": 10}
        for i in range(1, 26)
    ]
    pages: list[int] = []
    t = blocks.TableBlock(
        variant="reviews", rows=rows, page_size=10, on_page_change=lambda e: pages.append(e.value)
    )
    mounted(t)
    assert (
        len(t.review_rows) == 10
        and t.pagination is not None
        and t.pagination.get_prop("total") == 3
    )
    bar = next(c for c in t.review_rows[0].walk() if c.TYPE == "Progress")
    assert [s["value"] for s in bar.get_prop("sections")] == [75.0, 25.0]
    fire(t.pagination, "change", {"value": 3})
    assert (
        len(t.review_rows) == 5
        and pages == [3]
        and "Book 21" in [c.get_prop("text") for c in t.walk() if c.TYPE == "Anchor"]
    )
    t.set_rows(rows[:4])
    assert len(t.review_rows) == 4 and t.pagination.get_prop("total") == 1
    with pytest.raises(ValidationError):
        blocks.TableBlock(variant="reviews", provider=lambda q: [])


def test_table_block_scroll_selection_and_sort() -> None:
    rows = [{"id": i, "name": f"n{i:04d}"} for i in range(500)]
    sc = blocks.TableBlock(COLS, variant="scroll", rows=rows, row_count=50, height=240)
    assert sc.table is not None and sc.table.get_prop("virtual") is True
    assert sc.table.get_prop("height") == 240 and sc.row_count == 50
    page = sc.table.provider(query(limit=30))  # type: ignore[misc]
    assert len(page.rows) == 30 and page.total == 50  # type: ignore[union-attr]
    assert sc.count_input is not None
    fire(sc.count_input, "change", {"value": 120})
    assert sc.row_count == 120 and sc.table.provider(query()).total == 120  # type: ignore[misc, union-attr]
    sc.set_row_count(10_000)
    assert sc.row_count == 1000  # capped at max_rows
    with pytest.raises(ValidationError):
        blocks.TableBlock(COLS, rows=rows).set_row_count(3)

    got: list[Any] = []
    sel = blocks.TableBlock(COLS, variant="selection", rows=rows, on_selection_change=got.append)
    mounted(sel)
    assert sel.table is not None and sel.table.get_prop("selection") == "multiple"
    fire(sel.table, "selection_change", {"keys": [1, 5]})
    assert sel.selected_keys == [1, 5] and got[-1].keys == [1, 5] and got[-1].sender is sel
    assert sel.selected_text is not None and sel.selected_text.text == "2 selected"
    sel.select([2])
    assert sel.selected_keys == [2] and sel.selected_text.text == "1 selected"

    srt: list[Any] = []
    so = blocks.TableBlock(COLS, variant="sort", rows=rows, on_sort=srt.append, page_size=7)
    mounted(so)
    assert so.table is not None and so.table.get_prop("searchable") is True
    fire(so.table, "sort", {"keys": [], "column": "name", "value": "desc"})
    assert srt[-1].column == "name" and srt[-1].value == "desc"
    p = so.table.provider(query(limit=7, sort="id", direction="desc", search="n049"))  # type: ignore[misc]
    assert [r["id"] for r in p.rows][:2] == [499, 498] and p.total == 10  # type: ignore[union-attr]
    with pytest.raises(ValidationError):
        blocks.TableBlock(rows=rows)  # columns required
    with pytest.raises(ValidationError):
        blocks.TableBlock(COLS)  # rows or provider


# ------------------------------------------------------------------ DashboardGrid
def tile(label: str) -> Component:
    return ui.Text(label)


def test_dashboard_grid_layouts() -> None:
    asym = blocks.DashboardGrid([tile(str(i)) for i in range(5)])
    spans = [c.get_prop("span") for c in asym.walk() if c.TYPE == "GridColumn"]
    assert spans == [4, 8, 8, 4, 4]
    asym.add_tile(tile("x"), span=12)
    assert [c.get_prop("span") for c in asym.walk() if c.TYPE == "GridColumn"][-1] == 12

    lead = blocks.DashboardGrid([tile("L"), tile("a"), tile("b")], variant="lead")
    assert lead.lead is not None and [
        c.get_prop("text") for c in lead.lead.walk() if c.TYPE == "Text"
    ] == ["L"]
    assert lead.rest is not None and lead.rest.TYPE == "SimpleGrid" and len(lead.rest.children) == 2

    sub = blocks.DashboardGrid([tile("L"), tile("a")], variant="subgrid", lead_span=3)
    assert sub.rest is not None and sub.rest.TYPE == "Stack"
    assert [c.get_prop("span") for c in sub.walk() if c.TYPE == "GridColumn"] == [3, 9]

    ph = blocks.DashboardGrid(blocks.DashboardGrid.placeholders(4, 90))
    assert [c.TYPE for c in ph.tiles] == ["Skeleton"] * 4
    for bad in ({"spans": ()}, {"spans": (13,)}, {"lead_span": 12}, {"variant": "mosaic"}):
        with pytest.raises(ValidationError):
            blocks.DashboardGrid(**bad)
    with pytest.raises(ValidationError):
        blocks.DashboardGrid([tile("t")], variant="actions")
    with pytest.raises(ValidationError):
        asym.add_action(blocks.GridAction("a", "A"))


def test_dashboard_grid_actions_emit_typed_tile_ids() -> None:
    seen: list[tuple[str, Any]] = []
    g = blocks.DashboardGrid(
        variant="actions",
        actions=[
            blocks.GridAction("orders", "Orders", icon="receipt", badge="3"),
            blocks.GridAction("users", "Users", icon="users"),
        ],
        on_action=lambda e: seen.append((e.action, e.key)),
    )
    mounted(g)
    buttons = [c for c in g.walk() if c.TYPE == "UnstyledButton"]
    assert [b.get_prop("aria_label") for b in buttons] == ["Orders", "Users"]
    fire(buttons[1], "click")
    fire(buttons[0], "click")
    assert seen == [("open", "users"), ("open", "orders")]
    with pytest.raises(ValidationError):
        g.add_action(blocks.GridAction("users", "Again"))
    with pytest.raises(ValidationError):
        blocks.GridAction("Bad Id", "x")


# ------------------------------------------------------------------- EmptyState
def test_empty_state_kinds_and_action() -> None:
    seen: list[str] = []
    e = blocks.EmptyState(
        "No results",
        description="Try again",
        action_label="Clear filters",
        on_action=lambda ev: seen.append(ev.action),
    )
    mounted(e)
    assert e.kind == "empty" and e.get_prop("icon") == "inbox" and e.title == "No results"
    assert e.action_button is not None
    fire(e.action_button, "click")
    assert seen == ["primary"]
    e.set_kind("loading", title="Loading")
    assert (
        e.loader is not None
        and e.action_button.get_prop("disabled") is True
        and e.title == "Loading"
    )
    e.set_kind("error", title="Failed", description="Server down")
    assert (
        e.loader is None and e.get_prop("color") == "red" and e.get_prop("icon") == "alert-circle"
    )
    assert e.action_button.get_prop("disabled") is False
    assert blocks.EmptyState("x", kind="loading").loader is not None
    with pytest.raises(ValidationError):
        blocks.EmptyState("x", kind="weird")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        e.set_kind("nope")  # type: ignore[arg-type]


def test_filter_panel_block_is_the_real_panel() -> None:
    seen: list[dict[str, Any]] = []
    p = blocks.FilterPanel(
        [ui.Filter("q", "Search"), ui.Filter("role", "Role", kind="select", options=["a", "b"])],
        on_change=lambda e: seen.append(e.values),
    )
    mounted(p)
    p.set_values({"role": "a"})
    assert seen == [{"role": "a"}] and isinstance(p, ui.FilterPanel)


async def test_users_table_provider_rows_are_projected_to_the_shown_columns() -> None:
    """A page may not carry rows with more keys than its size: only shown columns travel."""
    data = users(12)
    seen: list[ui.TableQuery] = []

    async def provider(q: ui.TableQuery) -> ui.TablePage:
        seen.append(q)
        return ui.TablePage(rows=data[q.offset : q.offset + q.limit], total=len(data))

    t = blocks.UsersTable(provider=provider, variant="roles", page_size=5)
    page = await t.table.provider(query(limit=5))  # type: ignore[misc, union-attr]
    assert set(page.rows[0]) == {"id", "name", "email", "role"} and page.total == 12  # type: ignore[union-attr]
    t2 = blocks.UsersTable(users=data, variant="roles", page_size=5)
    assert set(t2.table.provider(query(limit=5)).rows[0]) == {"id", "name", "email", "role"}  # type: ignore[misc, union-attr]
    t3 = blocks.UsersTable(provider=lambda q: data[:3], page_size=5)  # plain list result
    assert set(t3.table.provider(query(limit=5))[0]) == {  # type: ignore[misc, index]
        "id",
        "name",
        "email",
        "role",
        "status",
    }
    tb = blocks.TableBlock(COLS, rows=[{"id": 1, "name": "a", "x": 1, "y": 2, "z": 3, "w": 4}])
    assert set(tb.table.provider(query()).rows[0]) == {"id", "name"}  # type: ignore[misc, union-attr]

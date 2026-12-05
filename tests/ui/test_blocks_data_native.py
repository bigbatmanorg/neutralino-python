"""P04.07 data/card blocks on the real runtime (WebKitGTK under a private Xvfb).

Three windows, each with many blocks: metrics (StatsCard variants, StatsGrid
variants), cards and tiles (InfoCard, UserCard, DashboardGrid, EmptyState,
FilterPanel), and people/tables (UsersTable variants, TableBlock variants).
Each block is rendered; interactions travel page -> Python as typed events and
Python updates (stats values, rows, kinds) reach the page.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

blocks = ui.blocks


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1200, height=1000, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


async def mount(app: ui.AsyncApplication) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    return s


async def no_page_errors(s: WindowSession) -> None:
    await asyncio.sleep(0.1)
    st = await drive(s, "state")
    assert st["errors"] == [], st["errors"]


async def typed(s: WindowSession, comp: ui.Component, text: str) -> None:
    """Type into an input and let the page commit the value to Python."""
    await drive(s, "setText", id=comp.id, text=text)
    await drive(s, "flush")


async def page_text(s: WindowSession, c: ui.Component) -> str:
    return " ".join(await drive(s, "selector", selector=f'[data-ui-id="{c.id}"]'))


async def wait_in(s: WindowSession, c: ui.Component, *needles: str, timeout: float = 8) -> str:
    """Wait until the page text of ``c`` contains every needle."""

    async def has() -> bool:
        t = await page_text(s, c)
        return all(n in t for n in needles)

    try:
        await until(has, timeout=timeout)
    except TimeoutError:
        raise AssertionError(f"{needles} not in {await page_text(s, c)!r}") from None
    return await page_text(s, c)


def section_widths(widths: list[str | None]) -> list[str]:
    return [(w or "") for w in widths]


ITEMS = [
    blocks.StatItem("rev", "Revenue", 13456, delta=13.5, prefix="$", goal=20000, color="teal"),
    blocks.StatItem("diff", "Diff", 4145, delta=-30.1, caption="vs 2025", color="red", share=40),
    blocks.StatItem("coup", "Coupons", 745, delta=18, color="blue", share=60),
]


# ----------------------------------------------------------------------- stats
async def test_stats_card_and_grid_variants(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(sandbox, runtime_bin, "Blocks stats")
    goals: list[blocks.StatsEvent] = []
    periods: list[str | None] = []
    metrics: list[str | None] = []
    steps: list[str | None] = []
    actions: list[str] = []
    grid_periods: list[str | None] = []

    def on_metric(e: blocks.StatsEvent) -> None:  # the application's Python rule
        metrics.append(e.metric)
        colored.set_stats(value=5, goal=20) if e.metric == "customers" else None

    def on_period(e: blocks.StatsEvent) -> None:
        periods.append(e.period)
        challenge.set_stats(days_left=20 if e.period == "30 days" else 5)

    def on_step(e: blocks.StatsEvent) -> None:
        steps.append(e.date)
        stepper.set_items([blocks.StatItem("orders", "Orders", 99, goal=120)])

    with app.page("/"), ui.Stack():
        progress = blocks.StatsCard(
            variant="progress",
            title="Revenue goal",
            value=25_000,
            goal=100_000,
            prefix="$",
            validate_goal=lambda g: "Goal too large" if g > 1_000_000 else None,
            on_goal_change=goals.append,
        )
        colored = blocks.StatsCard(
            variant="progress-colored",
            title="Orders goal",
            value=3,
            goal=12,
            metrics=["orders", "customers"],
            periods=["7 days", "30 days"],
            on_metric_change=on_metric,
        )
        challenge = blocks.StatsCard(
            variant="challenge",
            title="Delivery challenge",
            value=18,
            goal=24,
            days_left=5,
            periods=["7 days", "30 days"],
            on_period_change=on_period,
            on_action=lambda e: actions.append(e.action),
        )
        stepper = blocks.StatsCard(
            variant="stepper",
            date="2026-12-03",
            max_date="2026-12-04",
            items=[
                blocks.StatItem("orders", "Orders", 12, goal=20, icon="receipt"),
                blocks.StatItem("revenue", "Revenue", 340, goal=500, prefix="$", icon="wallet"),
            ],
            on_step=on_step,
        )
        ring = blocks.StatsCard(
            variant="ring",
            title="Storage",
            value=30,
            goal=120,
            suffix=" GB",
            button_label="Upgrade",
            on_action=lambda e: actions.append(f"ring:{e.action}"),
        )
        plain = blocks.StatsCard(title="Active users", value=1200, delta=4.2, caption="this month")
        grid = blocks.StatsGrid(
            ITEMS,
            periods=["7 days", "30 days"],
            on_period_change=lambda e: grid_periods.append(e.period),
        )
        ring_grid = blocks.StatsGrid(ITEMS, variant="ring")
        icon_grid = blocks.StatsGrid(ITEMS, variant="icons")
        group_grid = blocks.StatsGrid(ITEMS, variant="group")
        seg_grid = blocks.StatsGrid(
            ITEMS[1:], variant="segments", total=4890, delta=-2.5, caption="Orders vs previous"
        )
    s = await mount(app)
    try:
        # every block renders its numbers on the page
        assert await drive(s, "text", id=progress.value_text.id) == "$25,000 / $100,000"  # type: ignore[union-attr]
        assert await drive(s, "text", id=plain.value_text.id) == "1,200"  # type: ignore[union-attr]
        assert await drive(s, "text", id=plain.delta_text.id) == "+4.2%"  # type: ignore[union-attr]
        assert await drive(s, "text", id=ring.value_text.id) == "30 GB"  # type: ignore[union-attr]
        assert "25%" in await drive(s, "text", id=ring.ring.id)  # type: ignore[union-attr]
        assert await drive(s, "text", id=challenge.days_badge.id) == "5 days left"  # type: ignore[union-attr]
        assert await drive(s, "text", id=stepper.day_text.id) == "03"  # type: ignore[union-attr]
        assert await drive(s, "propOf", id=stepper.next_button.id, prop="disabled") in (False, None)  # type: ignore[union-attr]
        for g, texts in (
            (grid, ["$13,456", "+13.5%", "-30.1%", "745"]),
            (icon_grid, ["$13,456", "+18%"]),
            (group_grid, ["$13,456", "Coupons"]),
            (seg_grid, ["4,890", "-2.5%", "Orders vs previous", "40%"]),
        ):
            await wait_in(s, g, *texts)
        await wait_in(s, ring_grid, "67%")
        sections = await drive(
            s,
            "selAttrs",
            selector=f'[data-ui-id="{seg_grid.bar.id}"] .mantine-Progress-section',
            name="style",  # type: ignore[union-attr]
        )
        assert len(sections) == 2 and "40%" in section_widths(sections)[0]

        # progress: type a goal, Save -> typed goal_change; the bar and numbers update
        await typed(s, progress.goal_input, "50000")  # type: ignore[arg-type]
        await drive(s, "click", id=progress.save_button.id)  # type: ignore[union-attr]
        await until(lambda: goals)
        assert goals[-1].goal == 50_000 and goals[-1].name == "goal_change"
        await drive(s, "waitText", id=progress.value_text.id, text="$25,000 / $50,000")  # type: ignore[union-attr]
        assert await drive(s, "propOf", id=progress.progress.id, prop="value") == 50.0  # type: ignore[union-attr]
        # a rejected goal shows the validation text on the page and emits nothing
        await typed(s, progress.goal_input, "2000000")  # type: ignore[arg-type]
        await drive(s, "click", id=progress.save_button.id)  # type: ignore[union-attr]
        await until(lambda: drive(s, "fieldError", id=progress.goal_input.id))  # type: ignore[union-attr]
        assert await drive(s, "fieldError", id=progress.goal_input.id) == "Goal too large"  # type: ignore[union-attr]
        assert len(goals) == 1 and progress.goal == 50_000

        # coloured: choose metric -> Python rule derives value and goal
        await drive(
            s,
            "clickText",
            selector=f'[data-ui-id="{colored.metric_control.id}"] label',  # type: ignore[union-attr]
            text="customers",
        )
        await until(lambda: metrics == ["customers"])
        await drive(s, "waitText", id=colored.value_text.id, text="5 / 20")  # type: ignore[union-attr]

        # challenge: period selector and refresh button, Python updates the badge
        await drive(
            s,
            "clickText",
            selector=f'[data-ui-id="{challenge.period_control.id}"] label',  # type: ignore[union-attr]
            text="30 days",
        )
        await until(lambda: periods == ["30 days"])
        await drive(s, "waitText", id=challenge.days_badge.id, text="20 days left")  # type: ignore[union-attr]
        await drive(s, "click", id=challenge.refresh_button.id)  # type: ignore[union-attr]
        await until(lambda: actions == ["refresh"])
        challenge.set_stats(value=24)
        await drive(s, "waitText", id=challenge.percent_text.id, text="100%")  # type: ignore[union-attr]
        await drive(s, "waitText", id=challenge.value_text.id, text="24 / 24 orders")  # type: ignore[union-attr]

        # stepper: the previous-day arrow emits the ISO date; next is bounded by max_date
        await drive(s, "click", id=stepper.prev_button.id)  # type: ignore[union-attr]
        await until(lambda: steps == ["2026-12-02"])
        await drive(s, "waitText", id=stepper.day_text.id, text="02")  # type: ignore[union-attr]
        await wait_in(s, stepper, "99")
        await drive(s, "click", id=stepper.next_button.id)  # type: ignore[union-attr]
        await drive(s, "click", id=stepper.next_button.id)  # type: ignore[union-attr]
        await until(lambda: steps == ["2026-12-02", "2026-12-03", "2026-12-04"])
        await drive(s, "click", id=stepper.next_button.id)  # at max_date: disabled, no event
        await asyncio.sleep(0.2)
        assert steps[-1] == "2026-12-04" and len(steps) == 3

        # ring: the button emits action; Python pushes a new value into the ring
        await drive(s, "click", id=ring.action_button.id)  # type: ignore[union-attr]
        await until(lambda: "ring:primary" in actions)
        ring.set_stats(value=90)
        await drive(s, "waitText", id=ring.value_text.id, text="90 GB")  # type: ignore[union-attr]
        await until(lambda: "75%" in str(ring.ring.get_prop("label")))  # type: ignore[union-attr]
        assert "75%" in await drive(s, "text", id=ring.ring.id)  # type: ignore[union-attr]

        # plain card and grid: Python updates reach the page; the period selector emits
        plain.set_stats(value=1500, delta=-2)
        await drive(s, "waitText", id=plain.value_text.id, text="1,500")  # type: ignore[union-attr]
        await drive(s, "waitText", id=plain.delta_text.id, text="-2%")  # type: ignore[union-attr]
        grid.update_item("rev", value=15000, delta=-1)
        await wait_in(s, grid, "$15,000", "-1%")
        await drive(
            s,
            "clickText",
            selector=f'[data-ui-id="{grid.period_control.id}"] label',
            text="30 days",  # type: ignore[union-attr]
        )
        await until(lambda: grid_periods == ["30 days"])
        seg_grid.set_items(ITEMS[1:], total=5000, delta=3.5)
        await wait_in(s, seg_grid, "5,000", "+3.5%")
        await no_page_errors(s)
    finally:
        await app.shutdown()


# ----------------------------------------------------------------------- cards
async def test_cards_tiles_empty_state_and_filter_panel(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "Blocks cards")
    info: list[tuple[str, Any]] = []
    users: list[tuple[str, Any]] = []
    tiles: list[Any] = []
    empties: list[str] = []
    filters: list[dict[str, Any]] = []
    with app.page("/"), ui.Stack():
        badge = blocks.InfoCard(
            variant="badge",
            title="Verudela Beach",
            description="Beautiful sandy beach",
            badge="Croatia",
            badges=["Beach", "Sun"],
            favourite=False,
            action_label="Show details",
            on_action=lambda e: info.append((e.action, e.value)),
        )
        features = blocks.InfoCard(
            variant="features", title="Hotel", badges=["Wifi", "Pool"], action_label="Book now"
        )
        stats_card = blocks.InfoCard(
            variant="stats",
            title="Report",
            stats=[("Comments", "12"), ("Views", "3k")],
            progress=40,
        )
        task = blocks.InfoCard(
            variant="task",
            title="Write docs",
            assignee="Ada Lovelace",
            due="2026-12-24",
            progress=10,
        )
        follow = blocks.UserCard(
            variant="image",
            name="Robert Wolfkisser",
            role="Engineer",
            stats=[("Followers", "34K"), ("Follows", "187")],
            on_action=lambda e: users.append((e.action, e.value)),
        )
        action = blocks.UserCard(
            variant="action",
            name="Jane Fingerlicker",
            role="Designer",
            action_label="Message",
            note=True,
            on_action=lambda e: users.append((e.action, e.value)),
        )
        icons = blocks.UserCard(
            variant="icons", name="Jane", role="CEO", phone="+49 30 1234", email="jane@example.org"
        )
        lead = blocks.DashboardGrid(
            [ui.Text("lead tile"), ui.Text("tile a"), ui.Text("tile b")], variant="lead"
        )
        asym = blocks.DashboardGrid(
            [ui.Text(f"asym {i}") for i in range(4)], variant="asymmetrical"
        )
        sub = blocks.DashboardGrid(
            [ui.Text("sub lead"), ui.Text("sub a")], variant="subgrid", lead_span=3
        )
        loading = blocks.DashboardGrid(blocks.DashboardGrid.placeholders(3, 40))
        quick = blocks.DashboardGrid(
            variant="actions",
            actions=[
                blocks.GridAction("orders", "Orders", icon="receipt", badge="3"),
                blocks.GridAction("users", "Users", icon="users"),
            ],
            on_action=lambda e: tiles.append((e.action, e.key)),
        )
        empty = blocks.EmptyState(
            "No results",
            description="Change the filters",
            action_label="Clear filters",
            on_action=lambda e: empties.append(e.action),
        )
        panel = blocks.FilterPanel(
            [
                ui.Filter("q", "Search"),
                ui.Filter("role", "Role", kind="select", options=["admin", "user"]),
            ],
            on_change=lambda e: filters.append(e.values),
        )
    s = await mount(app)
    try:
        await wait_in(s, badge, "Verudela Beach", "Croatia", "Beach", "Sun")
        await wait_in(s, features, "Wifi", "Pool", "Book now")
        await wait_in(s, stats_card, "Comments", "40%")
        await wait_in(s, task, "Due 2026-12-24", "Write docs")
        await wait_in(s, icons, "jane@example.org", "+49 30 1234")
        for g, expected in ((lead, "tile b"), (asym, "asym 3"), (sub, "sub a"), (quick, "Orders")):
            await wait_in(s, g, expected)
        assert (
            await drive(s, "count", selector=f'[data-ui-id="{loading.id}"] .mantine-Skeleton-root')
            == 3
        )

        # InfoCard: favourite toggles and emits typed values; the primary button emits
        await drive(s, "click", id=badge.favourite_button.id)  # type: ignore[union-attr]
        await until(lambda: info == [("favourite", True)])
        await until(lambda: badge.favourite_button.get_prop("icon") == "heart-filled")  # type: ignore[union-attr]
        await drive(s, "click", id=badge.favourite_button.id)  # type: ignore[union-attr]
        await drive(s, "click", id=badge.action_button.id)  # type: ignore[union-attr]
        await until(lambda: info[-1] == ("primary", None))
        assert info[1] == ("favourite", False)
        task.set_progress(75)

        async def task_bar() -> bool:
            return await drive(s, "propOf", id=task.progress_bar.id, prop="value") == 75  # type: ignore[union-attr]

        await until(task_bar)
        stats_card.set_progress(90)
        await wait_in(s, stats_card, "90%")

        # UserCard follow toggle: typed bool; Python updates a stat
        await drive(s, "click", id=follow.follow_button.id)  # type: ignore[union-attr]
        await until(lambda: users == [("follow", True)])
        await drive(s, "waitText", id=follow.follow_button.id, text="Unfollow")  # type: ignore[union-attr]
        follow.set_stat(0, "35K")
        await wait_in(s, follow, "35K")

        # expandable note: open, empty submit is refused in the field, then a typed note
        await drive(s, "click", id=action.action_button.id)  # type: ignore[union-attr]
        await until(lambda: ("primary", None) in users)
        await drive(s, "waitExists", id=action.note_input.id)  # type: ignore[union-attr]
        await drive(s, "click", id=action.send_button.id)  # type: ignore[union-attr]
        await until(lambda: drive(s, "fieldError", id=action.note_input.id))  # type: ignore[union-attr]
        await typed(s, action.note_input, "call me back")  # type: ignore[arg-type]
        await drive(s, "click", id=action.send_button.id)  # type: ignore[union-attr]
        await until(lambda: ("note", "call me back") in users)

        # action tiles: click emits the tile id
        orders_btn = await drive(
            s,
            "selAttrs",
            selector=f'[data-ui-id="{quick.id}"] button[aria-label="Users"]',
            name="data-ui-id",
        )
        await drive(s, "click", id=orders_btn[0])
        await until(lambda: tiles == [("open", "users")])

        # EmptyState: action emits; Python switches the kind and the page follows
        await drive(s, "click", id=empty.action_button.id)  # type: ignore[union-attr]
        await until(lambda: empties == ["primary"])
        empty.set_kind("error", title="Something failed", description="Server down")
        await wait_in(s, empty, "Something failed", "Server down")
        empty.set_kind("loading", title="Loading")
        await until(
            lambda: drive(s, "count", selector=f'[data-ui-id="{empty.id}"] .mantine-Loader-root')
        )
        assert await drive(s, "propOf", id=empty.action_button.id, prop="disabled") is True  # type: ignore[union-attr]
        empty.set_kind("empty", title="No results")

        async def loader_gone() -> bool:
            sel = f'[data-ui-id="{empty.id}"] .mantine-Loader-root'
            return await drive(s, "count", selector=sel) == 0

        await until(loader_gone)

        # FilterPanel (blocks.FilterPanel): typing emits one typed snapshot
        await drive(s, "type", id=panel.input("q").id, text="ada")
        await until(lambda: filters and filters[-1] == {"q": "ada"}, timeout=8)
        await no_page_errors(s)
    finally:
        await app.shutdown()


# ---------------------------------------------------------------------- tables
async def add_form_shown(s: WindowSession, table: blocks.UsersTable) -> bool:
    """The page's store holds the add modal Python opened: title and empty fields."""
    assert table.edit_modal is not None
    if await drive(s, "propOf", id=table.edit_modal.id, prop="title") != "Add user":
        return False
    for name in ("name", "email"):
        if await drive(s, "propOf", id=table.fields[name].id, prop="value") != "":
            return False
    return True


def people(n: int) -> list[dict[str, Any]]:
    return [
        {
            "id": i,
            "name": f"User {i:03d}",
            "email": f"u{i}@example.org",
            "role": ("admin", "user", "guest")[i % 3],
            "status": "active" if i % 2 else "inactive",
            "job": "dev",
            "rate": float(i),
        }
        for i in range(1, n + 1)
    ]


async def test_users_table_and_table_block_variants(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "Blocks tables")
    saved: list[blocks.UserEvent] = []
    role_events: list[blocks.UserEvent] = []
    stack_events: list[blocks.UserEvent] = []
    selections: list[list[Any]] = []
    sorts: list[Any] = []
    pages: list[Any] = []
    reviews = [
        {"id": i, "title": f"Book {i:02d}", "year": 1990 + i, "positive": 30 + i, "negative": 10}
        for i in range(1, 31)
    ]
    cols = [
        ui.Column("id", "ID", kind="number", sortable=True),
        ui.Column("name", "Name", sortable=True),
    ]
    rows = [{"id": i, "name": f"n{i:04d}"} for i in range(400)]
    with app.page("/"), ui.Stack():
        table = blocks.UsersTable(
            users=people(120),
            page_size=10,
            on_save=saved.append,
            on_action=saved.append,
        )
        roles = blocks.UsersTable(
            users=people(30), variant="roles", page_size=5, on_role_change=role_events.append
        )
        stack = blocks.UsersTable(
            users=people(30), variant="stack", page_size=5, on_action=stack_events.append
        )
        review = blocks.TableBlock(
            variant="reviews", rows=reviews, page_size=10, on_page_change=pages.append
        )
        scroll = blocks.TableBlock(
            cols, variant="scroll", rows=rows, row_count=40, height=220, page_size=20
        )
        select = blocks.TableBlock(
            cols,
            variant="selection",
            rows=rows[:30],
            page_size=10,
            on_selection_change=lambda e: selections.append(e.keys),
        )
        sort = blocks.TableBlock(
            cols, variant="sort", rows=rows[:60], page_size=10, on_sort=sorts.append
        )
        panel = blocks.FilterPanel([ui.Filter("q", "Find", fields=["name"])])
        filtered = blocks.TableBlock(cols, variant="sort", rows=rows[:60], page_size=10)
        panel.on("change", lambda e: filtered.set_rows([r for r in rows[:60] if panel.matches(r)]))
    s = await mount(app)
    try:
        await drive(s, "watchQueries")
        # ---- UsersTable "table": one bounded page of 120 users
        await drive(s, "waitRowKey", id=table.table.id, key=1)
        assert len(await drive(s, "visibleRowKeys", id=table.table.id)) == 10
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.table.id}"] [data-ui-total]',
            text="120 rows",
        )
        await drive(s, "clickHeader", id=table.table.id, title="Name")
        await drive(s, "clickHeader", id=table.table.id, title="Name")  # descending
        await drive(s, "waitRowKey", id=table.table.id, key=120)
        # row action "edit": modal, e-mail validated in Python, then the typed save event
        await drive(s, "clickRowAction", id=table.table.id, key=120, action="edit")
        await drive(s, "waitExists", id=table.fields["email"].id)
        assert await drive(s, "value", id=table.fields["name"].id) == "User 120"
        await typed(s, table.fields["email"], "nope")
        await drive(s, "click", id=table.save_button.id)  # type: ignore[union-attr]
        await until(lambda: drive(s, "fieldError", id=table.fields["email"].id))
        assert saved == []
        await typed(s, table.fields["email"], "new@example.org")
        await typed(s, table.fields["name"], "User Z")
        await drive(s, "click", id=table.save_button.id)  # type: ignore[union-attr]
        await until(lambda: saved and saved[-1].name == "save")
        assert (saved[-1].action, saved[-1].key, saved[-1].values["email"]) == (
            "edit",
            120,
            "new@example.org",
        )
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.table.id}"] td[data-col="email"]',
            text="new@example.org",
        )
        # add: modal with a role Select, then the new row is counted
        await drive(s, "click", id=table.add_button.id)  # type: ignore[union-attr]
        # The edit modal may still be closing, its fields still in the DOM: wait
        # until the page holds the empty add form Python sent. Typed before that,
        # an edit carries the old value revision and is dropped as stale
        # (VERIFY-CI-002).
        await until(lambda: add_form_shown(s, table))
        await drive(s, "waitExists", id=table.fields["name"].id)
        await typed(s, table.fields["name"], "Newcomer")
        await typed(s, table.fields["email"], "newcomer@example.org")
        await drive(s, "chooseOption", id=table.fields["role"].id, label="user")
        await drive(s, "flush")
        await drive(s, "click", id=table.save_button.id)  # type: ignore[union-attr]
        await until(lambda: saved[-1].action == "add")
        assert saved[-1].key == 121 and len(table.users) == 121
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.table.id}"] [data-ui-total]',
            text="121 rows",
        )
        # delete with confirmation removes the row (local data) and emits the typed action
        await drive(s, "clickRowAction", id=table.table.id, key=120, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete User Z?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="ok"]')
        await until(lambda: saved[-1].action == "delete" and saved[-1].key == 120)
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.table.id}"] [data-ui-total]',
            text="120 rows",
        )
        wire = await drive(s, "queryLog", id=table.table.id)
        assert wire and all(q["limit"] <= 10 and q["rows"] <= 10 for q in wire)
        assert table.table.stats["rows"] <= 10 * table.table.stats["queries"]

        # ---- UsersTable "roles": inline role edit validated against the allowed roles
        await drive(s, "waitRowKey", id=roles.table.id, key=1)
        await drive(s, "editCell", id=roles.table.id, key=1, col="role", text="admin")
        await until(lambda: role_events and role_events[-1].values == {"role": "admin"})
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{roles.table.id}"] tbody tr[data-row-key="1"] td[data-col="role"]',
            text="admin",
        )
        await drive(s, "editCell", id=roles.table.id, key=2, col="role", text="root")
        await asyncio.sleep(0.4)
        assert len(role_events) == 1  # "root" is not an allowed role
        assert await drive(s, "cellText", id=roles.table.id, key=2, col="role") != "root"

        # ---- UsersTable "stack": note modal, typed text event
        await drive(s, "waitRowKey", id=stack.table.id, key=1)
        await drive(s, "clickRowAction", id=stack.table.id, key=3, action="note")
        await drive(s, "waitExists", id=stack.note_input.id)  # type: ignore[union-attr]
        await drive(s, "click", id=stack.note_button.id)  # type: ignore[union-attr]
        await until(lambda: drive(s, "fieldError", id=stack.note_input.id))  # type: ignore[union-attr]
        await typed(s, stack.note_input, "call back")  # type: ignore[arg-type]
        await drive(s, "click", id=stack.note_button.id)  # type: ignore[union-attr]
        await until(lambda: stack_events and stack_events[-1].values == {"text": "call back"})
        assert (stack_events[-1].action, stack_events[-1].key) == ("note", 3)
        await drive(s, "clickRowAction", id=stack.table.id, key=4, action="terminate")
        await drive(
            s,
            "waitSelector",
            selector="[data-ui-confirm-text]",
            text="Terminate the contract of User 004?",
        )
        await drive(s, "clickSelector", selector='[data-ui-confirm="ok"]')
        await until(lambda: stack_events[-1].action == "terminate")

        # ---- TableBlock reviews: component rows paged, split bar, page_change
        assert len(review.review_rows) == 10
        assert (
            await drive(s, "count", selector=f'[data-ui-id="{review.id}"] .mantine-Progress-root')
            == 10
        )
        await drive(s, "clickPage", id=review.pagination.id, page=2)  # type: ignore[union-attr]
        await until(lambda: pages and pages[-1].value == 2)
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{review.id}"] .mantine-Anchor-root',
            text="Book 11",
        )

        # ---- TableBlock scroll: virtual sticky body, row-count input changes the dataset size
        await drive(s, "waitRowKey", id=scroll.table.id, key=0)  # type: ignore[union-attr]
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{scroll.table.id}"] [data-ui-total]',
            text="40 rows",
        )  # type: ignore[union-attr]
        assert await drive(s, "renderedRows", id=scroll.table.id) < 40  # type: ignore[union-attr]
        await typed(s, scroll.count_input, "15")  # type: ignore[arg-type]
        await until(lambda: scroll.row_count == 15)
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{scroll.table.id}"] [data-ui-total]',
            text="15 rows",
        )  # type: ignore[union-attr]

        # ---- TableBlock selection: select-all emits typed keys and the counter follows
        await drive(s, "waitRowKey", id=select.table.id, key=0)  # type: ignore[union-attr]
        await drive(
            s,
            "clickSelector",
            selector=f'[data-ui-id="{select.table.id}"] [data-ui-select-all] input, [data-ui-id="{select.table.id}"] input[data-ui-select-all]',  # type: ignore[union-attr]
        )
        await until(lambda: selections)
        assert selections[-1] == list(range(10)) and select.selected_keys == list(range(10))
        await drive(s, "waitText", id=select.selected_text.id, text="10 selected")  # type: ignore[union-attr]
        select.select([3])
        await drive(s, "waitText", id=select.selected_text.id, text="1 selected")  # type: ignore[union-attr]

        # ---- TableBlock sort: header click -> typed sort event; page shows the order
        await drive(s, "waitRowKey", id=sort.table.id, key=0)  # type: ignore[union-attr]
        await drive(s, "clickHeader", id=sort.table.id, title="ID")  # type: ignore[union-attr]
        await drive(s, "clickHeader", id=sort.table.id, title="ID")  # type: ignore[union-attr]
        await until(lambda: sorts and sorts[-1].value == "desc")
        await drive(s, "waitRowKey", id=sort.table.id, key=59)  # type: ignore[union-attr]

        # ---- FilterPanel drives a TableBlock (rows replaced from Python)
        await drive(s, "waitRowKey", id=filtered.table.id, key=0)  # type: ignore[union-attr]
        await drive(s, "type", id=panel.input("q").id, text="n005")
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{filtered.table.id}"] [data-ui-total]',
            text="10 rows",
            timeout=8000,
        )  # type: ignore[union-attr]
        await no_page_errors(s)
    finally:
        await app.shutdown()

"""P04.02 tables on the real runtime (WebKitGTK under a private Xvfb).

A 100 000-row Python data provider answered in bounded pages (paged and
virtual tables): the page never receives the dataset; requests are counted
and sized on the wire, scrolling is debounced and bounded. Local tables:
sorting, filters, search, selection (select-all, keyboard), inline edit with
typed values, row actions with confirmation, rejection of undeclared actions,
and the static ui.Table.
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

N = 100_000


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1100, height=900, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    return app


async def mount(app: ui.AsyncApplication) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    return s


def synthetic_provider(log: list[ui.TableQuery]) -> Any:
    """100k synthetic records computed per requested window (no list of all rows)."""

    def row(i: int) -> dict[str, Any]:
        return {
            "id": i,
            "name": f"item {i:06d}",
            "status": "even" if i % 2 == 0 else "odd",
            "value": i * 3,
        }

    def provider(q: ui.TableQuery) -> ui.TablePage:
        log.append(q)
        status = q.filters.get("status")
        if status == "even":
            ids: range = range(0, N, 2)
        elif status == "odd":
            ids = range(1, N, 2)
        else:
            ids = range(N)
        if q.sort in ("id", "value") and q.direction == "desc":
            ids = ids[::-1]
        return ui.TablePage(
            rows=[row(i) for i in ids[q.offset : q.offset + q.limit]], total=len(ids)
        )

    return provider


COLUMNS = [
    ui.Column("id", "ID", kind="number", sortable=True),
    ui.Column("name", "Name"),
    ui.Column("status", "Status", kind="badge", filter="select", options=["even", "odd"]),
    ui.Column("value", "Value", kind="number", sortable=True),
]


async def test_100k_provider_paged_and_virtual_only_bounded_pages_travel(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "Tables P04 A")
    paged_q: list[ui.TableQuery] = []
    virt_q: list[ui.TableQuery] = []
    with app.page("/"), ui.Stack():
        paged = ui.DataTable(columns=COLUMNS, provider=synthetic_provider(paged_q), page_size=50)
        virt = ui.DataTable(
            columns=COLUMNS[:2],
            provider=synthetic_provider(virt_q),
            page_size=100,
            virtual=True,
            height=400,
            row_height=36,
        )
    s = await mount(app)
    try:
        await drive(s, "watchQueries")
        # The tree sent to the page holds no rows for provider tables.
        assert await drive(s, "propOf", id=paged.id, prop="rows") is None
        assert await drive(s, "propOf", id=virt.id, prop="rows") is None
        await drive(s, "waitRowKey", id=paged.id, key=0)
        await drive(s, "waitRowKey", id=virt.id, key=0)
        assert len(await drive(s, "visibleRowKeys", id=paged.id)) == 50
        # Virtual: only the rows in view are rendered (400 px / 36 px).
        assert len(await drive(s, "visibleRowKeys", id=virt.id)) <= 13

        # --- paged: page 3, sort desc, select filter
        await drive(s, "clickPage", id=paged.id, page=3)
        await drive(s, "waitRowKey", id=paged.id, key=100)
        await drive(s, "clickHeader", id=paged.id, title="Value")
        await drive(s, "clickHeader", id=paged.id, title="Value")
        await drive(s, "waitRowKey", id=paged.id, key=N - 1)
        await drive(s, "setFilter", id=paged.id, col="status", value="odd")
        await until(lambda: paged_q and paged_q[-1].filters == {"status": "odd"}, timeout=8)
        await drive(s, "waitRowKey", id=paged.id, key=N - 1)
        assert all(q.limit == 50 for q in paged_q)
        assert {q.sort for q in paged_q} <= {None, "value"}
        assert paged_q[-1].direction == "desc"

        # --- virtual: a fast scroll burst to the end
        earlier = await drive(s, "queryLog", clear=True)
        assert earlier and all(q["rows"] <= q["limit"] and q["bytes"] < 20_000 for q in earlier)
        # (the very first page was requested before the page hook was installed)
        assert len([q for q in earlier if q["id"] == paged.id]) == len(paged_q) - 1
        before = len(virt_q)
        target = 99_000 * 36
        await drive(s, "scrollBurst", id=virt.id, to=target, steps=40, interval=10)
        await drive(s, "waitRowKey", id=virt.id, key=99_000, timeout=10_000)
        await asyncio.sleep(0.4)  # nothing more is requested once settled
        burst = virt_q[before:]
        # debounced: one or two blocks for the final position, not one per step
        assert 1 <= len(burst) <= 3, [(q.offset, q.limit) for q in burst]
        assert all(q.limit == 100 for q in burst)
        assert all(98_900 <= q.offset <= 99_100 for q in burst), [q.offset for q in burst]
        keys = [int(k) for k in await drive(s, "visibleRowKeys", id=virt.id)]
        assert 99_000 in keys and len(keys) <= 13
        assert await drive(s, "renderedRows", id=virt.id) <= 16  # rows + 2 spacers

        # --- what travelled, measured in the page
        wire = await drive(s, "queryLog")
        assert len(wire) == len(burst)  # the page saw exactly these answers since the burst
        assert all(q["rows"] <= q["limit"] for q in wire)
        assert all(q["bytes"] < 20_000 for q in wire), max(q["bytes"] for q in wire)
        total_rows = paged.stats["rows"] + virt.stats["rows"]
        assert total_rows <= 1_000, total_rows  # of 100 000 records
        assert paged.stats["queries"] == len(paged_q) and virt.stats["queries"] == len(virt_q)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_local_table_selection_edit_confirmed_actions_keyboard_and_static_table(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "Tables P04 B")
    names = ["Ada", "Bob", "Carol", "Dan", "Eve", "Fay", "Gus", "Hal", "Ivy", "Jo"]
    data = [
        {"id": i + 1, "name": n, "role": "admin" if i % 3 == 0 else "user", "active": i % 2 == 0}
        for i, n in enumerate(names)
    ]
    selections: list[list[Any]] = []
    clicks: list[Any] = []
    edits: list[tuple[Any, str | None, Any]] = []
    actions: list[tuple[str, Any]] = []

    def on_edit(e: ui.TableEvent) -> None:
        edits.append((e.keys[0], e.column, e.value))
        for r in data:
            if r["id"] == e.keys[0]:
                r[str(e.column)] = e.value
        table.rows = [dict(r) for r in data]

    def on_action(e: ui.RowActionEvent) -> None:
        actions.append((e.action, e.key))
        if e.action == "delete":
            data[:] = [r for r in data if r["id"] != e.key]
            table.rows = [dict(r) for r in data]

    with app.page("/"), ui.Stack():
        table = ui.DataTable(
            columns=[
                ui.Column("id", "ID", kind="number", sortable=True),
                ui.Column("name", "Name", editable=True, filter="text"),
                ui.Column("role", "Role", kind="badge", filter="select", options=["admin", "user"]),
                ui.Column("active", "Active", kind="boolean", editable=True),
            ],
            rows=data,
            page_size=5,
            selection="multiple",
            searchable=True,
            row_actions=[
                ui.RowAction("archive", "Archive"),
                ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?"),
            ],
            on_selection_change=lambda e: selections.append(e.keys),
            on_row_click=lambda e: clicks.append(e.keys[0]),
            on_cell_edit=on_edit,
            on_row_action=on_action,
        )
        static = ui.Table(
            data={"head": ["Part", "Qty"], "body": [["Bolt", 10], ["Nut", 25]], "caption": "Stock"},
            striped=True,
        )
    s = await mount(app)
    try:
        await drive(s, "waitRowKey", id=table.id, key=1)
        assert await drive(s, "visibleRowKeys", id=table.id) == ["1", "2", "3", "4", "5"]
        # select all rows in view, then deselect one: keys keep their int type
        await drive(
            s,
            "clickSelector",
            selector=f'[data-ui-id="{table.id}"] [data-ui-select-all] input, [data-ui-id="{table.id}"] input[data-ui-select-all]',
        )
        await until(lambda: selections)
        assert selections[-1] == [1, 2, 3, 4, 5] and table.selected_keys == [1, 2, 3, 4, 5]
        await drive(
            s,
            "clickSelector",
            selector=f'[data-ui-id="{table.id}"] input[aria-label="Select row 2"]',
        )
        await until(lambda: len(selections) == 2)
        assert selections[-1] == [1, 3, 4, 5]
        # keyboard: Space toggles, Enter clicks, ArrowDown moves focus
        await drive(s, "rowKeyDown", id=table.id, key=2, name=" ")
        await until(lambda: len(selections) == 3)
        assert selections[-1] == [1, 3, 4, 5, 2]
        await drive(s, "rowKeyDown", id=table.id, key=4, name="Enter")
        await until(lambda: clicks == [4])
        assert await drive(s, "rowKeyDown", id=table.id, key=4, name="ArrowDown") == "5"

        # inline edit (text, Enter) and boolean checkbox: typed values
        await drive(s, "editCell", id=table.id, key=3, col="name", text="Cora")
        await until(lambda: edits)
        assert edits[-1] == (3, "name", "Cora")
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.id}"] tbody tr[data-row-key="3"] td[data-col="name"]',
            text="Cora",
        )
        await drive(s, "clickCell", id=table.id, key=2, col="active", selector="input")
        await until(lambda: len(edits) == 2)
        assert edits[-1] == (2, "active", True)

        # row action without and with confirmation (cancel, then confirm)
        await drive(s, "clickRowAction", id=table.id, key=1, action="archive")
        await until(lambda: actions == [("archive", 1)])
        await drive(s, "clickRowAction", id=table.id, key=3, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete Cora?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="cancel"]')
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", present=False)
        await asyncio.sleep(0.2)
        assert actions == [("archive", 1)]
        await drive(s, "clickRowAction", id=table.id, key=3, action="delete")
        await drive(s, "waitSelector", selector="[data-ui-confirm-text]", text="Delete Cora?")
        await drive(s, "clickSelector", selector='[data-ui-confirm="ok"]')
        await until(lambda: actions[-1] == ("delete", 3))
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{table.id}"] tbody tr[data-row-key="3"]',
            present=False,
        )

        # filters, search and sort (local data)
        await drive(s, "setFilter", id=table.id, col="role", value="admin")
        await until(lambda: drive_eq(s, table.id, ["1", "4", "7", "10"]))
        await drive(s, "setFilter", id=table.id, col="role", value="")
        await drive(s, "clickHeader", id=table.id, title="ID")
        await drive(s, "clickHeader", id=table.id, title="ID")
        await drive(s, "waitRowKey", id=table.id, key=10)
        assert (await drive(s, "visibleRowKeys", id=table.id))[0] == "10"

        # the page cannot invent actions, columns or edits Python did not declare
        gen = await drive(s, "generation")
        bad = [
            {
                "eid": "x1",
                "id": table.id,
                "name": "row_action",
                "payload": {"action": "drop", "key": 1},
            },
            {
                "eid": "x2",
                "id": table.id,
                "name": "cell_edit",
                "payload": {"keys": [1], "column": "id", "value": 9},
            },
            {
                "eid": "x3",
                "id": table.id,
                "name": "cell_edit",
                "payload": {"keys": [1], "column": "active", "value": "yes"},
            },
            {
                "eid": "x4",
                "id": table.id,
                "name": "selection_change",
                "payload": {"keys": [{"a": 1}]},
            },
        ]
        res = await drive(
            s, "sendRaw", method="ui_internal.events", params={"generation": gen, "events": bad}
        )
        assert res["ok"] and res["result"]["accepted"] == 0 and res["result"]["rejected"] == 4
        assert len(edits) == 2 and actions[-1] == ("delete", 3)

        # static table
        heads = await drive(s, "selector", selector=f'[data-ui-id="{static.id}"] th')
        assert heads == ["Part", "Qty"]
        cells = await drive(s, "selector", selector=f'[data-ui-id="{static.id}"] tbody td')
        assert cells == ["Bolt", "10", "Nut", "25"]
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def drive_eq(s: WindowSession, table_id: str, keys: list[str]) -> bool:
    return await drive(s, "visibleRowKeys", id=table_id) == keys


async def test_filter_panel_emits_typed_snapshots_and_filters_a_table(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    import datetime as dt

    app = make_app(sandbox, runtime_bin, "Tables P04 C")
    people = [
        {"id": 1, "name": "Ada", "role": "admin", "tags": ["vip"], "joined": "2024-02-01"},
        {"id": 2, "name": "Bob", "role": "user", "tags": ["new"], "joined": "2023-05-05"},
        {"id": 3, "name": "Bea", "role": "user", "tags": ["vip", "new"], "joined": "2024-07-09"},
        {"id": 4, "name": "Cy", "role": "admin", "tags": [], "joined": "2022-01-01"},
    ]
    events: list[ui.FilterEvent] = []

    def on_filters(e: ui.FilterEvent) -> None:
        events.append(e)
        table.rows = [dict(r, tags=", ".join(r["tags"])) for r in people if panel.matches(r)]

    with app.page("/"), ui.Stack():
        panel = ui.FilterPanel(
            [
                ui.Filter("q", "Search", fields=["name"]),
                ui.Filter("role", "Role", kind="select", options=["admin", "user"]),
                ui.Filter("tags", "Tags", kind="chips", options=["vip", "new"]),
                ui.Filter("joined", "Joined", kind="date_range", advanced=True),
            ],
            on_change=on_filters,
        )
        table = ui.DataTable(
            columns=[ui.Column("id"), ui.Column("name"), ui.Column("role"), ui.Column("tags")],
            rows=[dict(r, tags=", ".join(r["tags"])) for r in people],
            page_size=10,
        )
    s = await mount(app)
    try:
        await until(lambda: drive_rows(s, table.id, ["Ada", "Bob", "Bea", "Cy"]))
        q = panel.input("q")
        await drive(s, "setText", id=q.id, text="b")  # debounced search
        await until(lambda: events and events[-1].values == {"q": "b"}, timeout=5)
        await until(lambda: drive_rows(s, table.id, ["Bob", "Bea"]))
        await drive(s, "chooseOption", id=panel.input("role").id, label="user")
        await until(lambda: events[-1].values == {"q": "b", "role": "user"})
        assert events[-1].changed == ("role",) and events[-1].previous == {"q": "b"}
        grp = panel.input("tags")
        await drive(s, "clickText", selector=f'[data-ui-id="{grp.id}"] label', text="vip")
        await until(lambda: events[-1].values.get("tags") == ["vip"])
        await until(lambda: drive_rows(s, table.id, ["Bea"]))
        # advanced filters live in the collapse: open it, type a bad then a good date
        assert panel.collapse is not None and panel.more_button is not None
        await drive(s, "click", id=panel.more_button.id)
        await until(lambda: panel.collapse is not None and panel.collapse.expanded is True)
        start, _end = panel.input("joined")
        await drive(s, "clickText", selector=f'[data-ui-id="{grp.id}"] label', text="vip")
        await until(lambda: "tags" not in events[-1].values)
        await drive(s, "setText", id=start.id, text="2024-13-01")
        await until(lambda: start.error == "Use YYYY-MM-DD")
        await until(lambda: drive(s, "fieldError", id=start.id))
        n = len(events)
        await drive(s, "setText", id=start.id, text="2024-01-01")
        await until(lambda: "joined" in events[-1].values and len(events) > n)
        assert events[-1].values == {
            "q": "b",
            "role": "user",
            "joined": ui.DateRange(dt.date(2024, 1, 1), None),
        }
        await until(lambda: drive_rows(s, table.id, ["Bea"]))
        # Clear resets every input on the page and sends one empty snapshot
        await drive(s, "click", id=panel.clear_button.id)
        await until(lambda: events[-1].values == {})
        assert set(events[-1].changed) == {"q", "role", "joined"}
        await until(lambda: drive_rows(s, table.id, ["Ada", "Bob", "Bea", "Cy"]))
        assert await drive(s, "value", id=q.id) == "" and await drive(s, "value", id=start.id) == ""
        # the page cannot forge a panel event
        await drive(s, "emitCustom", id=panel.id, name="change", data={"values": {"role": "root"}})
        await asyncio.sleep(0.3)
        assert events[-1].values == {}
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def drive_rows(s: WindowSession, table_id: str, names: list[str]) -> bool:
    cells = await drive(
        s, "selector", selector=f'[data-ui-id="{table_id}"] tbody tr td:nth-child(2)'
    )
    return cells == names


async def test_refresh_with_fewer_pages_moves_to_the_last_page_not_an_empty_one(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """A filter kept in Python (``refresh()``) can shrink the total under the
    current page; the table must not stay on a page past the end (found by the
    workspace customers app)."""
    app = make_app(sandbox, runtime_bin, "Tables P06 refresh")
    count = {"n": 100}

    def provider(q: ui.TableQuery) -> ui.TablePage:
        ids = range(count["n"])[q.offset : q.offset + q.limit]
        return ui.TablePage(rows=[{"id": i, "name": f"r{i}"} for i in ids], total=count["n"])

    with app.page("/"):
        table = ui.DataTable(columns=COLUMNS[:2], provider=provider, page_size=10)
    s = await mount(app)
    try:
        await drive(s, "waitRowKey", id=table.id, key=0)
        await drive(s, "clickPage", id=table.id, page=5)
        await drive(s, "waitRowKey", id=table.id, key=40)
        count["n"] = 15  # two pages now
        table.refresh()
        await drive(s, "waitRowKey", id=table.id, key=10)
        keys = [int(k) for k in await drive(s, "visibleRowKeys", id=table.id)]
        assert keys == list(range(10, 15)), keys
    finally:
        await app.shutdown()


async def test_footer_counts_one_row_in_the_singular(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P10 clean-room finding: the footer read "1 rows"."""
    app = make_app(sandbox, runtime_bin, "Tables footer")
    with app.page("/"), ui.Stack():
        one = ui.DataTable(columns=COLUMNS[:2], rows=[{"id": 1, "name": "a"}], row_key="id")
        two = ui.DataTable(
            columns=COLUMNS[:2], rows=[{"id": 1, "name": "a"}, {"id": 2, "name": "b"}], row_key="id"
        )
    s = await mount(app)
    try:
        for table, text in ((one, "1 row"), (two, "2 rows")):
            sel = f'[data-ui-id="{table.id}"] [data-ui-total]'
            await drive(s, "waitSelector", selector=sel, text=text)  # exact text
    finally:
        await app.shutdown()

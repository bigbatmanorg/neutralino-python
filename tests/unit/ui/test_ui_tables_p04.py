"""P04.02 DataTable specs and validation (no runtime)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.execution import ExecutionEngine
from neutralino.ui._bases import _parse_query  # pyright: ignore[reportPrivateUsage]


@dataclass
class FakeCore:
    engine: ExecutionEngine
    limits: ui.UiLimits = field(default_factory=ui.UiLimits)


@dataclass
class FakeWindow:
    core: FakeCore


@pytest.fixture
async def window() -> AsyncIterator[FakeWindow]:
    engine = ExecutionEngine()
    yield FakeWindow(FakeCore(engine))
    await engine.shutdown(grace=0.1)


COLS = [
    ui.Column("id", "ID", kind="number", sortable=True),
    ui.Column("name", "Name", editable=True, filter="text"),
    ui.Column("role", kind="badge", filter="select", options=["admin", "user"]),
    ui.Column("active", kind="boolean", editable=True),
    ui.Column("born", kind="date", editable=True),
]


def make(**kw: Any) -> ui.DataTable:
    return ui.DataTable(
        columns=COLS,
        row_actions=[ui.RowAction("delete", "Delete", color="red", confirm="Delete {name}?")],
        selection="multiple",
        **kw,
    )


def test_columns_and_actions_serialise_to_allowlisted_json() -> None:
    t = make()
    cols = t.to_node()["props"]["columns"]
    assert cols[0] == {"key": "id", "title": "ID", "kind": "number", "sortable": True}
    assert cols[2] == {
        "key": "role",
        "kind": "badge",
        "filter": "select",
        "options": ["admin", "user"],
    }
    assert t.to_node()["props"]["rowActions"] == [
        {"action": "delete", "label": "Delete", "color": "red", "confirm": "Delete {name}?"}
    ]
    assert ui.Column("x").to_json() == {"key": "x"}
    assert ui.RowAction("go").to_json() == {"action": "go"}
    # mappings are accepted and validated the same way
    t.columns = [{"key": "a", "title": "A", "sortable": True}]
    assert t.columns == [{"key": "a", "title": "A", "sortable": True}]
    json.dumps(t.to_node())


@pytest.mark.parametrize(
    "columns",
    [
        "id",
        [{"key": "a", "render": "x => x"}],
        [{"key": "a b"}],
        [{"key": "a"}, {"key": "a"}],
        [{"key": "a", "kind": "html"}],
        [{"key": "a", "filter": "regex"}],
        [{"key": "a", "filter": "select"}],
        [{"key": "a", "sortable": "yes"}],
        [{"key": "a", "width": True}],
        [{"key": "a", "align": "justify"}],
        [{"key": "a", "title": "x" * 201}],
        [{"key": f"c{i}"} for i in range(65)],
        [42],
    ],
)
def test_bad_columns_rejected(columns: Any) -> None:
    with pytest.raises(ValidationError):
        ui.DataTable(columns=columns)


@pytest.mark.parametrize(
    "actions",
    [
        [{"action": "Delete"}],
        [{"action": "del", "onClick": "alert(1)"}],
        [{"action": "a"}, {"action": "a"}],
        [{"action": "a", "variant": "neon"}],
        [{"action": "a", "confirm": 5}],
        "delete",
    ],
)
def test_bad_row_actions_rejected(actions: Any) -> None:
    with pytest.raises(ValidationError):
        ui.DataTable(columns=[{"key": "id"}], row_actions=actions)


def test_query_checked_against_columns() -> None:
    cols = {c["key"]: c for c in make().columns}  # type: ignore[union-attr]
    q = _parse_query({"sort": "id", "filters": {"name": "a", "role": "user"}}, 1000, cols)
    assert q.sort == "id" and q.filters == {"name": "a", "role": "user"}
    for raw in (
        {"sort": "name"},  # not sortable
        {"filters": {"active": "x"}},  # no filter on this column
        {"filters": {"role": "root"}},  # not one of the options
        {"filters": {"name": 5}},
        {"search": "x" * 501},
        {"offset": 2**60},
        {"select": "*"},
    ):
        with pytest.raises(ValidationError):
            _parse_query(raw, 1000, cols)


async def test_provider_stats_and_total_validation(window: FakeWindow) -> None:
    t = make(provider=lambda q: ui.TablePage(rows=[{"id": i} for i in range(q.limit)], total=10))
    res = await t.handle_query({"limit": 5}, window)  # type: ignore[arg-type]
    assert len(res["rows"]) == 5 and t.stats == {"queries": 1, "rows": 5}
    # Regression: the page limit caps the row count, not the keys of a row.
    wide = make(
        provider=lambda q: ui.TablePage(
            rows=[{f"k{j}": j for j in range(7)} | {"id": i} for i in range(20)], total=20
        )
    )
    res = await wide.handle_query({"limit": 5}, window)  # type: ignore[arg-type]
    assert len(res["rows"]) == 5 and len(res["rows"][0]) == 8
    bad = make(provider=lambda q: ui.TablePage(rows=[], total=-1))
    with pytest.raises(ValidationError):
        await bad.handle_query({}, window)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        make(provider="sql")  # type: ignore[arg-type]


def test_events_validated_against_specs() -> None:
    t = make()
    ev = t._on_client_event("row_action", {"action": "delete", "key": 7})  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ev, ui.RowActionEvent) and (ev.action, ev.key) == ("delete", 7)
    ev = t._on_client_event("cell_edit", {"keys": [1], "column": "active", "value": True})  # pyright: ignore[reportPrivateUsage]
    assert isinstance(ev, ui.TableEvent) and ev.value is True
    ev = t._on_client_event("cell_edit", {"keys": [1], "column": "born", "value": "2020-02-29"})  # pyright: ignore[reportPrivateUsage]
    assert ev.value == "2020-02-29"
    ev = t._on_client_event("sort", {"keys": [], "column": "id", "value": "desc"})  # pyright: ignore[reportPrivateUsage]
    assert ev.column == "id"
    ev = t._on_client_event("selection_change", {"keys": ["a", 2]})  # pyright: ignore[reportPrivateUsage]
    assert t.selected_keys == ["a", 2]
    bad = [
        ("row_action", {"action": "drop", "key": 1}),
        ("row_action", {"action": "delete", "key": {"x": 1}}),
        ("cell_edit", {"keys": [1], "column": "id", "value": 3}),  # not editable
        ("cell_edit", {"keys": [1], "column": "active", "value": "yes"}),
        ("cell_edit", {"keys": [1], "column": "born", "value": "2021-02-30"}),
        ("cell_edit", {"keys": [1, 2], "column": "name", "value": "x"}),
        ("sort", {"keys": [], "column": "name", "value": "asc"}),
        ("selection_change", {"keys": [True]}),
        ("selection_change", {"keys": list(range(10_001))}),
        ("row_click", {"keys": [1, 2]}),
    ]
    for name, payload in bad:
        with pytest.raises(ValidationError):
            t._on_client_event(name, payload)  # pyright: ignore[reportPrivateUsage]
    single = ui.DataTable(columns=[{"key": "id"}], selection="single")
    with pytest.raises(ValidationError):
        single._on_client_event("selection_change", {"keys": [1, 2]})  # pyright: ignore[reportPrivateUsage]
    none = ui.DataTable(columns=[{"key": "id"}])
    with pytest.raises(ValidationError):
        none._on_client_event("selection_change", {"keys": [1]})  # pyright: ignore[reportPrivateUsage]


def test_number_cells_typed() -> None:
    t = ui.DataTable(columns=[ui.Column("n", kind="number", editable=True)])
    for raw, want in ((3, 3), ("4", 4), ("2.5", 2.5), (1.5, 1.5)):
        ev = t._on_client_event("cell_edit", {"keys": [1], "column": "n", "value": raw})  # pyright: ignore[reportPrivateUsage]
        assert ev.value == want
    for raw in ("x", True, None):
        with pytest.raises(ValidationError):
            t._on_client_event("cell_edit", {"keys": [1], "column": "n", "value": raw})  # pyright: ignore[reportPrivateUsage]


# ------------------------------------------------- UI-001 (remediation R1.07)
def test_row_action_when_serialises_and_is_validated() -> None:
    t = ui.DataTable(
        columns=[{"key": "id"}],
        rows=[{"id": 1, "is_dir": True}, {"id": 2, "is_dir": False}],
        row_actions=[ui.RowAction("open", "Open", when="is_dir"), ui.RowAction("info")],
    )
    assert t.get_prop("row_actions") == [
        {"action": "open", "label": "Open", "when": "is_dir"},
        {"action": "info"},
    ]
    for bad in ("", "a b", 5):
        with pytest.raises(ValidationError, match="when"):
            ui.DataTable(columns=[{"key": "id"}], row_actions=[{"action": "x", "when": bad}])


def test_row_action_when_is_enforced_for_local_rows() -> None:
    t = ui.DataTable(
        columns=[{"key": "id"}],
        rows=[{"id": 1, "is_dir": True}, {"id": 2, "is_dir": False}],
        row_actions=[ui.RowAction("open", when="is_dir"), ui.RowAction("info")],
    )
    ev = t._on_client_event("row_action", {"action": "open", "key": 1})  # pyright: ignore[reportPrivateUsage]
    assert ev is not None and ev.payload == {"action": "open", "key": 1}
    with pytest.raises(ValidationError, match="not available on this row"):
        t._on_client_event("row_action", {"action": "open", "key": 2})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError, match="not available on this row"):
        t._on_client_event("row_action", {"action": "open", "key": 99})  # pyright: ignore[reportPrivateUsage]
    # actions without `when` are unaffected
    assert t._on_client_event("row_action", {"action": "info", "key": 2}) is not None  # pyright: ignore[reportPrivateUsage]


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ([], True),
        ({}, True),
        ("x", True),
        (0.5, True),
        (True, True),  # JS-truthy
        ("", False),
        (0, False),
        (0.0, False),
        (False, False),
        (None, False),
    ],
)
def test_row_action_when_uses_the_pages_truthiness(value: Any, shown: bool) -> None:
    """Audit R1.12 #2: the page shows the action where JS `Boolean(row[when])`
    holds (an empty list or object counts); Python accepts exactly those rows."""
    t = ui.DataTable(
        columns=[{"key": "id"}],
        rows=[{"id": 1, "tags": value}],
        row_actions=[ui.RowAction("open", when="tags")],
    )
    event = {"action": "open", "key": 1}
    if shown:
        assert t._on_client_event("row_action", event) is not None  # pyright: ignore[reportPrivateUsage]
    else:
        with pytest.raises(ValidationError, match="not available on this row"):
            t._on_client_event("row_action", event)  # pyright: ignore[reportPrivateUsage]


def test_declared_row_actions_without_handler_warn_once(caplog: pytest.LogCaptureFixture) -> None:
    t = ui.DataTable(columns=[{"key": "id"}], rows=[], row_actions=[ui.RowAction("delete")])
    with caplog.at_level("WARNING", logger="neutralino.ui"):
        t.to_node()
        t.to_node()
    msgs = [r.getMessage() for r in caplog.records if "no row_action handler" in r.getMessage()]
    assert len(msgs) == 1 and "['delete']" in msgs[0]
    caplog.clear()
    handled = ui.DataTable(
        columns=[{"key": "id"}],
        rows=[],
        row_actions=[ui.RowAction("delete")],
        on_row_action=lambda ev: None,
    )
    with caplog.at_level("WARNING", logger="neutralino.ui"):
        handled.to_node()
    assert not [r for r in caplog.records if "no row_action handler" in r.getMessage()]

"""P04 seed block ui.FilterPanel: typed filter specs and one snapshot (no runtime)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError

FILTERS = [
    ui.Filter("q", "Search", fields=["name"]),
    ui.Filter("role", "Role", kind="select", options=["admin", "user"]),
    ui.Filter("teams", "Teams", kind="multiselect", options=["core", "web", "ops"]),
    ui.Filter("tags", "Tags", kind="chips", options=[{"value": "vip", "label": "VIP"}, "new"]),
    ui.Filter("joined", "Joined", kind="date_range", advanced=True),
]


class FakeWindow:
    live = True

    def __init__(self) -> None:
        self.events: list[ui.FilterEvent] = []

    def dispatch(self, comp: Any, event: Any) -> None:
        assert comp.handlers(event.name)
        self.events.append(event)


def make(**kw: Any) -> ui.FilterPanel:
    return ui.FilterPanel(FILTERS, **kw)


def test_composes_existing_typed_inputs() -> None:
    p = make()
    assert p.TYPE == "Paper" and p.wire_events() == []
    types = [c.TYPE for c in p.walk()]
    for t in ("SearchInput", "Select", "MultiSelect", "ChipGroup", "Chip", "TextInput"):
        assert t in types
    assert types.count("Collapse") == 1 and p.collapse is not None
    assert p.collapse.expanded is False
    assert isinstance(p.input("q"), ui.SearchInput)
    start, end = p.input("joined")
    assert isinstance(start, ui.TextInput) and isinstance(end, ui.TextInput)
    assert p.collapse in [c for c in p.walk()] and start.parent is not None
    with pytest.raises(ValidationError):
        p.input("nope")


def test_snapshot_is_typed_and_leaves_out_empty_filters() -> None:
    p = make()
    assert p.values == {}
    p.input("q").value = "  ada "
    p.input("role").value = "admin"
    p.input("teams").value = ["web", "core"]
    p.input("tags").value = ["vip"]
    p.input("joined")[0].value = "2024-01-31"
    snap = p.values
    assert snap == {
        "q": "ada",
        "role": "admin",
        "teams": ["web", "core"],
        "tags": ["vip"],
        "joined": ui.DateRange(dt.date(2024, 1, 31), None),
    }
    # a bad date marks the box and drops the range; start after end is an error
    p.input("joined")[1].value = "2024-02-30"
    assert "joined" not in p.values and p.input("joined")[1].error == "Use YYYY-MM-DD"
    p.input("joined")[1].value = "2024-01-01"
    assert "joined" not in p.values and p.input("joined")[1].error
    p.input("joined")[1].value = "2024-03-01"
    assert p.values["joined"] == ui.DateRange(dt.date(2024, 1, 31), dt.date(2024, 3, 1))
    assert p.input("joined")[1].error == ""


def test_initial_value_set_values_and_clear() -> None:
    p = make(value={"role": "user", "joined": (dt.date(2024, 1, 1), None)})
    assert p.values == {"role": "user", "joined": ui.DateRange(dt.date(2024, 1, 1))}
    p.set_values({"tags": ["new"], "joined": ui.DateRange(None, dt.date(2024, 6, 1))})
    assert p.values["tags"] == ["new"] and p.values["joined"].end == dt.date(2024, 6, 1)
    for bad in ({"role": "root"}, {"tags": ["x"]}, {"q": 5}, {"nope": 1}, {"joined": ("x", None)}):
        with pytest.raises(ValidationError):
            p.set_values(bad)
    p.clear_filters()
    assert p.values == {}


def test_change_dispatched_once_per_snapshot_change() -> None:
    seen: list[ui.FilterEvent] = []
    p = make(on_change=seen.append)
    w = FakeWindow()
    p._window = w  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    p.set_values({"role": "admin"})
    p.set_values({"role": "admin"})  # same snapshot: no event
    p.input("q").value = "x"
    p._refresh()  # pyright: ignore[reportPrivateUsage]
    p.clear_filters()
    assert [e.changed for e in w.events] == [("role",), ("q",), ("q", "role")]
    assert w.events[0].values == {"role": "admin"} and w.events[0].previous == {}
    assert w.events[-1].values == {} and w.events[-1].sender is p


def test_page_cannot_send_a_panel_event() -> None:
    p = make()
    with pytest.raises(ValidationError):
        p._on_client_event("change", {"values": {"role": "root"}})  # pyright: ignore[reportPrivateUsage]


def test_matches_rows() -> None:
    p = make()
    rows = [
        {"name": "Ada", "role": "admin", "teams": ["core"], "tags": "vip", "joined": "2024-02-01"},
        {"name": "Bob", "role": "user", "teams": ["web"], "tags": "new", "joined": "2023-05-05"},
        {"name": "Cy", "role": "user", "teams": [], "tags": None, "joined": None},
    ]
    assert len([r for r in rows if p.matches(r)]) == 3
    p.set_values({"q": "BO"})
    assert [r["name"] for r in rows if p.matches(r)] == ["Bob"]
    p.set_values({"q": None, "teams": ["core", "ops"]})
    assert [r["name"] for r in rows if p.matches(r)] == ["Ada"]
    p.set_values({"teams": [], "joined": ("2024-01-01", None)})
    assert [r["name"] for r in rows if p.matches(r)] == ["Ada"]
    assert p.matches(rows[1], {"tags": ["new"], "role": "user"})
    assert ui.DateRange(None, dt.date(2024, 1, 1)).__contains__("bad") is False


@pytest.mark.parametrize(
    "spec",
    [
        {"key": "a b"},
        {"key": "x", "kind": "regex"},
        {"key": "x", "kind": "select"},
        {"key": "x", "kind": "search", "options": ["a"]},
        {"key": "x", "kind": "chips", "options": ["a", "a"]},
        {"key": "x", "kind": "chips", "options": "ab"},
        {"key": "x", "kind": "select", "options": [{"value": "a", "onClick": "1"}]},
        {"key": "x", "label": "l" * 201},
        {"key": "x", "fields": ["a b"]},
        {"key": "x", "kind": "date_range", "fields": ["a"]},
        {"key": "x", "kind": "select", "options": [str(i) for i in range(501)]},
    ],
)
def test_bad_filter_specs_rejected(spec: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ui.FilterPanel([spec])


def test_panel_limits() -> None:
    with pytest.raises(ValidationError):
        ui.FilterPanel([])
    with pytest.raises(ValidationError):
        ui.FilterPanel([ui.Filter("a"), ui.Filter("a")])
    with pytest.raises(ValidationError):
        ui.FilterPanel([ui.Filter(f"f{i}") for i in range(33)])
    # mappings are accepted as specs
    p = ui.FilterPanel([{"key": "s", "kind": "select", "options": ["x"]}])
    assert p.filters[0].option_values == ("x",)

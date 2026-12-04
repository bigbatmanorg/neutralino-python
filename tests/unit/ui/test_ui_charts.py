"""Typed chart validation, streaming history and typed chart events (no runtime)."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Iterator
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._protocol import M_PATCH  # pyright: ignore[reportPrivateUsage]

from .test_ui_session import ENDPOINT, build, ops


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


ROWS = [{"t": "a", "x": 1, "y": 2}, {"t": "b", "x": None, "y": 3}]
SER = [{"name": "x"}, {"name": "y", "color": "teal.6", "label": "Y"}]


def line(**kw: Any) -> ui.LineChart:
    base: dict[str, Any] = {"data": ROWS, "data_key": "t", "series": SER}
    base.update(kw)
    return ui.LineChart(**base)


def test_gaps_none_are_kept_and_series_get_camel_wire_keys() -> None:
    c = ui.AreaChart(
        data=ROWS,
        data_key="t",
        series=[
            {"name": "x", "color": "red", "curve_type": "step", "y_axis_id": "r"},
            {"name": "y", "color": "b"},
        ],
    )
    assert c.get_prop("series")[0] == {  # type: ignore[index]
        "name": "x",
        "color": "red",
        "curveType": "step",
        "yAxisId": "r",
    }
    assert c.data[0]["x"] == 1 and c.data[1]["x"] is None  # type: ignore[index]


@pytest.mark.parametrize("bad", [math.nan, math.inf, "text", True, [1], {"a": 1}])
def test_invalid_series_values_rejected(bad: Any) -> None:
    with pytest.raises(ValidationError):
        line(data=[{"t": "a", "x": bad}])


def test_unknown_key_and_missing_x_key_rejected() -> None:
    with pytest.raises(ValidationError, match="neither data_key nor a declared series"):
        line(data=[{"t": "a", "zzz": 1}])
    with pytest.raises(ValidationError, match="missing the x key"):
        line(data=[{"x": 1}])


@pytest.mark.parametrize(
    "series",
    [
        [{"name": "x", "colour": "red"}],
        [{"name": ""}],
        [{"name": "a.b"}],
        [{"name": "x"}, {"name": "x"}],
        [{"name": "x", "color": "url(javascript:1)"}],
        [{"name": "x", "curve_type": "zigzag"}],
        "x",
    ],
)
def test_invalid_series_rejected(series: Any) -> None:
    with pytest.raises(ValidationError):
        ui.LineChart(data=[], data_key="t", series=series)


def test_update_checks_against_merged_props_and_keeps_old_value_on_error() -> None:
    c = line()
    with pytest.raises(ValidationError):
        c.update(data=[{"t": "a", "nope": 1}])
    assert c.data == ROWS  # type: ignore[comparison-overlap]
    c.update(series=[{"name": "x"}], data=[{"t": "z", "x": 5}])
    with pytest.raises(ValidationError):
        c.update(series=[{"name": "other"}])  # existing rows use key x


def test_composite_needs_series_type_and_area_needs_color() -> None:
    with pytest.raises(ValidationError, match="type"):
        ui.CompositeChart(data=[], data_key="t", series=[{"name": "x"}])
    with pytest.raises(ValidationError, match="color"):
        ui.AreaChart(data=[], data_key="t", series=[{"name": "x"}])
    ui.CompositeChart(
        data=ROWS,
        data_key="t",
        series=[{"name": "x", "type": "bar"}, {"name": "y", "type": "line"}],
    )


def test_reference_lines_typed() -> None:
    c = line(
        reference_lines=[{"y": 3, "label": "limit", "color": "red.5", "stroke_dasharray": "4 4"}]
    )
    assert c.get_prop("reference_lines") == [
        {"y": 3, "label": "limit", "color": "red.5", "strokeDasharray": "4 4"}
    ]
    for bad in ([{"label": "none"}], [{"x": 1, "y": 2}], [{"y": 1, "js": "x"}], [{"y": math.nan}]):
        with pytest.raises(ValidationError):
            line(reference_lines=bad)


def test_candlestick_ohlc_consistency_and_gaps() -> None:
    ok = [
        {"t": "1", "open": 1, "high": 3, "low": 0, "close": 2},
        {"t": "2", "open": None, "high": None, "low": None, "close": None},
    ]
    ui.CandlestickChart(data=ok, data_key="t")
    with pytest.raises(ValidationError, match="OHLC"):
        ui.CandlestickChart(
            data=[{"t": "1", "open": 1, "high": 0, "low": 0, "close": 2}], data_key="t"
        )
    with pytest.raises(ValidationError):
        ui.CandlestickChart(
            data=[{"t": "1", "open": 1, "high": 3, "low": 0, "close": math.nan}], data_key="t"
        )


def test_bubble_scatter_radar_radial_shapes() -> None:
    dk = {"x": "x", "y": "y", "z": "z"}
    ui.BubbleChart(data=[{"x": 1, "y": 2, "z": 3}], data_key=dk, range=[10, 50])
    with pytest.raises(ValidationError):
        ui.BubbleChart(data=[{"x": 1, "y": 2}], data_key=dk, range=[10, 50])
    with pytest.raises(ValidationError):
        ui.BubbleChart(data=[], data_key={"x": "x", "y": "y"}, range=[10, 50])
    with pytest.raises(ValidationError):
        ui.BubbleChart(data=[], data_key=dk, range=[50, 10])
    ui.ScatterChart(
        data=[{"name": "g", "color": "blue", "data": [{"a": 1, "b": 2}]}],
        data_key={"x": "a", "y": "b"},
    )
    with pytest.raises(ValidationError):
        ui.ScatterChart(
            data=[{"name": "g", "color": "blue", "data": [{"a": 1, "b": None}]}],
            data_key={"x": "a", "y": "b"},
        )
    ui.RadarChart(data=[{"k": "A", "s": 3}], data_key="k", series=[{"name": "s", "color": "blue"}])
    with pytest.raises(ValidationError):
        ui.RadarChart(
            data=[{"k": "A", "s": 3}],
            data_key="k",
            series=[{"name": "s", "color": "b", "opacity": 2}],
        )
    ui.RadialBarChart(data=[{"name": "a", "v": 3, "color": "red"}], data_key="v")
    with pytest.raises(ValidationError):
        ui.RadialBarChart(data=[{"name": "a", "v": -math.inf}], data_key="v")


def test_cell_charts() -> None:
    ui.PieChart(data=[{"name": "a", "value": 1, "color": "red"}])
    ui.BarsList(data=[{"name": "a", "value": 1}, {"name": "a", "value": 2, "variant": "light"}])
    for bad in (
        [{"name": "a", "value": -1, "color": "red"}],
        [{"name": "a", "value": 1}],  # color required
        [{"name": "a", "value": math.nan, "color": "red"}],
        [{"name": "a", "value": 1, "color": "red"}, {"name": "a", "value": 1, "color": "red"}],
        [{"name": "a", "value": 1, "color": "red", "onClick": "x"}],
    ):
        with pytest.raises(ValidationError):
            ui.DonutChart(data=bad)


def test_heatmap_matrix_tree_sankey_gauge_bullet() -> None:
    ui.Heatmap(data={"2025-01-01": 2}, start_date="2025-01-01", end_date="2025-03-01")
    for bad in (
        {"2025-13-01": 1},
        {"01/02/2025": 1},
        {"2025-01-01": math.nan},
        {"2025-01-01": None},
    ):
        with pytest.raises(ValidationError):
            ui.Heatmap(data=bad)
    with pytest.raises(ValidationError):
        ui.Heatmap(data={}, start_date="2025-03-01", end_date="2025-01-01")
    ui.MatrixChart(data=[{"x": "a", "y": "b", "value": None}], x_labels=["a"], y_labels=["b"])
    with pytest.raises(ValidationError, match="x_labels"):
        ui.MatrixChart(data=[{"x": "z", "y": "b", "value": 1}], x_labels=["a"])
    ui.Treemap(data=[{"name": "r", "children": [{"name": "l", "value": 2}]}])
    with pytest.raises(ValidationError, match="leaf"):
        ui.SunburstChart(data=[{"name": "r"}])
    deep: dict[str, Any] = {"name": "x", "value": 1}
    for _ in range(10):
        deep = {"name": "x", "children": [deep]}
    with pytest.raises(ValidationError, match="deeper"):
        ui.Treemap(data=[deep])
    ui.SankeyChart(
        data={
            "nodes": [{"name": "a"}, {"name": "b"}],
            "links": [{"source": 0, "target": 1, "value": 1}],
        }
    )
    with pytest.raises(ValidationError, match="index"):
        ui.SankeyChart(
            data={"nodes": [{"name": "a"}], "links": [{"source": 0, "target": 3, "value": 1}]}
        )
    ui.GaugeChart(
        value=3,
        min=0,
        max=10,
        sections=[{"value": 5, "color": "red"}, {"value": 10, "color": "green"}],
    )
    with pytest.raises(ValidationError):
        ui.GaugeChart(value=3, min=5, max=1)
    with pytest.raises(ValidationError, match="increasing"):
        ui.BulletChart(value=1, ranges=[{"value": 5, "color": "r"}, {"value": 4, "color": "g"}])
    with pytest.raises(ValidationError):
        ui.GaugeChart(value=math.nan)


def test_value_format_allowlist() -> None:
    line(value_format="bytes")
    with pytest.raises(ValidationError):
        line(value_format="(v) => v")


def test_sparkline_values_and_gaps() -> None:
    s = ui.Sparkline(data=[1, None, 3.5])
    s.append(4, None)
    assert s.data == [1, None, 3.5, 4, None]  # type: ignore[comparison-overlap]
    for bad in ([1, math.nan], ["1"], [True], [[1]]):
        with pytest.raises(ValidationError):
            ui.Sparkline(data=bad)
    with pytest.raises(ValidationError):
        s.append(math.inf)
    assert len(s.data) == 5  # type: ignore[arg-type]


# ----------------------------------------------------------------- streams
def test_streaming_is_bounded_and_batched(
    loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = build()
    with b.app.page("/c"):
        charts = [
            line(data=[], max_points=50),
            ui.AreaChart(
                data=[], data_key="t", series=[{"name": "x", "color": "red"}], max_points=50
            ),
            ui.BarChart(data=[], data_key="t", series=[{"name": "x"}], max_points=50),
            ui.CompositeChart(
                data=[], data_key="t", series=[{"name": "x", "type": "line"}], max_points=50
            ),
            ui.CandlestickChart(data=[], data_key="t", max_points=50),
            ui.Sparkline(data=[], max_points=50),
        ]
    b.session.navigate("/c")
    monkeypatch.setattr(b.session, "_kick", lambda: None)
    b.session.mount(ENDPOINT, "p", loop)  # type: ignore[arg-type]
    ops(b)
    for i in range(5000):
        for c in charts:
            if isinstance(c, ui.Sparkline):
                c.append(None if i % 7 == 0 else float(i))
            elif isinstance(c, ui.CandlestickChart):
                c.append({"t": i, "open": 1, "high": 3, "low": 0, "close": 2})
            elif isinstance(c, (ui.LineChart,)):
                c.append({"t": i, "x": None if i % 5 == 0 else i, "y": 1})
            else:
                c.append({"t": i, "x": None if i % 5 == 0 else i})
    sent = ops(b)
    assert len(sent) == len(charts)  # one coalesced append op per chart, not 5000
    for op in sent:
        assert op["op"] == "append" and len(op["items"]) <= 50 and op["max"] == 50
    for c in charts:
        assert len(c.get_prop("data")) == 50
    assert sum(len(str(o)) for o in sent) < 100_000
    assert M_PATCH  # patch channel constant is the same one the session uses


def test_non_streaming_charts_reject_append_and_bad_append_changes_nothing() -> None:
    p = ui.PieChart(data=[{"name": "a", "value": 1, "color": "red"}])
    with pytest.raises(ValidationError, match="does not stream"):
        p.append({"name": "b"})
    c = line(data=[])
    c.append({"t": 1, "x": 1})
    with pytest.raises(ValidationError):
        c.append({"t": 2, "x": 2}, {"t": 3, "x": math.nan})
    with pytest.raises(ValidationError):
        c.append({"t": 2, "bogus": 2})
    assert c.data == [{"t": 1, "x": 1}]  # type: ignore[comparison-overlap]


# ------------------------------------------------------------------ events
def test_chart_events_are_typed_and_resolved_from_python_data() -> None:
    c = line()
    ev = c._on_client_event("point_click", {"index": 1})  # pyright: ignore[reportPrivateUsage]
    assert ev is not None and ev.payload == {"index": 1, "row": ROWS[1], "label": "b"}
    for bad in ({"index": 2}, {"index": -1}, {"index": True}, {"index": "1"}, {}):
        with pytest.raises(ValidationError):
            c._on_client_event("point_click", bad)  # pyright: ignore[reportPrivateUsage]
    lg = c._on_client_event("legend_click", {"series": "y"})  # pyright: ignore[reportPrivateUsage]
    assert lg is not None and lg.payload == {"series": "y"}
    with pytest.raises(ValidationError):
        c._on_client_event("legend_click", {"series": "nope"})  # pyright: ignore[reportPrivateUsage]
    pie = ui.PieChart(data=[{"name": "a", "value": 1, "color": "red"}])
    ev = pie._on_client_event("slice_click", {"index": 0})  # pyright: ignore[reportPrivateUsage]
    assert ev is not None and ev.payload["name"] == "a"

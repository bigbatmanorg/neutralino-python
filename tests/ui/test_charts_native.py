"""Real-runtime behaviour of the chart family (P04.03): every chart type renders
real SVG/DOM with the expected series count, Python data updates reach the page,
a high-rate stream stays bounded and batched (with None gaps), and typed chart
events reach Python."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

ROWS = [{"t": f"d{i}", "a": i, "b": None if i == 2 else i * 2} for i in range(6)]
SERIES = [{"name": "a", "color": "blue.6"}, {"name": "b", "color": "teal.6"}]
CELLS = [
    {"name": "a", "value": 4, "color": "blue.6"},
    {"name": "b", "value": 6, "color": "teal.6"},
]
TREE = [
    {
        "name": "x",
        "color": "blue.6",
        "children": [{"name": "x1", "value": 3}, {"name": "x2", "value": 5}],
    },
    {"name": "y", "value": 4, "color": "teal.6"},
]


def _app(title: str, runtime_bin: Path, sandbox: native.Sandbox) -> ui.AsyncApplication:
    app = ui.AsyncApplication(title=title, runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    return app


async def _ready(app: ui.AsyncApplication) -> Any:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    return s


def _n(c: ui.Component, selector: str) -> str:
    return f'[data-ui-id="{c.id}"] {selector}'


async def count(s: Any, c: ui.Component, selector: str) -> int:
    return int(await drive(s, "count", selector=_n(c, selector)))


async def becomes_count(
    s: Any, c: ui.Component, selector: str, want: int, timeout: float = 15
) -> None:
    async def ok() -> bool:
        return await count(s, c, selector) == want

    try:
        await until(ok, timeout=timeout)
    except TimeoutError:
        raise AssertionError(
            f"{c.TYPE} {selector}: {await count(s, c, selector)} != {want}"
        ) from None


async def test_every_chart_type_renders_and_python_updates_reach_the_page(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app("charts render", runtime_bin, sandbox)
    cs: dict[str, ui.Component] = {}
    with app.page("/"), ui.Stack():
        cs["line"] = ui.LineChart(data=ROWS, data_key="t", series=SERIES, with_legend=True)
        cs["area"] = ui.AreaChart(data=ROWS, data_key="t", series=SERIES, type="stacked")
        cs["bar"] = ui.BarChart(data=ROWS, data_key="t", series=SERIES)
        cs["comp"] = ui.CompositeChart(
            data=ROWS,
            data_key="t",
            series=[{"name": "a", "type": "bar"}, {"name": "b", "type": "line"}],
        )
        cs["candle"] = ui.CandlestickChart(
            data=[
                {"t": "1", "open": 1, "high": 3, "low": 0, "close": 2},
                {"t": "2", "open": 2, "high": 4, "low": 1, "close": 1},
                {"t": "3", "open": None, "high": None, "low": None, "close": None},
            ],
            data_key="t",
        )
        cs["spark"] = ui.Sparkline(
            data=[1, 2, None, 4, 3], trend_colors={"positive": "teal", "negative": "red"}
        )
        cs["scatter"] = ui.ScatterChart(
            data=[{"name": "g", "color": "blue", "data": [{"x": 1, "y": 2}, {"x": 2, "y": 4}]}],
            data_key={"x": "x", "y": "y"},
        )
        cs["bubble"] = ui.BubbleChart(
            data=[{"x": 1, "y": 2, "z": 3}, {"x": 2, "y": 4, "z": 9}],
            data_key={"x": "x", "y": "y", "z": "z"},
            range=[10, 40],
        )
        cs["radar"] = ui.RadarChart(
            data=[{"k": "A", "s": 1}, {"k": "B", "s": 3}, {"k": "C", "s": None}],
            data_key="k",
            series=[{"name": "s", "color": "blue"}],
        )
        cs["pie"] = ui.PieChart(data=[*CELLS, {"name": "zero", "value": 0, "color": "red"}])
        cs["donut"] = ui.DonutChart(data=CELLS, chart_label="T", value_format="integer")
        cs["funnel"] = ui.FunnelChart(data=CELLS)
        cs["radial"] = ui.RadialBarChart(data=CELLS, data_key="value")
        cs["heat"] = ui.Heatmap(
            data={"2025-01-02": 3, "2025-01-05": 7},
            start_date="2025-01-01",
            end_date="2025-01-31",
            with_legend=True,
        )
        cs["matrix"] = ui.MatrixChart(
            data=[{"x": "a", "y": "p", "value": 1}, {"x": "b", "y": "p", "value": None}]
        )
        cs["bars"] = ui.BarsList(
            data=[{"name": "a", "value": 5}, {"name": "b", "value": 3}],
            value_format="percent_value",
        )
        cs["tree"] = ui.Treemap(data=TREE)
        cs["sun"] = ui.SunburstChart(data=TREE)
        cs["sankey"] = ui.SankeyChart(
            data={
                "nodes": [{"name": "a"}, {"name": "b"}, {"name": "c"}],
                "links": [
                    {"source": 0, "target": 1, "value": 3},
                    {"source": 0, "target": 2, "value": 2},
                ],
            }
        )
        cs["bullet"] = ui.BulletChart(
            value=65,
            target=80,
            ranges=[{"value": 50, "color": "red.3"}, {"value": 100, "color": "green.3"}],
        )
        cs["gauge"] = ui.GaugeChart(value=42, target=80)
        cs["waffle"] = ui.WaffleChart(data=CELLS)
        # gaps and degenerate data must render without errors
        cs["all_none"] = ui.LineChart(
            data=[{"t": "a", "a": None}, {"t": "b", "a": None}],
            data_key="t",
            series=[{"name": "a"}],
        )
        cs["empty_bar"] = ui.BarChart(data=[], data_key="t", series=[{"name": "a"}])
        cs["empty_spark"] = ui.Sparkline(data=[])
    s = await _ready(app)
    try:
        expect: list[tuple[str, str, int]] = [
            ("line", ".recharts-line-curve", 2),  # one path per series, gap kept inside
            ("area", ".recharts-area-curve", 2),
            ("bar", ".recharts-bar", 2),
            ("bar", ".recharts-bar-rectangle", 11),  # 12 values, the None gap draws no bar
            ("comp", ".recharts-bar", 1),
            ("comp", ".recharts-line-curve", 1),
            ("candle", ".recharts-bar-rectangle", 2),  # the all-None candle is a gap
            ("spark", ".recharts-area-curve", 1),
            ("scatter", ".recharts-scatter-symbol", 2),
            ("bubble", ".recharts-scatter-symbol", 2),
            ("radar", ".recharts-radar-polygon", 1),
            ("pie", ".recharts-pie-sector", 3),
            ("donut", ".recharts-pie-sector", 2),
            ("funnel", ".recharts-funnel-trapezoid", 2),
            ("radial", ".recharts-radial-bar-sector", 2),
            ("matrix", "rect", 2),
            ("bars", ".mantine-BarsList-bar", 2),
            ("tree", ".recharts-treemap-depth-1", 2),
            ("sun", ".recharts-sector", 4),
            ("waffle", "rect", 100),
            ("all_none", ".recharts-surface", 1),
            ("empty_bar", ".recharts-surface", 1),
            ("empty_spark", ".recharts-surface", 1),
        ]
        for name, selector, want in expect:
            await becomes_count(s, cs[name], selector, want)
        # root-svg charts: the data-ui-id sits on the <svg> itself
        assert (
            int(await drive(s, "count", selector=f'svg[data-ui-id="{cs["gauge"].id}"] path')) == 2
        )
        assert (
            int(await drive(s, "count", selector=f'svg[data-ui-id="{cs["heat"].id}"] rect')) >= 31
        )
        await becomes_count(s, cs["sankey"], ".recharts-sankey-links path", 2)
        await becomes_count(s, cs["sankey"], ".recharts-sankey-nodes rect", 3)
        assert "T" in (await drive(s, "text", id=cs["donut"].id))  # centre label
        assert "5%" in (await drive(s, "text", id=cs["bars"].id))  # typed value_format
        assert int(await drive(s, "count", selector=f'[data-ui-id="{cs["bullet"].id}"] div')) > 3

        # ---- Python updates reach the page
        line, pie, gauge, bars = cs["line"], cs["pie"], cs["gauge"], cs["bars"]
        assert isinstance(line, ui.LineChart) and isinstance(pie, ui.PieChart)
        line.update(
            series=[{"name": "a", "color": "red.6"}], data=[{"t": "q", "a": 1}, {"t": "r", "a": 3}]
        )
        await becomes_count(s, line, ".recharts-line-curve", 1)
        pie.update(data=CELLS)
        await becomes_count(s, pie, ".recharts-pie-sector", 2)
        before = await drive(
            s, "selAttr", selector=f'svg[data-ui-id="{gauge.id}"] path:nth-of-type(2)', name="d"
        )
        assert isinstance(gauge, ui.GaugeChart)
        gauge.value = 90

        async def moved() -> bool:
            now = await drive(
                s, "selAttr", selector=f'svg[data-ui-id="{gauge.id}"] path:nth-of-type(2)', name="d"
            )
            return now != before

        await until(moved)
        assert isinstance(bars, ui.BarsList)
        bars.data = [{"name": "only", "value": 1}]
        await becomes_count(s, bars, ".mantine-BarsList-bar", 1)
        st = await drive(s, "state")
        assert st["errors"] == []
        assert (await drive(s, "smoke", ids=[c.id for c in cs.values()]))["uiErrors"] == []
    finally:
        await app.shutdown()


async def test_high_rate_streams_stay_bounded_and_batched_with_gaps(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app("charts stream", runtime_bin, sandbox)
    cap = 100
    with app.page("/"), ui.Stack():
        line = ui.LineChart(
            data=[], data_key="t", series=[{"name": "v"}, {"name": "w"}], max_points=cap
        )
        area = ui.AreaChart(
            data=[], data_key="t", series=[{"name": "v", "color": "red"}], max_points=cap
        )
        bar = ui.BarChart(data=[], data_key="t", series=[{"name": "v"}], max_points=cap)
        comp = ui.CompositeChart(
            data=[], data_key="t", series=[{"name": "v", "type": "line"}], max_points=cap
        )
        candle = ui.CandlestickChart(data=[], data_key="t", max_points=cap)
        spark = ui.Sparkline(data=[], max_points=cap)
    s = await _ready(app)
    try:
        before = dict(s.stats)
        n = 5000

        def produce() -> None:
            for i in range(n):
                gap = i % 7 == 0
                v = None if gap else float(i % 50)
                line.append({"t": i, "v": v, "w": float(i)})
                area.append({"t": i, "v": v})
                bar.append({"t": i, "v": v})
                comp.append({"t": i, "v": v})
                candle.append({"t": i, "open": 1, "high": 3, "low": 0, "close": 2})
                spark.append(v)

        th = threading.Thread(target=produce)
        th.start()
        await asyncio.to_thread(th.join)
        await s.drain(30)
        for c in (line, area, bar, comp, candle, spark):
            assert len(c.get_prop("data")) == cap  # bounded in Python
            page = await drive(s, "propOf", id=c.id, prop="data")
            assert len(page) == cap  # and in the page
        assert line.get_prop("data")[-1]["t"] == n - 1  # newest kept
        patches = s.stats["patches"] - before["patches"]
        assert patches < 300, patches  # 6 x 5000 appends coalesce into batches
        assert s.stats["ops"] - before["ops"] < 3000
        await becomes_count(s, line, ".recharts-line-curve", 2)
        await becomes_count(
            s,
            bar,
            ".recharts-bar-rectangle",
            sum(1 for r in bar.get_prop("data") if r["v"] is not None),
        )
        await becomes_count(s, spark, ".recharts-area-curve", 1)
        st = await drive(s, "state")
        assert st["errors"] == []
        assert st["domNodes"] < 20_000  # the DOM does not grow with the stream
    finally:
        await app.shutdown()


async def test_chart_events_reach_python_typed(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = _app("charts events", runtime_bin, sandbox)
    got: dict[str, list[Any]] = {
        "point": [],
        "legend": [],
        "bar": [],
        "slice": [],
        "bars": [],
        "radar": [],
    }
    with app.page("/"), ui.Stack():
        line = ui.LineChart(
            data=ROWS,
            data_key="t",
            series=SERIES,
            with_legend=True,
            on_point_click=lambda e: got["point"].append(e.payload),
            on_legend_click=lambda e: got["legend"].append(e.payload),
        )
        bar = ui.BarChart(
            data=ROWS,
            data_key="t",
            series=SERIES,
            on_point_click=lambda e: got["bar"].append(e.payload),
        )
        pie = ui.PieChart(
            data=CELLS, with_legend=True, on_slice_click=lambda e: got["slice"].append(e.payload)
        )
        bars = ui.BarsList(
            data=[{"name": "a", "value": 5}, {"name": "b", "value": 3}],
            on_bar_click=lambda e: got["bars"].append(e.payload),
        )
        radar = ui.RadarChart(
            data=[{"k": "A", "s": 1}, {"k": "B", "s": 3}, {"k": "C", "s": 2}],
            data_key="k",
            series=[{"name": "s", "color": "blue"}],
            with_legend=True,
            on_legend_click=lambda e: got["radar"].append(e.payload),
        )
    s = await _ready(app)
    try:
        await becomes_count(s, line, ".recharts-line-curve", 2)
        await becomes_count(s, bar, ".recharts-bar", 2)
        await drive(s, "charts_click_at", id=line.id, fx=0.5, fy=0.4)
        await until(lambda: got["point"])
        p = got["point"][0]
        assert set(p) == {"index", "row", "label"} and 0 <= p["index"] < len(ROWS)
        assert (
            p["row"] == ROWS[p["index"]] and p["label"] == ROWS[p["index"]]["t"]
        )  # from Python's own data
        await drive(s, "charts_click_at", id=bar.id, fx=0.2, fy=0.5)
        await until(lambda: got["bar"])
        assert got["bar"][0]["row"] == ROWS[got["bar"][0]["index"]]
        await drive(
            s,
            "charts_dispatch_click",
            id=line.id,
            selector=".mantine-ChartLegend-legendItem",
            index=1,
        )
        await until(lambda: got["legend"])
        assert got["legend"][0] == {"series": "b"}
        await drive(s, "charts_dispatch_click", id=pie.id, selector=".recharts-pie-sector", index=1)
        await until(lambda: got["slice"])
        assert got["slice"][0]["name"] == "b" and got["slice"][0]["index"] == 1
        await drive(
            s, "charts_dispatch_click", id=bars.id, selector=".mantine-BarsList-barLabel", index=1
        )
        await until(lambda: got["bars"])
        assert got["bars"][0] == {"index": 1, "row": {"name": "b", "value": 3}, "name": "b"}
        await drive(
            s,
            "charts_dispatch_click",
            id=radar.id,
            selector=".recharts-legend-item, .mantine-ChartLegend-legendItem",
            index=0,
        )
        await until(lambda: got["radar"])
        assert got["radar"][0] == {"series": "s"}
        # a forged index never reaches a handler
        n = len(got["point"])
        await drive(s, "emitChart", id=line.id, name="point_click", payload={"index": 99})
        await asyncio.sleep(0.5)
        assert len(got["point"]) == n
        assert (await drive(s, "state"))["errors"] == []
    finally:
        await app.shutdown()

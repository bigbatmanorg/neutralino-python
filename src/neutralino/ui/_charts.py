"""Typed validation of chart configuration and data (P04.03).

Everything that reaches the page is checked here first: series specs, data
rows (finite numbers or ``None`` for gaps), data keys that must match the
declared series, typed reference lines, tree/graph data, ISO dates. Nothing is
a callback; value formatting uses the ``value_format`` allowlist.
"""

from __future__ import annotations

import datetime
import math
import re
from collections.abc import Callable, Mapping, Sequence
from typing import Any, cast

from ..errors import ValidationError

CARTESIAN = frozenset({"LineChart", "AreaChart", "BarChart", "CompositeChart"})
# Components whose ``data`` is an append-only history (time-series like).
STREAMING = frozenset(
    {
        "LineChart",
        "AreaChart",
        "BarChart",
        "CompositeChart",
        "CandlestickChart",
        "Sparkline",
        "BubbleChart",
    }
)
VALUE_FORMATS = (
    "default",
    "integer",
    "one_decimal",
    "two_decimals",
    "percent",
    "percent_value",
    "compact",
    "bytes",
    "usd",
    "eur",
)
CURVES = ("bump", "linear", "natural", "monotone", "step", "stepBefore", "stepAfter")
MAX_ROWS = 100_000
MAX_NODES = 5_000

_COLOR_RE = re.compile(r"^[A-Za-z0-9#.,%()\s/_-]{1,64}$")
_CAMEL = {
    "y_axis_id": "yAxisId",
    "stroke_dasharray": "strokeDasharray",
    "curve_type": "curveType",
    "stack_id": "stackId",
    "stroke_color": "strokeColor",
    "text_color": "textColor",
}


# ---------------------------------------------------------------- primitives
def _num(v: Any, path: str) -> float | int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValidationError(f"{path}: expected a number, got {type(v).__name__}")
    if isinstance(v, float) and not math.isfinite(v):
        raise ValidationError(f"{path}: NaN/Infinity is not allowed")
    return v


def _num_or_none(v: Any, path: str) -> float | int | None:
    return None if v is None else _num(v, path)


def _str(v: Any, path: str, *, max_len: int = 200) -> str:
    if not isinstance(v, str):
        raise ValidationError(f"{path}: expected str, got {type(v).__name__}")
    if len(v) > max_len:
        raise ValidationError(f"{path}: longer than {max_len} characters")
    return v


def _color(v: Any, path: str) -> str:
    s = _str(v, path, max_len=64)
    if not _COLOR_RE.fullmatch(s) or "url(" in s.lower() or "expression(" in s.lower():
        raise ValidationError(f"{path}: not a valid color (theme color name or CSS color)")
    return s


def _mapping(v: Any, path: str) -> Mapping[str, Any]:
    if not isinstance(v, Mapping):
        raise ValidationError(f"{path}: expected a mapping, got {type(v).__name__}")
    return cast("Mapping[str, Any]", v)


def _seq(v: Any, path: str, *, max_len: int = MAX_ROWS) -> Sequence[Any]:
    if isinstance(v, (str, Mapping)) or not isinstance(v, Sequence):
        raise ValidationError(f"{path}: expected a list")
    s = cast("Sequence[Any]", v)
    if len(s) > max_len:
        raise ValidationError(f"{path}: more than {max_len} items")
    return s


def _keys(m: Mapping[str, Any], allowed: Sequence[str], path: str) -> None:
    extra = [k for k in m if k not in allowed]
    if extra:
        raise ValidationError(f"{path}: unknown keys {sorted(extra)}; allowed: {sorted(allowed)}")


def _camel_dict(m: Mapping[str, Any]) -> dict[str, Any]:
    return {_CAMEL.get(k, k): v for k, v in m.items()}


def _opt_scalar(v: Any, path: str) -> str | float | int:
    if isinstance(v, str):
        return _str(v, path, max_len=64)
    return _num(v, path)


def _enum(v: Any, values: Sequence[str], path: str) -> str:
    if v not in values:
        raise ValidationError(f"{path}: {v!r} is not one of {list(values)}")
    return cast("str", v)


# -------------------------------------------------------------------- series
_SERIES_KEYS: dict[str, tuple[str, ...]] = {
    "LineChart": ("name", "color", "label", "y_axis_id", "stroke_dasharray", "curve_type"),
    "AreaChart": ("name", "color", "label", "y_axis_id", "stroke_dasharray", "curve_type"),
    "BarChart": ("name", "color", "label", "y_axis_id", "stack_id"),
    "CompositeChart": ("name", "color", "label", "y_axis_id", "stroke_dasharray", "type"),
    "RadarChart": ("name", "color", "label", "stroke_color", "opacity"),
}


def check_series(ctype: str, value: Any) -> list[dict[str, Any]]:
    keys = _SERIES_KEYS[ctype]
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, raw in enumerate(_seq(value, "series", max_len=64)):
        p = f"series[{i}]"
        m = _mapping(raw, p)
        # accept camelCase spellings that the wire uses
        snake = {_snake(k): v for k, v in m.items()}
        _keys(snake, keys, p)
        name = _str(snake.get("name"), f"{p}.name", max_len=100)
        if not name or "." in name:
            raise ValidationError(f"{p}.name: must be a non-empty key without '.'")
        if name in seen:
            raise ValidationError(f"{p}.name: duplicate series {name!r}")
        seen.add(name)
        s: dict[str, Any] = {"name": name}
        for k, v in snake.items():
            if k == "name":
                continue
            if k in ("color", "stroke_color"):
                s[k] = _color(v, f"{p}.{k}")
            elif k in ("label", "y_axis_id", "stack_id"):
                s[k] = _str(v, f"{p}.{k}", max_len=100)
            elif k == "stroke_dasharray":
                s[k] = _opt_scalar(v, f"{p}.{k}")
            elif k == "curve_type":
                s[k] = _enum(v, CURVES, f"{p}.{k}")
            elif k == "type":
                s[k] = _enum(v, ("line", "area", "bar"), f"{p}.{k}")
            elif k == "opacity":
                o = _num(v, f"{p}.{k}")
                if not 0 <= o <= 1:
                    raise ValidationError(f"{p}.{k}: must be between 0 and 1")
                s[k] = o
        if ctype == "CompositeChart" and "type" not in s:
            raise ValidationError(f"{p}.type: required (line, area or bar)")
        if ctype in ("AreaChart", "RadarChart") and "color" not in s:
            raise ValidationError(f"{p}.color: required")
        out.append(_camel_dict(s))
    return out


def _snake(k: str) -> str:
    return re.sub(r"([A-Z])", lambda m: "_" + m.group(1).lower(), k)


def _series_names(series: Any) -> list[str] | None:
    if not isinstance(series, list):
        return None
    return [s["name"] for s in cast("list[dict[str, Any]]", series)]


# --------------------------------------------------------------- reference
def check_reference_lines(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(_seq(value, "reference_lines", max_len=50)):
        p = f"reference_lines[{i}]"
        m = _mapping(raw, p)
        snake = {_snake(k): v for k, v in m.items()}
        _keys(snake, ("x", "y", "label", "color", "stroke_dasharray", "label_position"), p)
        if ("x" in snake) == ("y" in snake):
            raise ValidationError(f"{p}: exactly one of x or y is required")
        out.append(_camel_dict(_ref_common(snake, p)))
    return out


def check_reference_areas(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(_seq(value, "reference_areas", max_len=50)):
        p = f"reference_areas[{i}]"
        snake = {_snake(k): v for k, v in _mapping(raw, p).items()}
        _keys(snake, ("x1", "x2", "y1", "y2", "label", "color", "label_position"), p)
        if not any(k in snake for k in ("x1", "x2", "y1", "y2")):
            raise ValidationError(f"{p}: at least one of x1, x2, y1, y2 is required")
        out.append(_ref_common(snake, p))
    return out


def check_reference_dots(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(_seq(value, "reference_dots", max_len=50)):
        p = f"reference_dots[{i}]"
        snake = {_snake(k): v for k, v in _mapping(raw, p).items()}
        _keys(snake, ("x", "y", "label", "color", "label_position"), p)
        if "x" not in snake or "y" not in snake:
            raise ValidationError(f"{p}: x and y are required")
        out.append(_ref_common(snake, p))
    return out


_LABEL_POS = ("top", "bottom", "left", "right", "center", "insideTop", "insideBottom")


def _ref_common(snake: Mapping[str, Any], p: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in snake.items():
        if k in ("x", "y", "x1", "x2", "y1", "y2"):
            out[k] = _opt_scalar(v, f"{p}.{k}")
        elif k == "label":
            out[k] = _str(v, f"{p}.{k}", max_len=100)
        elif k == "color":
            out[k] = _color(v, f"{p}.{k}")
        elif k == "stroke_dasharray":
            out[k] = _opt_scalar(v, f"{p}.{k}")
        elif k == "label_position":
            out["labelPosition"] = _enum(v, _LABEL_POS, f"{p}.{k}")
    return out


def check_gradient_stops(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(_seq(value, "gradient_stops", max_len=20)):
        p = f"gradient_stops[{i}]"
        m = _mapping(raw, p)
        _keys(m, ("offset", "color"), p)
        off = _num(m.get("offset"), f"{p}.offset")
        if not 0 <= off <= 100:
            raise ValidationError(f"{p}.offset: must be between 0 and 100")
        out.append({"offset": off, "color": _color(m.get("color"), f"{p}.color")})
    return out


def check_colors(value: Any, name: str = "colors", *, exact: int | None = None) -> list[str]:
    items = _seq(value, name, max_len=64)
    if exact is not None and len(items) != exact:
        raise ValidationError(f"{name}: expected exactly {exact} colors")
    return [_color(c, f"{name}[{i}]") for i, c in enumerate(items)]


def check_str_list(value: Any, name: str, *, exact: int | None = None) -> list[str]:
    items = _seq(value, name, max_len=1000)
    if exact is not None and len(items) != exact:
        raise ValidationError(f"{name}: expected exactly {exact} items")
    return [_str(s, f"{name}[{i}]", max_len=100) for i, s in enumerate(items)]


def check_pair(value: Any, name: str) -> list[float | int]:
    items = _seq(value, name, max_len=2)
    if len(items) != 2:
        raise ValidationError(f"{name}: expected [min, max]")
    lo, hi = _num(items[0], f"{name}[0]"), _num(items[1], f"{name}[1]")
    if lo > hi:
        raise ValidationError(f"{name}: min must not exceed max")
    return [lo, hi]


# --------------------------------------------------------------- data keys
def check_data_key(ctype: str, value: Any) -> Any:
    if ctype in ("ScatterChart", "BubbleChart"):
        keys = ("x", "y", "z") if ctype == "BubbleChart" else ("x", "y")
        m = _mapping(value, "data_key")
        _keys(m, keys, "data_key")
        if set(m) != set(keys):
            raise ValidationError(f"data_key: needs exactly {list(keys)}")
        return {k: _str(m[k], f"data_key.{k}", max_len=100) for k in keys}
    return _str(value, "data_key", max_len=100)


def check_data_keys(value: Any) -> dict[str, str]:
    m = _mapping(value, "data_keys")
    keys = ("open", "high", "low", "close")
    _keys(m, keys, "data_keys")
    if set(m) != set(keys):
        raise ValidationError("data_keys: needs open, high, low and close")
    return {k: _str(m[k], f"data_keys.{k}", max_len=100) for k in keys}


def check_labels(ctype: str, value: Any) -> dict[str, str]:
    m = _mapping(value, "labels")
    allowed = ("open", "high", "low", "close") if ctype == "CandlestickChart" else ("x", "y")
    _keys(m, allowed, "labels")
    return {k: _str(v, f"labels.{k}", max_len=100) for k, v in m.items()}


def check_units(value: Any) -> dict[str, str]:
    m = _mapping(value, "unit")
    _keys(m, ("x", "y"), "unit")
    return {k: _str(v, f"unit.{k}", max_len=32) for k, v in m.items()}


# -------------------------------------------------------------------- rows
def _x_value(v: Any, path: str) -> str | float | int:
    if isinstance(v, str):
        return v
    return _num(v, path)


def check_cartesian_rows(
    rows: Sequence[Any],
    data_key: str | None,
    allowed: Sequence[str] | None,
    path: str = "data",
) -> None:
    """Rows of ``{data_key: x, <series>: number | None}``."""
    allow = None if allowed is None or data_key is None else {data_key, *allowed}
    for i, r in enumerate(rows):
        p = f"{path}[{i}]"
        row = _mapping(r, p)
        if data_key is not None:
            if data_key not in row:
                raise ValidationError(f"{p}: missing the x key {data_key!r}")
            _x_value(row[data_key], f"{p}.{data_key}")
        for k, v in row.items():
            if k == data_key:
                continue
            if allow is not None and k not in allow:
                raise ValidationError(f"{p}.{k}: key is neither data_key nor a declared series")
            if isinstance(v, (Mapping, list, tuple)):
                raise ValidationError(f"{p}.{k}: nested values are not allowed")
            if v is None:
                continue
            if isinstance(v, bool):
                raise ValidationError(f"{p}.{k}: booleans are not chart values")
            if isinstance(v, str):
                if allowed is not None:
                    raise ValidationError(f"{p}.{k}: series values are numbers or None (gap)")
            else:
                _num(v, f"{p}.{k}")


def check_candle_rows(
    rows: Sequence[Any], data_key: str | None, keys: Mapping[str, str], path: str = "data"
) -> None:
    for i, r in enumerate(rows):
        p = f"{path}[{i}]"
        row = _mapping(r, p)
        if data_key is not None:
            if data_key not in row:
                raise ValidationError(f"{p}: missing the x key {data_key!r}")
            _x_value(row[data_key], f"{p}.{data_key}")
        allow = {*keys.values(), *([data_key] if data_key else [])}
        for k in row:
            if k not in allow:
                raise ValidationError(f"{p}.{k}: unknown key; allowed: {sorted(allow)}")
        vals = {n: _num_or_none(row.get(col), f"{p}.{col}") for n, col in keys.items()}
        o, h, lo, c = vals["open"], vals["high"], vals["low"], vals["close"]
        if None not in (o, h, lo, c):
            assert o is not None and h is not None and lo is not None and c is not None
            if h < max(o, c) or lo > min(o, c) or lo > h:
                raise ValidationError(f"{p}: inconsistent OHLC (need low <= open/close <= high)")


def check_xyz_rows(rows: Sequence[Any], keys: Mapping[str, str], path: str = "data") -> None:
    for i, r in enumerate(rows):
        p = f"{path}[{i}]"
        row = _mapping(r, p)
        _keys(row, tuple(keys.values()), p)
        for col in keys.values():
            if col not in row:
                raise ValidationError(f"{p}: missing {col!r}")
            _num(row[col], f"{p}.{col}")


def check_scatter_data(value: Any, data_key: Mapping[str, str] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    names: set[str] = set()
    for i, raw in enumerate(_seq(value, "data", max_len=64)):
        p = f"data[{i}]"
        m = _mapping(raw, p)
        _keys(m, ("name", "color", "data", "y_axis_id", "yAxisId"), p)
        name = _str(m.get("name"), f"{p}.name", max_len=100)
        if name in names:
            raise ValidationError(f"{p}.name: duplicate series {name!r}")
        names.add(name)
        item: dict[str, Any] = {"name": name, "color": _color(m.get("color"), f"{p}.color")}
        yid = m.get("y_axis_id", m.get("yAxisId"))
        if yid is not None:
            item["yAxisId"] = _str(yid, f"{p}.y_axis_id", max_len=100)
        pts = _seq(m.get("data"), f"{p}.data", max_len=MAX_ROWS)
        keys = tuple(data_key.values()) if data_key else None
        for j, pt in enumerate(pts):
            pm = _mapping(pt, f"{p}.data[{j}]")
            if keys is not None:
                _keys(pm, keys, f"{p}.data[{j}]")
                if set(pm) != set(keys):
                    raise ValidationError(f"{p}.data[{j}]: needs exactly {list(keys)}")
            for k, v in pm.items():
                _num(v, f"{p}.data[{j}].{k}")
        item["data"] = list(pts)
        out.append(item)
    return out


def check_cells(ctype: str, value: Any, *, color_required: bool = True) -> list[dict[str, Any]]:
    """Pie/Donut/Funnel/Waffle cells and BarsList bars: ``{name, value, color}``."""
    allowed = ["name", "value", "color", "key"]
    if ctype == "BarsList":
        allowed = ["name", "value", "color", "text_color", "variant"]
        color_required = False
    out: list[dict[str, Any]] = []
    names: set[str] = set()
    for i, raw in enumerate(_seq(value, "data", max_len=1000)):
        p = f"data[{i}]"
        snake = {_snake(k): v for k, v in _mapping(raw, p).items()}
        _keys(snake, allowed, p)
        name = _str(snake.get("name"), f"{p}.name")
        if name in names and ctype != "BarsList":
            raise ValidationError(f"{p}.name: duplicate {name!r}")
        names.add(name)
        val = _num(snake.get("value"), f"{p}.value")
        if val < 0:
            raise ValidationError(f"{p}.value: must not be negative")
        cell: dict[str, Any] = {"name": name, "value": val}
        if "color" in snake:
            cell["color"] = _color(snake["color"], f"{p}.color")
        elif color_required:
            raise ValidationError(f"{p}.color: required")
        if "key" in snake:
            cell["key"] = _opt_scalar(snake["key"], f"{p}.key")
        if "text_color" in snake:
            cell["textColor"] = _color(snake["text_color"], f"{p}.text_color")
        if "variant" in snake:
            cell["variant"] = _enum(snake["variant"], ("light", "filled"), f"{p}.variant")
        out.append(cell)
    return out


def check_radial_rows(rows: Sequence[Any], data_key: str | None) -> None:
    for i, r in enumerate(rows):
        p = f"data[{i}]"
        row = _mapping(r, p)
        allowed = {"name", "color", "opacity", *([data_key] if data_key else [])}
        _keys(row, tuple(allowed), p)
        _str(row.get("name"), f"{p}.name")
        if data_key is not None:
            _num(row.get(data_key), f"{p}.{data_key}")
        if "color" in row:
            _color(row["color"], f"{p}.color")
        if "opacity" in row:
            o = _num(row["opacity"], f"{p}.opacity")
            if not 0 <= o <= 1:
                raise ValidationError(f"{p}.opacity: must be between 0 and 1")


def check_sparkline(value: Any) -> list[float | int | None]:
    return [_num_or_none(v, f"data[{i}]") for i, v in enumerate(_seq(value, "data"))]


_ISO_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_heatmap(value: Any) -> dict[str, float | int]:
    m = _mapping(value, "data")
    if len(m) > 4000:
        raise ValidationError("data: more than 4000 days")
    out: dict[str, float | int] = {}
    for k, v in m.items():
        if not _ISO_DAY.fullmatch(k):
            raise ValidationError(f"data[{k!r}]: keys are YYYY-MM-DD dates")
        try:
            datetime.date.fromisoformat(k)
        except ValueError as e:
            raise ValidationError(f"data[{k!r}]: not a calendar date") from e
        out[k] = _num(v, f"data[{k!r}]")
    return out


def check_matrix(value: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for i, raw in enumerate(_seq(value, "data", max_len=10_000)):
        p = f"data[{i}]"
        m = _mapping(raw, p)
        _keys(m, ("x", "y", "value"), p)
        x, y = _str(m.get("x"), f"{p}.x"), _str(m.get("y"), f"{p}.y")
        if (x, y) in seen:
            raise ValidationError(f"{p}: duplicate cell ({x!r}, {y!r})")
        seen.add((x, y))
        out.append({"x": x, "y": y, "value": _num_or_none(m.get("value"), f"{p}.value")})
    return out


def check_tree(value: Any) -> list[dict[str, Any]]:
    count = 0

    def node(raw: Any, p: str, depth: int) -> dict[str, Any]:
        nonlocal count
        count += 1
        if count > MAX_NODES:
            raise ValidationError(f"data: more than {MAX_NODES} nodes")
        if depth > 8:
            raise ValidationError(f"{p}: nested deeper than 8 levels")
        m = _mapping(raw, p)
        _keys(m, ("name", "value", "color", "children"), p)
        out: dict[str, Any] = {"name": _str(m.get("name"), f"{p}.name")}
        if "color" in m:
            out["color"] = _color(m["color"], f"{p}.color")
        if m.get("children") is not None:
            kids = _seq(m["children"], f"{p}.children", max_len=MAX_NODES)
            out["children"] = [node(k, f"{p}.children[{j}]", depth + 1) for j, k in enumerate(kids)]
        if "value" in m:
            v = _num(m["value"], f"{p}.value")
            if v < 0:
                raise ValidationError(f"{p}.value: must not be negative")
            out["value"] = v
        elif not out.get("children"):
            raise ValidationError(f"{p}: leaf nodes need a value")
        return out

    return [node(r, f"data[{i}]", 0) for i, r in enumerate(_seq(value, "data", max_len=MAX_NODES))]


def check_sankey(value: Any) -> dict[str, Any]:
    m = _mapping(value, "data")
    _keys(m, ("nodes", "links"), "data")
    nodes_raw = _seq(m.get("nodes"), "data.nodes", max_len=500)
    links_raw = _seq(m.get("links"), "data.links", max_len=5000)
    nodes: list[dict[str, Any]] = []
    for i, n in enumerate(nodes_raw):
        p = f"data.nodes[{i}]"
        nm = _mapping(n, p)
        _keys(nm, ("name", "color"), p)
        item: dict[str, Any] = {"name": _str(nm.get("name"), f"{p}.name")}
        if "color" in nm:
            item["color"] = _color(nm["color"], f"{p}.color")
        nodes.append(item)
    links: list[dict[str, Any]] = []
    for i, ln in enumerate(links_raw):
        p = f"data.links[{i}]"
        lm = _mapping(ln, p)
        _keys(lm, ("source", "target", "value"), p)
        ends: list[int] = []
        for k in ("source", "target"):
            e = lm.get(k)
            if isinstance(e, bool) or not isinstance(e, int) or not 0 <= e < len(nodes):
                raise ValidationError(f"{p}.{k}: must be a node index in [0, {len(nodes)})")
            ends.append(e)
        if ends[0] == ends[1]:
            raise ValidationError(f"{p}: source and target must differ")
        v = _num(lm.get("value"), f"{p}.value")
        if v < 0:
            raise ValidationError(f"{p}.value: must not be negative")
        links.append({"source": ends[0], "target": ends[1], "value": v})
    return {"nodes": nodes, "links": links}


def _increasing(items: list[dict[str, Any]], p: str) -> None:
    last = -math.inf
    for i, it in enumerate(items):
        if it["value"] <= last:
            raise ValidationError(f"{p}[{i}].value: bounds must be strictly increasing")
        last = it["value"]


def check_bands(value: Any, name: str, *, label: bool) -> list[dict[str, Any]]:
    """Bullet ranges / gauge sections: ``{value (upper bound), color, label?}``."""
    out: list[dict[str, Any]] = []
    for i, raw in enumerate(_seq(value, name, max_len=20)):
        p = f"{name}[{i}]"
        m = _mapping(raw, p)
        _keys(m, ("value", "color", "label") if label else ("value", "color"), p)
        item: dict[str, Any] = {
            "value": _num(m.get("value"), f"{p}.value"),
            "color": _color(m.get("color"), f"{p}.color"),
        }
        if "label" in m:
            item["label"] = _str(m["label"], f"{p}.label", max_len=100)
        out.append(item)
    if not out:
        raise ValidationError(f"{name}: needs at least one entry")
    _increasing(out, name)
    return out


def check_trend_colors(value: Any) -> dict[str, str]:
    m = _mapping(value, "trend_colors")
    _keys(m, ("positive", "negative", "neutral"), "trend_colors")
    if "positive" not in m or "negative" not in m:
        raise ValidationError("trend_colors: positive and negative are required")
    return {k: _color(v, f"trend_colors.{k}") for k, v in m.items()}


# ---------------------------------------------------------- prop dispatch
_Check = Callable[[str, Any], Any]


def _simple(fn: Callable[[Any], Any]) -> _Check:
    return lambda _t, v: fn(v)


_BY_NAME: dict[str, _Check] = {
    "reference_lines": _simple(check_reference_lines),
    "reference_areas": _simple(check_reference_areas),
    "reference_dots": _simple(check_reference_dots),
    "gradient_stops": _simple(check_gradient_stops),
    "split_colors": lambda _t, v: check_colors(v, "split_colors", exact=2),
    "colors": lambda _t, v: check_colors(v, "colors"),
    "x_labels": lambda _t, v: check_str_list(v, "x_labels"),
    "y_labels": lambda _t, v: check_str_list(v, "y_labels"),
    "month_labels": lambda _t, v: check_str_list(v, "month_labels", exact=12),
    "weekday_labels": lambda _t, v: check_str_list(v, "weekday_labels", exact=7),
    "legend_labels": lambda _t, v: check_str_list(v, "legend_labels", exact=2),
    "domain": lambda _t, v: check_pair(v, "domain"),
    "range": lambda _t, v: check_pair(v, "range"),
    "trend_colors": _simple(check_trend_colors),
    "data_key": check_data_key,
    "data_keys": _simple(check_data_keys),
    "labels": check_labels,
    "unit": lambda t, v: check_units(v) if t == "ScatterChart" else v,
    "ranges": lambda _t, v: check_bands(v, "ranges", label=True),
    "sections": lambda _t, v: check_bands(v, "sections", label=False),
}


def check_prop(ctype: str, name: str, wire: Any) -> Any:
    """Type-specific validation of one already JSON-checked prop value."""
    if name == "series" and ctype in _SERIES_KEYS:
        return check_series(ctype, wire)
    if name == "data":
        return _check_data_shape(ctype, wire)
    fn = _BY_NAME.get(name)
    return fn(ctype, wire) if fn is not None else wire


def _check_data_shape(ctype: str, wire: Any) -> Any:
    if ctype == "Sparkline":
        return check_sparkline(wire)
    if ctype == "ScatterChart":
        return check_scatter_data(wire, None)
    if ctype in ("PieChart", "DonutChart", "FunnelChart", "WaffleChart", "BarsList"):
        return check_cells(ctype, wire)
    if ctype == "Heatmap":
        return check_heatmap(wire)
    if ctype == "MatrixChart":
        return check_matrix(wire)
    if ctype in ("Treemap", "SunburstChart"):
        return check_tree(wire)
    if ctype == "SankeyChart":
        return check_sankey(wire)
    return wire  # cartesian-style rows are checked against their keys in check_consistency


def check_rows(ctype: str, rows: Sequence[Any], props: Mapping[str, Any]) -> None:
    """Validate row-shaped data against the keys declared in ``props``."""
    dk = props.get("data_key")
    if ctype in CARTESIAN or ctype == "RadarChart":
        check_cartesian_rows(rows, cast("str | None", dk), _series_names(props.get("series")))
    elif ctype == "CandlestickChart":
        keys = cast(
            "Mapping[str, str]",
            props.get("data_keys") or {k: k for k in ("open", "high", "low", "close")},
        )
        check_candle_rows(rows, cast("str | None", dk), keys)
    elif ctype == "BubbleChart":
        if isinstance(dk, Mapping):
            check_xyz_rows(rows, cast("Mapping[str, str]", dk))
    elif ctype == "RadialBarChart":
        check_radial_rows(rows, cast("str | None", dk))


def check_consistency(ctype: str, props: Mapping[str, Any]) -> None:
    """Cross-prop checks over converted (wire) props."""
    data = props.get("data")
    if ctype == "ScatterChart" and isinstance(data, list):
        dk = props.get("data_key")
        if isinstance(dk, Mapping):
            check_scatter_data(data, cast("Mapping[str, str]", dk))
    elif ctype in (
        *CARTESIAN,
        "RadarChart",
        "CandlestickChart",
        "BubbleChart",
        "RadialBarChart",
    ) and isinstance(data, list):
        check_rows(ctype, cast("list[Any]", data), props)
    if ctype == "MatrixChart" and isinstance(data, list):
        xl, yl = props.get("x_labels"), props.get("y_labels")
        for i, c in enumerate(cast("list[dict[str, Any]]", data)):
            if isinstance(xl, list) and c["x"] not in xl:
                raise ValidationError(f"data[{i}].x: {c['x']!r} is not in x_labels")
            if isinstance(yl, list) and c["y"] not in yl:
                raise ValidationError(f"data[{i}].y: {c['y']!r} is not in y_labels")
    if ctype == "GaugeChart":
        lo, hi = props.get("min", 0), props.get("max", 100)
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and lo >= hi:
            raise ValidationError("min must be smaller than max")
    if ctype == "Heatmap":
        s, e = props.get("start_date"), props.get("end_date")
        if isinstance(s, str) and isinstance(e, str) and s > e:
            raise ValidationError("start_date must not be after end_date")
    y0, y1 = props.get("y_min"), props.get("y_max")
    if isinstance(y0, (int, float)) and isinstance(y1, (int, float)) and y0 >= y1:
        raise ValidationError("y_min must be smaller than y_max")


def series_or_cell_names(ctype: str, props: Mapping[str, Any]) -> list[str]:
    """Names a legend item can refer to (series, or the cell names of pie-like charts)."""
    if ctype in CARTESIAN or ctype == "RadarChart":
        return _series_names(props.get("series")) or []
    data = props.get("data")
    if isinstance(data, list):
        cells = cast("list[Any]", data)
        return [
            str(cast("Mapping[str, Any]", c)["name"])
            for c in cells
            if isinstance(c, dict) and "name" in c
        ]
    return []

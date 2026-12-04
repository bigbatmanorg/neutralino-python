"""UI protocol validation and prop conversion (non-native unit tests)."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from neutralino.errors import ValidationError
from neutralino.ui._component import _KINDS, PropSpec, convert  # pyright: ignore[reportPrivateUsage]
from neutralino.ui._protocol import UiLimits, check_value, require, to_wire


# ------------------------------------------------------------ check_value
@pytest.mark.parametrize(
    "value",
    [None, True, 1, 1.5, "x", [], {}, [1, [2, {"a": None}]], (1, 2), {"a": {"b": [1]}}],
)
def test_check_value_accepts_plain_json(value: Any) -> None:
    check_value(value)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_check_value_rejects_non_finite(value: float) -> None:
    with pytest.raises(ValidationError, match="NaN/Infinity"):
        check_value({"x": [value]})


@pytest.mark.parametrize("value", [2**53, -(2**53), 10**20])
def test_check_value_rejects_unsafe_integers(value: int) -> None:
    with pytest.raises(ValidationError, match="safe range"):
        check_value(value)


@pytest.mark.parametrize("value", [2**53 - 1, -(2**53 - 1)])
def test_check_value_accepts_boundary_integers(value: int) -> None:
    check_value(value)


def test_check_value_rejects_non_string_keys() -> None:
    with pytest.raises(ValidationError, match="keys must be strings"):
        check_value({1: "a"})


@pytest.mark.parametrize(
    "value", [{1, 2}, dt.datetime(2020, 1, 1), b"x", object(), lambda: 1, dt.date(2020, 1, 1)]
)
def test_check_value_rejects_unsupported_objects(value: Any) -> None:
    with pytest.raises(ValidationError, match="not JSON"):
        check_value({"v": value})


def test_check_value_reports_path() -> None:
    with pytest.raises(ValidationError, match=r"value\.a\[1\]"):
        check_value({"a": [1, {1, 2}]})


def test_check_value_depth_bound() -> None:
    deep: Any = 1
    for _ in range(5):
        deep = [deep]
    check_value(deep, max_depth=5)
    with pytest.raises(ValidationError, match="nested deeper"):
        check_value(deep, max_depth=3)


def test_check_value_item_bounds() -> None:
    check_value(list(range(5)), max_items=5)
    with pytest.raises(ValidationError, match="more than 5 items"):
        check_value(list(range(6)), max_items=5)
    with pytest.raises(ValidationError, match="more than 2 keys"):
        check_value({"a": 1, "b": 2, "c": 3}, max_items=2)


def test_to_wire_turns_tuples_into_lists() -> None:
    assert to_wire({"a": (1, (2, 3))}) == {"a": [1, [2, 3]]}


def test_require_rejects_bool_for_int() -> None:
    assert require({"n": 3}, "n", int) == 3
    with pytest.raises(ValidationError):
        require({"n": True}, "n", int)
    with pytest.raises(ValidationError):
        require({}, "n", str)


# --------------------------------------------------------------- UiLimits
def test_limits_defaults_and_json() -> None:
    lim = UiLimits()
    assert lim.to_json() == {
        "maxNodes": lim.max_nodes,
        "maxEvents": lim.max_events,
        "maxListItems": lim.max_list_items,
        "maxQueryRows": lim.max_query_rows,
    }


@pytest.mark.parametrize("bad", [0, -1, True, 1.5, "3"])
def test_limits_reject_non_positive_ints(bad: Any) -> None:
    with pytest.raises(ValidationError, match="max_nodes"):
        UiLimits(max_nodes=bad)


@pytest.mark.parametrize("bad", [0, -1.0, True, "1"])
def test_limits_reject_bad_patch_timeout(bad: Any) -> None:
    with pytest.raises(ValidationError, match="patch_timeout"):
        UiLimits(patch_timeout=bad)


def test_limits_accept_float_timeout() -> None:
    assert UiLimits(patch_timeout=0.5).patch_timeout == 0.5


# ---------------------------------------------------------------- convert
def spec(kind: str, **kw: Any) -> PropSpec:
    return PropSpec("p", "p", kind, **kw)


def test_unknown_kind_rejected_by_propspec() -> None:
    with pytest.raises(ValueError, match="unknown prop kind"):
        PropSpec("a", "a", "bogus")


def test_every_kind_has_a_conversion_path() -> None:
    samples: dict[str, Any] = {
        "string": "a",
        "color": "red",
        "icon": "x",
        "url": "https://example.org",
        "number": 1.5,
        "integer": 2,
        "boolean": True,
        "enum": "a",
        "size": "md",
        "any_scalar": "s",
        "json": {"a": [1]},
        "string_list": ["a"],
        "number_list": [1, 2],
        "options": ["a"],
        "date": "2020-01-02",
        "datetime": "2020-01-02T03:04:05",
        "time": "03:04",
        "dates": ["2020-01-02", None],
        "datetimes": "2020-01-02 03:04:05",
        "schedule_events": [{"id": 1}],
        "records": [{"a": 1}],
        "style": {"color": "red"},
    }
    assert set(samples) == set(_KINDS)
    for kind, v in samples.items():
        convert(spec(kind, values=("a",)), v)


def test_string_and_max_length() -> None:
    assert convert(spec("string"), "hi") == "hi"
    with pytest.raises(ValidationError, match="expected str"):
        convert(spec("string"), 3)
    with pytest.raises(ValidationError, match="longer than 2"):
        convert(spec("string", max_items=2), "abc")


def test_number_bounds_and_types() -> None:
    s = spec("number", minimum=0, maximum=10)
    assert convert(s, 5) == 5
    assert convert(s, 2.5) == 2.5
    for bad in (-1, 11, True, "3", float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            convert(s, bad)


def test_integer_rejects_bool_and_float() -> None:
    s = spec("integer", minimum=1, maximum=5)
    assert convert(s, 3) == 3
    for bad in (True, 3.0, "3", 0, 6):
        with pytest.raises(ValidationError):
            convert(s, bad)


def test_boolean_is_strict() -> None:
    assert convert(spec("boolean"), False) is False
    for bad in (0, 1, "true", None):
        with pytest.raises(ValidationError):
            convert(spec("boolean"), bad)


def test_enum_values() -> None:
    s = spec("enum", values=("a", "b"))
    assert convert(s, "a") == "a"
    with pytest.raises(ValidationError, match="not one of"):
        convert(s, "c")


def test_size_accepts_token_string_or_number() -> None:
    s = spec("size", minimum=0)
    assert convert(s, "md") == "md"
    assert convert(s, 12) == 12
    assert convert(s, 1.5) == 1.5
    with pytest.raises(ValidationError):
        convert(s, -1)
    with pytest.raises(ValidationError):
        convert(s, True)


def test_any_scalar() -> None:
    s = spec("any_scalar")
    assert convert(s, "x") == "x"
    assert convert(s, True) is True
    assert convert(s, 3) == 3
    with pytest.raises(ValidationError):
        convert(s, [1])


def test_date_from_string_date_and_datetime() -> None:
    s = spec("date")
    assert convert(s, "2024-02-29") == "2024-02-29"
    assert convert(s, dt.date(2024, 2, 29)) == "2024-02-29"
    assert convert(s, dt.datetime(2024, 2, 29, 12, 30)) == "2024-02-29"
    for bad in ("2024-13-01", "nope", 5):
        with pytest.raises(ValidationError, match="ISO date"):
            convert(s, bad)


def test_datetime_conversion() -> None:
    # wall time in the dates renderer's format; sub-seconds dropped
    s = spec("datetime")
    assert convert(s, dt.datetime(2024, 1, 2, 3, 4, 5, 999)) == "2024-01-02 03:04:05"
    assert convert(s, "2024-01-02T03:04:05") == "2024-01-02 03:04:05"
    assert convert(s, "2024-01-02 03:04") == "2024-01-02 03:04:00"
    for bad in ("x", 5, dt.date(2024, 1, 2)):
        with pytest.raises(ValidationError, match="ISO datetime"):
            convert(s, bad)


def test_aware_datetime_is_local_wall_time() -> None:
    aware = dt.datetime(2024, 7, 1, 12, 0, tzinfo=dt.UTC)
    local = aware.astimezone().replace(tzinfo=None)
    assert convert(spec("datetime"), aware) == local.isoformat(sep=" ")


def test_dates_and_datetimes_kinds() -> None:
    s = spec("dates")
    assert convert(s, dt.date(2024, 2, 29)) == "2024-02-29"
    assert convert(s, dt.datetime(2024, 2, 29, 8, 0)) == "2024-02-29 08:00:00"
    assert convert(s, ("2024-02-01", None)) == ["2024-02-01", None]
    assert convert(s, "2024-02-01 10:00:00") == "2024-02-01 10:00:00"
    with pytest.raises(ValidationError):
        convert(s, ["2024-13-01"])
    with pytest.raises(ValidationError, match="1000"):
        convert(s, ["2024-01-01"] * 1001)
    t = spec("datetimes")
    assert convert(t, [dt.datetime(2024, 1, 1, 9), "2024-01-02T10:30"]) == [
        "2024-01-01 09:00:00",
        "2024-01-02 10:30:00",
    ]
    with pytest.raises(ValidationError):
        convert(t, dt.date(2024, 1, 1))


def test_schedule_events_kind_takes_objects_with_to_wire_or_mappings() -> None:
    class E:
        def to_wire(self) -> dict[str, Any]:
            return {"id": 1, "title": "x"}

    s = spec("schedule_events")
    assert convert(s, [E(), {"id": 2}]) == [{"id": 1, "title": "x"}, {"id": 2}]
    for bad in ("x", {"id": 1}, [object()], [{"a": float("nan")}]):
        with pytest.raises(ValidationError):
            convert(s, bad)


def test_time_conversion() -> None:
    s = spec("time")
    assert convert(s, dt.time(3, 4)) == "03:04:00"
    assert convert(s, "03:04") == "03:04:00"
    assert convert(s, dt.time(3, 4, 5, 999)) == "03:04:05"
    for bad in ("25:00", "x", 4):
        with pytest.raises(ValidationError, match="ISO time"):
            convert(s, bad)


def test_string_list() -> None:
    s = spec("string_list")
    assert convert(s, ("a", "b")) == ["a", "b"]
    for bad in ("abc", [1], 5):
        with pytest.raises(ValidationError):
            convert(s, bad)


def test_number_list_applies_bounds() -> None:
    s = spec("number_list", minimum=0, maximum=5)
    assert convert(s, [0, 2.5, 5]) == [0, 2.5, 5]
    for bad in ([6], [True], "12", [float("nan")]):
        with pytest.raises(ValidationError):
            convert(s, bad)


def test_options_normalization() -> None:
    out = convert(
        spec("options"),
        ["a", {"value": "b"}, {"value": "c", "label": "C", "disabled": 1, "group": "g"}],
    )
    assert out == [
        {"value": "a", "label": "a"},
        {"value": "b", "label": "b"},
        {"value": "c", "label": "C", "disabled": True, "group": "g"},
    ]


@pytest.mark.parametrize(
    "bad",
    [
        [{"value": "a", "bogus": 1}],
        [{"label": "no value"}],
        [{"value": 1}],
        [{"value": "a", "group": 3}],
        [5],
        "abc",
    ],
)
def test_options_invalid(bad: Any) -> None:
    with pytest.raises(ValidationError):
        convert(spec("options"), bad)


def test_style_valid() -> None:
    assert convert(spec("style"), {"background-color": "red", "opacity": 0.5, "z-index": 3}) == {
        "background-color": "red",
        "opacity": 0.5,
        "z-index": 3,
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"background": "URL(http://x)"},
        {"width": "expression(alert(1))"},
        {"bad name": "x"},
        {"a;b": "x"},
        {"": "x"},
        {1: "x"},
        {"a": True},
        {"a": None},
        "color:red",
    ],
)
def test_style_invalid(bad: Any) -> None:
    with pytest.raises(ValidationError):
        convert(spec("style"), bad)


def test_records_validates_rows() -> None:
    assert convert(spec("records"), [{"a": (1, 2)}]) == [{"a": [1, 2]}]
    for bad in ("abc", {"a": 1}, [1], [{"a": {1, 2}}], [{"a": float("nan")}]):
        with pytest.raises(ValidationError):
            convert(spec("records"), bad)


def test_records_can_exceed_default_item_cap() -> None:
    rows = [{"i": i} for i in range(10_001)]
    assert len(convert(spec("records"), rows)) == 10_001


def test_json_checked_and_copied() -> None:
    src = {"a": (1, 2)}
    out = convert(spec("json"), src)
    assert out == {"a": [1, 2]}
    with pytest.raises(ValidationError):
        convert(spec("json"), {"a": object()})


def test_none_nullable_vs_not() -> None:
    assert convert(spec("string", nullable=True), None) is None
    with pytest.raises(ValidationError, match="None is not allowed"):
        convert(spec("string"), None)


def test_error_path_uses_spec_name_or_explicit() -> None:
    with pytest.raises(ValidationError, match=r"^p:"):
        convert(spec("boolean"), 1)
    with pytest.raises(ValidationError, match=r"^custom\.x:"):
        convert(spec("boolean"), 1, "custom.x")

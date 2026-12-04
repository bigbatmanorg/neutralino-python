"""Typed DataTable column and row-action specs (``ui.Column``, ``ui.RowAction``).

Columns and actions are plain data validated in Python before they reach the
page (allowlisted keys, enums, bounded text); the renderer never receives
callbacks or format functions. ``RowAction.confirm`` is a text template whose
``{column}`` placeholders the page fills with the row's values (as text).
"""

from __future__ import annotations

import datetime as _dt
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, cast

from ..errors import ValidationError

__all__ = ["Column", "RowAction", "normalize_actions", "normalize_columns"]

ColumnKind = Literal["text", "number", "boolean", "date", "badge"]
FilterKind = Literal["text", "select"]
KINDS: Final = ("text", "number", "boolean", "date", "badge")
FILTERS: Final = ("text", "select")
ALIGNS: Final = ("left", "center", "right")
KEY_RE: Final = re.compile(r"^[A-Za-z_][A-Za-z0-9_.\-]{0,63}$")
ACTION_RE: Final = re.compile(r"^[a-z][a-z0-9_\-]{0,63}$")
PLACEHOLDER_RE: Final = re.compile(r"\{([A-Za-z_][A-Za-z0-9_.\-]{0,63})\}")
MAX_COLUMNS: Final = 64
MAX_ACTIONS: Final = 16
MAX_TEXT: Final = 200


@dataclass(frozen=True)
class Column:
    """One DataTable column.

    ``key``: row field; ``kind`` formats the cell and types inline edits;
    ``sortable``/``filter`` enable header sort and a per-column filter
    (``text`` contains / ``select`` equals one of ``options``) that the page
    sends to the provider in ``TableQuery.sort``/``filters``."""

    key: str
    title: str | None = None
    kind: ColumnKind = "text"
    sortable: bool = False
    filter: FilterKind | None = None
    options: Sequence[str] = ()
    editable: bool = False
    width: int | str | None = None
    align: Literal["left", "center", "right"] | None = None

    def to_json(self) -> dict[str, Any]:
        return normalize_columns([self])[0]


@dataclass(frozen=True)
class RowAction:
    """A per-row button. ``action`` is the name delivered in the
    ``row_action`` event (only declared actions are accepted from the page);
    ``confirm`` asks first, e.g. ``"Delete {name}?"``. ``when`` names a row
    field: the button is shown only on rows where that field is truthy, and
    for local ``rows`` Python rejects the action on other rows too (with a
    ``provider`` the page hides it; the handler still decides)."""

    action: str
    label: str | None = None
    color: str | None = None
    confirm: str | None = None
    variant: Literal["subtle", "light", "filled", "outline"] = "subtle"
    when: str | None = None

    def to_json(self) -> dict[str, Any]:
        return normalize_actions([self])[0]


def _text(v: Any, path: str, *, limit: int = MAX_TEXT) -> str:
    if not isinstance(v, str) or len(v) > limit:
        raise ValidationError(f"{path}: expected text of at most {limit} characters")
    return v


_COLUMN_KEYS: Final = {
    "key",
    "title",
    "kind",
    "sortable",
    "filter",
    "options",
    "editable",
    "width",
    "align",
}


def normalize_columns(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Sequence):
        raise ValidationError("columns: expected a list of ui.Column or mappings")
    items = list(cast("Sequence[Any]", value))
    if len(items) > MAX_COLUMNS:
        raise ValidationError(f"columns: at most {MAX_COLUMNS}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, c in enumerate(items):
        p = f"columns[{i}]"
        if isinstance(c, Column):
            m: dict[str, Any] = {
                k: getattr(c, k) for k in _COLUMN_KEYS if getattr(c, k) not in (None, (), False)
            }
            if c.kind != "text":
                m["kind"] = c.kind
        elif isinstance(c, Mapping):
            m = dict(cast("Mapping[str, Any]", c))
        else:
            raise ValidationError(f"{p}: expected ui.Column or a mapping")
        unknown = set(m) - _COLUMN_KEYS
        if unknown:
            raise ValidationError(f"{p}: unknown column keys {sorted(unknown)}")
        key = m.get("key")
        if not isinstance(key, str) or not KEY_RE.fullmatch(key):
            raise ValidationError(f"{p}: key must be a field name")
        if key in seen:
            raise ValidationError(f"{p}: duplicate column {key!r}")
        seen.add(key)
        col: dict[str, Any] = {"key": key}
        if "title" in m and m["title"] is not None:
            col["title"] = _text(m["title"], f"{p}.title")
        kind = m.get("kind", "text")
        if kind not in KINDS:
            raise ValidationError(f"{p}.kind: one of {list(KINDS)}")
        if kind != "text":
            col["kind"] = kind
        for flag in ("sortable", "editable"):
            if flag in m:
                if not isinstance(m[flag], bool):
                    raise ValidationError(f"{p}.{flag}: expected bool")
                if m[flag]:
                    col[flag] = True
        flt = m.get("filter")
        if flt is not None:
            if flt not in FILTERS:
                raise ValidationError(f"{p}.filter: one of {list(FILTERS)}")
            col["filter"] = flt
        opts = m.get("options", ())
        if isinstance(opts, str) or not isinstance(opts, Sequence):
            raise ValidationError(f"{p}.options: expected a list of text")
        opts_l = [_text(o, f"{p}.options") for o in cast("Sequence[Any]", opts)]
        if len(opts_l) > 200:
            raise ValidationError(f"{p}.options: at most 200")
        if flt == "select" and not opts_l:
            raise ValidationError(f"{p}: a select filter needs options")
        if opts_l:
            col["options"] = opts_l
        w = m.get("width")
        if w is not None:
            if isinstance(w, bool) or not isinstance(w, (int, str)):
                raise ValidationError(f"{p}.width: px number or CSS size text")
            if isinstance(w, str):
                _text(w, f"{p}.width", limit=20)
            col["width"] = w
        a = m.get("align")
        if a is not None:
            if a not in ALIGNS:
                raise ValidationError(f"{p}.align: one of {list(ALIGNS)}")
            col["align"] = a
        out.append(col)
    return out


def normalize_actions(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Sequence):
        raise ValidationError("row_actions: expected a list of ui.RowAction or mappings")
    items = list(cast("Sequence[Any]", value))
    if len(items) > MAX_ACTIONS:
        raise ValidationError(f"row_actions: at most {MAX_ACTIONS}")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, a in enumerate(items):
        p = f"row_actions[{i}]"
        if isinstance(a, RowAction):
            m: dict[str, Any] = {
                "action": a.action,
                "label": a.label,
                "color": a.color,
                "confirm": a.confirm,
                "variant": a.variant,
                "when": a.when,
            }
        elif isinstance(a, Mapping):
            m = dict(cast("Mapping[str, Any]", a))
        else:
            raise ValidationError(f"{p}: expected ui.RowAction or a mapping")
        unknown = set(m) - {"action", "label", "color", "confirm", "variant", "when"}
        if unknown:
            raise ValidationError(f"{p}: unknown row action keys {sorted(unknown)}")
        name = m.get("action")
        if not isinstance(name, str) or not ACTION_RE.fullmatch(name):
            raise ValidationError(f"{p}.action: lower-case name (a-z, 0-9, _ -)")
        if name in seen:
            raise ValidationError(f"{p}: duplicate action {name!r}")
        seen.add(name)
        act: dict[str, Any] = {"action": name}
        for k in ("label", "color", "confirm"):
            if m.get(k) is not None:
                act[k] = _text(m[k], f"{p}.{k}")
        when = m.get("when")
        if when is not None:
            if not isinstance(when, str) or not KEY_RE.fullmatch(when):
                raise ValidationError(f"{p}.when: the name of a row field")
            act["when"] = when
        var = m.get("variant")
        if var is not None and var != "subtle":
            if var not in ("light", "filled", "outline"):
                raise ValidationError(f"{p}.variant: subtle, light, filled or outline")
            act["variant"] = var
        out.append(act)
    return out


def convert_cell(kind: str, value: Any, path: str) -> Any:
    """Type an inline edit from the page by the column kind."""
    if kind == "number":
        if isinstance(value, str):
            try:
                value = float(value) if any(c in value for c in ".eE") else int(value)
            except ValueError:
                raise ValidationError(f"{path}: expected a number") from None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValidationError(f"{path}: expected a number")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValidationError(f"{path}: NaN/Infinity is not allowed")
        return value
    if kind == "boolean":
        if not isinstance(value, bool):
            raise ValidationError(f"{path}: expected a boolean")
        return value
    if kind == "date":
        if not isinstance(value, str):
            raise ValidationError(f"{path}: expected an ISO date")
        try:
            return _dt.date.fromisoformat(value).isoformat()
        except ValueError:
            raise ValidationError(f"{path}: expected an ISO date (YYYY-MM-DD)") from None
    if not isinstance(value, str) or len(value) > 10_000:
        raise ValidationError(f"{path}: expected text")
    return value


def is_key(v: Any) -> bool:
    """Row keys are strings or safe integers."""
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        return -(2**53 - 1) <= v <= 2**53 - 1
    return isinstance(v, str) and len(v) <= 256

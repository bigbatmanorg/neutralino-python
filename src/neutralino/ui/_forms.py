"""Form structure: field paths, nested/repeated values, conditional fields.

A form's fields are the named value components below it. Their *path* is the
dot-joined chain of enclosing ``ui.Field`` scopes, ``ui.FieldList`` names and
item indexes plus the field's own ``name`` (which may itself contain dots)::

    Form
      Field(name="company")          -> company
        TextInput(name="name")       -> company.name
        TextInput(name="address.city") -> company.address.city
      FieldList(name="lines")        -> lines (a list)
        FieldListItem                -> lines.0
          TextInput(name="sku")      -> lines.0.sku

Values are nested by path (``{"company": {"name": ..}, "lines": [{"sku": ..}]}``)
and errors are keyed by path. Hidden fields (``visible=False`` on the field or
an enclosing component inside the form) are neither validated nor submitted.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from ..errors import ValidationError
from ..types import UNSET
from ._component import TREE_LOCK, Component, detached
from .validators import FieldError, Rule

if TYPE_CHECKING:
    from ._bases import ValueComponent
    from ._session import WindowSession

__all__ = ["FormLayout", "collect", "flatten", "nest"]


@dataclass
class FormLayout:
    fields: dict[str, ValueComponent] = field(default_factory=dict[str, "ValueComponent"])
    groups: dict[str, Component] = field(default_factory=dict[str, Component])
    lists: dict[str, int] = field(default_factory=dict[str, int])  # FieldList path -> items
    hidden: set[str] = field(default_factory=set[str])  # hidden field paths
    hidden_groups: set[str] = field(default_factory=set[str])  # hidden Field/FieldList paths


def _segments(name: str) -> list[str]:
    parts = name.split(".")
    if any(not p for p in parts):
        raise ValidationError(f"invalid field name {name!r} (empty path segment)")
    return parts


def collect(root: Component, *, include_root: bool = False) -> FormLayout:
    """Walk ``root`` and return its fields/groups by path (raises on duplicates)."""
    from ._bases import FormComponent, ValueComponent

    out = FormLayout()

    def visit(c: Component, prefix: tuple[str, ...], hidden: bool) -> None:
        hidden = hidden or c.get_prop("visible") is False
        kind = c.TYPE
        if kind in ("FieldList", "Field") and isinstance(nm := c.get_prop("name"), str) and nm:
            path = (*prefix, *_segments(nm))
            key = ".".join(path)
            if key in out.groups or key in out.fields:
                raise ValidationError(f"duplicate field name {key!r} in form")
            out.groups[key] = c
            if hidden:
                out.hidden_groups.add(key)
            if kind == "FieldList":
                items = list(c.children)
                out.lists[key] = len(items)
                for i, item in enumerate(items):
                    for k in item.children:
                        visit(k, (*path, str(i)), hidden or item.get_prop("visible") is False)
                return
            for k in c.children:
                visit(k, path, hidden)
            return
        if isinstance(c, ValueComponent) and "name" in c.PROPS:
            nm = c.get_prop("name")
            if isinstance(nm, str) and nm:
                key = ".".join((*prefix, *_segments(nm)))
                if key in out.fields or key in out.groups:
                    raise ValidationError(f"duplicate field name {key!r} in form")
                out.fields[key] = c
                if hidden:
                    out.hidden.add(key)
        if isinstance(c, FormComponent) and c is not root:
            return  # a nested form owns its own fields
        for lst in list(c._slots.values()):  # pyright: ignore[reportPrivateUsage]
            for k in list(lst):
                visit(k, prefix, hidden)

    with TREE_LOCK:
        if include_root:
            visit(root, (), False)
        else:
            for lst in list(root._slots.values()):  # pyright: ignore[reportPrivateUsage]
                for k in list(lst):
                    visit(k, (), False)
    _check_conflicts(out)
    return out


def _conflict(a: str, b: str) -> ValidationError:
    return ValidationError(f"conflicting field paths {a!r} and {b!r} in form")


def _check_conflicts(lay: FormLayout) -> None:
    """Value fields are leaves; paths inside a FieldList ``l`` are
    ``l.<item index>.<name>``. Anything else would make the nested values
    ambiguous (one value silently replacing another)."""
    paths = [*lay.fields, *lay.groups]
    for path in paths:
        parts = path.split(".")
        for i in range(1, len(parts)):
            head = ".".join(parts[:i])
            if head in lay.fields:
                raise _conflict(head, path)
            if head in lay.lists:
                rest = parts[i:]
                idx = rest[0]
                if (
                    len(rest) < 2
                    or not (idx.isascii() and idx.isdigit())
                    or str(int(idx)) != idx
                    or int(idx) >= lay.lists[head]
                ):
                    raise _conflict(head, path)


def nest(flat: Mapping[str, Any], lists: Mapping[str, int] | None = None) -> dict[str, Any]:
    """``{"a.b": 1, "l.0.x": 2}`` -> ``{"a": {"b": 1}, "l": [{"x": 2}]}``.

    ``lists`` gives FieldList paths and their item counts (empty lists stay
    ``[]``; list items are objects). Overlapping paths (``a`` and ``a.b``, a
    value at a list item index, a list path with a non-index or out-of-range
    segment) raise :class:`ValidationError` naming both paths; nothing is
    silently overwritten."""
    lists = dict(lists or {})
    root: dict[str, Any] = {}
    # Containers built here -> the path that created them (for messages);
    # anything else found in the tree is a submitted value (a leaf).
    made: dict[int, str] = {id(root): ""}

    def container(parts: Sequence[str], path: str) -> Any:
        cur: Any = root
        for i, p in enumerate(parts):
            here = ".".join(parts[: i + 1])
            if isinstance(cur, list):
                items = cast("list[Any]", cur)
                if not (p.isascii() and p.isdigit()) or int(p) >= len(items):
                    raise _conflict(made[id(items)], path)
                cur = items[int(p)]
                continue
            d = cast("dict[str, Any]", cur)
            if p not in d:
                if here in lists:
                    new: Any = [{} for _ in range(lists[here])]
                    for item in new:
                        made[id(item)] = here
                    made[id(new)] = here
                else:
                    new = {}
                    made[id(new)] = path
                d[p] = new
            elif id(d[p]) not in made:  # a value already sits here
                raise _conflict(here, path)
            cur = d[p]
        return cur

    for path in sorted(lists, key=lambda k: k.count(".")):
        container(path.split("."), path)
    for path, value in flat.items():
        parts = path.split(".")
        parent = container(parts[:-1], path)
        if isinstance(parent, list):
            raise _conflict(made[id(cast("list[Any]", parent))], path)  # list items are objects
        d = cast("dict[str, Any]", parent)
        if parts[-1] in d:
            existing = d[parts[-1]]
            raise _conflict(made.get(id(existing), path), path)
        d[parts[-1]] = value
    return root


def flatten(values: Mapping[str, Any], prefix: str = "") -> Iterator[tuple[str, Any]]:
    """Inverse of :func:`nest` for mappings: yields ``(path, leaf)``.
    Lists are leaves (FieldList values are handled by the list itself)."""
    for k, v in values.items():
        path = f"{prefix}{k}"
        if isinstance(v, Mapping):
            yield from flatten(cast("Mapping[str, Any]", v), path + ".")
        else:
            yield path, v


# ---------------------------------------------------------------- validators
def validator_arity(fn: Callable[..., Any]) -> int:
    """1: ``fn(value)``; 2: ``fn(value, values)`` (cross-field)."""
    if isinstance(fn, Rule):
        return 2
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return 1
    pos = [
        p for p in sig.parameters.values() if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    if any(p.kind is p.VAR_POSITIONAL for p in sig.parameters.values()) or len(pos) >= 2:
        return 2
    if not pos:
        raise ValidationError("a validator takes the value (and optionally the form values)")
    return 1


async def run_validator(
    fn: Callable[..., Any] | None,
    value: Any,
    values: Mapping[str, Any],
    window: WindowSession | None = None,
) -> FieldError | None:
    """A sync validator runs on a worker thread when there is a window."""
    from ._bases import _call_callback  # pyright: ignore[reportPrivateUsage]

    if fn is None:
        return None
    args = (value, values) if validator_arity(fn) == 2 else (value,)
    return FieldError.of(await _call_callback(window, "ui:validate", fn, *args))


def to_error(v: Any) -> FieldError | None:
    return FieldError.of(v)


# ---------------------------------------------------------------- field lists
def build_item(
    fl: Component,
    template: Callable[..., Any] | None,
    values: Mapping[str, Any] | None,
    item_factory: Callable[[], Component],
) -> Component:
    """Create one detached list item: run ``template`` inside it and assign
    ``values`` (relative paths) to the fields it created."""
    with detached():
        item = item_factory()
    if template is not None:
        n = len(
            [
                p
                for p in inspect.signature(template).parameters.values()
                if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty
            ]
        )
        with cast("Any", item):
            if n == 0:
                template()
            elif n == 1:
                template(dict(values or {}))
            else:
                raise ValidationError("FieldList template takes no argument or the item values")
    if values:
        layout = collect(item)
        for path, v in flatten(values):
            f = layout.fields.get(path)
            if f is not None:
                f.update(**{f.VALUE_PROP: v})
    return item


def mark_pristine(root: Component) -> None:
    """Current committed values become the initial values (not dirty)."""
    from ._bases import ValueComponent

    with TREE_LOCK:
        for c in root.walk():
            if isinstance(c, ValueComponent):
                c._initial = c._props.get(c.VALUE_PROP, UNSET)  # pyright: ignore[reportPrivateUsage]
                c._touched = False  # pyright: ignore[reportPrivateUsage]

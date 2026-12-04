"""Server-driven UI: a validated JSON/dict schema -> a component tree.

A schema node names a *registered component type* (the typed components of
``neutralino.ui``), its props (validated by the component's own contract),
children/slots and event bindings to *registered actions* (named Python
callables in an :class:`Actions` registry). Nothing in a schema is executed:
no code, no expressions, no callbacks, no imports. Unknown types, unknown or
invalid props, events the component does not have, actions that are not
registered, executable strings (``javascript:`` URLs, ``<script``, inline
``on…=`` handlers), oversize or too deep payloads are rejected with a
:class:`SchemaError` naming the path::

    actions = ui.schema.Actions()

    @actions.action("save")
    def save(ev: ui.schema.ActionEvent) -> None:
        print(ev.args, ev.values)

    tree = ui.schema.build(
        {
            "type": "Stack",
            "children": [
                {"type": "Title", "props": {"text": "Report", "order": 2}},
                {"type": "Button", "props": {"label": "Save"},
                 "on": {"click": {"action": "save", "args": {"id": 3}}}},
            ],
        },
        actions=actions,
    )
    page.add(tree.root)   # or build inside ``with app.page("/")``

Node keys: ``type`` (required), ``props``, ``children``, ``slots``
(``{slot: [nodes]}``), ``on`` (``{event: action | {action, args}}``), ``key``
(name for :attr:`SchemaTree.refs`, to update widgets live), ``provider``
(DataTable: a registered data provider) and ``item`` (FieldList: the nodes of
one item). ``unknown="placeholder"`` renders unknown types as a neutral
notice instead of failing (content from newer servers).
"""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, cast

from ..errors import ValidationError
from ..types import UNSET
from ._component import Component, detached, handler_arity
from ._events import Event
from ._protocol import check_value

__all__ = [
    "ActionEvent",
    "Actions",
    "SchemaError",
    "SchemaLimits",
    "SchemaTree",
    "build",
    "build_json",
    "registered_types",
]

NODE_KEYS: Final = frozenset(
    {"type", "props", "children", "slots", "on", "key", "provider", "item"}
)
NAME_RE: Final = re.compile(r"^[a-z][a-z0-9_.\-]{0,63}$")
KEY_RE: Final = re.compile(r"^[A-Za-z][A-Za-z0-9_\-]{0,63}$")
# Types a schema may never create: application-defined frontend code and
# DOM-escaping helpers. Everything else comes from the typed registry.
DENIED_TYPES: Final = frozenset({"CustomComponent", "Portal", "FocusTrap", "Hotkeys", "Page"})
# Props a schema may never set (trusted markup bypasses sanitising).
DENIED_PROPS: Final = frozenset({"trusted"})
# Markup props the component itself sanitizes in the page (DOMPurify): they
# carry untrusted documents, so they are screened by the sanitizer instead of
# being rejected for containing tags.
SANITIZED_PROPS: Final = frozenset({("Html", "html")})
_EXEC_RE: Final = re.compile(
    r"(?i)(?:^|[\s\"'=(])(?:javascript|vbscript|livescript)\s*:|data\s*:\s*(?:text/html|application/|image/svg)|<\s*script|<[^>]*\son[a-z]+\s*=|expression\s*\("
)


class SchemaError(ValidationError):
    """An invalid schema; ``path`` points at the offending node or value."""

    def __init__(self, path: str, message: str) -> None:
        super().__init__(f"{path}: {message}")
        self.path = path


@dataclass(frozen=True)
class SchemaLimits:
    """Bounds of one schema (applied before anything is built)."""

    max_bytes: int = 256 * 1024
    max_nodes: int = 2_000
    max_depth: int = 24
    max_string: int = 20_000
    max_args_bytes: int = 4_096


@dataclass
class ActionEvent:
    """What a registered action receives: the action ``name`` and its static
    ``args`` from the schema, the component event that triggered it
    (``event``, e.g. a ``RowActionEvent``), the ``sender`` and, for form
    submissions, the validated ``values``."""

    name: str
    args: dict[str, Any]
    event: Event | None
    sender: Component | None
    values: dict[str, Any] = field(default_factory=dict[str, Any])


class Actions:
    """Registry of named Python actions and table data providers a schema may
    reference. Handlers take no argument or one :class:`ActionEvent`; sync
    handlers run on a worker thread, async ones on the loop (like any UI
    callback)."""

    def __init__(self) -> None:
        self._actions: dict[str, Callable[..., Any]] = {}
        self._providers: dict[str, Callable[..., Any]] = {}

    def add(self, name: str, fn: Callable[..., Any]) -> None:
        if not NAME_RE.fullmatch(name):
            raise ValidationError(f"invalid action name {name!r}")
        if name in self._actions:
            raise ValidationError(f"action {name!r} is already registered")
        handler_arity(fn)  # 0 or 1 positional argument, checked now
        self._actions[name] = fn

    def action(self, name: str) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Decorator: ``@actions.action("save")``."""

        def deco(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.add(name, fn)
            return fn

        return deco

    def add_provider(self, name: str, fn: Callable[..., Any]) -> None:
        """A DataTable provider (``TableQuery -> TablePage``) usable as ``"provider": name``."""
        if not NAME_RE.fullmatch(name):
            raise ValidationError(f"invalid provider name {name!r}")
        if not callable(fn):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("provider must be callable")
        self._providers[name] = fn

    def __contains__(self, name: object) -> bool:
        return name in self._actions

    def names(self) -> list[str]:
        return sorted(self._actions)

    def _handler(self, name: str, args: dict[str, Any], event_name: str) -> Callable[..., Any]:
        fn = self._actions[name]
        wants = handler_arity(fn) == 1

        def make(ev: Event) -> ActionEvent:
            values = getattr(ev, "values", None)
            return ActionEvent(
                name=name,
                args=dict(args),
                event=ev,
                sender=ev.sender,
                values=dict(cast("dict[str, Any]", values)) if isinstance(values, dict) else {},
            )

        if inspect.iscoroutinefunction(fn):

            async def run_async(ev: Event) -> Any:
                return await (fn(make(ev)) if wants else fn())

            run_async.__name__ = f"action:{name}"
            return run_async

        def run(ev: Event) -> Any:
            return fn(make(ev)) if wants else fn()

        run.__name__ = f"action:{name}"
        return run


@dataclass
class SchemaTree:
    """A built tree: ``root`` plus the components named by ``key``."""

    root: Component
    refs: dict[str, Component]
    placeholders: list[str]


def registered_types() -> dict[str, type[Component]]:
    """Component types a schema may use (the typed registry minus denied ones)."""
    from . import components as comps

    out: dict[str, type[Component]] = {}
    for name in comps.__all__:
        cls = getattr(comps, name, None)
        if (
            isinstance(cls, type)
            and issubclass(cls, Component)
            and getattr(cls, "TYPE", None) == name
            and name not in DENIED_TYPES
        ):
            out[name] = cls
    return out


def _check_strings(v: Any, path: str, limits: SchemaLimits) -> None:
    stack: list[tuple[Any, str]] = [(v, path)]
    while stack:
        x, p = stack.pop()
        if isinstance(x, str):
            if len(x) > limits.max_string:
                raise SchemaError(p, f"text longer than {limits.max_string} characters")
            if _EXEC_RE.search(x):
                raise SchemaError(
                    p, "executable content (script, javascript: URL or inline handler)"
                )
        elif isinstance(x, Mapping):
            for k, item in cast("Mapping[str, Any]", x).items():
                if k.startswith("__"):
                    raise SchemaError(p, f"reserved key {k!r}")
                stack.append((item, f"{p}.{k}"))
        elif isinstance(x, list):
            for i, item in enumerate(cast("list[Any]", x)):
                stack.append((item, f"{p}[{i}]"))


def _preflight(spec: Any, limits: SchemaLimits) -> None:
    if not isinstance(spec, Mapping):
        raise SchemaError("root", "a schema is an object with a type")
    try:
        check_value(spec, max_depth=limits.max_depth * 4, path="root")
    except ValidationError as err:
        raise SchemaError("root", f"not plain bounded JSON ({err})") from None
    size = len(json.dumps(spec, separators=(",", ":"), ensure_ascii=False).encode())
    if size > limits.max_bytes:
        raise SchemaError("root", f"schema is {size} bytes (limit {limits.max_bytes})")


Unknown = Literal["error", "placeholder"]


class _Builder:
    def __init__(
        self,
        actions: Actions | None,
        limits: SchemaLimits,
        unknown: Unknown,
        types: Mapping[str, type[Component]],
    ) -> None:
        self.actions = actions or Actions()
        self.limits = limits
        self.unknown: Unknown = unknown
        self.types = types
        self.nodes = 0
        self.refs: dict[str, Component] = {}
        self.placeholders: list[str] = []

    def node(self, spec: Any, path: str, depth: int) -> Component:
        if depth > self.limits.max_depth:
            raise SchemaError(path, f"nested deeper than {self.limits.max_depth}")
        self.nodes += 1
        if self.nodes > self.limits.max_nodes:
            raise SchemaError(path, f"more than {self.limits.max_nodes} nodes")
        if not isinstance(spec, Mapping):
            raise SchemaError(path, "a node is an object with a type")
        m = cast("Mapping[str, Any]", spec)
        bad = set(m) - NODE_KEYS
        if bad:
            raise SchemaError(path, f"unknown node keys {sorted(bad)}")
        tname = m.get("type")
        if not isinstance(tname, str):
            raise SchemaError(path, "type must be a string")
        cls = self.types.get(tname)
        if cls is None:
            if self.unknown == "placeholder" and re.fullmatch(
                r"[A-Za-z][A-Za-z0-9_.\-]{0,63}", tname
            ):
                self.placeholders.append(f"{path}:{tname}")
                return self._placeholder(tname)
            raise SchemaError(path, f"unknown or not allowed component type {tname!r}")
        props = m.get("props", {})
        if not isinstance(props, Mapping):
            raise SchemaError(f"{path}.props", "props must be an object")
        props = dict(cast("Mapping[str, Any]", props))
        allowed = set(cls.PROPS) | set(Component._COMMON)  # pyright: ignore[reportPrivateUsage]
        for k in props:
            if k in DENIED_PROPS or k.startswith(("on_", "_")) or k not in allowed:
                raise SchemaError(f"{path}.props.{k}", f"{tname} has no schema prop {k!r}")
        _check_strings(
            {k: v for k, v in props.items() if (tname, k) not in SANITIZED_PROPS},
            f"{path}.props",
            self.limits,
        )
        kwargs: dict[str, Any] = dict(props)
        # DataTable data comes from a registered provider, never from the schema.
        if "provider" in m:
            pname = m["provider"]
            if "provider" not in inspect.signature(cls.__init__).parameters:
                raise SchemaError(f"{path}.provider", f"{tname} takes no provider")
            fn = self.actions._providers.get(pname) if isinstance(pname, str) else None  # pyright: ignore[reportPrivateUsage]
            if fn is None:
                raise SchemaError(f"{path}.provider", f"provider {pname!r} is not registered")
            kwargs["provider"] = fn
        if "item" in m:
            if tname != "FieldList":
                raise SchemaError(f"{path}.item", "only a FieldList has an item template")
            items = m["item"]
            if not isinstance(items, list):
                raise SchemaError(f"{path}.item", "item is a list of nodes")
            item_specs = cast("list[Any]", items)

            def template(specs: list[Any] = item_specs, p: str = path, d: int = depth) -> None:
                # called inside the new FieldListItem: build and attach there
                from ._component import _build_stack  # pyright: ignore[reportPrivateUsage]

                sub = _Builder(self.actions, self.limits, self.unknown, self.types)
                built = [sub.node(s, f"{p}.item[{i}]", d + 1) for i, s in enumerate(specs)]
                stack = _build_stack.get()
                for c in built:
                    stack[-1].add(c)

            # validate the item nodes once now (the template rebuilds them per item)
            probe = _Builder(self.actions, self.limits, self.unknown, self.types)
            probe.nodes = self.nodes
            for i, s in enumerate(item_specs):
                probe.node(s, f"{path}.item[{i}]", depth + 1).remove()
            self.nodes = probe.nodes

            kwargs["template"] = template
        try:
            with detached():
                comp = cls(**kwargs)
        except ValidationError as err:
            raise SchemaError(f"{path}.props", str(err)) from None
        except TypeError as err:
            raise SchemaError(f"{path}.props", f"invalid props for {tname}: {err}") from None
        for ev_name, binding in self._bindings(m.get("on"), cls, path):
            action, args = binding
            comp.on(ev_name, self.actions._handler(action, args, ev_name))  # pyright: ignore[reportPrivateUsage]
        kids = m.get("children", [])
        if not isinstance(kids, list):
            raise SchemaError(f"{path}.children", "children is a list of nodes")
        if kids and not cls.CHILDREN:
            raise SchemaError(f"{path}.children", f"{tname} takes no children")
        for i, k in enumerate(cast("list[Any]", kids)):
            comp.add(self.node(k, f"{path}.children[{i}]", depth + 1))
        slots = m.get("slots", {})
        if not isinstance(slots, Mapping):
            raise SchemaError(f"{path}.slots", "slots is an object of node lists")
        for sname, sk in cast("Mapping[str, Any]", slots).items():
            if sname not in cls.SLOTS:
                raise SchemaError(f"{path}.slots.{sname}", f"{tname} has no slot {sname!r}")
            if not isinstance(sk, list):
                raise SchemaError(f"{path}.slots.{sname}", "a slot is a list of nodes")
            for i, k in enumerate(cast("list[Any]", sk)):
                comp.add(self.node(k, f"{path}.slots.{sname}[{i}]", depth + 1), slot=sname)
        key = m.get("key")
        if key is not None:
            if not isinstance(key, str) or not KEY_RE.fullmatch(key):
                raise SchemaError(f"{path}.key", "key: letters, digits, '_' and '-'")
            if key in self.refs:
                raise SchemaError(f"{path}.key", f"duplicate key {key!r}")
            self.refs[key] = comp
        return comp

    def _bindings(
        self, on: Any, cls: type[Component], path: str
    ) -> list[tuple[str, tuple[str, dict[str, Any]]]]:
        if on is None:
            return []
        if not isinstance(on, Mapping):
            raise SchemaError(f"{path}.on", "on is an object {event: action}")
        out: list[tuple[str, tuple[str, dict[str, Any]]]] = []
        for ev_name, b in cast("Mapping[str, Any]", on).items():
            p = f"{path}.on.{ev_name}"
            if ev_name not in cls.EVENTS:
                raise SchemaError(p, f"{cls.TYPE} has no event {ev_name!r}")
            if isinstance(b, str):
                action, args = b, {}
            elif isinstance(b, Mapping):
                bm = cast("Mapping[str, Any]", b)
                if set(bm) - {"action", "args"}:
                    raise SchemaError(p, "a binding is {action, args}")
                action, args = bm.get("action"), bm.get("args", {})
            else:
                raise SchemaError(p, "a binding is an action name or {action, args}")
            if not isinstance(action, str) or action not in self.actions:
                raise SchemaError(p, f"action {action!r} is not registered")
            if not isinstance(args, Mapping):
                raise SchemaError(f"{p}.args", "args is an object")
            _check_strings(args, f"{p}.args", self.limits)
            if len(json.dumps(args)) > self.limits.max_args_bytes:
                raise SchemaError(
                    f"{p}.args", f"args larger than {self.limits.max_args_bytes} bytes"
                )
            out.append((ev_name, (action, dict(cast("Mapping[str, Any]", args)))))
        return out

    def _placeholder(self, tname: str) -> Component:
        from .components import Alert

        with detached():
            return Alert(
                title="Unsupported content",
                text=f"This view contains a block of type '{tname}' that this app cannot show.",
                color="gray",
                variant="light",
            )


def build(
    spec: Mapping[str, Any],
    *,
    actions: Actions | None = None,
    unknown: Literal["error", "placeholder"] = "error",
    limits: SchemaLimits | None = None,
    types: Sequence[str] | None = None,
) -> SchemaTree:
    """Validate ``spec`` and build its component tree.

    Built inside a container's ``with`` block, the root attaches there like
    any component; otherwise it is detached (``parent.add(tree.root)``).
    ``types`` narrows the allowed component types further (an allowlist).
    The whole schema is validated before anything is attached: on error
    nothing is added and :class:`SchemaError` names the path."""
    from ._component import TREE_LOCK, _build_stack  # pyright: ignore[reportPrivateUsage]

    if unknown not in ("error", "placeholder"):
        raise ValidationError("unknown must be 'error' or 'placeholder'")
    lim = limits or SchemaLimits()
    _preflight(spec, lim)
    reg = registered_types()
    if types is not None:
        extra = set(types) - set(reg)
        if extra:
            raise ValidationError(f"not registered types: {sorted(extra)}")
        reg = {k: v for k, v in reg.items() if k in set(types)}
    b = _Builder(actions, lim, unknown, reg)
    root = b.node(spec, "root", 0)
    stack = _build_stack.get()
    if stack:
        with TREE_LOCK:
            stack[-1].add(root)
    return SchemaTree(root=root, refs=b.refs, placeholders=b.placeholders)


def build_json(
    text: str | bytes,
    *,
    actions: Actions | None = None,
    unknown: Literal["error", "placeholder"] = "error",
    limits: SchemaLimits | None = None,
    types: Sequence[str] | None = None,
) -> SchemaTree:
    """:func:`build` from JSON text (size checked before parsing; NaN and
    duplicate keys rejected)."""
    lim = limits or SchemaLimits()
    raw = text.encode() if isinstance(text, str) else text
    if len(raw) > lim.max_bytes:
        raise SchemaError("root", f"schema is {len(raw)} bytes (limit {lim.max_bytes})")

    def no_dupes(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        d: dict[str, Any] = {}
        for k, v in pairs:
            if k in d:
                raise SchemaError("root", f"duplicate key {k!r}")
            d[k] = v
        return d

    def no_const(c: str) -> Any:
        raise SchemaError("root", f"{c} is not JSON")

    try:
        spec = json.loads(raw, object_pairs_hook=no_dupes, parse_constant=no_const)
    except (ValueError, RecursionError) as err:
        if isinstance(err, SchemaError):
            raise
        raise SchemaError("root", f"invalid JSON ({type(err).__name__})") from None
    return build(spec, actions=actions, unknown=unknown, limits=lim, types=types)


# ---------------------------------------------------------------- dynamic forms
FIELD_KEYS: Final = frozenset(
    {
        "name",
        "type",
        "label",
        "description",
        "placeholder",
        "default",
        "required",
        "options",
        "min",
        "max",
        "min_length",
        "max_length",
        "pattern",
        "pattern_message",
        "matches_field",
        "message",
        "visible_when",
        "fields",
        "min_items",
        "max_items",
        "add_label",
        "sync",
        "disabled",
    }
)
FORM_KEYS: Final = frozenset(
    {"fields", "submit_label", "reset_label", "cancelable", "validate_on", "submit_action"}
)
FIELD_TYPES: Final = (
    "text",
    "email",
    "password",
    "textarea",
    "number",
    "integer",
    "select",
    "multiselect",
    "segmented",
    "checkbox",
    "switch",
    "date",
    "group",
    "list",
)
MAX_FORM_FIELDS: Final = 1_000
_DATE_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _iso_date_rule() -> Any:
    import datetime as _dt

    from .validators import Rule

    def check(v: Any, _: Mapping[str, Any]) -> bool:
        return (
            isinstance(v, str) and bool(_DATE_RE.fullmatch(v)) and bool(_dt.date.fromisoformat(v))
        )

    return Rule("date", check, "Use a date like 2024-12-31")


def _predicate(spec: Any, path: str) -> Callable[[Mapping[str, Any]], bool]:
    """``visible_when`` as data: ``{field, equals | not_equals | in | not_empty}``."""
    from .validators import _lookup  # pyright: ignore[reportPrivateUsage]

    if not isinstance(spec, Mapping):
        raise SchemaError(path, "visible_when is {field, equals|not_equals|in|not_empty}")
    m = cast("Mapping[str, Any]", spec)
    ops = set(m) - {"field"}
    if (
        not isinstance(m.get("field"), str)
        or len(ops) != 1
        or not ops
        <= {
            "equals",
            "not_equals",
            "in",
            "not_empty",
        }
    ):
        raise SchemaError(path, "visible_when is {field, equals|not_equals|in|not_empty}")
    target: str = m["field"]
    op = ops.pop()
    arg = m[op]
    if op == "in" and not isinstance(arg, list):
        raise SchemaError(path, "visible_when.in must be a list")
    if op == "not_empty" and arg is not True:
        raise SchemaError(path, "visible_when.not_empty must be true")

    def when(values: Mapping[str, Any]) -> bool:
        v = _lookup(values, target)
        if op == "equals":
            return v == arg
        if op == "not_equals":
            return v != arg
        if op == "in":
            return v in cast("list[Any]", arg)
        return v not in (None, "", [], False)

    return when


class _FormBuilder:
    def __init__(self, limits: SchemaLimits) -> None:
        self.limits = limits
        self.count = 0
        self.conditions: list[tuple[Component, Callable[[Mapping[str, Any]], bool]]] = []

    def fields(self, specs: Any, path: str, depth: int) -> None:
        if not isinstance(specs, list) or not specs:
            raise SchemaError(path, "fields is a non-empty list")
        if depth > 6:
            raise SchemaError(path, "groups/lists nested deeper than 6")
        names: set[str] = set()
        for i, f in enumerate(cast("list[Any]", specs)):
            self.field(f, f"{path}[{i}]", depth, names)

    def field(self, spec: Any, path: str, depth: int, names: set[str]) -> None:
        from . import components as c
        from . import validators as v

        self.count += 1
        if self.count > MAX_FORM_FIELDS:
            raise SchemaError(path, f"more than {MAX_FORM_FIELDS} fields")
        if not isinstance(spec, Mapping):
            raise SchemaError(path, "a field is an object")
        m = cast("Mapping[str, Any]", spec)
        bad = set(m) - FIELD_KEYS
        if bad:
            raise SchemaError(path, f"unknown field keys {sorted(bad)}")
        _check_strings(m, path, self.limits)
        name, ftype = m.get("name"), m.get("type", "text")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", name):
            raise SchemaError(f"{path}.name", "a field name: letters, digits and '_'")
        if name in names:
            raise SchemaError(f"{path}.name", f"duplicate field {name!r}")
        names.add(name)
        if ftype not in FIELD_TYPES:
            raise SchemaError(f"{path}.type", f"one of {list(FIELD_TYPES)}")
        rule_keys = ("min", "max", "min_length", "max_length", "pattern", "pattern_message")
        rule_keys += ("matches_field", "message")
        rule_spec: dict[str, Any] = {k: m[k] for k in rule_keys if k in m}
        if ftype not in ("number", "integer") and {"min", "max"} & set(rule_spec):
            raise SchemaError(path, "min/max apply to number fields (use min_length/max_length)")
        common: dict[str, Any] = {"name": name}
        for k in ("label", "description", "placeholder"):
            if k in m:
                common[k] = m[k]
        if "required" in m:
            if not isinstance(m["required"], bool):
                raise SchemaError(f"{path}.required", "expected a boolean")
            common["required"] = m["required"]
        if "disabled" in m:
            common["disabled"] = m["disabled"]
        if "sync" in m:
            common["sync"] = m["sync"]
        options = m.get("options")
        try:
            comp: Component
            with detached():
                if ftype == "group":
                    legend: Any = m.get("label", UNSET)
                    comp = c.Field(name=name, legend=legend)
                    with comp:
                        self.fields(m.get("fields"), f"{path}.fields", depth + 1)
                elif ftype == "list":
                    item_specs = m.get("fields")
                    self._probe(item_specs, f"{path}.fields", depth + 1)

                    def template(specs: Any = item_specs, p: str = path, d: int = depth) -> None:
                        sub = _FormBuilder(self.limits)
                        sub.fields(specs, f"{p}.fields", d + 1)

                    kw: dict[str, Any] = {"name": name, "template": template}
                    for k in ("min_items", "max_items", "add_label", "label", "description"):
                        if k in m:
                            kw[k] = m[k]
                    default = m.get("default", [])
                    if not isinstance(default, list):
                        raise SchemaError(f"{path}.default", "a list default is a list of objects")
                    kw["initial"] = cast("list[Any]", default)
                    comp = c.FieldList(**kw)
                else:
                    comp = self._input(ftype, common, m, options, rule_spec, path)
        except ValidationError as err:
            if isinstance(err, SchemaError):
                raise
            raise SchemaError(path, str(err)) from None
        if ftype in ("group", "list"):
            if rule_spec:
                raise SchemaError(path, "validation keys apply to inputs, not groups/lists")
        else:
            try:
                rule = v.from_spec(rule_spec) if rule_spec else None
            except ValidationError as err:
                raise SchemaError(path, str(err)) from None
            extra: list[Any] = []
            if ftype == "email":
                extra.append(v.email())
            elif ftype == "integer":
                extra.append(v.integer())
            elif ftype == "date":
                extra.append(_iso_date_rule())
            elif ftype in ("select", "segmented", "multiselect") and options is not None:
                extra.append(v.one_of(cast("list[Any]", options)))
            rules = [r for r in (*extra, rule) if r is not None]
            if rules:
                cast("Any", comp).validator = rules[0] if len(rules) == 1 else v.all_of(*rules)
        if "visible_when" in m:
            self.conditions.append((comp, _predicate(m["visible_when"], f"{path}.visible_when")))
        from ._component import _build_stack  # pyright: ignore[reportPrivateUsage]

        _build_stack.get()[-1].add(comp)

    def _probe(self, specs: Any, path: str, depth: int) -> None:
        from .components import FieldListItem

        with detached():
            probe = FieldListItem()
        sub = _FormBuilder(self.limits)
        sub.count = self.count
        with probe:
            sub.fields(specs, path, depth)
        self.count = sub.count
        probe.remove()

    def _input(
        self,
        ftype: str,
        common: dict[str, Any],
        m: Mapping[str, Any],
        options: Any,
        rule_spec: dict[str, Any],
        path: str,
    ) -> Component:
        from . import components as c

        default = m.get("default")
        if ftype in ("select", "multiselect", "segmented"):
            if not isinstance(options, list) or not options:
                raise SchemaError(f"{path}.options", f"a {ftype} needs options")
        elif options is not None:
            raise SchemaError(f"{path}.options", f"a {ftype} field has no options")
        kw = dict(common)
        opts: Any = cast("Any", options)
        if ftype in ("text", "email", "date", "password", "textarea"):
            if "max_length" in rule_spec and ftype != "password":
                kw["max_length"] = rule_spec["max_length"]
            cls = {"password": c.PasswordInput, "textarea": c.Textarea}.get(ftype, c.TextInput)
            return cls(value="" if default is None else default, **kw)
        if ftype in ("number", "integer"):
            for k in ("min", "max"):
                if k in rule_spec:
                    kw[k] = rule_spec[k]
            if ftype == "integer":
                kw["allow_decimal"] = False
            return c.NumberInput(**({"value": default} if default is not None else {}), **kw)
        if ftype == "select":
            if default is not None:
                kw["value"] = default
            return c.Select(data=opts, **kw)
        if ftype == "multiselect":
            return c.MultiSelect(data=opts, value=default if default is not None else [], **kw)
        if ftype == "segmented":
            kw.pop("label", None)
            kw.pop("description", None)
            kw.pop("placeholder", None)
            kw.pop("required", None)
            return c.SegmentedControl(
                data=opts, value=default if default is not None else opts[0], **kw
            )
        kw.pop("placeholder", None)
        cls2 = c.Checkbox if ftype == "checkbox" else c.Switch
        return cls2(checked=bool(default) if default is not None else False, **kw)


def build_form(
    schema: Mapping[str, Any],
    *,
    form_cls: type[Component] | None = None,
    actions: Actions | None = None,
    on_submit: Callable[..., Any] | None = None,
    validate: Callable[[dict[str, Any]], Any] | None = None,
    limits: SchemaLimits | None = None,
) -> Component:
    """A ``ui.Form`` from a declarative form schema (see ``Form.from_schema``)."""
    from . import components as c

    lim = limits or SchemaLimits()
    _preflight(schema, lim)
    bad = set(schema) - FORM_KEYS
    if bad:
        raise SchemaError("form", f"unknown form keys {sorted(bad)}")
    _check_strings({k: v for k, v in schema.items() if k != "fields"}, "form", lim)
    cls = form_cls or c.Form
    kw: dict[str, Any] = {}
    for k in ("cancelable", "validate_on"):
        if k in schema:
            kw[k] = schema[k]
    handlers: list[Callable[..., Any]] = []
    if on_submit is not None:
        handlers.append(on_submit)
    sa = schema.get("submit_action")
    if sa is not None:
        if actions is None or not isinstance(sa, str) or sa not in actions:
            raise SchemaError("form.submit_action", f"action {sa!r} is not registered")
        handlers.append(actions._handler(sa, {}, "submit"))  # pyright: ignore[reportPrivateUsage]
    try:
        with detached():
            form = cls(validate=validate, **kw)  # type: ignore[call-arg]
    except ValidationError as err:
        raise SchemaError("form", str(err)) from None
    fb = _FormBuilder(lim)
    with cast("Any", form):
        fb.fields(schema.get("fields"), "form.fields", 0)
        with c.Group(gap="xs"):
            c.Button(str(schema.get("submit_label", "Submit")), type="submit")
            if "reset_label" in schema:
                c.Button(str(schema["reset_label"]), type="reset", variant="default")
    for h in handlers:
        form.on("submit", h)
    from ._bases import FormComponent

    assert isinstance(form, FormComponent)
    for comp, when in fb.conditions:
        form.show_when(comp, when)
    from ._component import _build_stack  # pyright: ignore[reportPrivateUsage]

    stack = _build_stack.get()
    if stack:
        stack[-1].add(form)
    return form

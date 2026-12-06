"""Retained component tree: typed props, slots, ownership and events.

Every mutation happens under one re-entrant tree lock and is turned into a
queued wire operation for the window that owns the node (if it is mounted).
Nothing here blocks on the event loop, so components may be changed from
sync callbacks, async callbacks and background threads alike.
"""

from __future__ import annotations

import contextlib
import contextvars
import datetime as _dt
import inspect
import itertools
import math
import re
import threading
from collections.abc import Callable, Generator, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Generic, Literal, Self, TypeVar, cast, overload

from ..errors import ValidationError
from ..types import UNSET, Unset
from ._protocol import check_value, to_wire

if TYPE_CHECKING:
    from ._session import WindowSession

__all__ = [
    "BREAKPOINTS",
    "Breakpoint",
    "Component",
    "Container",
    "EventSpec",
    "Prop",
    "PropSpec",
    "Subscription",
    "detached",
]

T = TypeVar("T")
C = TypeVar("C", bound="Component")

TREE_LOCK = threading.RLock()
_ids = itertools.count(1)
_build_stack: contextvars.ContextVar[tuple[Container, ...]] = contextvars.ContextVar(
    "neutralino_ui_build_stack", default=()
)
_DETACHED: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "neutralino_ui_detached", default=False
)

# --------------------------------------------------------------- prop types
_KINDS = frozenset(
    {
        "string",
        "number",
        "integer",
        "boolean",
        "enum",
        "size",
        "color",
        "json",
        "string_list",
        "number_list",
        "options",
        "date",
        "datetime",
        "time",
        "dates",
        "datetimes",
        "schedule_events",
        "records",
        "style",
        "icon",
        "url",
        "any_scalar",
    }
)
_URL_RE = re.compile(
    r"^((?i:https?)://[^\s<>\"'`\\]{1,2000}|(?i:mailto):[^\s<>\"'`\\]{1,500}|#[A-Za-z0-9_\-./~%]{0,500})$"
)


@dataclass(frozen=True)
class PropSpec:
    """Contract of one property (generated from contracts/ui/components)."""

    name: str
    wire: str
    kind: str
    nullable: bool = False
    values: tuple[Any, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    max_items: int | None = None

    def __post_init__(self) -> None:
        if self.kind not in _KINDS:
            raise ValueError(f"unknown prop kind {self.kind!r}")


@dataclass(frozen=True)
class EventSpec:
    """Contract of one event: wire name and the event class handlers receive."""

    name: str
    event_class: str = "Event"
    always: bool = False  # the renderer always emits it (value commits, close requests)
    payload: PropSpec | None = None  # typed ``value`` carried by the event, if any


_SIZE_TOKENS = frozenset({"xs", "sm", "md", "lg", "xl"})
BREAKPOINTS: tuple[str, ...] = ("xs", "sm", "md", "lg", "xl")
Breakpoint = Literal["xs", "sm", "md", "lg", "xl"]


def _number(spec: PropSpec, v: Any, path: str) -> float | int:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise ValidationError(f"{path}: expected a number, got {type(v).__name__}")
    if isinstance(v, float) and not math.isfinite(v):
        raise ValidationError(f"{path}: NaN/Infinity is not allowed")
    if spec.minimum is not None and v < spec.minimum:
        raise ValidationError(f"{path}: {v} is below the minimum {spec.minimum}")
    if spec.maximum is not None and v > spec.maximum:
        raise ValidationError(f"{path}: {v} is above the maximum {spec.maximum}")
    return v


def _iso_date(v: Any, path: str) -> str:
    if isinstance(v, _dt.datetime):
        return v.date().isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, str):
        try:
            return _dt.date.fromisoformat(v).isoformat()
        except ValueError:
            pass
    raise ValidationError(f"{path}: expected an ISO date (YYYY-MM-DD) or datetime.date")


def _wall(v: _dt.datetime) -> str:
    """``YYYY-MM-DD HH:MM:SS`` wall time (the dates renderer's format).

    Aware values are shown in the local time zone of this machine (the page
    runs on the same machine); components with a ``timezone`` convert them
    to that zone before this. Sub-second precision is dropped.
    """
    if v.tzinfo is not None and v.utcoffset() is not None:
        v = v.astimezone().replace(tzinfo=None)
    return v.replace(microsecond=0, tzinfo=None).isoformat(sep=" ")


def _iso_datetime(v: Any, path: str) -> str:
    if isinstance(v, _dt.datetime):
        return _wall(v)
    if isinstance(v, str) and len(v) <= 64:
        try:
            return _wall(_dt.datetime.fromisoformat(v))
        except ValueError:
            pass
    raise ValidationError(f"{path}: expected an ISO datetime or datetime.datetime")


def _iso_date_or_datetime(v: Any, path: str) -> str:
    """A date (``YYYY-MM-DD``) or, when it carries a time, a datetime."""
    if isinstance(v, _dt.datetime):
        return _wall(v)
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, str) and len(v) <= 64:
        if len(v) == 10:
            return _iso_date(v, path)
        return _iso_datetime(v, path)
    raise ValidationError(f"{path}: expected an ISO date/datetime or datetime.date")


def _date_values(v: Any, path: str, one: Callable[[Any, str], str]) -> Any:
    """One date-like value, or a sequence (range/multiple) of them or None."""
    if isinstance(v, (str, _dt.date)):
        return one(v, path)
    if isinstance(v, Sequence):
        items = list(cast("Sequence[Any]", v))
        if len(items) > 1_000:
            raise ValidationError(f"{path}: more than 1000 dates")
        return [None if x is None else one(x, f"{path}[{i}]") for i, x in enumerate(items)]
    raise ValidationError(f"{path}: expected a date, a datetime or a sequence of them")


def _iso_time(v: Any, path: str) -> str:
    if isinstance(v, _dt.time):
        return v.isoformat(timespec="seconds")
    if isinstance(v, str):
        try:
            return _dt.time.fromisoformat(v).isoformat(timespec="seconds")
        except ValueError:
            pass
    raise ValidationError(f"{path}: expected an ISO time (HH:MM[:SS]) or datetime.time")


def _option(v: Any, path: str) -> dict[str, Any]:
    if isinstance(v, str):
        return {"value": v, "label": v}
    if isinstance(v, Mapping):
        m = cast("Mapping[str, Any]", v)
        unknown = set(m) - {"value", "label", "disabled", "group", "description"}
        if unknown:
            raise ValidationError(f"{path}: unknown option keys {sorted(unknown)}")
        value = m.get("value")
        if not isinstance(value, str):
            raise ValidationError(f"{path}: option value must be a string")
        out: dict[str, Any] = {"value": value, "label": str(m.get("label", value))}
        if "disabled" in m:
            out["disabled"] = bool(m["disabled"])
        for k in ("group", "description"):
            if k in m:
                if not isinstance(m[k], str):
                    raise ValidationError(f"{path}: option {k} must be a string")
                out[k] = m[k]
        return out
    raise ValidationError(f"{path}: options are strings or {{value, label}} mappings")


def convert(spec: PropSpec, v: Any, path: str = "") -> Any:
    """Validate ``v`` against ``spec`` and return its wire value."""
    path = path or spec.name
    if v is None:
        if spec.nullable:
            return None
        raise ValidationError(f"{path}: None is not allowed (omit the argument for the default)")
    k = spec.kind
    if k in ("string", "color", "icon"):
        if not isinstance(v, str):
            raise ValidationError(f"{path}: expected str, got {type(v).__name__}")
        if spec.max_items is not None and len(v) > spec.max_items:
            raise ValidationError(f"{path}: longer than {spec.max_items} characters")
        return v
    if k == "url":
        # Links: http(s), mailto: or an in-app "#/route"/fragment; nothing else
        # (javascript:, data:, file:, relative paths) reaches the page.
        if not isinstance(v, str) or not _URL_RE.fullmatch(v):
            raise ValidationError(
                f"{path}: only http(s)://, mailto: or #fragment links are allowed"
            )
        return v
    if k == "boolean":
        if not isinstance(v, bool):
            raise ValidationError(f"{path}: expected bool, got {type(v).__name__}")
        return v
    if k == "number":
        return _number(spec, v, path)
    if k == "integer":
        if isinstance(v, bool) or not isinstance(v, int):
            raise ValidationError(f"{path}: expected int, got {type(v).__name__}")
        return _number(spec, v, path)
    if k == "enum":
        if v not in spec.values:
            raise ValidationError(f"{path}: {v!r} is not one of {list(spec.values)}")
        return v
    if k == "size":
        if isinstance(v, str):
            return v
        return _number(spec, v, path)
    if k == "any_scalar":
        if isinstance(v, (str, bool)):
            return v
        return _number(spec, v, path)
    if k == "date":
        return _iso_date(v, path)
    if k == "datetime":
        return _iso_datetime(v, path)
    if k == "time":
        return _iso_time(v, path)
    if k == "dates":
        return _date_values(v, path, _iso_date_or_datetime)
    if k == "datetimes":
        return _date_values(v, path, _iso_datetime)
    if k == "schedule_events":
        # ScheduleEvent objects (``to_wire()``) or plain records
        if isinstance(v, (str, Mapping)) or not isinstance(v, Sequence):
            raise ValidationError(f"{path}: expected a sequence of schedule events")
        items: list[Any] = []
        for i, e in enumerate(cast("Sequence[Any]", v)):
            to = getattr(e, "to_wire", None)
            if callable(to):
                items.append(to())
            elif isinstance(e, Mapping):
                items.append(e)
            else:
                raise ValidationError(f"{path}[{i}]: expected a ScheduleEvent or a mapping")
        check_value(items, path=path, max_items=max(10_000, len(items)))
        return to_wire(items)
    if k == "string_list":
        if isinstance(v, str) or not isinstance(v, Sequence):
            raise ValidationError(f"{path}: expected a sequence of str")
        items = list(cast("Sequence[Any]", v))
        for i, s in enumerate(items):
            if not isinstance(s, str):
                raise ValidationError(f"{path}[{i}]: expected str")
        return items
    if k == "number_list":
        if isinstance(v, str) or not isinstance(v, Sequence):
            raise ValidationError(f"{path}: expected a sequence of numbers")
        return [_number(spec, x, f"{path}[{i}]") for i, x in enumerate(cast("Sequence[Any]", v))]
    if k == "options":
        if isinstance(v, str) or not isinstance(v, Sequence):
            raise ValidationError(f"{path}: expected a sequence of options")
        return [_option(o, f"{path}[{i}]") for i, o in enumerate(cast("Sequence[Any]", v))]
    if k == "style":
        if not isinstance(v, Mapping):
            raise ValidationError(f"{path}: expected a mapping of CSS properties")
        out: dict[str, Any] = {}
        for key, val in cast("Mapping[Any, Any]", v).items():
            if not isinstance(key, str) or not key.replace("-", "").isalnum():
                raise ValidationError(f"{path}: invalid CSS property name {key!r}")
            if isinstance(val, bool) or not isinstance(val, (str, int, float)):
                raise ValidationError(f"{path}.{key}: CSS values are str or numbers")
            if isinstance(val, str) and ("url(" in val.lower() or "expression(" in val.lower()):
                raise ValidationError(f"{path}.{key}: url()/expression() not allowed in styles")
            out[key] = val
        check_value(out, path=path)
        return out
    if k == "records":
        if isinstance(v, (str, Mapping)) or not isinstance(v, Sequence):
            raise ValidationError(f"{path}: expected a sequence of mappings")
        rows = list(cast("Sequence[Any]", v))
        for i, r in enumerate(rows):
            if not isinstance(r, Mapping):
                raise ValidationError(f"{path}[{i}]: expected a mapping")
        check_value(rows, path=path, max_items=max(10_000, len(rows)))
        return to_wire(rows)
    # json
    check_value(v, path=path)
    return to_wire(v)


# ---------------------------------------------------------- descriptors
class Prop(Generic[T]):
    """Typed property descriptor bound to a :class:`PropSpec` of the class."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __set_name__(self, owner: type, name: str) -> None:
        self.name = name

    @overload
    def __get__(self, obj: None, objtype: type | None = None) -> Prop[T]: ...
    @overload
    def __get__(self, obj: Component, objtype: type | None = None) -> T: ...
    def __get__(self, obj: Component | None, objtype: type | None = None) -> Prop[T] | T:
        if obj is None:
            return self
        return cast("T", obj._read_prop(self.name))  # pyright: ignore[reportPrivateUsage]

    def __set__(self, obj: Component, value: T) -> None:
        obj.set_prop(self.name, value)


# ----------------------------------------------------------- subscriptions
class Subscription:
    """Returned by :meth:`Component.on`; ``dispose()`` removes the handler."""

    def __init__(self, dispose: Callable[[], None]) -> None:
        self._dispose: Callable[[], None] | None = dispose

    @property
    def active(self) -> bool:
        return self._dispose is not None

    def dispose(self) -> None:
        fn, self._dispose = self._dispose, None
        if fn is not None:
            fn()

    def __enter__(self) -> Subscription:
        return self

    def __exit__(self, *exc: object) -> None:
        self.dispose()


def handler_arity(fn: Callable[..., Any]) -> int:
    """0 (no-arg action) or 1 (receives the event). Deterministic, never guesses."""
    if not callable(fn):
        raise ValidationError("event handler must be callable")
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError) as err:
        raise ValidationError(f"cannot inspect handler signature: {err}") from None
    positional = [
        p
        for p in sig.parameters.values()
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD) and p.default is p.empty
    ]
    if any(p.kind is p.VAR_POSITIONAL for p in sig.parameters.values()):
        return 1
    kw_required = [
        p for p in sig.parameters.values() if p.kind is p.KEYWORD_ONLY and p.default is p.empty
    ]
    if kw_required:
        raise ValidationError("event handlers cannot have required keyword-only parameters")
    if len(positional) > 1:
        raise ValidationError(
            f"event handler takes {len(positional)} required arguments; expected 0 or 1 (event)"
        )
    return len(positional)


@dataclass
class _Handler:
    fn: Callable[..., Any]
    arity: int
    token: object = field(default_factory=object)


# ------------------------------------------------------------- components
@contextlib.contextmanager
def detached() -> Generator[None]:
    """Construct components without attaching them to the enclosing container."""
    tok = _DETACHED.set(True)
    try:
        yield
    finally:
        _DETACHED.reset(tok)


class Component:
    """Base of every UI component.

    Properties are typed (validated on assignment) and each change is sent to
    the window that shows the component as one queued, coalesced operation.
    ``id`` is stable for the component's lifetime.
    """

    TYPE: ClassVar[str] = "Component"
    PROPS: ClassVar[Mapping[str, PropSpec]] = {}
    EVENTS: ClassVar[Mapping[str, EventSpec]] = {}
    SLOTS: ClassVar[tuple[str, ...]] = ()
    CHILDREN: ClassVar[bool] = False

    _COMMON: ClassVar[Mapping[str, PropSpec]] = {
        "visible": PropSpec("visible", "visible", "boolean"),
        "classes": PropSpec("classes", "className", "string"),
        "styles": PropSpec("styles", "style", "style"),
        "aria_label": PropSpec("aria_label", "aria-label", "string"),
        # Responsive visibility (Mantine ``visibleFrom``/``hiddenFrom`` breakpoints).
        "visible_from": PropSpec("visible_from", "visibleFrom", "enum", values=BREAKPOINTS),
        "hidden_from": PropSpec("hidden_from", "hiddenFrom", "enum", values=BREAKPOINTS),
    }

    def __init__(
        self,
        *,
        props: Mapping[str, Any] | None = None,
        slots: Mapping[str, Component | Sequence[Component] | None] | None = None,
        handlers: Mapping[str, Callable[..., Any] | None] | None = None,
        children: Sequence[Component] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
        visible_from: Breakpoint | Unset = UNSET,
        hidden_from: Breakpoint | Unset = UNSET,
    ) -> None:
        self._id = f"n{next(_ids)}"
        self._props: dict[str, Any] = {}  # python name -> wire value
        self._handlers: dict[str, list[_Handler]] = {}
        self._parent: Component | None = None
        self._slot: str | None = None
        self._slots: dict[str, list[Component]] = {}
        self._window: WindowSession | None = None
        self._auto = False
        self._disposed = False
        self._value_rev = 0
        self._cleanup: list[Callable[[], None]] = []
        for name, value in (props or {}).items():
            if value is UNSET:
                continue
            self._props[name] = self._convert(name, value)
        for name, value in (
            ("visible", visible),
            ("classes", " ".join(classes) if isinstance(classes, (list, tuple)) else classes),
            ("styles", styles),
            ("aria_label", aria_label),
            ("visible_from", visible_from),
            ("hidden_from", hidden_from),
        ):
            if value is not UNSET:
                self._props[name] = convert(self._COMMON[name], value)
        for ev, fn in (handlers or {}).items():
            if fn is not None:
                self._add_handler(ev, fn)
        build = _build_stack.get()
        parent = build[-1] if build and not _DETACHED.get() else None
        claimed: list[tuple[str, Component]] = []
        for slot, comp in (slots or {}).items():
            if comp is None:
                continue
            if slot not in self.SLOTS:
                raise ValidationError(f"{self.TYPE} has no slot {slot!r}")
            items = [comp] if isinstance(comp, Component) else list(comp)
            claimed.extend((slot, c) for c in items)
        if children:
            if not self.CHILDREN:
                raise ValidationError(f"{self.TYPE} does not take children")
            claimed.extend(("children", c) for c in children)
        with TREE_LOCK:
            for slot, c in claimed:
                self._claim(c, parent)
                self._link(c, slot, None)
            if parent is not None:
                parent._attach(self, "children", None, auto=True)  # pyright: ignore[reportPrivateUsage]

    # ------------------------------------------------------------ identity
    @property
    def id(self) -> str:
        return self._id

    @property
    def parent(self) -> Component | None:
        return self._parent

    @property
    def disposed(self) -> bool:
        return self._disposed

    @property
    def children(self) -> tuple[Component, ...]:
        """Read-only view of the default ``children`` slot."""
        with TREE_LOCK:
            return tuple(self._slots.get("children", ()))

    def slot(self, name: str) -> tuple[Component, ...]:
        with TREE_LOCK:
            return tuple(self._slots.get(name, ()))

    def __repr__(self) -> str:
        return f"<{self.TYPE} {self._id}>"

    @classmethod
    def _spec(cls, name: str) -> PropSpec:
        spec = cls.PROPS.get(name) or cls._COMMON.get(name)
        if spec is None:
            raise ValidationError(f"{cls.TYPE} has no property {name!r}")
        return spec

    # ----------------------------------------------------------- props
    def get_prop(self, name: str) -> Any:
        self._spec(name)
        with TREE_LOCK:
            v = self._props.get(name, UNSET)
        return v if v is UNSET else self._from_wire(name, v)

    def _read_prop(self, name: str) -> Any:
        """The typed attribute view of a property (``component.value``);
        inputs override it to give an unset text value as ``""``."""
        return self.get_prop(name)

    def _from_wire(self, name: str, wire_value: Any) -> Any:
        """Python view of a stored wire value (typed date components override it)."""
        return wire_value

    def set_prop(self, name: str, value: Any) -> None:
        self.update(**{name: value})

    def update(self, **props: Any) -> None:
        """Validate and set several properties atomically (one operation)."""
        self._check_alive()
        converted: dict[str, Any] = {}
        for name, value in props.items():
            spec = self._spec(name)
            converted[name] = UNSET if value is UNSET else self._convert(name, value, spec)
        with TREE_LOCK:
            changed: dict[str, Any] = {}
            for name, value in converted.items():
                old = self._props.get(name, UNSET)
                if value is UNSET:
                    if old is UNSET:
                        continue
                    del self._props[name]
                    changed.setdefault("__unset", []).append(self._spec(name).wire)
                    continue
                if old == value and type(old) is type(value):
                    continue
                self._props[name] = value
                changed[self._spec(name).wire] = value
            if not changed:
                return
            value_prop = self._value_prop()
            if value_prop is not None and value_prop in converted:
                self._value_rev += 1
                changed["__vrev"] = self._value_rev
            if self._window is not None:
                self._window.queue_set(self, changed)

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        """Validate one property value (subclasses add domain checks)."""
        return convert(spec or self._spec(name), value)

    def _commit_from_client(self, name: str, wire_value: Any) -> Any:
        """Store a value the frontend committed (no echo back to the page)."""
        spec = self._spec(name)
        value = convert(spec, wire_value)
        with TREE_LOCK:
            old = self._props.get(name, UNSET)
            self._props[name] = value
        return old

    def _value_prop(self) -> str | None:
        return None

    @property
    def visible(self) -> bool:
        v = self.get_prop("visible")
        return True if v is UNSET else bool(v)

    @visible.setter
    def visible(self, value: bool) -> None:
        self.set_prop("visible", value)

    @property
    def classes(self) -> str | Unset:
        return cast("str | Unset", self.get_prop("classes"))

    @classes.setter
    def classes(self, value: str | Sequence[str]) -> None:
        self.set_prop("classes", value if isinstance(value, str) else " ".join(value))

    @property
    def styles(self) -> Mapping[str, str | int | float] | Unset:
        return cast("Mapping[str, str | int | float] | Unset", self.get_prop("styles"))

    @styles.setter
    def styles(self, value: Mapping[str, str | int | float]) -> None:
        self.set_prop("styles", value)

    # ----------------------------------------------------------- events
    def on(self, event: str, handler: Callable[..., Any]) -> Subscription:
        """Add ``handler`` for ``event``; returns a disposable subscription."""
        self._check_alive()
        h = self._add_handler(event, handler)

        def remove() -> None:
            with TREE_LOCK:
                lst = self._handlers.get(event, [])
                if h in lst:
                    lst.remove(h)
                    if not lst:
                        del self._handlers[event]
                        if self._window is not None:
                            self._window.queue_events_changed(self)

        return Subscription(remove)

    def _add_handler(self, event: str, fn: Callable[..., Any]) -> _Handler:
        if event not in self.EVENTS:
            raise ValidationError(f"{self.TYPE} has no event {event!r} (has {sorted(self.EVENTS)})")
        h = _Handler(fn, handler_arity(fn))
        with TREE_LOCK:
            first = event not in self._handlers
            self._handlers.setdefault(event, []).append(h)
            if first and self._window is not None:
                self._window.queue_events_changed(self)
        return h

    def handlers(self, event: str) -> list[_Handler]:
        with TREE_LOCK:
            return list(self._handlers.get(event, ()))

    def wire_events(self) -> list[str]:
        return sorted(
            name for name, spec in self.EVENTS.items() if spec.always or name in self._handlers
        )

    # ------------------------------------------------------- tree structure
    def _check_alive(self) -> None:
        if self._disposed:
            raise ValidationError(f"{self!r} was removed (disposed)")

    def _claim(self, child: Component, auto_parent: Component | None) -> None:
        """Take ``child`` for an explicit slot/children argument.

        A child auto-attached to the container being built (because it was
        constructed inside the same ``with`` block) is moved; any other
        attached component must be detached explicitly first.
        """
        if child is self:
            raise ValidationError("a component cannot contain itself")
        child._check_alive()  # pyright: ignore[reportPrivateUsage]
        p = child._parent  # pyright: ignore[reportPrivateUsage]
        if p is None:
            return
        if child._auto and p is auto_parent:  # pyright: ignore[reportPrivateUsage]
            p._unlink(child)  # pyright: ignore[reportPrivateUsage]
            return
        raise ValidationError(
            f"{child!r} is already attached to {p!r}; call .detach() first or use .move_to()"
        )

    def _attach(self, child: Component, slot: str, index: int | None, *, auto: bool) -> None:
        with TREE_LOCK:
            self._check_alive()
            if slot != "children" and slot not in self.SLOTS:
                raise ValidationError(f"{self.TYPE} has no slot {slot!r}")
            if slot == "children" and not self.CHILDREN:
                raise ValidationError(f"{self.TYPE} does not take children")
            if child._parent is not None:  # pyright: ignore[reportPrivateUsage]
                raise ValidationError(f"{child!r} is already attached; detach it first")
            anc: Component | None = self
            while anc is not None:
                if anc is child:
                    raise ValidationError("attaching would create a cycle")
                anc = anc._parent  # pyright: ignore[reportPrivateUsage]
            self._link(child, slot, index)
            child._auto = auto  # pyright: ignore[reportPrivateUsage]

    def _link(self, child: Component, slot: str, index: int | None) -> None:
        cw = child._window  # pyright: ignore[reportPrivateUsage]
        if cw is not None and self._window is not None and cw is not self._window:
            raise ValidationError("a component cannot move between windows")
        lst = self._slots.setdefault(slot, [])
        if index is None or index >= len(lst):
            index = len(lst)
        lst.insert(index, child)
        child._parent, child._slot = self, slot  # pyright: ignore[reportPrivateUsage]
        child._auto = False  # pyright: ignore[reportPrivateUsage]
        if self._window is not None:
            self._window.adopt(self, child, slot, index)

    def _unlink(self, child: Component) -> None:
        slot = child._slot or "children"  # pyright: ignore[reportPrivateUsage]
        lst = self._slots.get(slot, [])
        if child in lst:
            lst.remove(child)
        if not lst:
            self._slots.pop(slot, None)
        child._parent, child._slot, child._auto = None, None, False  # pyright: ignore[reportPrivateUsage]
        if child._window is not None:  # pyright: ignore[reportPrivateUsage]
            child._window.release(child, self)  # pyright: ignore[reportPrivateUsage]

    def add(self, child: C, *, slot: str = "children", index: int | None = None) -> C:
        """Attach a detached component (explicit composition)."""
        child._check_alive()  # pyright: ignore[reportPrivateUsage]
        self._attach(child, slot, index, auto=False)
        return child

    def detach(self) -> Component:
        """Remove from the parent but keep the component (it can be re-added)."""
        with TREE_LOCK:
            if self._parent is not None:
                self._parent._unlink(self)  # pyright: ignore[reportPrivateUsage]
        return self

    def move_to(
        self, parent: Component, *, slot: str = "children", index: int | None = None
    ) -> None:
        """Re-parent within the same window (one ``move`` operation when mounted)."""
        with TREE_LOCK:
            self._check_alive()
            if self._parent is parent and (self._slot or "children") == slot:
                lst = parent._slots.get(slot, [])  # pyright: ignore[reportPrivateUsage]
                lst.remove(self)
                idx = len(lst) if index is None or index > len(lst) else index
                lst.insert(idx, self)
                if parent._window is not None:  # pyright: ignore[reportPrivateUsage]
                    parent._window.queue_move(self, parent, slot, idx)  # pyright: ignore[reportPrivateUsage]
                return
            self.detach()
            parent._attach(self, slot, index, auto=False)  # pyright: ignore[reportPrivateUsage]

    def remove(self) -> None:
        """Detach and dispose: handlers and cleanups run, later updates raise."""
        with TREE_LOCK:
            if self._disposed:
                return
            self.detach()
            self._dispose_tree()

    def _dispose_tree(self) -> None:
        for lst in list(self._slots.values()):
            for c in list(lst):
                c._dispose_tree()  # pyright: ignore[reportPrivateUsage]
        self._disposed = True
        self._handlers.clear()
        cleanups, self._cleanup = self._cleanup, []
        for fn in cleanups:
            with contextlib.suppress(Exception):
                fn()

    def clear(self, slot: str = "children") -> None:
        """Remove (and dispose) every child of ``slot``."""
        with TREE_LOCK:
            for c in list(self._slots.get(slot, ())):
                c.remove()

    def walk(self) -> Iterator[Component]:
        yield self
        for lst in list(self._slots.values()):
            for c in list(lst):
                yield from c.walk()

    # ---------------------------------------------------------- serialise
    def to_node(self) -> dict[str, Any]:
        """Wire node: {id, type, props, slots, events, vrev}."""
        props = {self._spec(k).wire: v for k, v in self._props.items()}
        node: dict[str, Any] = {"id": self._id, "type": self.TYPE, "props": props}
        if self._slots:
            node["slots"] = {
                name: [c.to_node() for c in lst] for name, lst in self._slots.items() if lst
            }
        ev = self.wire_events()
        if ev:
            node["events"] = ev
        if self._value_prop() is not None:
            node["vrev"] = self._value_rev
        extra = self._extra_node()
        if extra:
            node.update(extra)
        return node

    def _extra_node(self) -> dict[str, Any] | None:
        return None

    # --------------------------------------------------- frontend commands
    def _command(self, command: str, args: Mapping[str, Any] | None = None) -> None:
        """Fire-and-forget command to the page (no-op when not mounted)."""
        w = self._window
        if w is not None:
            w.command_nowait(self, command, dict(args or {}))

    def focus(self) -> None:
        """Move keyboard focus to the component (when mounted)."""
        self._command("focus")

    def scroll_into_view(
        self,
        *,
        smooth: bool = False,
        align: Literal["start", "center", "end", "nearest"] = "nearest",
    ) -> None:
        """Scroll the page so the component is visible (when mounted)."""
        sm: Any = smooth
        if not isinstance(sm, bool):
            raise ValidationError("smooth must be a bool")
        if align not in ("start", "center", "end", "nearest"):
            raise ValidationError("align must be start, center, end or nearest")
        self._command("scroll_into_view", {"smooth": smooth, "align": align})

    # ------------------------------------------------ event dispatch hook
    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        """Validate and apply a frontend event; returns the event object to dispatch."""
        from ._events import Event

        spec = self.EVENTS.get(name)
        if spec is not None and spec.payload is not None:
            extra = set(payload) - {"value"}
            if extra:
                raise ValidationError(
                    f"{self.TYPE}.{name}: unexpected payload keys {sorted(extra)}"
                )
            value = convert(spec.payload, payload.get("value"), f"{self.TYPE}.{name}")
            return Event(name=name, sender=self, payload={"value": value})
        return Event(name=name, sender=self, payload=dict(payload))

    def _add_cleanup(self, fn: Callable[[], None]) -> None:
        self._cleanup.append(fn)


class Container(Component):
    """A component with a ``children`` slot; usable as a context manager."""

    CHILDREN: ClassVar[bool] = True
    _tokens: list[tuple[contextvars.Token[tuple[Container, ...]], contextvars.Token[bool]]]

    def __enter__(self) -> Self:
        self._check_alive()
        tokens = self.__dict__.setdefault("_tokens", [])
        tokens.append((_build_stack.set((*_build_stack.get(), self)), _DETACHED.set(False)))
        return self

    def __exit__(self, *exc: object) -> None:
        tb, td = self._tokens.pop()
        _DETACHED.reset(td)
        _build_stack.reset(tb)

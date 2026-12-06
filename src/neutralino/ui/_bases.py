"""Behavioural base classes used by generated components.

Generated wrappers (``components/_generated.py``) only declare contracts and
typed signatures; the behaviour of inputs, overlays, forms, tables and charts
lives here.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
from collections import deque
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal, cast

from ..errors import NeutralinoError, RpcError, ValidationError
from ..types import UNSET, Unset
from . import _charts
from ._component import TREE_LOCK, Component, Container, PropSpec, Subscription, convert
from ._events import ChangeEvent, Event, RowActionEvent, SubmitEvent, TableEvent
from ._protocol import check_value, to_wire
from .validators import FieldError

if TYPE_CHECKING:
    from ._forms import FormLayout
    from ._session import WindowSession

__all__ = [
    "MAX_CUSTOM_EVENT_BYTES",
    "ChartComponent",
    "CustomBase",
    "CustomComponentError",
    "FormComponent",
    "HotkeysBase",
    "OverlayComponent",
    "TableComponent",
    "TablePage",
    "TableQuery",
    "ValueComponent",
    "ValueContainer",
]

log = logging.getLogger("neutralino.ui")

Validator = Callable[..., Any]
"""``validator(value)`` or ``validator(value, values)`` (values of the whole
form by path) returning ``None`` when valid or an error (``str`` or
``ui.validators.FieldError``), possibly awaitable."""

SyncPolicy = Literal["change", "debounce", "blur"]
SYNC_POLICIES: tuple[str, ...] = ("change", "debounce", "blur")


def _window_or_raise(comp: Component) -> WindowSession:
    w = comp._window  # pyright: ignore[reportPrivateUsage]
    if w is None or not w.live:
        raise RpcError("DISCONNECTED", f"{comp!r} is not shown in a mounted window")
    return w


class ValueComponent(Component):
    """An input with a committed ``value`` owned by Python.

    The page keeps the draft while the user types and commits it according to
    ``SYNC`` (``change``: every change, ``debounce``: after a pause and on
    blur, ``blur``: on blur only). Form submissions always carry the current
    draft. Assigning ``value`` from Python wins: the page replaces the draft
    and drops older pending edits (edit revisions, ``vrev``).
    """

    VALUE_PROP: ClassVar[str] = "value"
    CHANGE_EVENT: ClassVar[str] = "change"
    SYNC: ClassVar[str] = "change"

    _VALUE_COMMON: ClassVar[Mapping[str, PropSpec]] = {
        # Per-instance commit policy (overrides the contract's ``SYNC``).
        "sync": PropSpec("sync", "sync", "enum", values=SYNC_POLICIES),
    }

    def __init__(
        self,
        *,
        validator: Validator | None = None,
        sync: SyncPolicy | Unset = UNSET,
        **kw: Any,
    ) -> None:
        super().__init__(**kw)
        self.validator: Validator | None = validator
        if sync is not UNSET:
            self._props["sync"] = convert(self._VALUE_COMMON["sync"], sync)
        # Form state: the value a form ``reset()`` returns to, and whether the
        # user committed a change since (``touched``).
        self._initial: Any = self._props.get(self.VALUE_PROP, UNSET)
        self._touched = False

    @property
    def touched(self) -> bool:
        """The user committed a change of this input (since construction or
        the last form ``reset``)."""
        return self._touched

    @property
    def dirty(self) -> bool:
        """The committed value differs from the initial value."""
        return self._stored_value() != self._or_empty(self._initial)

    def _empty_value(self) -> Any:
        """The wire value of an input that has none: ``""`` for a text input
        (its string value cannot be ``None``), otherwise ``None`` (no value)."""
        spec = self.PROPS.get(self.VALUE_PROP)
        if spec is not None and spec.kind == "string" and not spec.nullable:
            return ""
        return None

    def _or_empty(self, wire: Any) -> Any:
        """``wire``, or the text input's empty value for ``UNSET``."""
        if wire is UNSET:
            empty = self._empty_value()
            return UNSET if empty is None else empty
        return wire

    def _stored_value(self) -> Any:
        """The committed wire value; an untouched text input reads ``""``."""
        with TREE_LOCK:
            return self._or_empty(self._props.get(self.VALUE_PROP, UNSET))

    def _read_prop(self, name: str) -> Any:
        # ``get_prop`` keeps reporting UNSET (generated bindings rely on it).
        v = self.get_prop(name)
        return self._or_empty(v) if name == self.VALUE_PROP else v

    def _form(self) -> FormComponent | None:
        p = self.parent
        while p is not None:
            if isinstance(p, FormComponent):
                return p
            p = p.parent
        return None

    @classmethod
    def _spec(cls, name: str) -> PropSpec:
        spec = cls._VALUE_COMMON.get(name)
        return spec if spec is not None else super()._spec(name)

    @property
    def sync(self) -> SyncPolicy:
        """Effective commit policy: ``change`` (every change), ``debounce``
        (after a pause, on blur and before any action) or ``blur`` (on blur,
        Enter and before any action/submit). Form submissions always carry
        the current draft whatever the policy."""
        v = self.get_prop("sync")
        return cast("SyncPolicy", self.SYNC if v is UNSET else v)

    @sync.setter
    def sync(self, value: SyncPolicy) -> None:
        self.set_prop("sync", value)

    def _value_prop(self) -> str | None:
        return self.VALUE_PROP

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        if name != self.CHANGE_EVENT:
            return super()._on_client_event(name, payload)  # typed payloads are validated
        if "value" not in payload:
            raise ValidationError("change event without value")
        new = payload["value"]
        spec = self._spec(self.VALUE_PROP)
        convert(spec, new)  # validates type before committing
        self._check_client_value(new)
        old = self._commit_from_client(self.VALUE_PROP, new)
        self._touched = True
        form = self._form()
        if form is not None:
            form._field_committed(self)  # pyright: ignore[reportPrivateUsage]
        return ChangeEvent(
            name=name,
            sender=self,
            payload=dict(payload),
            value=self.get_prop(self.VALUE_PROP),
            previous=None if old is UNSET else self._from_wire(self.VALUE_PROP, old),
        )

    def _check_client_value(self, value: Any) -> None:
        """Server-side re-check of declared constraints (the page's are advisory)."""
        limit = self._props.get("max_length") if "max_length" in self.PROPS else None
        if isinstance(limit, int) and isinstance(value, str) and len(value) > limit:
            raise ValidationError(f"value longer than max_length {limit}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return
        lo = self._props.get("min") if "min" in self.PROPS else None
        hi = self._props.get("max") if "max" in self.PROPS else None
        if isinstance(lo, (int, float)) and value < lo:
            raise ValidationError(f"value below min {lo}")
        if isinstance(hi, (int, float)) and value > hi:
            raise ValidationError(f"value above max {hi}")

    def _check_submitted_value(self, value: Any) -> None:
        """The same declared constraints, for a value arriving in a form
        submission (errors go back to the field instead of reverting it)."""
        self._check_client_value(value)

    async def fetch_value(self) -> Any:
        """Ask the page for the current draft (may be newer than ``value``)."""
        w = _window_or_raise(self)
        result = await w.command(self, "get_value")
        if isinstance(result, Mapping) and "value" in result:
            return cast("Mapping[str, Any]", result)["value"]
        raise RpcError("PROTOCOL_ERROR", "page returned no value")

    def get_value(self, timeout: float = 10.0) -> Any:
        """Blocking :meth:`fetch_value` for worker threads (refuses the loop thread)."""
        w = _window_or_raise(self)
        loop = w.loop
        assert loop is not None
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            raise RuntimeError(
                "get_value() blocks: use 'await component.fetch_value()' in async code"
            )
        return asyncio.run_coroutine_threadsafe(self.fetch_value(), loop).result(timeout)

    def reset(self) -> None:
        """Clear the field error (the value is kept; assign ``value`` to change it)."""
        if "error" in self.PROPS:
            self.update(error=UNSET)

    async def run_validator(
        self, value: Any, values: Mapping[str, Any] | None = None
    ) -> FieldError | None:
        """Run ``validator`` (``(value)`` or ``(value, values)``): ``None`` or a typed error."""
        from ._forms import run_validator

        return await run_validator(self.validator, value, values or {}, self._window)


class ValueContainer(ValueComponent, Container):
    """A value input that also holds children (RadioGroup, CheckboxGroup, ...)."""

    CHILDREN: ClassVar[bool] = True


class OverlayComponent(Container):
    """Modal/Drawer-like overlay: ``opened`` is Python-owned; ``close`` requests
    (Escape, overlay click, close button) set it to False and call ``on_close``;
    ``open`` (user-toggled popovers and menus) sets it to True.

    A contract ``value`` (for example the ``step`` of a Tour) is committed from
    the page like a :class:`ValueComponent` value and sends a ``ChangeEvent``."""

    VALUE_PROP: ClassVar[str] = ""  # empty: no committed value
    CHANGE_EVENT: ClassVar[str] = "change"

    def _value_prop(self) -> str | None:
        return self.VALUE_PROP or None

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        if name == "close":
            self._commit_from_client("opened", False)
        elif name == "open" and "open" in self.EVENTS:
            self._commit_from_client("opened", True)
        elif self.VALUE_PROP and name == self.CHANGE_EVENT:
            if "value" not in payload:
                raise ValidationError("change event without value")
            convert(self._spec(self.VALUE_PROP), payload["value"])  # type check before commit
            old = self._commit_from_client(self.VALUE_PROP, payload["value"])
            return ChangeEvent(
                name=name,
                sender=self,
                payload=dict(payload),
                value=self.get_prop(self.VALUE_PROP),
                previous=None if old is UNSET else old,
            )
        return Event(name=name, sender=self, payload=dict(payload))

    def open(self) -> None:
        self.update(opened=True)

    def close(self) -> None:
        self.update(opened=False)


# ------------------------------------------------------------------ forms
class FormComponent(Container):
    """A form: submission carries a complete snapshot of its named fields.

    Fields are the named value components inside the form; ``ui.Field``
    scopes and ``ui.FieldList`` items prefix their names, so values are
    nested by dot path and errors are keyed by path (see ``_forms``). Hidden
    fields are neither validated nor submitted.

    Submitting validates the snapshot in Python (types, declared constraints
    such as ``min``/``max``, ``max_length``, date bounds and FieldList
    ``min_items``/``max_items``, ``required``, field validators with
    ``(value)`` or ``(value, values)``, then ``validate``),
    commits all values atomically and calls ``on_submit`` with the nested
    values; errors go back to the fields. Concurrent submissions of the same
    form are rejected (the page disables submit while one is pending); a
    running async ``on_submit`` can be cancelled (``cancel_submit`` or the
    page's Cancel button when ``cancelable``).
    """

    def __init__(
        self,
        *,
        validate: Callable[[dict[str, Any]], Any] | None = None,
        **kw: Any,
    ) -> None:
        super().__init__(**kw)
        self.validate_fn = validate
        self._submitting = False
        self._submit_task: asyncio.Task[None] | None = None
        self._cancel_requested = False
        self.last_values: dict[str, Any] = {}
        self.errors: dict[str, FieldError] = {}
        """Errors of the last validation by path (``""``: form-level)."""
        self._conditions: list[tuple[Component, Callable[[Mapping[str, Any]], Any]]] = []
        # Per-field validation generation (field id -> counter), see _validate_field.
        self._validation_gen: dict[str, int] = {}

    @classmethod
    def from_schema(
        cls,
        schema: Mapping[str, Any],
        *,
        actions: Any = None,
        on_submit: Callable[..., Any] | None = None,
        validate: Callable[[dict[str, Any]], Any] | None = None,
    ) -> Any:
        """Build a form from a declarative schema (server-driven forms)::

            {"fields": [{"name": "email", "type": "email", "label": "E-mail",
                         "required": true},
                        {"name": "kind", "type": "select", "options": ["a", "b"]},
                        {"name": "vat", "type": "text", "pattern": "[A-Z]{2}\\d+",
                         "visible_when": {"field": "kind", "equals": "b"}},
                        {"name": "lines", "type": "list", "fields": [...]}],
             "submit_label": "Save", "submit_action": "save_order"}

        Field types: text, email, password, textarea, number, integer, select,
        multiselect, segmented, checkbox, switch, date (ISO text), group
        (nested ``ui.Field``), list (``ui.FieldList``). Validation keys
        (required, min/max, min_length/max_length, pattern, matches_field)
        become ``ui.validators`` rules; ``visible_when`` is data
        (``{field, equals|not_equals|in|not_empty}``). Nothing is evaluated;
        ``submit_action`` must be registered in ``actions``
        (``ui.schema.Actions``). Invalid schemas raise ``ui.schema.SchemaError``."""
        from .schema import build_form

        return build_form(
            schema,
            form_cls=cls,
            actions=actions,
            on_submit=on_submit,
            validate=validate,
        )

    # ------------------------------------------------------------ structure
    def layout(self) -> FormLayout:
        """Fields, groups (Field/FieldList) and hidden paths of this form."""
        from ._forms import collect

        return collect(self)

    def fields(self) -> dict[str, ValueComponent]:
        """Named value components inside this form (path -> component)."""
        return self.layout().fields

    def field(self, path: str) -> ValueComponent:
        """The input at ``path`` (``KeyError`` if there is none)."""
        return self.fields()[path]

    def _committed(self, f: ValueComponent) -> Any:
        """Committed value, typed (dates as ``date``/``datetime`` ...)."""
        v = f._read_prop(f.VALUE_PROP)  # pyright: ignore[reportPrivateUsage]
        return None if v is UNSET else v

    @staticmethod
    def _wire(f: ValueComponent) -> Any:
        """Committed value as stored on the wire (what submit converts/commits);
        an input without a value gives its empty value (``""`` or ``None``)."""
        with TREE_LOCK:
            v = f._props.get(f.VALUE_PROP, UNSET)  # pyright: ignore[reportPrivateUsage]
        return f._empty_value() if v is UNSET else v  # pyright: ignore[reportPrivateUsage]

    @staticmethod
    def _typed(f: ValueComponent, wire: Any) -> Any:
        return None if wire is None else f._from_wire(f.VALUE_PROP, wire)  # pyright: ignore[reportPrivateUsage]

    def values(self) -> dict[str, Any]:
        """Committed values of the visible fields, nested by path."""
        from ._forms import nest

        lay = self.layout()
        flat = {p: self._committed(f) for p, f in lay.fields.items() if p not in lay.hidden}
        return nest(flat, _visible_lists(lay))

    def _all_values(self, lay: FormLayout | None = None) -> dict[str, Any]:
        from ._forms import nest

        lay = lay or self.layout()
        return nest({p: self._committed(f) for p, f in lay.fields.items()}, lay.lists)

    @property
    def dirty(self) -> bool:
        """Some field (or list structure) differs from its initial value."""
        return bool(self.dirty_fields())

    def dirty_fields(self) -> list[str]:
        """Paths of fields whose committed value differs from the initial one
        (and of FieldLists whose items were added, removed or moved)."""
        lay = self.layout()
        out = [p for p, f in lay.fields.items() if f.dirty]
        out += [p for p, g in lay.groups.items() if getattr(g, "dirty", False) is True]
        return sorted(out)

    @property
    def touched(self) -> frozenset[str]:
        """Paths of the fields the user changed (since construction/reset)."""
        return frozenset(p for p, f in self.layout().fields.items() if f.touched)

    def is_touched(self, path: str) -> bool:
        return path in self.touched

    @property
    def submitting(self) -> bool:
        return self._submitting

    # ------------------------------------------------------ conditional fields
    def show_when(
        self, component: Component, when: Callable[[Mapping[str, Any]], Any]
    ) -> Subscription:
        """Conditional field: ``component`` is visible while
        ``when(values)`` is truthy (``values``: all committed values, nested).
        Re-evaluated after every committed change in the form and, with the
        submitted snapshot, before validation; hidden fields are not
        validated or submitted."""
        if not callable(when):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("show_when needs a callable")
        entry = (component, when)
        with TREE_LOCK:
            self._conditions.append(entry)
            self._apply_conditions(self._all_values())

        def remove() -> None:
            with TREE_LOCK:
                if entry in self._conditions:
                    self._conditions.remove(entry)

        sub = Subscription(remove)
        component._add_cleanup(sub.dispose)  # pyright: ignore[reportPrivateUsage]
        return sub

    def _apply_conditions(self, values: Mapping[str, Any]) -> None:
        for comp, when in list(self._conditions):
            if comp.disposed:
                continue
            show = bool(when(values))
            if comp.visible != show:
                comp.update(visible=show)

    def _field_committed(self, f: ValueComponent) -> None:
        """A field committed a page change (under the tree lock)."""
        if self._conditions:
            self._apply_conditions(self._all_values())
        if "validate_on" in self.PROPS and self.get_prop("validate_on") == "change":
            w = self._window
            if w is not None and w.live:
                gen = self._validation_gen.get(f.id, 0) + 1
                self._validation_gen[f.id] = gen
                w.call_soon(self._validate_field, f, gen, label="ui:validate")

    async def _validate_field(self, f: ValueComponent, gen: int | None = None) -> None:
        """Validate one field after a committed change. ``gen`` is the
        field's validation generation at commit time: a result that is no
        longer the newest (a later change or a submission started since) is
        discarded, so a slow validation of an older value cannot overwrite
        a newer result."""
        if f.disposed:
            return
        lay = self.layout()
        path = next((p for p, x in lay.fields.items() if x is f), None)
        if path is None or path in lay.hidden:
            return
        v = self._committed(f)
        err: FieldError | None
        if _required(f) and _empty(v):
            err = FieldError("required", "Required")
        else:
            err = await f.run_validator(v, self._all_values(lay))
        with TREE_LOCK:
            if gen is not None and self._validation_gen.get(f.id) != gen:
                return  # superseded
            if err is None:
                self.errors.pop(path, None)
            else:
                self.errors[path] = err
            if "error" in f.PROPS and not f.disposed:
                f.update(error=str(err) if err else UNSET)

    # --------------------------------------------------------------- errors
    def set_errors(self, errors: Mapping[str, Any]) -> None:
        """Show errors by path (``None``/``""`` clears one); key ``""`` is the
        form-level error. Paths may name fields, ``ui.Field`` scopes or
        ``ui.FieldList`` lists. Use it for server checks outside a submission
        (e.g. a debounced availability check)."""
        lay = self.layout()
        with TREE_LOCK:
            for path, raw in errors.items():
                err = FieldError.of(raw)
                target: Component | None = (
                    self if path == "" else lay.fields.get(path) or lay.groups.get(path)
                )
                if target is None:
                    raise ValidationError(f"no field {path!r} in form")
                if err is None:
                    self.errors.pop(path, None)
                else:
                    self.errors[path] = err
                if "error" in target.PROPS:
                    target.update(error=str(err) if err else UNSET)

    def clear_errors(self) -> None:
        lay = self.layout()
        with TREE_LOCK:
            self.errors = {}
            for c in (*lay.fields.values(), *lay.groups.values(), self):
                if "error" in c.PROPS and c.get_prop("error") is not UNSET:
                    c.update(error=UNSET)

    # ----------------------------------------------------------- submission
    async def handle_submit(
        self, snapshot: Mapping[str, Any], window: WindowSession
    ) -> dict[str, Any]:
        if self._submitting:
            return {"ok": False, "error": "a submission is already running", "busy": True}
        # Busy from here, through async validators, until the handlers finish.
        self._submitting = True
        try:
            return await self._handle_submit(snapshot, window)
        finally:
            self._submitting = False

    async def _handle_submit(
        self, snapshot: Mapping[str, Any], window: WindowSession
    ) -> dict[str, Any]:
        from ._forms import nest, run_validator

        lay = self.layout()
        by_id = {f.id: p for p, f in lay.fields.items()}
        for f in lay.fields.values():  # pending per-field validations are superseded
            self._validation_gen[f.id] = self._validation_gen.get(f.id, 0) + 1
        if set(snapshot) - set(by_id):
            raise ValidationError("submission names fields that are not in the form")
        errors: dict[str, FieldError] = {}
        converted: dict[str, Any] = {}
        for path, f in lay.fields.items():
            raw = snapshot[f.id] if f.id in snapshot else self._wire(f)
            if raw is None:  # an untouched text input: "" (its natural empty value)
                raw = f._empty_value()  # pyright: ignore[reportPrivateUsage]
            spec = f._spec(f.VALUE_PROP)  # pyright: ignore[reportPrivateUsage]
            try:
                converted[path] = (
                    convert(spec, raw) if raw is not None or not spec.nullable else None
                )
            except ValidationError as err:
                errors[path] = FieldError("type", str(err).split(": ", 1)[-1])
                converted[path] = self._wire(f)
                continue
            if raw is not None:
                # Declared constraints (min/max, max_length, date bounds, ...)
                # exactly as a change event checks them: the page's are advisory.
                try:
                    f._check_submitted_value(raw)  # pyright: ignore[reportPrivateUsage]
                except ValidationError as err:
                    errors[path] = FieldError("constraint", str(err).split(": ", 1)[-1])
        if self._conditions:
            with TREE_LOCK:
                typed_all = {p: self._typed(lay.fields[p], v) for p, v in converted.items()}
                self._apply_conditions(nest(typed_all, lay.lists))
            lay = self.layout()
        active = {p: v for p, v in converted.items() if p not in lay.hidden}  # wire values
        typed = {p: self._typed(lay.fields[p], v) for p, v in active.items()}
        errors = {p: e for p, e in errors.items() if p not in lay.hidden}
        errors.update(_list_limit_errors(lay))
        # Validators, the form validator and handlers see typed values.
        values = nest(typed, _visible_lists(lay))
        for path, v in typed.items():
            if path in errors and errors[path].code != "constraint":
                continue
            f = lay.fields[path]
            if _required(f) and _empty(v):
                errors[path] = FieldError("required", "Required")
                continue
            err = await run_validator(f.validator, v, values, window)
            if err is not None:
                # A field's own rule (e.g. a schema ``range``) explains a
                # violated constraint better than the generic message.
                errors[path] = err
        if not errors and self.validate_fn is not None:
            r = await _call_callback(window, "ui:validate", self.validate_fn, values)
            if isinstance(r, (str, FieldError)) and str(r):
                return self._fail(lay, {"": FieldError.of(r) or FieldError("invalid", str(r))})
            if isinstance(r, Mapping):
                for path, msg in cast("Mapping[str, Any]", r).items():
                    e = FieldError.of(msg)
                    if e is not None and (path in lay.fields or path in lay.groups or path == ""):
                        errors[path] = e
        if errors:
            return self._fail(lay, errors)
        with TREE_LOCK:
            for path, v in active.items():
                f = lay.fields[path]
                if v != self._wire(f):
                    f._touched = True  # pyright: ignore[reportPrivateUsage]
                f._commit_from_client(f.VALUE_PROP, v)  # pyright: ignore[reportPrivateUsage]
            self.clear_errors()
            self.last_values = values
        return await self._run_submit(values, window)

    async def _run_submit(self, values: dict[str, Any], window: WindowSession) -> dict[str, Any]:
        event = SubmitEvent(name="submit", sender=self, payload={}, window=window, values=values)
        self._cancel_requested = False
        task = asyncio.ensure_future(self._call_submit_handlers(event, window))
        self._submit_task = task
        try:
            await task
        except asyncio.CancelledError:
            cur = asyncio.current_task()
            if (
                self._cancel_requested
                and task.cancelled()
                and (cur is None or not cur.cancelling())
            ):
                return {
                    "ok": False,
                    "errors": {},
                    "error": "Submission cancelled",
                    "cancelled": True,
                }
            raise
        except ValidationError as err:
            return {"ok": False, "errors": {}, "error": str(err)}
        except Exception as err:
            window.core.report_error(window, err, "ui:submit", notify=False)
            return {"ok": False, "errors": {}, "error": "Submission failed"}
        finally:
            self._submit_task = None
        return {"ok": True, "errors": {}, "error": None}

    async def _call_submit_handlers(self, event: SubmitEvent, window: WindowSession) -> None:
        for h in self.handlers("submit"):
            fn = h.fn
            args: tuple[Any, ...] = (event,) if h.arity == 1 else ()
            if inspect.iscoroutinefunction(fn):
                await fn(*args)
            else:
                r = await window.core.engine.run_in_thread(
                    "ui:submit", _with_window(window, fn), *args
                )
                if inspect.isawaitable(r):
                    await r

    def cancel_submit(self) -> bool:
        """Cancel the running ``on_submit`` (async handlers stop at their next
        ``await``; a sync handler's thread finishes but its result is
        discarded). The validated values stay committed. Thread-safe."""
        task = self._submit_task
        if task is None or task.done():
            return False
        self._cancel_requested = True
        loop = task.get_loop()
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            task.cancel()
        else:
            loop.call_soon_threadsafe(task.cancel)
        return True

    def _fail(self, lay: FormLayout, errors: dict[str, FieldError]) -> dict[str, Any]:
        out: dict[str, str] = {}
        form_error: str | None = None
        with TREE_LOCK:
            self.errors = dict(errors)
            for path, c in (*lay.fields.items(), *lay.groups.items()):
                if "error" in c.PROPS:
                    e = errors.get(path)
                    c.update(error=str(e) if e else UNSET)
                    if e:
                        out[c.id] = str(e)
            if "" in errors:
                form_error = str(errors[""])
        return {"ok": False, "errors": out, "error": form_error}

    # ----------------------------------------------------------- reset/fresh
    def reset(self, values: Mapping[str, Any] | None = None) -> None:
        """Back to the initial state: FieldLists rebuild their initial items,
        fields get their initial values (``values``, nested or by path, first
        become the new initial values), errors and touched flags are
        cleared, and the page drops its drafts."""
        from ._forms import flatten

        with TREE_LOCK:
            lay = self.layout()
            for g in lay.groups.values():
                reset_items = getattr(g, "reset_items", None)
                if callable(reset_items):
                    reset_items()
            lay = self.layout()
            if values:
                for path, v in flatten(values):
                    f = lay.fields.get(path)
                    if f is None:
                        raise ValidationError(f"no field {path!r} in form")
                    f._initial = convert(f._spec(f.VALUE_PROP), v)  # pyright: ignore[reportPrivateUsage]
            for f in lay.fields.values():
                f.update(**{f.VALUE_PROP: f._initial})  # pyright: ignore[reportPrivateUsage]
                f._touched = False  # pyright: ignore[reportPrivateUsage]
            self.clear_errors()
            if self._conditions:
                self._apply_conditions(self._all_values())
        self._command("reset")

    async def snapshot(self) -> dict[str, Any]:
        """The page's current drafts of the visible fields, nested by path
        (fresh: includes text not committed yet; not validated, not committed)."""
        from ._forms import nest

        w = _window_or_raise(self)
        res = await w.command(self, "get_value")
        if not isinstance(res, Mapping) or not isinstance(
            drafts := cast("Mapping[str, Any]", res).get("value"), Mapping
        ):
            raise RpcError("PROTOCOL_ERROR", "page returned no form values")
        drafts = cast("Mapping[str, Any]", drafts)
        lay = self.layout()
        flat = {
            p: self._typed(f, drafts[f.id]) if f.id in drafts else self._committed(f)
            for p, f in lay.fields.items()
            if p not in lay.hidden
        }
        return nest(flat, _visible_lists(lay))

    def get_snapshot(self, timeout: float = 10.0) -> dict[str, Any]:
        """Blocking :meth:`snapshot` for worker threads (refuses the loop thread)."""
        w = _window_or_raise(self)
        assert w.loop is not None
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run_coroutine_threadsafe(self.snapshot(), w.loop).result(timeout)
        raise RuntimeError("get_snapshot() blocks: use 'await form.snapshot()' in async code")

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        if name == "cancel":
            self.cancel_submit()
        elif name == "reset":
            self.reset()
        return Event(name=name, sender=self, payload={})


def _visible_lists(lay: FormLayout) -> dict[str, int]:
    return {k: n for k, n in lay.lists.items() if k not in lay.hidden_groups}


def _list_limit_errors(lay: FormLayout) -> dict[str, FieldError]:
    """``min_items``/``max_items`` of the visible FieldLists (structure edits
    enforce them, but a list can start outside its limits)."""
    out: dict[str, FieldError] = {}
    for path, n in _visible_lists(lay).items():
        g = lay.groups[path]
        mn = g.get_prop("min_items") if "min_items" in g.PROPS else None
        mx = g.get_prop("max_items") if "max_items" in g.PROPS else None
        if isinstance(mn, int) and n < mn:
            out[path] = FieldError("min_items", f"Add at least {mn} items", {"min": mn})
        elif isinstance(mx, int) and n > mx:
            out[path] = FieldError("max_items", f"At most {mx} items", {"max": mx})
    return out


def _required(f: Component) -> bool:
    return "required" in f.PROPS and f.get_prop("required") is True


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, (str, list)) and len(cast("Any", v)) == 0)


async def _call_callback(
    window: WindowSession | None, label: str, fn: Callable[..., Any], *args: Any
) -> Any:
    """Run a user callback like a handler: coroutine functions on the loop,
    plain functions on the engine's worker pool (they may block). Without a
    window (unmounted, direct calls) it runs inline."""
    if window is None or inspect.iscoroutinefunction(fn):
        r = fn(*args)
    else:
        r = await window.core.engine.run_in_thread(label, _with_window(window, fn), *args)
    if inspect.isawaitable(r):
        r = await r
    return r


def _with_window(window: WindowSession, fn: Callable[..., Any]) -> Callable[..., Any]:
    from ._session import _current_window  # pyright: ignore[reportPrivateUsage]

    def run(*args: Any) -> Any:
        tok = _current_window.set(window)
        try:
            return fn(*args)
        finally:
            _current_window.reset(tok)

    return run


# ----------------------------------------------------------------- tables
@dataclass(frozen=True)
class TableQuery:
    """What the page asks for: a window of rows (``offset``/``limit``) with
    optional sort (column, "asc"/"desc"), per-column filters and search."""

    offset: int = 0
    limit: int = 50
    sort: str | None = None
    direction: str = "asc"
    search: str | None = None
    filters: dict[str, Any] = field(default_factory=dict[str, Any])


@dataclass(frozen=True)
class TablePage:
    rows: Sequence[Mapping[str, Any]]
    total: int | None = None


Provider = Callable[
    [TableQuery],
    "TablePage | Sequence[Mapping[str, Any]] | Awaitable[TablePage | Sequence[Mapping[str, Any]]]",
]


class TableComponent(Component):
    """DataTable: local ``rows`` (small data) or a ``provider`` callable that
    returns only the requested window (server paging, sort, filter, search).
    Only visible rows travel to the page; nothing loads the full dataset.

    ``columns`` and ``row_actions`` are validated specs (``ui.Column``,
    ``ui.RowAction`` or equivalent mappings). Page events are checked against
    them: sort/filter only on sortable/filterable columns, ``row_action`` only
    for declared actions, ``cell_edit`` only on editable columns (the value is
    typed by the column kind), selection keys are JSON scalars."""

    MAX_SELECTED: ClassVar[int] = 10_000

    def __init__(self, *, provider: Provider | None = None, **kw: Any) -> None:
        super().__init__(**kw)
        if provider is not None and not callable(provider):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("provider must be callable")
        self.provider = provider
        self._query_gen = 0
        self.stats: dict[str, int] = {"queries": 0, "rows": 0}
        """Provider calls answered and rows sent to the page (boundedness checks)."""
        self._warned_unhandled = False

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        from ._tables import normalize_actions, normalize_columns

        if name == "columns" and value is not None:
            value = normalize_columns(value)
        elif name == "row_actions" and value is not None:
            value = normalize_actions(value)
        elif name == "selected" and value is not None:
            value = self._check_keys(value)
        return super()._convert(name, value, spec)

    def _check_keys(self, keys: Any) -> list[Any]:
        from ._tables import is_key

        if not isinstance(keys, (list, tuple)):
            raise ValidationError("keys must be a list")
        out = list(cast("Sequence[Any]", keys))
        if len(out) > self.MAX_SELECTED:
            raise ValidationError(f"at most {self.MAX_SELECTED} keys")
        if not all(is_key(k) for k in out):
            raise ValidationError("row keys must be strings or safe integers")
        return out

    def _columns(self) -> dict[str, dict[str, Any]]:
        cols = self._props.get("columns")
        return {c["key"]: c for c in cast("list[dict[str, Any]]", cols or [])}

    @property
    def selected_keys(self) -> list[Any]:
        """Keys of the selected rows (committed by ``selection_change``)."""
        v = self._props.get("selected")
        return list(cast("list[Any]", v)) if isinstance(v, list) else []

    def _extra_node(self) -> dict[str, Any] | None:
        actions = cast("list[dict[str, Any]]", self._props.get("row_actions") or [])
        if actions and not self._handlers.get("row_action") and not self._warned_unhandled:
            # Without a handler the page never sends row actions: say so once.
            self._warned_unhandled = True
            log.warning(
                "%s %s declares row actions %s but has no row_action handler; "
                "clicking them does nothing (pass on_row_action= or .on('row_action', ...))",
                self.TYPE,
                self.id,
                [a["action"] for a in actions],
            )
        return {"remote": self.provider is not None, "qgen": self._query_gen}

    def refresh(self) -> None:
        """Tell the page to re-query the provider (data changed)."""
        with TREE_LOCK:
            self._query_gen += 1
            if self._window is not None:
                self._window.queue_set(self, {"__qgen": self._query_gen})

    async def handle_query(self, raw: Mapping[str, Any], window: WindowSession) -> dict[str, Any]:
        if self.provider is None:
            raise ValidationError("table has no provider")
        q = _parse_query(raw, window.core.limits.max_query_rows, self._columns())
        r = await _call_callback(window, "ui:provider", self.provider, q)
        page = r if isinstance(r, TablePage) else TablePage(rows=list(r))
        rows = list(page.rows)[: q.limit]  # the page bound: at most ``limit`` rows
        # Rows are wire-checked with the default bounds: ``limit`` caps the row
        # count above, not the number of keys in a row.
        check_value(rows, path="rows")
        total: Any = page.total
        if total is not None and (
            isinstance(total, bool) or not isinstance(total, int) or total < 0
        ):
            raise ValidationError("TablePage.total must be an int >= 0 or None")
        self.stats["queries"] += 1
        self.stats["rows"] += len(rows)
        return {"rows": to_wire(rows), "total": total, "offset": q.offset}

    def _check_action_shown(self, action: str, key: Any) -> None:
        """A ``RowAction(when=field)`` on local ``rows`` is accepted only for a
        row whose field is truthy, the same rule the page uses to show it."""
        spec = next(
            a
            for a in cast("list[dict[str, Any]]", self._props.get("row_actions") or [])
            if a["action"] == action
        )
        when = spec.get("when")
        rows = self._props.get("rows") if "rows" in self.PROPS else None
        if when is None or self.provider is not None or not isinstance(rows, list):
            return
        rk = self._props.get("row_key") or "id"
        for r in cast("list[Any]", rows):
            if isinstance(r, Mapping) and cast("Mapping[str, Any]", r).get(rk) == key:
                v = cast("Mapping[str, Any]", r).get(when)
                # JavaScript's Boolean(v) (rows reach the page as JSON): empty
                # lists and objects count as true there, unlike in Python.
                if (
                    v is not None
                    and v is not False
                    and v != ""
                    and not (isinstance(v, int | float) and (v == 0 or v != v))
                ):
                    return
                break
        raise ValidationError(f"row_action: {action!r} is not available on this row")

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        from ._tables import convert_cell, is_key

        if name == "row_action":
            action = payload.get("action")
            declared = {
                a["action"]
                for a in cast("list[dict[str, Any]]", self._props.get("row_actions") or [])
            }
            if not isinstance(action, str) or action not in declared:
                raise ValidationError("row_action: not a declared row action")
            key = payload.get("key")
            if not is_key(key):
                raise ValidationError("row_action: invalid row key")
            self._check_action_shown(action, key)
            return RowActionEvent(
                name=name,
                sender=self,
                payload={"action": action, "key": key},
                action=action,
                key=key,
            )
        if name in ("selection_change", "row_click", "cell_edit", "sort"):
            keys = self._check_keys(payload.get("keys", []))
            column = payload.get("column")
            value = payload.get("value")
            cols = self._columns()
            if name == "selection_change":
                mode = self._props.get("selection", "none")
                if mode == "none" or (mode == "single" and len(keys) > 1):
                    raise ValidationError(f"selection_change: selection is {mode!r}")
                self._commit_from_client("selected", keys)
            elif name == "cell_edit":
                col = cols.get(column) if isinstance(column, str) else None
                if col is None or not col.get("editable") or len(keys) != 1:
                    raise ValidationError("cell_edit: not an editable column of one row")
                value = convert_cell(col.get("kind", "text"), value, f"cell_edit.{column}")
            elif name == "sort":
                col = cols.get(column) if isinstance(column, str) else None
                if col is None or not col.get("sortable") or value not in ("asc", "desc"):
                    raise ValidationError("sort: not a sortable column/direction")
            elif len(keys) != 1:
                raise ValidationError("row_click: one row key")
            return TableEvent(
                name=name,
                sender=self,
                payload={"keys": keys, "column": column, "value": value},
                keys=keys,
                column=column if isinstance(column, str) else None,
                value=value,
            )
        return Event(name=name, sender=self, payload=dict(payload))


def _parse_query(
    raw: Mapping[str, Any], max_rows: int, columns: Mapping[str, Mapping[str, Any]] | None = None
) -> TableQuery:
    """Validate a page query; with ``columns``, sort must name a sortable
    column and filters filterable ones (select filters: one of the options)."""
    unknown = set(raw) - {"offset", "limit", "sort", "direction", "search", "filters"}
    if unknown:
        raise ValidationError(f"unknown query keys {sorted(unknown)}")
    offset, limit = raw.get("offset", 0), raw.get("limit", 50)
    if isinstance(offset, bool) or not isinstance(offset, int) or not 0 <= offset <= 2**53 - 1:
        raise ValidationError("offset must be an int >= 0")
    if isinstance(limit, bool) or not isinstance(limit, int) or not 0 < limit <= max_rows:
        raise ValidationError(f"limit must be an int in 1..{max_rows}")
    sort = raw.get("sort")
    if sort is not None and not isinstance(sort, str):
        raise ValidationError("sort must be a column name")
    if sort is not None and columns is not None and not (columns.get(sort) or {}).get("sortable"):
        raise ValidationError(f"column {sort!r} is not sortable")
    direction = raw.get("direction", "asc")
    if direction not in ("asc", "desc"):
        raise ValidationError("direction must be asc or desc")
    search = raw.get("search")
    if search is not None and (not isinstance(search, str) or len(search) > 500):
        raise ValidationError("search must be a string (at most 500 characters)")
    filters = raw.get("filters", {})
    if not isinstance(filters, Mapping):
        raise ValidationError("filters must be an object")
    check_value(filters, path="filters")
    filters = dict(cast("Mapping[str, Any]", filters))
    if columns is not None:
        for k, fv in filters.items():
            col = columns.get(k) or {}
            kind = col.get("filter")
            if kind is None:
                raise ValidationError(f"column {k!r} has no filter")
            if not isinstance(fv, str) or len(fv) > 500:
                raise ValidationError(f"filter {k!r}: expected text")
            if kind == "select" and fv not in col.get("options", []):
                raise ValidationError(f"filter {k!r}: not one of the options")
    return TableQuery(offset, limit, sort, cast("str", direction), search, filters)


# ----------------------------------------------------------------- custom
#: Largest ``data`` of one custom component event (UTF-8 JSON), both sides.
MAX_CUSTOM_EVENT_BYTES = 256 * 1024
_CUSTOM_EVENT_RE = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_CUSTOM_PHASES = frozenset({"mount", "update", "command", "dispose", "render", "register"})


class CustomComponentError(NeutralinoError):
    """A custom component failed in the page (reported by the renderer).

    ``phase`` is ``mount``, ``update``, ``command``, ``dispose``, ``render`` or
    ``register`` (the module never registered the name); ``message`` is the
    page's error text (at most 500 characters). The page shows an error notice
    in place of the component; the rest of the page keeps working.
    """

    def __init__(self, component: str, phase: str, message: str) -> None:
        super().__init__(f"custom component {component!r} failed in {phase}: {message}")
        self.component = component
        self.phase = phase
        self.message = message


class CustomBase(Component):
    """Application-registered custom component (see ``CustomComponent``)."""

    def send(self, name: str, data: Any = None) -> None:
        """Fire-and-forget: call the component's ``command(name, data)`` in the page."""
        check_value(data, path="data")
        self._command("custom", {"name": name, "data": to_wire(data)})

    async def request(self, name: str, data: Any = None) -> Any:
        """Call ``command(name, data)`` in the page and return its JSON result."""
        check_value(data, path="data")
        w = _window_or_raise(self)
        return await w.command(self, "custom", {"name": name, "data": to_wire(data)})

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        if name == "error":
            phase, message = payload.get("phase"), payload.get("message")
            if phase not in _CUSTOM_PHASES or not isinstance(message, str):
                raise ValidationError("malformed custom component error")
            message = message[:500]
            log.warning(
                "custom component %r failed in %s: %s", self.get_prop("component"), phase, message
            )
            return Event(name=name, sender=self, payload={"phase": phase, "message": message})
        ev_name = payload.get("name")
        if not isinstance(ev_name, str) or not _CUSTOM_EVENT_RE.fullmatch(ev_name):
            raise ValidationError("custom event without a valid name")
        data = payload.get("data")
        check_value(data, path="data")
        if len(json.dumps(data, separators=(",", ":")).encode()) > MAX_CUSTOM_EVENT_BYTES:
            raise ValidationError(f"custom event data larger than {MAX_CUSTOM_EVENT_BYTES} bytes")
        return Event(name=name, sender=self, payload={"name": ev_name, "data": data})

    def _failure(self, event: Event) -> CustomComponentError:
        return CustomComponentError(
            str(self.get_prop("component")), event.payload["phase"], event.payload["message"]
        )


# ----------------------------------------------------------------- charts
class ChartComponent(Component):
    """Typed charts. ``data``/``series``/keys are validated before anything is
    sent (finite numbers or ``None`` gaps, keys matching the declared series).
    Time-series like charts keep a bounded ``data`` history (``max_points``)
    and stream appended points to the page in coalesced batches."""

    DEFAULT_MAX_POINTS: ClassVar[int] = 1_000

    def __init__(self, *, props: Mapping[str, Any] | None = None, **kw: Any) -> None:
        if props:
            conv = {n: self._convert(n, v) for n, v in props.items() if v is not UNSET}
            _charts.check_consistency(self.TYPE, conv)
        super().__init__(props=props, **kw)

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        wire = super()._convert(name, value, spec)
        return _charts.check_prop(self.TYPE, name, wire)

    def update(self, **props: Any) -> None:
        conv = {n: self._convert(n, v) for n, v in props.items() if v is not UNSET}
        with TREE_LOCK:
            merged = {k: v for k, v in self._props.items() if props.get(k, 0) is not UNSET}
        merged.update(conv)
        _charts.check_consistency(self.TYPE, merged)
        super().update(**props)

    def _max_points(self) -> int:
        m = self.get_prop("max_points") if "max_points" in self.PROPS else UNSET
        return m if isinstance(m, int) and m > 0 else self.DEFAULT_MAX_POINTS

    def append(self, *points: Any) -> None:
        """Append data points (oldest beyond ``max_points`` are dropped)."""
        if self.TYPE not in _charts.STREAMING:
            raise ValidationError(f"{self.TYPE} does not stream; use update(data=...)")
        if not points:
            return
        if self.TYPE == "Sparkline":
            new = _charts.check_sparkline(list(points))
        else:
            new = convert(self._spec("data"), list(points))
            with TREE_LOCK:
                props = dict(self._props)
            props["data"] = new
            _charts.check_consistency(self.TYPE, props)
        cap = self._max_points()
        with TREE_LOCK:
            self._check_alive()
            cur = self._props.get("data")
            hist: deque[Any] = deque(
                cast("list[Any]", cur) if isinstance(cur, list) else [], maxlen=cap
            )
            hist.extend(new)
            self._props["data"] = list(hist)
            if self._window is not None:
                self._window.queue_append(self, "data", list(new[-cap:]), cap)

    def extend(self, points: Sequence[Any]) -> None:
        self.append(*points)

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        if name not in ("point_click", "slice_click", "bar_click", "legend_click"):
            return super()._on_client_event(name, payload)
        data = self.get_prop("data")
        rows = cast("list[Any]", data) if isinstance(data, list) else []
        if name == "legend_click":
            names = _charts.series_or_cell_names(self.TYPE, self._props)
            series = payload.get("series")
            if not isinstance(series, str) or series not in names:
                raise ValidationError(f"{self.TYPE}.legend_click: unknown series")
            return Event(name=name, sender=self, payload={"series": series})
        idx = payload.get("index")
        if isinstance(idx, bool) or not isinstance(idx, int) or not 0 <= idx < len(rows):
            raise ValidationError(f"{self.TYPE}.{name}: index outside the data")
        row: Any = rows[idx]
        fields: Mapping[str, Any] = cast("Mapping[str, Any]", row) if isinstance(row, dict) else {}
        out: dict[str, Any] = {"index": idx, "row": row}
        if name == "point_click":
            dk = self._props.get("data_key")
            out["label"] = fields.get(dk) if isinstance(dk, str) else None
        else:
            out["name"] = fields.get("name")
        return Event(name=name, sender=self, payload=out)


# ---------------------------------------------------------------- hotkeys
class HotkeysBase(Component):
    """Non-visual keyboard shortcuts: ``bindings`` follow the hotkey grammar
    (``normalize_binding``); a ``hotkey`` event carries the matched binding
    and is accepted only for a currently bound hotkey."""

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "bindings" and value is not None:
            from ._behaviours import normalize_bindings

            value = normalize_bindings(value)
        return super()._convert(name, value, spec)

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Event | None:
        ev = super()._on_client_event(name, payload)
        if name == "hotkey" and ev is not None:
            bound = self.get_prop("bindings")
            if not isinstance(bound, list) or ev.payload.get("value") not in bound:
                raise ValidationError("hotkey event for a binding that is not bound")
        return ev

"""``ui.State[T]``: a plain observable value with explicit subscriptions."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, Generic, TypeVar

from ..errors import ValidationError
from ._component import Component, Subscription

if TYPE_CHECKING:
    from ._desktop import Settings, SettingsChange

log = logging.getLogger("neutralino.ui")

__all__ = ["State"]

T = TypeVar("T")
_MAX_ROUNDS = 100  # deliveries of one set() before subscribers that never settle fail
U = TypeVar("U")


def _identity(x: Any) -> Any:
    return x


class State(Generic[T]):
    """Holds a value; ``subscribe`` callbacks run on change (not on equal sets).

    ``bind(component, prop, transform)`` keeps a component property in sync
    (one-way); ``bind_value(input)`` keeps an input's value and the state in
    sync both ways without echo loops. Bindings end when the component is
    removed or the returned subscription is disposed.
    """

    def __init__(self, value: T) -> None:
        self._value = value
        self._subs: list[Callable[[T], Any]] = []
        self._lock = threading.RLock()
        self._notifying = False
        self._changed = False

    @property
    def value(self) -> T:
        return self._value

    @value.setter
    def value(self, v: T) -> None:
        self.set(v)

    def set(self, v: T) -> None:
        with self._lock:
            if v == self._value and type(v) is type(self._value):
                return
            self._value = v
            if self._notifying:
                # Set again while subscribers run (by a subscriber, or another
                # thread): the running delivery sends the newest value next.
                self._changed = True
                return
            self._notifying = True
            subs = list(self._subs)
        try:
            for _ in range(_MAX_ROUNDS):
                for fn in subs:
                    fn(v)
                with self._lock:
                    if not self._changed:
                        return
                    self._changed = False
                    v, subs = self._value, list(self._subs)
            raise RuntimeError(
                f"state keeps changing in its subscribers ({_MAX_ROUNDS} rounds); "
                "a subscriber must converge (e.g. clamp, not increment)"
            )
        finally:
            with self._lock:
                self._notifying = False
                self._changed = False

    def subscribe(self, fn: Callable[[T], Any], *, immediate: bool = False) -> Subscription:
        with self._lock:
            self._subs.append(fn)
        if immediate:
            fn(self._value)

        def remove() -> None:
            with self._lock:
                if fn in self._subs:
                    self._subs.remove(fn)

        return Subscription(remove)

    def bind(
        self, component: Component, prop: str, transform: Callable[[T], Any] | None = None
    ) -> Subscription:
        """One-way: ``component.<prop> = transform(state.value)`` now and on change."""
        tf: Callable[[T], Any] = transform if transform is not None else _identity

        def push(v: T) -> None:
            if not component.disposed:
                component.set_prop(prop, tf(v))

        sub = self.subscribe(push, immediate=True)
        component._add_cleanup(sub.dispose)  # pyright: ignore[reportPrivateUsage]
        return sub

    def bind_value(self, component: Component) -> Subscription:
        """Two-way binding with an input's ``value`` (no echo loops)."""
        from ._bases import ValueComponent

        if not isinstance(component, ValueComponent):
            raise TypeError("bind_value needs an input component")
        prop = component.VALUE_PROP
        out = self.bind(component, prop)

        def on_change(ev: Any) -> None:
            self.set(ev.value)

        sub_in = component.on(component.CHANGE_EVENT, on_change)

        def dispose() -> None:
            out.dispose()
            sub_in.dispose()

        return Subscription(dispose)

    def derive(self, fn: Callable[[T], U]) -> State[U]:
        """A read-only state computed from this one."""
        d: State[U] = State(fn(self._value))
        self.subscribe(lambda v: d.set(fn(v)))
        return d

    def debounced(self, wait_ms: float) -> State[T]:
        """A read-only state that follows this one ``wait_ms`` after its last
        change (trailing edge, latest value)."""
        return self._limited(wait_ms, "debounce")

    def throttled(self, wait_ms: float) -> State[T]:
        """A read-only state that follows this one at most once per
        ``wait_ms`` (first change at once, latest value at the end of each
        interval)."""
        return self._limited(wait_ms, "throttle")

    def _limited(self, wait_ms: float, mode: Any) -> State[T]:
        from ._behaviours import Limited

        d: State[T] = State(self._value)
        lim = Limited(d.set, wait_ms, mode)
        lim.__name__ = f"State.{mode}d"
        self.subscribe(lim.call_global)
        return d

    def persist(
        self,
        settings: Settings,
        key: str,
        *,
        decode: Callable[[Any], T] | None = None,
    ) -> State[T]:
        """Load the value stored under ``key`` (when present) and save every
        change there (atomic JSON settings, e.g. ``app.settings``). Changes of
        the key made through ``settings`` elsewhere update the state.
        ``decode`` converts/validates a loaded value; when it raises, the
        stored value is ignored (logged) and the current value kept. Values
        must be JSON. Returns this state."""
        from ._desktop import Settings as _Settings

        if not isinstance(settings, _Settings):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("persist needs a ui.Settings (e.g. app.settings)")
        if not isinstance(key, str) or not key:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("persist needs a non-empty settings key")

        def load(raw: Any) -> None:
            try:
                value = decode(raw) if decode is not None else raw
            except Exception as err:
                log.warning("ignored stored value of %r: %s", key, err)
                return
            self.set(value)

        if key in settings:
            load(settings.get(key))

        def save(v: T) -> None:
            settings.set(key, v)

        def external(change: SettingsChange) -> None:
            if key in change.changed and change.changed[key] != self._value:
                load(change.changed[key])

        self.subscribe(save)
        settings.subscribe(external)
        return self

    def __repr__(self) -> str:
        return f"State({self._value!r})"

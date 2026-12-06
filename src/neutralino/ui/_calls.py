"""Call context and concurrency bookkeeping for generated bindings (F05).

The Designer's emitter writes ordinary callbacks; this module holds the few
pieces every binding needs and that would otherwise be repeated in each one:

* :class:`CallContext` is the cancellation token of one call. A user function
  that declares a ``ctx`` parameter receives it and may check
  ``ctx.cancelled`` between steps. Sync work runs on the engine's worker
  threads and is never killed: cancelling only sets the flag and drops the
  late result. Async work is a task: cancelling cancels it.
* :class:`CallGroup` applies one binding's policy: ``single_flight`` ignores
  a call while one runs, ``latest_wins`` cancels the running call when a new
  one starts, ``parallel`` runs every call. Only a call that is still
  current may write its result (:meth:`CallGroup.current`), so a cancelled
  or superseded call never updates the page.

Work is started outside the event handler (``WindowSession.call_soon``
without an order key), so a second click reaches the policy at once instead
of queueing behind the first call. Without a window (tests, ``ui.detached``)
sync work runs in the calling thread and async work becomes a task of the
running loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as _dt
import enum
import inspect
import json
import math
import threading
from collections.abc import Callable, Generator, Mapping, Sequence
from pathlib import Path, PurePath
from typing import Any, Literal, cast

from ..errors import ValidationError
from ..types import UNSET

__all__ = ["CallContext", "CallGroup"]

Policy = Literal["single_flight", "latest_wins", "parallel"]
_POLICIES = ("single_flight", "latest_wins", "parallel")
_CONVERT = ("int", "float", "str", "bool", "date", "path", "json")
Convert = Literal["int", "float", "str", "bool", "date", "path", "json"]


class CallContext:
    """The cancellation token of one call made by a generated binding.

    Declare a parameter named ``ctx`` to receive it::

        def process(path: str, ctx: ui.CallContext | None = None) -> list[dict]:
            for name in names:
                if ctx is not None and ctx.cancelled:
                    break
                ...
    """

    def __init__(self) -> None:
        self._flag = threading.Event()
        self._lock = threading.Lock()
        self._task: asyncio.Future[Any] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def cancelled(self) -> bool:
        """True once the call was cancelled or superseded."""
        return self._flag.is_set()

    @property
    def task(self) -> asyncio.Future[Any] | None:
        """The task running async work (None for sync work)."""
        return self._task

    def cancel(self) -> None:
        """Mark the call cancelled; async work is cancelled too. Sync work
        keeps running until it returns (threads are never killed)."""
        self._flag.set()
        with self._lock:
            task, loop = self._task, self._loop
        if task is None or loop is None or task.done():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            task.cancel()
        else:
            with contextlib.suppress(RuntimeError):  # the loop is closed
                loop.call_soon_threadsafe(task.cancel)

    def _bind(self, task: asyncio.Future[Any], loop: asyncio.AbstractEventLoop) -> None:
        with self._lock:
            self._task, self._loop = task, loop
        if self.cancelled:  # cancelled before the task existed
            loop.call_soon(task.cancel)


class CallGroup:
    """The concurrency policy of one binding and its running calls."""

    def __init__(self, policy: Policy = "single_flight", *, label: str = "ui:binding") -> None:
        if policy not in _POLICIES:
            raise ValidationError(f"policy must be one of {', '.join(_POLICIES)}")
        self.policy = policy
        self.label = label
        self._lock = threading.Lock()
        self._active: list[CallContext] = []

    @property
    def running(self) -> int:
        """Calls started and neither finished nor cancelled."""
        with self._lock:
            return len(self._active)

    def start(self, work: Callable[..., Any], *args: Any) -> CallContext | None:
        """Start ``work(ctx, *args)`` under the policy; None when a
        ``single_flight`` call is still running (the call is ignored)."""
        with self._lock:
            if self.policy == "single_flight" and self._active:
                return None
            superseded = list(self._active) if self.policy == "latest_wins" else []
            if superseded:
                self._active.clear()
            ctx = CallContext()
            self._active.append(ctx)
        for old in superseded:
            old.cancel()
        try:
            self._spawn(ctx, work, args)
        except BaseException:
            with self._lock:
                if ctx in self._active:
                    self._active.remove(ctx)
            raise
        return ctx

    def _spawn(self, ctx: CallContext, work: Callable[..., Any], args: tuple[Any, ...]) -> None:
        from ._session import _current_window  # pyright: ignore[reportPrivateUsage]

        is_async = inspect.iscoroutinefunction(work)
        session = _current_window.get()
        if session is not None and session.loop is not None:
            if is_async:

                async def run() -> None:
                    task = asyncio.current_task()
                    if task is not None:
                        ctx._bind(task, asyncio.get_running_loop())  # pyright: ignore[reportPrivateUsage]
                    await work(ctx, *args)

                session.call_soon(run, label=self.label)
            else:
                session.call_soon(work, ctx, *args, label=self.label)
            return
        if not is_async:
            work(ctx, *args)
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            raise ValidationError("an async binding needs a running window or event loop") from None
        task = loop.create_task(work(ctx, *args))
        ctx._bind(task, loop)  # pyright: ignore[reportPrivateUsage]

    @contextlib.contextmanager
    def current(self, ctx: CallContext) -> Generator[bool]:
        """``with group.current(ctx) as current:`` - True while ``ctx`` may
        write its result (not cancelled, not superseded). The check and the
        writes inside the block are atomic with :meth:`start` and
        :meth:`cancel`."""
        with self._lock:
            yield ctx in self._active and not ctx.cancelled

    def finish(self, ctx: CallContext) -> bool:
        """``ctx`` ended; True when it was current and no other call runs
        (the caller resets its loading state)."""
        with self._lock:
            if ctx not in self._active:
                return False
            self._active.remove(ctx)
            return not self._active

    def cancel(self) -> bool:
        """Cancel every running call; True when there was one (the caller
        resets its loading state)."""
        with self._lock:
            calls, self._active = self._active, []
        for ctx in calls:
            ctx.cancel()
        return bool(calls)

    # ------------------------------------------------------------ values
    @staticmethod
    def value(
        raw: Any,
        *,
        path: Sequence[str | int] = (),
        convert: Convert | None = None,
    ) -> Any:
        """A source value for a call: ``UNSET`` becomes None, then the field
        ``path`` (mapping keys, sequence indexes, attributes of objects such
        as events) and the explicit conversion. No expressions. ``path`` and
        ``json`` read a blank text as None (never the path ".")."""
        value = None if raw is UNSET else raw
        for key in path:
            if value is None:
                return None
            if isinstance(key, int) and isinstance(value, Sequence) and not isinstance(value, str):
                value = cast("Sequence[Any]", value)[key]
            elif isinstance(value, Mapping):
                value = cast("Mapping[Any, Any]", value)[key]
            else:
                value = getattr(value, str(key))
        if value is None or value is UNSET or convert is None:
            return None if value is UNSET else value
        if convert not in _CONVERT:
            raise ValidationError(f"convert must be one of {', '.join(_CONVERT)}")
        if convert == "int":
            return int(value)
        if convert == "float":
            return float(value)
        if convert == "str":
            return str(value)
        if convert == "bool":
            if isinstance(value, str):
                low = value.strip().lower()
                if low in ("true", "yes", "on", "1"):
                    return True
                if low in ("false", "no", "off", "0", ""):
                    return False
                raise ValueError(f"{value!r} is not a yes/no value")
            return bool(value)
        if convert in ("path", "json") and isinstance(value, str) and not value.strip():
            return None
        if convert == "path":
            return Path(value)
        if convert == "json":
            if not isinstance(value, str):
                return value
            try:
                return json.loads(value)
            except ValueError as e:
                raise ValueError(f"the text is not JSON: {e}") from None
        if isinstance(value, _dt.datetime):
            return value.date()
        if isinstance(value, _dt.date):
            return value
        return _dt.date.fromisoformat(str(value))

    @staticmethod
    def selected(table: Any, path: Sequence[str | int]) -> list[Any]:
        """The field at ``path`` of each selected row of a table with local
        ``rows`` (selection order); a provider table has no rows here."""
        keys = list(table.selected_keys)
        rows = table.get_prop("rows")
        if not isinstance(rows, list):
            raise ValidationError(f"{table.TYPE} {table.id} has no local rows to read")
        key = table.get_prop("row_key")
        key = "id" if key is UNSET or key is None else key
        index: dict[Any, Mapping[str, Any]] = {}
        for r in cast("list[Any]", rows):
            if isinstance(r, Mapping):
                row = cast("Mapping[str, Any]", r)
                index[row.get(key)] = row
        return [CallGroup.value(index[k], path=path) for k in keys if k in index]

    @staticmethod
    def progress(item: Any) -> float | None:
        """The percentage of a ``(done, total)`` tuple item; None for any
        other item."""
        if not (isinstance(item, tuple) and len(cast("tuple[Any, ...]", item)) == 2):
            return None
        done, total = cast("tuple[Any, Any]", item)
        ok = all(
            isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v)
            for v in (done, total)
        )
        if not ok:
            return None
        if total <= 0:
            return 0.0
        return max(0.0, min(100.0, 100.0 * done / total))

    @staticmethod
    def to_prop(value: Any, kind: str) -> Any:
        """A call result shaped for a prop of ``kind`` (the contract's prop
        kind): text for string props (None -> ""), rows for records,
        JSON values for json. Dataclasses, paths, enums, dates and tuples are
        converted; any other object is refused, never ``repr``-ed."""
        if kind == "string":
            if value is None:
                return ""
            if isinstance(value, str):
                return value
            data = _json(value)
            if isinstance(data, str):
                return data
            return json.dumps(data, ensure_ascii=False)
        if kind == "records":
            rows: Any = _json(value)
            if isinstance(rows, dict):
                rows = [cast("dict[str, Any]", rows)]
            if not isinstance(rows, list):
                raise ValidationError(f"{type(value).__name__} is not a list of records")
            out: list[dict[str, Any]] = []
            for r in cast("list[Any]", rows):
                out.append(cast("dict[str, Any]", r) if isinstance(r, dict) else {"value": r})
            return out
        if kind in ("json", "string_list", "number_list"):
            return _json(value)
        return value


def _json(value: Any, depth: int = 0) -> Any:
    if depth > 64:
        raise ValidationError("value nested too deeply")
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, enum.Enum):
        return _json(value.value, depth + 1)
    if isinstance(value, PurePath):
        return str(value)
    if isinstance(value, _dt.date | _dt.time):
        return value.isoformat()
    if isinstance(value, bytes):
        return f"{len(value)} bytes"
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _json(getattr(value, f.name), depth + 1) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(k): _json(v, depth + 1) for k, v in cast("Mapping[Any, Any]", value).items()}
    if isinstance(value, list | tuple | set | frozenset):
        items = cast("Any", value)
        if isinstance(value, set | frozenset):
            with contextlib.suppress(TypeError):
                items = sorted(items)
        return [_json(v, depth + 1) for v in items]
    raise ValidationError(
        f"a {type(value).__name__} result cannot be shown: return JSON data, "
        "dataclasses, paths or dates (objects are never repr-ed)"
    )

"""Typed Python APIs for frontend behaviour (P03.06: the hooks coverage rows).

Nothing here wraps React hooks mechanically. The page reports its
environment and idle state as typed events on the page root (existing
``ui_internal.events``); Python drives page effects through allowlisted
commands (existing ``ui_internal.command``) and desktop effects through the
native SDK. See ``decisions/ADR-018`` Amendment 2.

* :class:`Environment` - ``Window.environment`` snapshot.
* :class:`Pending` - result of a window operation (``await`` it or ``.result()``).
* :func:`debounce` / :func:`throttle` - per-window rate limiting of callbacks.
* :class:`ModalHandle`, :class:`NotificationHandle`, :class:`NavigationProgress`.
* :func:`normalize_binding` - the ``ui.Hotkeys`` binding grammar.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import hashlib
import heapq
import inspect
import itertools
import logging
import math
import os
import re
import threading
import time
from collections.abc import Callable, Coroutine, Generator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, NamedTuple, ParamSpec, TypeVar, cast

from .._icon import RUNTIME_MIN_BYTES, pad_png, png_size
from ..errors import NativeError, ValidationError
from ..types import UNSET, Unset
from ._component import TREE_LOCK, Component
from ._protocol import ID_RE

if TYPE_CHECKING:
    from ._session import WindowSession

log = logging.getLogger("neutralino.ui")

__all__ = [
    "ENVIRONMENT_FIELDS",
    "Environment",
    "Limited",
    "ModalHandle",
    "NavigationProgress",
    "NotificationHandle",
    "Pending",
    "Viewport",
    "debounce",
    "normalize_binding",
    "parse_environment",
    "throttle",
]

T = TypeVar("T")
P = ParamSpec("P")

ColorScheme = Literal["light", "dark"]
Orientation = Literal["landscape", "portrait"]


# ================================================================ environment
class Viewport(NamedTuple):
    """Page viewport in CSS pixels."""

    width: int
    height: int


# Mantine's default breakpoints (em * 16 px).
_BREAKPOINTS: tuple[tuple[str, int], ...] = (
    ("xl", 1408),
    ("lg", 1200),
    ("md", 992),
    ("sm", 768),
    ("xs", 576),
)
_LANG_RE = re.compile(r"^[A-Za-z]{1,8}(?:-[A-Za-z0-9]{1,8}){0,7}$")
_MAX_LANGUAGES = 16
_MAX_VIEWPORT = 100_000


@dataclass(frozen=True)
class Environment:
    """What the page reports about its environment.

    ``color_scheme`` is the scheme the page shows (the application theme
    resolved: ``"system"`` becomes light or dark); ``system_color_scheme`` is
    the OS preference (``prefers-color-scheme``). ``visible`` is the document
    visibility, ``online`` ``navigator.onLine``, ``languages`` the WebView's
    preferred languages, ``viewport`` the page size in CSS pixels and
    ``orientation`` the screen orientation (from the viewport when the
    WebView does not report one).
    """

    color_scheme: ColorScheme
    system_color_scheme: ColorScheme
    reduced_motion: bool
    visible: bool
    online: bool
    languages: tuple[str, ...]
    viewport: Viewport
    orientation: Orientation

    @property
    def breakpoint(self) -> Literal["base", "xs", "sm", "md", "lg", "xl"]:
        """Largest Mantine default breakpoint the viewport width reaches."""
        for name, px in _BREAKPOINTS:
            if self.viewport.width >= px:
                return cast("Literal['xs', 'sm', 'md', 'lg', 'xl']", name)
        return "base"

    def to_json(self) -> dict[str, Any]:
        return {
            "color_scheme": self.color_scheme,
            "system_color_scheme": self.system_color_scheme,
            "reduced_motion": self.reduced_motion,
            "visible": self.visible,
            "online": self.online,
            "languages": list(self.languages),
            "viewport": [self.viewport.width, self.viewport.height],
            "orientation": self.orientation,
        }


ENVIRONMENT_FIELDS: frozenset[str] = frozenset(Environment.__dataclass_fields__)


def _bool(m: Mapping[str, Any], key: str) -> bool:
    v = m.get(key)
    if not isinstance(v, bool):
        raise ValidationError(f"environment.{key}: expected a bool")
    return v


def _choice(m: Mapping[str, Any], key: str, allowed: tuple[str, ...]) -> Any:
    v = m.get(key)
    if v not in allowed:
        raise ValidationError(f"environment.{key}: expected one of {list(allowed)}")
    return v


def parse_environment(raw: Any) -> Environment:
    """Strictly validate an environment report from the page."""
    if not isinstance(raw, Mapping):
        raise ValidationError("environment: expected an object")
    m = cast("Mapping[str, Any]", raw)
    keys = frozenset(m)
    if keys != ENVIRONMENT_FIELDS:
        raise ValidationError(
            f"environment: keys must be {sorted(ENVIRONMENT_FIELDS)} "
            f"(missing {sorted(ENVIRONMENT_FIELDS - keys)}, "
            f"unknown {sorted(keys - ENVIRONMENT_FIELDS)})"
        )
    langs = m["languages"]
    if not isinstance(langs, list) or len(cast("list[Any]", langs)) > _MAX_LANGUAGES:
        raise ValidationError(f"environment.languages: a list of at most {_MAX_LANGUAGES}")
    for lang in cast("list[Any]", langs):
        if not isinstance(lang, str) or not _LANG_RE.fullmatch(lang):
            raise ValidationError("environment.languages: BCP 47 language tags expected")
    vp = m["viewport"]
    if not (isinstance(vp, list) and len(cast("list[Any]", vp)) == 2):
        raise ValidationError("environment.viewport: [width, height] expected")
    w, h = cast("list[Any]", vp)
    for v in (w, h):
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= _MAX_VIEWPORT:
            raise ValidationError(f"environment.viewport: integers in 0..{_MAX_VIEWPORT}")
    return Environment(
        color_scheme=_choice(m, "color_scheme", ("light", "dark")),
        system_color_scheme=_choice(m, "system_color_scheme", ("light", "dark")),
        reduced_motion=_bool(m, "reduced_motion"),
        visible=_bool(m, "visible"),
        online=_bool(m, "online"),
        languages=tuple(cast("list[str]", langs)),
        viewport=Viewport(int(w), int(h)),
        orientation=_choice(m, "orientation", ("landscape", "portrait")),
    )


def environment_changes(old: Environment | None, new: Environment) -> frozenset[str]:
    if old is None:
        return ENVIRONMENT_FIELDS
    return frozenset(f for f in ENVIRONMENT_FIELDS if getattr(old, f) != getattr(new, f))


# ==================================================================== Pending
def _on_loop(loop: asyncio.AbstractEventLoop | None) -> bool:
    try:
        return loop is not None and asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


class Pending(Generic[T]):
    """A window operation running on the application's event loop.

    ``await`` it in async callbacks, call ``result(timeout)`` in sync
    callbacks (they run on worker threads), or ignore it: a failure is then
    logged. ``result()`` on the event-loop thread raises instead of
    deadlocking.
    """

    def __init__(
        self, fut: concurrent.futures.Future[T], loop: asyncio.AbstractEventLoop | None
    ) -> None:
        self._fut = fut
        self._loop = loop

    @classmethod
    def completed(cls, value: T) -> Pending[T]:
        f: concurrent.futures.Future[T] = concurrent.futures.Future()
        f.set_result(value)
        return cls(f, None)

    def __await__(self) -> Generator[Any, None, T]:
        return asyncio.wrap_future(self._fut).__await__()

    def result(self, timeout: float | None = None) -> T:
        if not self._fut.done() and _on_loop(self._loop):
            raise RuntimeError(
                "Pending.result() would block the event loop: use 'await' in async callbacks"
            )
        return self._fut.result(timeout)

    def done(self) -> bool:
        return self._fut.done()

    def cancel(self) -> bool:
        return self._fut.cancel()

    def add_done_callback(self, fn: Callable[[Pending[T]], Any]) -> None:
        self._fut.add_done_callback(lambda _f: fn(self))

    def __repr__(self) -> str:
        return f"<Pending {'done' if self.done() else 'running'}>"


def app_loop(session: WindowSession) -> asyncio.AbstractEventLoop | None:
    return session.loop or getattr(session.core.native, "_loop", None)


def run_on_window(
    session: WindowSession, label: str, make: Callable[[], Coroutine[Any, Any, T]]
) -> Pending[T]:
    """Run ``make()`` on the application loop as a task owned by ``session``
    (cancelled when the window closes)."""
    loop = app_loop(session)
    if loop is None or loop.is_closed():
        raise ValidationError("the application is not running")
    if session.closed:
        raise ValidationError("the window is closed")

    async def runner() -> T:
        task = asyncio.current_task()
        if task is not None:
            session._track(task)  # pyright: ignore[reportPrivateUsage]
        return await make()

    fut = asyncio.run_coroutine_threadsafe(runner(), loop)

    def report(f: concurrent.futures.Future[T]) -> None:
        if f.cancelled():
            return
        err = f.exception()
        if err is not None:
            log.warning("%s failed: %s", label, err)

    fut.add_done_callback(report)
    return Pending(fut, loop)


# ================================================================ native window
def check_title(text: Any) -> str:
    if not isinstance(text, str):
        raise ValidationError("title must be a string")
    if len(text) > 1024:
        raise ValidationError("title is longer than 1024 characters")
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in text):
        raise ValidationError("title must not contain control characters")
    return text


ICON_MAX_BYTES = 4 * 1024 * 1024
_ICON_MAGIC: dict[str, tuple[bytes, ...]] = {
    ".png": (b"\x89PNG\r\n\x1a\n",),
    ".jpg": (b"\xff\xd8\xff",),
    ".jpeg": (b"\xff\xd8\xff",),
    ".ico": (b"\x00\x00\x01\x00",),
    ".bmp": (b"BM",),
    ".gif": (b"GIF87a", b"GIF89a"),
}


def read_icon(path: Any) -> tuple[bytes, str]:
    """Validate a local icon file: a regular file of at most 4 MiB whose
    content matches its extension (PNG, JPEG, ICO, BMP or GIF). A PNG must
    have a valid header (it is padded when staged); any other format must
    have at least 4096 bytes, because the pinned runtime ignores smaller
    icon files on Linux (spec 24 I4)."""
    if not isinstance(path, (str, os.PathLike)):
        raise ValidationError("icon must be a local file path")
    raw = os.fspath(cast("str | os.PathLike[str]", path))
    p = Path(raw)
    if "://" in raw:
        raise ValidationError("icon must be a local file path, not a URL")
    ext = p.suffix.lower()
    if ext not in _ICON_MAGIC:
        raise ValidationError(f"icon must be one of {sorted(_ICON_MAGIC)} (got {ext or 'none'})")
    try:
        st = p.stat()
    except OSError:
        raise ValidationError(f"icon {p} does not exist") from None
    if not p.is_file():
        raise ValidationError(f"icon {p} is not a regular file")
    if not 0 < st.st_size <= ICON_MAX_BYTES:
        raise ValidationError(f"icon {p} must be 1 byte to {ICON_MAX_BYTES} bytes")
    data = p.read_bytes()
    if not data.startswith(_ICON_MAGIC[ext]):
        raise ValidationError(f"icon {p} is not a valid {ext[1:].upper()} file")
    if ext == ".png":
        png_size(data, f"icon {p}")
    elif len(data) < RUNTIME_MIN_BYTES:
        raise ValidationError(
            f"icon {p} has {len(data)} bytes: the Neutralino runtime ignores icon files under "
            f"{RUNTIME_MIN_BYTES} bytes on Linux. Use a PNG (small PNGs are padded "
            "automatically) or a larger file"
        )
    return data, ext


def stage_icon(root: Path, data: bytes, ext: str) -> str:
    """Copy icon bytes into the runtime's private instance root; returns the
    app-path-relative name the native ``window.setIcon`` reads. A PNG under
    4096 bytes is padded so the runtime does not ignore it (spec 24 I4)."""
    if ext == ".png":
        data = pad_png(data)
    name = hashlib.sha256(data).hexdigest()[:20] + ext
    d = root / "icons"
    d.mkdir(mode=0o700, exist_ok=True)
    target = d / name
    if not target.exists():
        tmp = d / f".{name}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        tmp.replace(target)
    return f"/icons/{name}"


_PERMISSION_CODES = frozenset({"NE_RT_NATPRME", "NE_RT_APIPRME"})


async def call_native(route: str, helper: str, coro: Coroutine[Any, Any, T]) -> T:
    """Await a native call; a permission error names the allow-list fix."""
    try:
        return await coro
    except NativeError as e:
        if e.code in _PERMISSION_CODES:
            raise NativeError(
                e.code,
                f"{e.message} - the native allow list refuses {route}; add it with "
                f"native_allow_list=ui.desktop_routes({helper!r}, ...)",
                method=e.method,
                request_id=e.request_id,
                details=e.details,
            ) from None
        raise


# ==================================================================== hotkeys
HOTKEY_MODIFIERS: tuple[str, ...] = ("mod", "ctrl", "alt", "shift", "meta")
_NAMED_KEYS = frozenset(
    {
        "space",
        "arrowleft",
        "arrowright",
        "arrowup",
        "arrowdown",
        "escape",
        "enter",
        "tab",
        "backspace",
        "delete",
        "insert",
        "home",
        "end",
        "pageup",
        "pagedown",
        "plus",
        "minus",
        "asterisk",
        "slash",
        *(f"f{i}" for i in range(1, 25)),
    }
)
_CHAR_KEY = re.compile(r"^[a-z0-9`\-=\[\];',./\\]$")
MAX_BINDINGS = 64


def normalize_binding(binding: Any) -> str:
    """Validate one hotkey: ``[modifier+]...key``, case-insensitive.

    Modifiers are ``mod`` (Ctrl, or Cmd on macOS), ``ctrl``, ``alt``,
    ``shift`` and ``meta``, each at most once; ``mod`` cannot be combined
    with ``ctrl``/``meta``. The key is one letter, digit or punctuation
    character, or a named key (``escape``, ``enter``, ``space``, ``tab``,
    arrows, ``f1``..``f24``, ``plus`` for ``+`` ...). Returns the canonical
    form (lower case, modifiers in the order above): ``"Shift+Mod+S"`` ->
    ``"mod+shift+s"``.
    """
    if not isinstance(binding, str):
        raise ValidationError("hotkey bindings are strings like 'mod+s'")
    s = binding.strip().lower()
    if not s or len(s) > 64:
        raise ValidationError(f"invalid hotkey {binding!r}")
    parts = [p.strip() for p in s.split("+")]
    if any(not p for p in parts):
        raise ValidationError(f"invalid hotkey {binding!r} (write 'plus' for the + key)")
    *mods, key = parts
    seen: set[str] = set()
    for m in mods:
        if m not in HOTKEY_MODIFIERS:
            raise ValidationError(
                f"invalid hotkey {binding!r}: unknown modifier {m!r} (one of {HOTKEY_MODIFIERS})"
            )
        if m in seen:
            raise ValidationError(f"invalid hotkey {binding!r}: modifier {m!r} repeated")
        seen.add(m)
    if "mod" in seen and seen & {"ctrl", "meta"}:
        raise ValidationError(f"invalid hotkey {binding!r}: 'mod' already means ctrl/meta")
    if key in HOTKEY_MODIFIERS:
        raise ValidationError(f"invalid hotkey {binding!r}: a key must follow the modifiers")
    if key not in _NAMED_KEYS and not _CHAR_KEY.fullmatch(key):
        raise ValidationError(f"invalid hotkey {binding!r}: unknown key {key!r}")
    return "+".join([*(m for m in HOTKEY_MODIFIERS if m in seen), key])


def normalize_bindings(bindings: Any) -> list[str]:
    if isinstance(bindings, str) or not isinstance(bindings, Sequence):
        raise ValidationError("bindings must be a list of hotkeys like ['mod+s', 'escape']")
    seq = cast("Sequence[Any]", bindings)
    if len(seq) > MAX_BINDINGS:
        raise ValidationError(f"at most {MAX_BINDINGS} hotkey bindings")
    out: list[str] = []
    for b in seq:
        n = normalize_binding(b)
        if n in out:
            raise ValidationError(f"hotkey {n!r} is bound twice")
        out.append(n)
    return out


# ================================================================== scheduler
class _Timer:
    __slots__ = ("cancelled", "fn")

    def __init__(self, fn: Callable[[], Any]) -> None:
        self.fn = fn
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class _Scheduler:
    """One daemon thread firing short timer callbacks (no thread per timer)."""

    def __init__(self) -> None:
        self._cv = threading.Condition()
        self._heap: list[tuple[float, int, _Timer]] = []
        self._seq = itertools.count()
        self._thread: threading.Thread | None = None

    def call_later(self, delay: float, fn: Callable[[], Any]) -> _Timer:
        t = _Timer(fn)
        with self._cv:
            heapq.heappush(self._heap, (time.monotonic() + max(0.0, delay), next(self._seq), t))
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(
                    target=self._run, name="neutralino-ui-timers", daemon=True
                )
                self._thread.start()
            self._cv.notify()
        return t

    def _run(self) -> None:
        while True:
            with self._cv:
                while True:
                    while self._heap and self._heap[0][2].cancelled:
                        heapq.heappop(self._heap)
                    if not self._heap:
                        self._cv.wait()
                        continue
                    delay = self._heap[0][0] - time.monotonic()
                    if delay <= 0:
                        t = heapq.heappop(self._heap)[2]
                        break
                    self._cv.wait(delay)
            if t.cancelled:
                continue
            try:
                t.fn()
            except Exception:
                log.exception("UI timer callback failed")


SCHEDULER = _Scheduler()
_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=4, thread_name_prefix="neutralino-ui-limited"
)


def _check_wait(wait_ms: Any) -> float:
    if isinstance(wait_ms, bool) or not isinstance(wait_ms, (int, float)):
        raise ValidationError("wait_ms must be a number of milliseconds")
    if not math.isfinite(wait_ms) or not 0 < wait_ms <= 3_600_000:
        raise ValidationError("wait_ms must be > 0 and at most 3600000 (one hour)")
    return float(wait_ms) / 1000.0


def _max_positional(fn: Callable[..., Any]) -> int | None:
    """How many positional arguments ``fn`` accepts (None: any)."""
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return None
    n = 0
    for p in sig.parameters.values():
        if p.kind is p.VAR_POSITIONAL:
            return None
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD):
            n += 1
    return n


class _Slot:
    __slots__ = ("args", "gen", "last", "loop", "timer", "window")

    def __init__(self, window: WindowSession | None) -> None:
        self.window = window
        self.timer: _Timer | None = None
        self.args: tuple[tuple[Any, ...], dict[str, Any]] | None = None
        self.gen = 0
        self.last = -math.inf
        self.loop: asyncio.AbstractEventLoop | None = None


class Limited(Generic[P]):
    """A debounced or throttled callable (see :func:`debounce`, :func:`throttle`).

    Calls are tracked per window: the window whose callback makes the call
    (``ui.current_window()``), or one shared slot outside windows. Pending
    calls of a window are cancelled when it closes. In a window the function
    runs like an event handler (sync on a worker thread, async on the loop,
    failures reported to the application's error handler).
    """

    def __init__(
        self, fn: Callable[P, Any], wait_ms: float, mode: Literal["debounce", "throttle"]
    ) -> None:
        if not callable(fn):
            raise ValidationError("debounce/throttle need a callable")
        self._fn = fn
        self._wait = _check_wait(wait_ms)
        self._mode = mode
        self._is_async = inspect.iscoroutinefunction(fn)
        self._npos = _max_positional(fn)
        self._lock = threading.RLock()
        self._slots: dict[int, _Slot] = {}
        self.__name__ = getattr(fn, "__name__", type(self).__name__)
        self.__doc__ = getattr(fn, "__doc__", None)
        self.calls = 0
        """Number of times the wrapped function actually ran."""

    @property
    def wait_ms(self) -> float:
        return self._wait * 1000.0

    @property
    def pending(self) -> bool:
        """True while a call is waiting to run (in any window)."""
        with self._lock:
            return any(s.args is not None for s in self._slots.values())

    def __call__(self, *args: P.args, **kwargs: P.kwargs) -> None:
        from ._session import current_window

        self._call(current_window(), args, kwargs)

    def call_global(self, *args: Any, **kwargs: Any) -> None:
        """Call through the shared (window-independent) slot."""
        self._call(None, args, kwargs)

    def _call(
        self, window: WindowSession | None, args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> None:
        if window is not None and window.closed:
            return  # the window is gone: nothing to run for it
        loop: asyncio.AbstractEventLoop | None = None
        if window is None and self._is_async:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                raise ValidationError(
                    f"{self.__name__} is async: call it from a window callback or a running "
                    "event loop"
                ) from None
        if self._npos is not None:
            args = args[: self._npos]
        call = (tuple(args), dict(kwargs))
        run_now = False
        with self._lock:
            slot = self._slot(window)
            if loop is not None:
                slot.loop = loop
            if self._mode == "debounce":
                if slot.timer is not None:
                    slot.timer.cancel()
                slot.args = call
                slot.gen += 1
                slot.timer = self._arm(slot, self._wait)
            else:
                now = time.monotonic()
                if slot.timer is None and now - slot.last >= self._wait:
                    slot.last = now
                    run_now = True
                else:
                    slot.args = call
                    if slot.timer is None:
                        slot.gen += 1
                        slot.timer = self._arm(slot, self._wait - (now - slot.last))
        if run_now:
            self._invoke(window, loop, call)

    def _slot(self, window: WindowSession | None) -> _Slot:
        key = id(window) if window is not None else 0
        slot = self._slots.get(key)
        if slot is None:
            slot = _Slot(window)
            self._slots[key] = slot
            if window is not None:
                window.on_close(lambda: self._drop(key))
        return slot

    def _drop(self, key: int) -> None:
        with self._lock:
            slot = self._slots.pop(key, None)
            if slot is not None and slot.timer is not None:
                slot.timer.cancel()

    def _arm(self, slot: _Slot, delay: float) -> _Timer:
        gen = slot.gen
        return SCHEDULER.call_later(delay, lambda: self._fire(slot, gen))

    def _fire(self, slot: _Slot, gen: int) -> None:
        with self._lock:
            if slot.gen != gen or slot.args is None:
                if slot.gen == gen:
                    slot.timer = None
                return
            call, slot.args, slot.timer = slot.args, None, None
            slot.last = time.monotonic()
        self._invoke(slot.window, slot.loop, call)

    def _invoke(
        self,
        window: WindowSession | None,
        loop: asyncio.AbstractEventLoop | None,
        call: tuple[tuple[Any, ...], dict[str, Any]],
    ) -> None:
        args, kwargs = call
        self.calls += 1
        fn = self._fn
        if window is not None:
            if window.closed:
                return

            if self._is_async:

                async def run_async() -> None:
                    await fn(*args, **kwargs)

                target: Callable[..., Any] = run_async
            else:

                def run_sync() -> None:
                    fn(*args, **kwargs)

                target = run_sync
            try:
                window.call_soon(target, label=f"ui:{self.__name__}")
            except ValidationError as err:
                log.debug("dropped %s call: %s", self.__name__, err)
            return
        if self._is_async:
            if loop is None or loop.is_closed():
                return

            def start() -> None:
                task = asyncio.ensure_future(cast("Any", fn)(*args, **kwargs))
                task.add_done_callback(_log_task_error)

            loop.call_soon_threadsafe(start)
            return
        if threading.current_thread().name == "neutralino-ui-timers":
            _EXECUTOR.submit(_logged, fn, args, kwargs)
        else:
            _logged(fn, args, kwargs)

    def cancel(self) -> None:
        """Forget pending calls (every window)."""
        with self._lock:
            for slot in self._slots.values():
                if slot.timer is not None:
                    slot.timer.cancel()
                slot.timer, slot.args = None, None
                slot.gen += 1

    def flush(self) -> None:
        """Run pending calls now."""
        with self._lock:
            ready = [(s.window, s.loop, s.args) for s in self._slots.values() if s.args is not None]
            for s in self._slots.values():
                if s.timer is not None:
                    s.timer.cancel()
                s.timer, s.args = None, None
                s.gen += 1
                s.last = time.monotonic()
        for window, loop, call in ready:
            assert call is not None
            self._invoke(window, loop, call)

    def __repr__(self) -> str:
        return f"<{self._mode} {self.__name__} {self.wait_ms:g}ms>"


def _logged(fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> None:
    try:
        fn(*args, **kwargs)
    except Exception:
        log.exception("rate-limited callback %s failed", getattr(fn, "__name__", fn))


def _log_task_error(task: asyncio.Future[Any]) -> None:
    if not task.cancelled() and task.exception() is not None:
        log.error("rate-limited callback failed", exc_info=task.exception())


def debounce(wait_ms: float) -> Callable[[Callable[P, Any]], Limited[P]]:
    """Decorator: run the function ``wait_ms`` after the last call (trailing
    edge, latest arguments). Use it on event handlers (``on_change=``)::

        @ui.debounce(300)
        def search(ev: ui.ChangeEvent[str]) -> None: ...

    ``.flush()`` runs a pending call now, ``.cancel()`` drops it.
    """
    _check_wait(wait_ms)

    def wrap(fn: Callable[P, Any]) -> Limited[P]:
        return Limited(fn, wait_ms, "debounce")

    return wrap


def throttle(wait_ms: float) -> Callable[[Callable[P, Any]], Limited[P]]:
    """Decorator: run at most once per ``wait_ms`` - the first call at once,
    then the latest call at the end of each interval (leading + trailing)."""
    _check_wait(wait_ms)

    def wrap(fn: Callable[P, Any]) -> Limited[P]:
        return Limited(fn, wait_ms, "throttle")

    return wrap


# ==================================================================== overlays
_MODAL_PROPS = (
    "size",
    "centered",
    "full_screen",
    "close_on_escape",
    "close_on_click_outside",
    "with_close_button",
)


def take_content(content: Any) -> Component:
    if not isinstance(content, Component):
        raise ValidationError("modal content must be a ui component")
    with TREE_LOCK:
        if content.disposed:
            raise ValidationError(f"{content!r} was removed (disposed)")
        if content.parent is not None:
            if content._auto:  # pyright: ignore[reportPrivateUsage]
                content.detach()  # built inside a with-block: take it
            else:
                raise ValidationError(
                    f"{content!r} is already attached to {content.parent!r}; detach it first"
                )
    return content


class ModalHandle:
    """An open modal of ``Window.open_modal`` / ``Window.confirm``.

    ``modal`` is the real ``ui.Modal`` in the window's overlay root; its
    content is owned by it and disposed when the modal closes. ``on_close``
    runs exactly once, whether the user or Python closed it.
    """

    def __init__(
        self, window: WindowSession, modal: Any, on_close: Callable[..., Any] | None
    ) -> None:
        self.window = window
        self.modal = modal
        self.id: str = modal.id
        self._on_close = on_close
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed

    def update(
        self, *, title: str | Unset = UNSET, content: Component | None = None, **props: Any
    ) -> None:
        if self._closed:
            raise ValidationError("the modal is closed")
        bad = set(props) - set(_MODAL_PROPS)
        if bad:
            raise ValidationError(f"unknown modal options {sorted(bad)}")
        new = take_content(content) if content is not None else None
        with TREE_LOCK:
            self.modal.update(title=title, **props)
            if new is not None:
                self.modal.clear()
                self.modal.add(new)

    def close(self) -> None:
        self._finish()

    def _finish(self) -> None:
        with TREE_LOCK:
            if self._closed:
                return
            self._closed = True
            self.window.modals.pop(self.id, None)
            if not self.modal.disposed:
                self.modal.remove()
        cb = self._on_close
        if cb is None:
            return
        try:
            self.window.call_soon(cb, label="ui:modal_close")
        except ValidationError:
            if not inspect.iscoroutinefunction(cb):
                cb()

    def __repr__(self) -> str:
        return f"<ModalHandle {self.id}{' closed' if self._closed else ''}>"


def open_modal(
    window: WindowSession,
    title: str | None,
    content: Component,
    on_close: Callable[..., Any] | None,
    props: Mapping[str, Any],
) -> ModalHandle:
    from .components import Modal

    if window.closed:
        raise ValidationError("the window is closed")
    if on_close is not None and not callable(on_close):
        raise ValidationError("on_close must be callable")
    bad = set(props) - set(_MODAL_PROPS)
    if bad:
        raise ValidationError(f"unknown modal options {sorted(bad)}")
    body = take_content(content)
    kw = {k: v for k, v in props.items() if v is not UNSET}
    if title is not None:
        kw["title"] = title
    from ._component import detached

    with detached():
        modal = Modal(opened=True, **kw)
    modal.add(body)
    handle = ModalHandle(window, modal, on_close)
    modal.on("close", lambda: handle._finish())  # pyright: ignore[reportPrivateUsage]
    with TREE_LOCK:
        window.modals[handle.id] = handle
        window.current_page().add(modal, slot="overlays")
    return handle


def confirm(
    window: WindowSession,
    title: Any,
    message: Any,
    confirm_label: str,
    cancel_label: str,
    confirm_color: str | None,
) -> Pending[bool]:
    from ._component import detached
    from .components import Button, Group, Stack, Text

    for name, v in (("title", title), ("message", message)):
        if not isinstance(v, str):
            raise ValidationError(f"{name} must be a string")
    loop = app_loop(window)
    fut: concurrent.futures.Future[bool] = concurrent.futures.Future()

    def settle(value: bool) -> None:
        if not fut.done():
            fut.set_result(value)

    box: list[ModalHandle] = []

    def choose(value: bool) -> None:
        settle(value)
        if box:
            box[0].close()

    with detached():
        ok = Button(confirm_label, on_click=lambda: choose(True))
        if confirm_color is not None:
            ok.update(color=confirm_color)
        body = Stack(
            gap="md",
            children=[
                Text(message),
                Group(
                    justify="flex-end",
                    children=[
                        Button(cancel_label, variant="default", on_click=lambda: choose(False)),
                        ok,
                    ],
                ),
            ],
        )
    handle = open_modal(window, title, body, lambda: settle(False), {})
    box.append(handle)
    window.on_close(lambda: settle(False))
    return Pending(fut, loop)


# =============================================================== notifications
_NOTIFY_IDS = itertools.count(1)


def notification_args(
    *,
    message: Any = UNSET,
    title: Any = UNSET,
    color: Any = UNSET,
    auto_close: Any = UNSET,
    loading: Any = UNSET,
    with_close_button: Any = UNSET,
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if message is not UNSET:
        out["message"] = str(message)[:2000]
    if title is not UNSET and title is not None:
        out["title"] = str(title)[:200]
    if color is not UNSET and color is not None:
        if not isinstance(color, str) or not re.fullmatch(r"[A-Za-z0-9#.()%, \-]{1,32}", color):
            raise ValidationError("color must be a Mantine colour name or CSS colour")
        out["color"] = color
    if auto_close is not UNSET and auto_close is not None:
        if isinstance(auto_close, bool) or (
            isinstance(auto_close, int) and 1 <= auto_close <= 3_600_000
        ):
            out["autoClose"] = auto_close
        else:
            raise ValidationError("auto_close is False, True or milliseconds (1..3600000)")
    for key, wire, v in (
        ("loading", "loading", loading),
        ("with_close_button", "withCloseButton", with_close_button),
    ):
        if v is UNSET or v is None:
            continue
        if not isinstance(v, bool):
            raise ValidationError(f"{key} must be a bool")
        out[wire] = v
    return out


def notification_id(nid: Any) -> str:
    if nid is None:
        return f"py-{next(_NOTIFY_IDS)}"
    if not isinstance(nid, str) or not ID_RE.fullmatch(nid):
        raise ValidationError("notification id: 1-64 characters [A-Za-z0-9_.:-]")
    return nid


class NotificationHandle:
    """A notification shown by ``Window.notify`` (update or hide it by handle)."""

    def __init__(self, window: WindowSession, nid: str) -> None:
        self.window = window
        self.id = nid

    def update(
        self,
        *,
        message: str | Unset = UNSET,
        title: str | Unset | None = UNSET,
        color: str | Unset | None = UNSET,
        auto_close: int | bool | Unset | None = UNSET,
        loading: bool | Unset = UNSET,
        with_close_button: bool | Unset = UNSET,
    ) -> None:
        args = notification_args(
            message=message,
            title=title,
            color=color,
            auto_close=auto_close,
            loading=loading,
            with_close_button=with_close_button,
        )
        args["id"] = self.id
        self.window.command_nowait(None, "update_notification", args)

    def hide(self) -> None:
        self.window.command_nowait(None, "hide_notification", {"id": self.id})

    def __repr__(self) -> str:
        return f"<NotificationHandle {self.id}>"


class NavigationProgress:
    """``Window.navigation_progress``: the window's top progress bar
    (Mantine nprogress). All methods are fire-and-forget page commands."""

    def __init__(self, window: WindowSession) -> None:
        self._w = window

    def _send(self, action: str, value: float | None = None) -> None:
        args: dict[str, Any] = {"action": action}
        if value is not None:
            args["value"] = value
        self._w.command_nowait(None, "navigation_progress", args)

    def start(self) -> None:
        """Start auto-incrementing from the current value."""
        self._send("start")

    def stop(self) -> None:
        """Stop auto-incrementing (the bar keeps its value)."""
        self._send("stop")

    def set(self, value: float) -> None:
        """Set the progress to ``value`` percent (0..100)."""
        v: Any = value
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValidationError("value must be a number")
        if not math.isfinite(v) or not 0 <= v <= 100:
            raise ValidationError("value must be in 0..100")
        self._send("set", float(value))

    def increment(self) -> None:
        self._send("increment")

    def decrement(self) -> None:
        self._send("decrement")

    def complete(self) -> None:
        """Fill the bar and hide it."""
        self._send("complete")

    def reset(self) -> None:
        """Hide the bar and set it to 0."""
        self._send("reset")

"""Desktop convenience for ``ui.Application`` (P02.06).

* :class:`AppPaths` - per-application data/config/cache/log/state directories
  following each OS's convention, created lazily (``0o700`` on POSIX).
* :class:`Settings` - a small atomic JSON settings file.
* window geometry persistence (``remember_geometry=True``).
* :class:`DesktopHelpers` - validated wrappers over the existing native routes
  (``os.showOpenDialog`` ..., ``clipboard.*``, ``os.open``); they add argument
  validation and clearer permission errors, never a second native surface.

See ``docs/desktop-helpers.md`` for the per-platform caveats.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import logging
import math
import os
import re
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, cast, overload

from .. import config as config_mod
from .._paths import (  # re-exported: defined there so it imports without the UI
    AppPaths,
    _make_private_dirs,  # pyright: ignore[reportPrivateUsage]
    slug_app_id,
    validate_app_id,
)
from .._paths import (
    PathKind as PathKind,
)
from ..errors import (
    CallTimeoutError,
    ConnectionLostError,
    NativeError,
    NotReadyError,
    StartupError,
    UnsupportedError,
    ValidationError,
)

if TYPE_CHECKING:
    from .. import application as core_app
    from ..api.types import FileFilter

log = logging.getLogger("neutralino.ui.desktop")

__all__ = [
    "DESKTOP_ROUTES",
    "GEOMETRY_ROUTES",
    "AppPaths",
    "DesktopHelpers",
    "Settings",
    "SettingsChange",
    "check_url",
    "desktop_routes",
    "normalize_filters",
    "validate_app_id",
]

# ----------------------------------------------------------------- settings
_MAX_DEPTH = 64
_MAX_KEY = 256


def _clean(value: Any, depth: int = 0) -> Any:
    """A JSON-only deep copy of ``value`` (tuples become lists)."""
    if depth > _MAX_DEPTH:
        raise ValidationError(f"settings value nested deeper than {_MAX_DEPTH}")
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValidationError("settings values must be finite numbers (no NaN/Infinity)")
        return float(value)
    if isinstance(value, (list, tuple)):
        return [_clean(v, depth + 1) for v in cast("Sequence[Any]", value)]
    if isinstance(value, Mapping):
        out: dict[str, Any] = {}
        for k, v in cast("Mapping[Any, Any]", value).items():
            if not isinstance(k, str):
                raise ValidationError(
                    f"settings object keys must be strings, not {type(k).__name__}"
                )
            out[k] = _clean(v, depth + 1)
        return out
    raise ValidationError(f"settings values must be JSON values, not {type(value).__name__}")


def _check_key(key: Any) -> str:
    if not isinstance(key, str) or not key or len(key) > _MAX_KEY:
        raise ValidationError(f"settings keys must be non-empty strings of at most {_MAX_KEY}")
    return key


class _Corrupt(Exception):
    pass


def _reject_constant(name: str) -> Any:
    raise _Corrupt("non-finite number")


def _decode(raw: bytes, max_bytes: int) -> dict[str, Any]:
    if len(raw) > max_bytes:
        raise _Corrupt(f"larger than {max_bytes} bytes")
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_reject_constant)
    except UnicodeDecodeError:
        raise _Corrupt("not UTF-8") from None
    except json.JSONDecodeError as e:
        # e.msg/lineno/colno never contain the document's content
        raise _Corrupt(f"invalid JSON ({e.msg} at line {e.lineno} column {e.colno})") from None
    except RecursionError:
        raise _Corrupt("nested too deeply") from None
    if not isinstance(data, dict):
        raise _Corrupt("top level is not a JSON object")
    try:
        return cast("dict[str, Any]", _clean(data))
    except ValidationError:
        raise _Corrupt("unsupported value") from None


@dataclass(frozen=True)
class SettingsChange:
    """What one mutation changed: new values by key, and removed keys."""

    changed: Mapping[str, Any] = field(default_factory=lambda: dict[str, Any]())
    removed: frozenset[str] = frozenset()


class Settings:
    """A JSON object stored atomically in one file.

    Values must be JSON (``None``, ``bool``, ``int``, finite ``float``,
    ``str``, lists/tuples and string-keyed mappings); keys are non-empty
    strings. Each mutation writes a temporary file in the same directory,
    flushes and fsyncs it, and ``os.replace``-s it over the old file, so a
    crash leaves the old or the new file, never a mix. A file that cannot be
    read as a settings object (invalid JSON, wrong type, larger than
    ``max_bytes``) is renamed to ``<name>.corrupt-<timestamp>`` and the
    settings start empty; the log names the file and the reason, never its
    content. Thread-safe within one process; several processes writing the
    same file are not coordinated (the last write wins).
    """

    def __init__(self, path: str | os.PathLike[str], *, max_bytes: int = 1 << 20) -> None:
        if max_bytes < 2:
            raise ValidationError("max_bytes must be at least 2")
        self._path = Path(path)
        self.max_bytes = max_bytes
        self._lock = threading.RLock()
        self._data: dict[str, Any] | None = None
        self._subscribers: list[Callable[[SettingsChange], Any]] = []

    @property
    def path(self) -> Path:
        """The settings file (``app.settings``: ``app.paths.config_dir / "settings.json"``).
        It may not exist yet: the first change creates it."""
        return self._path

    # ------------------------------------------------------------ reading
    def _loaded(self) -> dict[str, Any]:
        if self._data is None:
            self._data = self._read()
        return self._data

    def _read(self) -> dict[str, Any]:
        try:
            with open(self.path, "rb") as f:
                raw = f.read(self.max_bytes + 1)
        except FileNotFoundError:
            return {}
        except IsADirectoryError:
            raise ValidationError(f"settings path {self.path} is a directory") from None
        try:
            return _decode(raw, self.max_bytes)
        except _Corrupt as e:
            self._quarantine(str(e))
            return {}

    def _quarantine(self, reason: str) -> None:
        stamp = time.strftime("%Y%m%dT%H%M%S")
        target = self.path.with_name(f"{self.path.name}.corrupt-{stamp}")
        n = 1
        while target.exists():
            target = self.path.with_name(f"{self.path.name}.corrupt-{stamp}-{n}")
            n += 1
        try:
            self.path.replace(target)
        except OSError as e:
            log.warning(
                "settings file %s is unreadable (%s) and could not be moved aside (%s); "
                "starting with empty settings",
                self.path,
                reason,
                e.strerror,
            )
            return
        log.warning(
            "settings file %s is unreadable (%s); moved it to %s and started with empty settings",
            self.path,
            reason,
            target.name,
        )

    def reload(self) -> None:
        """Forget the cached values; the next access reads the file again."""
        with self._lock:
            self._data = None

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            data = self._loaded()
            if key in data:
                return copy.deepcopy(data[key])
            return default

    def __getitem__(self, key: str) -> Any:
        with self._lock:
            return copy.deepcopy(self._loaded()[key])

    def __contains__(self, key: object) -> bool:
        with self._lock:
            return key in self._loaded()

    def __len__(self) -> int:
        with self._lock:
            return len(self._loaded())

    def as_dict(self) -> dict[str, Any]:
        with self._lock:
            return copy.deepcopy(self._loaded())

    # ------------------------------------------------------------ writing
    def set(self, key: str, value: Any) -> None:
        self.update({_check_key(key): value})

    def __setitem__(self, key: str, value: Any) -> None:
        self.set(key, value)

    def update(self, values: Mapping[str, Any] | None = None, /, **kw: Any) -> None:
        """Set several keys in one atomic write."""
        given: dict[str, Any] = {}
        for k, v in [*(values or {}).items(), *kw.items()]:
            given[_check_key(k)] = _clean(v)
        if not given:
            return
        with self._lock:
            old = self._loaded()
            new = {**old, **given}
            changed = {k: v for k, v in given.items() if k not in old or old[k] != v}
            if not changed:
                return
            self._write(new)
        self._notify(SettingsChange(copy.deepcopy(changed), frozenset()))

    def delete(self, key: str) -> bool:
        """Remove ``key``; returns False if it was not set."""
        _check_key(key)
        with self._lock:
            old = self._loaded()
            if key not in old:
                return False
            new = {k: v for k, v in old.items() if k != key}
            self._write(new)
        self._notify(SettingsChange({}, frozenset({key})))
        return True

    def __delitem__(self, key: str) -> None:
        if not self.delete(key):
            raise KeyError(key)

    def clear(self) -> None:
        with self._lock:
            old = self._loaded()
            if not old:
                return
            self._write({})
        self._notify(SettingsChange({}, frozenset(old)))

    def _write(self, data: dict[str, Any]) -> None:
        blob = (
            json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
        ).encode("utf-8")
        if len(blob) > self.max_bytes:
            raise ValidationError(
                f"settings would take {len(blob)} bytes, more than max_bytes={self.max_bytes}"
            )
        directory = self.path.parent
        _make_private_dirs(directory)
        fd, tmp = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(blob)
                f.flush()
                os.fsync(f.fileno())
            Path(tmp).replace(self.path)
        except BaseException:
            with contextlib.suppress(OSError):
                Path(tmp).unlink()
            raise
        if os.name == "posix":
            with contextlib.suppress(OSError):
                dfd = os.open(directory, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
        self._data = data

    # ------------------------------------------------------- subscription
    def subscribe(self, fn: Callable[[SettingsChange], Any]) -> Callable[[], None]:
        """Call ``fn(change)`` after each successful mutation (on the mutating
        thread, outside the lock). Returns an unsubscribe function."""
        with self._lock:
            self._subscribers.append(fn)

        def unsubscribe() -> None:
            with self._lock, contextlib.suppress(ValueError):
                self._subscribers.remove(fn)

        return unsubscribe

    def _notify(self, change: SettingsChange) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for fn in subs:
            try:
                fn(change)
            except Exception:
                log.exception("settings subscriber failed")

    def __repr__(self) -> str:
        return f"<Settings {str(self.path)!r}>"


# ----------------------------------------------------------------- geometry
GEOMETRY_ROUTES: tuple[str, ...] = (
    "window.getPosition",
    "window.getSize",
    "window.isMaximized",
    "window.isMinimized",
)
GEOMETRY_FILE = "window-geometry.json"
_MIN_SIZE, _MAX_SIZE, _MAX_POS = 160, 16384, 16384


def is_wayland(env: Mapping[str, str], platform: str | None = None) -> bool:
    """True when a GTK runtime started with ``env`` would use Wayland."""
    if not (platform or sys.platform).startswith(("linux", "freebsd")):
        return False
    backend = env.get("GDK_BACKEND", "")
    if backend:
        return backend.split(",")[0].strip() == "wayland"
    return bool(env.get("WAYLAND_DISPLAY")) or env.get("XDG_SESSION_TYPE") == "wayland"


def _int(v: Any) -> int | None:
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def sanitize_geometry(raw: Any, *, position: bool = True) -> dict[str, Any]:
    """Clamp a stored geometry to sane bounds; drop what cannot be used."""
    if not isinstance(raw, Mapping):
        return {}
    g = cast("Mapping[str, Any]", raw)
    out: dict[str, Any] = {}
    w, h = _int(g.get("width")), _int(g.get("height"))
    if w is not None and h is not None and w > 0 and h > 0:
        out["width"] = min(max(w, _MIN_SIZE), _MAX_SIZE)
        out["height"] = min(max(h, _MIN_SIZE), _MAX_SIZE)
    x, y = _int(g.get("x")), _int(g.get("y"))
    if position and x is not None and y is not None and abs(x) <= _MAX_POS and abs(y) <= _MAX_POS:
        out["x"], out["y"] = x, y
    if g.get("maximized") is True:
        out["maximized"] = True
    return out


def geometry_window_options(saved: Mapping[str, Any]) -> dict[str, Any]:
    """Window settings that restore ``saved`` at startup (config/CLI, no flicker)."""
    opts: dict[str, Any] = {}
    if "width" in saved:
        opts["width"], opts["height"] = saved["width"], saved["height"]
    if "x" in saved:
        opts["x"], opts["y"] = saved["x"], saved["y"]
        opts["center"] = False
    if saved.get("maximized"):
        opts["maximize"] = True
    return opts


class GeometryTracker:
    """Polls the main window's geometry and saves it debounced (stable for
    two polls), plus once more on an orderly stop."""

    def __init__(self, store: Settings, *, position: bool, interval: float = 1.0) -> None:
        self.store = store
        self.position = position
        self.interval = interval
        self._saved = sanitize_geometry(store.get("main"), position=position)
        self._normal = {k: v for k, v in self._saved.items() if k != "maximized"}
        self._task: asyncio.Task[None] | None = None
        self._disabled = False
        self.errors = 0

    @property
    def saved(self) -> dict[str, Any]:
        return dict(self._saved)

    async def capture(self, window: Any) -> dict[str, Any] | None:
        if await window.is_minimized():
            return None
        if await window.is_maximized():
            return {**self._normal, "maximized": True}
        size = await window.get_size()
        g: dict[str, Any] = {"width": size["width"], "height": size["height"]}
        if self.position:
            pos = await window.get_position()
            g["x"], g["y"] = pos["x"], pos["y"]
        g = sanitize_geometry(g, position=self.position)
        if "width" not in g:
            return None
        self._normal = dict(g)
        return g

    def save(self, g: Mapping[str, Any]) -> None:
        if dict(g) == self._saved:
            return
        try:
            self.store.set("main", dict(g))
        except (OSError, ValidationError) as e:
            self.errors += 1
            log.warning("could not save the window geometry: %s", type(e).__name__)
            return
        self._saved = dict(g)

    async def _try_capture(self, window: Any) -> dict[str, Any] | None:
        try:
            return await self.capture(window)
        except NativeError as e:
            if e.code in _PERMISSION_CODES:
                log.warning(
                    "remember_geometry: the native allow list refuses %s; geometry is not saved "
                    "(allow %s)",
                    e.method or "a window route",
                    ", ".join(GEOMETRY_ROUTES),
                )
                self._disabled = True
            self.errors += 1
            return None
        except (UnsupportedError, KeyError, TypeError):
            self._disabled = True  # not window mode / unexpected shape
            self.errors += 1
            return None

    async def _poll(self, get_window: Callable[[], Any]) -> None:
        pending: dict[str, Any] | None = None
        while not self._disabled:
            await asyncio.sleep(self.interval)
            try:
                g = await self._try_capture(get_window())
            except (ConnectionLostError, NotReadyError, StartupError, CallTimeoutError):
                continue  # runtime gone or restarting: stop() ends the loop
            if g is None or g == self._saved:
                pending = None
                continue
            if g == pending:
                self.save(g)
                pending = None
            else:
                pending = g

    def start(self, get_window: Callable[[], Any]) -> None:
        """Start polling ``get_window()`` (the main window API) on the running loop."""
        if self._task is None:
            self._task = asyncio.get_running_loop().create_task(self._poll(get_window))

    async def stop(self, get_window: Callable[[], Any] | None, *, final: bool = True) -> None:
        """Stop polling; with ``final`` capture and save the geometry once more
        (best effort: after the runtime is gone the last poll stands)."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(BaseException):
                await task
        if final and get_window is not None and not self._disabled:
            try:
                g = await asyncio.wait_for(self._try_capture(get_window()), 3.0)
            except Exception:
                g = None
            if g is not None:
                self.save(g)


# ------------------------------------------------------------- validation
_PERMISSION_CODES = frozenset({"NE_RT_NATPRME", "NE_RT_APIPRME"})
_EXT_RE = re.compile(r"[A-Za-z0-9]{1,32}")
_MAX_FILTERS, _MAX_EXTS, _MAX_TEXT, _MAX_BODY = 32, 64, 1024, 64 * 1024
_MAX_URL, _MAX_CLIPBOARD = 8192, 16 * 1024 * 1024
# RFC 3986 characters except "$": os.open runs `xdg-open "<url>"` / `open "<url>"`
# through /bin/sh on Linux/macOS (upstream api/os/os.cpp), where $ " ` \ expand.
_URL_CHARS = re.compile(r"[A-Za-z0-9\-._~:/?#\[\]@!&'()*+,;=%]+")
_PCT = re.compile(r"%(?![0-9A-Fa-f]{2})")
URL_SCHEMES = frozenset({"http", "https", "mailto"})

FilterSpec = tuple[str, Sequence[str]] | Mapping[str, Any]


def _check_text(value: Any, name: str, limit: int = _MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{name} must be a string")
    if len(value) > limit:
        raise ValidationError(f"{name} is longer than {limit} characters")
    if "\x00" in value:
        raise ValidationError(f"{name} contains a NUL character")
    return value


def _check_path(value: Any, name: str) -> str:
    if not isinstance(value, (str, os.PathLike)):
        raise ValidationError(f"{name} must be a path")
    return _check_text(os.fspath(cast("str | os.PathLike[str]", value)), name, 4096)


def normalize_filters(filters: Sequence[FilterSpec] | None) -> list[FileFilter] | None:
    """``[("Images", ["png", "jpg"])]`` -> the native ``[{name, extensions}]``.

    Extensions are bare alphanumeric tokens (``png``, not ``.png`` or
    ``*.png``) or ``*``; the runtime prefixes ``*.`` itself.
    """
    if filters is None:
        return None
    if isinstance(filters, (str, bytes)) or not isinstance(filters, Sequence):  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError('filters must be a list like [("Images", ["png", "jpg"])]')
    seq = cast("Sequence[Any]", filters)
    if not seq:
        return None
    if len(seq) > _MAX_FILTERS:
        raise ValidationError(f"at most {_MAX_FILTERS} filters")
    out: list[FileFilter] = []
    for item in seq:
        if isinstance(item, Mapping):
            m = cast("Mapping[str, Any]", item)
            if set(m) != {"name", "extensions"}:
                raise ValidationError("a filter mapping needs exactly 'name' and 'extensions'")
            name, exts = m["name"], m["extensions"]
        elif isinstance(item, tuple) and len(cast("tuple[Any, ...]", item)) == 2:
            name, exts = cast("tuple[Any, Any]", item)
        else:
            raise ValidationError('each filter is ("Name", ["ext", ...]) or {name, extensions}')
        name = _check_text(name, "filter name", 128)
        if not name.strip() or any(ord(c) < 0x20 for c in name):
            raise ValidationError("filter names must be non-empty printable text")
        if isinstance(exts, (str, bytes)) or not isinstance(exts, Sequence):
            raise ValidationError(f"filter {name!r}: extensions must be a list of strings")
        ext_list = list(cast("Sequence[Any]", exts))
        if not ext_list or len(ext_list) > _MAX_EXTS:
            raise ValidationError(f"filter {name!r}: 1 to {_MAX_EXTS} extensions")
        for ext in ext_list:
            if not isinstance(ext, str) or not (ext == "*" or _EXT_RE.fullmatch(ext)):
                raise ValidationError(
                    f"filter {name!r}: extension {ext!r} must be letters/digits only "
                    "(write 'png', not '.png' or '*.png'), or '*'"
                )
        out.append({"name": name, "extensions": cast("list[str]", ext_list)})
    return out


def check_url(url: Any) -> str:
    """Accept only ``http``/``https`` (with a host, without credentials) and
    ``mailto`` URLs made of RFC 3986 characters minus ``$``; percent-encode
    anything else. ``file:``, ``javascript:``, ``data:`` and custom schemes
    are refused."""
    if not isinstance(url, str) or not url:
        raise ValidationError("url must be a non-empty string")
    if len(url) > _MAX_URL:
        raise ValidationError(f"url is longer than {_MAX_URL} characters")
    if not _URL_CHARS.fullmatch(url) or _PCT.search(url):
        raise ValidationError(
            "url contains characters that must be percent-encoded (spaces, quotes, $, `, "
            "backslash, control or non-ASCII characters, or a stray %)"
        )
    scheme, sep, rest = url.partition(":")
    scheme = scheme.lower()
    if not sep or scheme not in URL_SCHEMES:
        raise ValidationError(
            f"open_url only opens http, https and mailto URLs (got scheme {scheme!r})"
        )
    if scheme == "mailto":
        if not rest or rest.startswith("/"):
            raise ValidationError("mailto: URL without an address")
        return url
    if not rest.startswith("//"):
        raise ValidationError(f"{scheme} URL without a host")
    authority = rest[2:].split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if "@" in authority:
        raise ValidationError("URLs with user credentials (user@host) are refused")
    host = authority.rsplit(":", 1)[0] if not authority.endswith("]") else authority
    if not host or host.startswith("-"):
        raise ValidationError(f"{scheme} URL without a valid host")
    return url


_MESSAGE_CHOICES = frozenset(
    {"OK", "OK_CANCEL", "YES_NO", "YES_NO_CANCEL", "RETRY_CANCEL", "ABORT_RETRY_IGNORE"}
)
_ICONS = frozenset({"INFO", "WARNING", "ERROR", "QUESTION"})

MessageChoice = Literal[
    "OK", "OK_CANCEL", "YES_NO", "YES_NO_CANCEL", "RETRY_CANCEL", "ABORT_RETRY_IGNORE"
]
MessageIcon = Literal["INFO", "WARNING", "ERROR", "QUESTION"]


def _check_choice(value: Any, allowed: frozenset[str], name: str) -> str:
    if value not in allowed:
        raise ValidationError(f"{name} must be one of {sorted(allowed)}")
    return cast("str", value)


# ------------------------------------------------------------ native routes
DESKTOP_ROUTES: dict[str, tuple[str, ...]] = {
    "open_file": ("os.showOpenDialog",),
    "save_file": ("os.showSaveDialog",),
    "select_folder": ("os.showFolderDialog",),
    "message_box": ("os.showMessageBox",),
    "confirm": ("os.showMessageBox",),
    "notify_native": ("os.showNotification",),
    "clipboard_text": ("clipboard.readText",),
    "set_clipboard_text": ("clipboard.writeText",),
    "open_url": ("os.open",),
    "remember_geometry": GEOMETRY_ROUTES,
    # Window behaviours (P03.06)
    "set_title": ("window.setTitle",),
    "set_fullscreen": ("window.setFullScreen", "window.exitFullScreen"),
    "set_icon": ("window.setIcon",),
}


def desktop_routes(*helpers: str) -> list[str]:
    """Native routes the named helpers need, for ``native_allow_list=``.

    ``desktop_routes()`` returns the routes of every helper. The same list
    applies to the page (upstream has one policy per runtime, ADR-006/017).
    """
    names = helpers or tuple(DESKTOP_ROUTES)
    out: set[str] = set()
    for h in names:
        if h not in DESKTOP_ROUTES:
            raise ValidationError(f"unknown desktop helper {h!r}; one of {sorted(DESKTOP_ROUTES)}")
        out.update(DESKTOP_ROUTES[h])
    return sorted(out)


DIALOG_TIMEOUT = 24 * 3600.0  # dialogs wait for the user, not for the request timeout


class DesktopHelpers:
    """Validated async wrappers over the core application's native API."""

    def __init__(self, native: Callable[[], core_app.AsyncApplication]) -> None:
        self._native = native

    async def _call(self, route: str, coro: Any) -> Any:
        try:
            return await coro
        except NativeError as e:
            if e.code in _PERMISSION_CODES:
                raise NativeError(
                    e.code,
                    f"{e.message} - the native allow list refuses {route}; add it with "
                    f"native_allow_list=[{route!r}, ...] (see ui.desktop_routes())",
                    method=e.method,
                    request_id=e.request_id,
                    details=e.details,
                ) from None
            raise

    @overload
    async def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: Literal[False] = False,
        default_path: str | os.PathLike[str] | None = None,
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> str | None: ...
    @overload
    async def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: Literal[True],
        default_path: str | os.PathLike[str] | None = None,
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> list[str]: ...
    async def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: bool = False,
        default_path: str | os.PathLike[str] | None = None,
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> str | list[str] | None:
        kw: dict[str, Any] = {"timeout": timeout, "multi_selections": bool(multiple)}
        if not isinstance(multiple, bool):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("multiple must be a bool")
        if title is not None:
            kw["title"] = _check_text(title, "title")
        f = normalize_filters(filters)
        if f is not None:
            kw["filters"] = f
        if default_path is not None:
            kw["default_path"] = _check_path(default_path, "default_path")
        paths = await self._call("os.showOpenDialog", self._native().os.show_open_dialog(**kw))
        result = [str(p) for p in cast("list[Any]", paths or [])]
        if multiple:
            return result
        return result[0] if result else None

    async def save_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        default_path: str | os.PathLike[str] | None = None,
        force_overwrite: bool = False,
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> str | None:
        kw: dict[str, Any] = {"timeout": timeout}
        if title is not None:
            kw["title"] = _check_text(title, "title")
        f = normalize_filters(filters)
        if f is not None:
            kw["filters"] = f
        if default_path is not None:
            kw["default_path"] = _check_path(default_path, "default_path")
        if force_overwrite:
            kw["force_overwrite"] = True
        path = await self._call("os.showSaveDialog", self._native().os.show_save_dialog(**kw))
        return str(path) if path else None

    async def select_folder(
        self,
        title: str | None = None,
        *,
        default_path: str | os.PathLike[str] | None = None,
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> str | None:
        kw: dict[str, Any] = {"timeout": timeout}
        if title is not None:
            kw["title"] = _check_text(title, "title")
        if default_path is not None:
            kw["default_path"] = _check_path(default_path, "default_path")
        path = await self._call("os.showFolderDialog", self._native().os.show_folder_dialog(**kw))
        return str(path) if path else None

    async def message_box(
        self,
        title: str,
        message: str,
        *,
        buttons: MessageChoice = "OK",
        icon: MessageIcon = "INFO",
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> str:
        """Native message box; returns the pressed button (OK, CANCEL, YES, NO,
        ABORT, RETRY or IGNORE)."""
        t = _check_text(title, "title")
        m = _check_text(message, "message", _MAX_BODY)
        c = _check_choice(buttons, _MESSAGE_CHOICES, "buttons")
        i = _check_choice(icon, _ICONS, "icon")
        result = await self._call(
            "os.showMessageBox",
            self._native().os.show_message_box(t, m, c, i, timeout=timeout),
        )
        return str(result)

    async def confirm(
        self,
        title: str,
        message: str,
        *,
        icon: MessageIcon = "QUESTION",
        timeout: float | None = DIALOG_TIMEOUT,
    ) -> bool:
        """Native Yes/No question; True only for Yes."""
        return (
            await self.message_box(title, message, buttons="YES_NO", icon=icon, timeout=timeout)
        ) == "YES"

    async def notify_native(
        self, title: str, body: str, *, icon: MessageIcon = "INFO", timeout: float | None = None
    ) -> None:
        t = _check_text(title, "title")
        b = _check_text(body, "body", _MAX_BODY)
        i = _check_choice(icon, _ICONS, "icon")
        await self._call(
            "os.showNotification", self._native().os.show_notification(t, b, i, timeout=timeout)
        )

    async def clipboard_text(self, *, timeout: float | None = None) -> str:
        result = await self._call(
            "clipboard.readText", self._native().clipboard.read_text(timeout=timeout)
        )
        return str(result or "")

    async def set_clipboard_text(self, text: str, *, timeout: float | None = None) -> None:
        t = _check_text(text, "text", _MAX_CLIPBOARD)
        await self._call(
            "clipboard.writeText", self._native().clipboard.write_text(t, timeout=timeout)
        )

    async def open_url(self, url: str, *, timeout: float | None = None) -> None:
        """Open an http(s)/mailto URL in the user's default handler."""
        u = check_url(url)
        await self._call("os.open", self._native().os.open(u, timeout=timeout))


# ------------------------------------------------------------- app identity
def config_mapping(config: Any, origin: Path | None) -> Mapping[str, Any] | None:
    """The config as a mapping (a path is read the way the core reads it)."""
    if config is None:
        return None
    if isinstance(config, Mapping):
        return cast("Mapping[str, Any]", config)
    path = Path(cast("str | os.PathLike[str]", config))
    if not path.is_absolute() and not path.exists() and origin is not None:
        path = origin / path
    return config_mod.load_config(path)


def resolve_app_id(
    app_id: str | None, title: str | None, cfg: Mapping[str, Any] | None, origin: Path | None
) -> str:
    """``app_id`` > the config's ``applicationId`` > title slug > the id the
    core derives from the project path."""
    if app_id is not None:
        validate_app_id(app_id)
        existing = (cfg or {}).get("applicationId")
        if existing is not None and existing != app_id:
            raise ValidationError(
                f"app_id={app_id!r} differs from the config's applicationId {existing!r}; "
                "set one of them"
            )
        return app_id
    existing = (cfg or {}).get("applicationId")
    if isinstance(existing, str):
        try:
            return validate_app_id(existing)
        except ValidationError:
            log.warning(
                "applicationId %r cannot be used as a directory name; app.paths uses the "
                "title instead (pass app_id=)",
                existing,
            )
    if title:
        slug = slug_app_id(title)
        if slug is not None:
            return slug
    return config_mod.derive_application_id(origin or Path.cwd())

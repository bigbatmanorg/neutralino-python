"""``ui.Application`` / ``ui.AsyncApplication``: thin facades over the core apps.

The facade owns one core application (``native``) and one UI core. It
registers the ``ui_internal.*`` RPC methods on the core registry, composes
the renderer resources, and maps every page (peer) to its logical window
through the verified RPC context (session endpoint + peer id), never through
an id in the payload.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import threading
from collections.abc import AsyncIterator, Callable, Coroutine, Generator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, TypeVar, cast, overload

from .. import application as core_app
from .. import config as config_mod
from ..api.storage import StorageApi, SyncStorageApi
from ..errors import RpcError, StartupError, ValidationError
from ..events import EventBus
from ..rpc import RpcContext
from ..sync_client import SyncEvents
from ..types import UNSET, Unset
from ._assets import AppAssets, renderer_manifest, stage
from ._bases import FormComponent, TableComponent
from ._behaviours import (
    Environment,
    ModalHandle,
    NavigationProgress,
    NotificationHandle,
    Pending,
    app_loop,
    call_native,
    check_title,
    confirm,
    notification_id,
    open_modal,
    read_icon,
    run_on_window,
    stage_icon,
)
from ._component import (
    TREE_LOCK,
    Component,
    Subscription,
    _build_stack,  # pyright: ignore[reportPrivateUsage]
)
from ._desktop import (
    GEOMETRY_FILE,
    GEOMETRY_ROUTES,
    AppPaths,
    DesktopHelpers,
    FilterSpec,
    GeometryTracker,
    MessageChoice,
    MessageIcon,
    Settings,
    config_mapping,
    geometry_window_options,
    is_wayland,
    resolve_app_id,
)
from ._events import EnvironmentEvent, Handler, IdleEvent
from ._protocol import (
    M_DISPOSE,
    M_EVENTS,
    M_HELLO,
    M_LOG_QUERY,
    M_QUERY,
    M_RESYNC,
    M_SUBMIT,
    M_TERMINAL_ACK,
    M_TERMINAL_INPUT,
    M_TERMINAL_RESIZE,
    M_TERMINAL_STREAM,
    M_TEXT_STREAM,
    PROTOCOL_VERSION,
    ROUTE_RE,
    UiLimits,
)
from ._security import NativeProfile, resolve_native_profile
from ._session import BatchScope, Page, WindowSession, _current_window  # pyright: ignore[reportPrivateUsage]
from ._theme import normalize_theme

if TYPE_CHECKING:
    from ..execution import ExecutionEngine
    from ..rpc import RpcEndpoint
    from .components._terminal import TerminalRuntime

log = logging.getLogger("neutralino.ui")
TERMINAL_HEARTBEAT = 10.0
"""Seconds without terminal output before a ``{"hb": true}`` item (the RPC
layer ends a stream after ``stream_idle_timeout``, 30 s, without an item)."""
TEXT_INTERVAL = 1 / 30
"""Pause after a streaming-text item that caught up with the text: the page
gets at most about 30 updates per second, each with everything appended."""

__all__ = ["Application", "AsyncApplication", "PageHandle", "UiCore", "Window"]

F = TypeVar("F", bound=Callable[..., Any])
T = TypeVar("T")

# Native routes the renderer itself needs (on top of the SDK minimum): none.
# Applications that use native helpers add their own routes explicitly.
UI_NATIVE_ALLOW_LIST: tuple[str, ...] = ()


def _caller_dir(depth: int = 3) -> Path | None:
    import inspect

    frame = inspect.stack()[depth]
    f = frame.filename
    if f.startswith("<"):
        return None
    return Path(f).resolve().parent


class UiCore:
    """State shared by the sync and async facades (one per application)."""

    def __init__(
        self,
        native: core_app.AsyncApplication,
        *,
        theme: Mapping[str, Any] | str | None,
        limits: UiLimits | None,
        origin: Path | None,
        asset_roots: Sequence[str | os.PathLike[str]] = (),
    ) -> None:
        self.native = native
        self.limits = limits or UiLimits()
        self.theme = normalize_theme(theme)
        self.origin = origin
        # The application's own directory (the file that created the app; the
        # working directory only in an interactive session) is the base of
        # relative asset paths; asset_roots adds other trusted directories.
        base = origin if origin is not None else Path.cwd()
        extra: list[Path] = []
        if isinstance(asset_roots, (str, os.PathLike)):
            raise ValidationError("asset_roots must be a sequence of directories")
        for r in asset_roots:
            rp = Path(r)
            rp = rp if rp.is_absolute() else base / rp
            if not rp.is_dir():
                raise ValidationError(f"asset root {str(r)!r} is not a directory")
            extra.append(rp.resolve())
        self.asset_roots: tuple[Path, ...] = (base.resolve(), *extra)
        self.builders: dict[str, Callable[[], Any]] = {}
        self.assets = AppAssets(roots=self.asset_roots)
        self.batches = BatchScope()  # app.batch() state of this application only
        self.main = WindowSession(self, main=True)
        self.windows: dict[str, WindowSession] = {}  # token -> secondary window
        self.on_error: Callable[[WindowSession | None, BaseException], Any] | None = None
        self.error_count = 0
        self._unregister: list[Callable[[], None]] = []
        self._register_methods()

    @property
    def engine(self) -> ExecutionEngine:
        return self.native.engine

    # ---------------------------------------------------------- resources
    def resolve(self, path: str | os.PathLike[str]) -> Path:
        """Window icon paths (not page assets): as given, else from the app directory."""
        p = Path(path)
        if not p.is_absolute() and self.origin is not None and not p.exists():
            p = self.origin / p
        return p

    def stage_resources(self) -> Path:
        cfg = {
            "protocol": PROTOCOL_VERSION,
            "custom": self.assets.manifest(),
        }
        extra = {"ui-app.json": json.dumps(cfg, sort_keys=True).encode()}
        return stage(self.assets, extra)

    # ------------------------------------------------------- RPC methods
    def _register_methods(self) -> None:
        reg = self.native.registry
        for name, fn in (
            (M_HELLO, self._hello),
            (M_EVENTS, self._events),
            (M_SUBMIT, self._submit),
            (M_QUERY, self._query),
            (M_RESYNC, self._resync),
            (M_DISPOSE, self._dispose),
            (M_TERMINAL_ACK, self._terminal_ack),
            (M_TERMINAL_INPUT, self._terminal_input),
            (M_TERMINAL_RESIZE, self._terminal_resize),
            (M_LOG_QUERY, self._log_query),
        ):
            self._unregister.append(reg.register(name, fn))
        self._unregister.append(reg.register(M_TERMINAL_STREAM, self._terminal_stream, stream=True))
        self._unregister.append(reg.register(M_TEXT_STREAM, self._text_stream, stream=True))

    # ---------------------------------------------- terminal (F02A wire v1)
    def _terminal(self, ctx: RpcContext, generation: int, id: str) -> TerminalRuntime:
        from .components._terminal import TerminalRuntime  # no import cycle at load

        session = self._session_for(ctx, generation)
        with TREE_LOCK:
            comp = session.nodes.get(id)
        if not isinstance(comp, TerminalRuntime):
            raise RpcError("INVALID_PARAMS", "unknown terminal")
        return comp

    async def _terminal_stream(
        self, ctx: RpcContext, generation: int, id: str, epoch: int, **params: Any
    ) -> AsyncIterator[dict[str, Any]]:
        """Ordered output from offset ``from``; see TermLog.next_item."""
        start = params.get("from", 0)
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise RpcError("INVALID_PARAMS", "from must be a byte offset >= 0")
        log = self._terminal(ctx, generation, id)._log  # pyright: ignore[reportPrivateUsage]
        log.open_reader(epoch, start)
        position = start
        try:
            while True:
                item, position = await asyncio.to_thread(
                    log.next_item, epoch, position, TERMINAL_HEARTBEAT
                )
                if item is None:
                    if log.closed:
                        return
                    yield {"hb": True}
                    continue
                if "reset" in item:
                    epoch = int(item["epoch"])
                yield item
                if "exit" in item:
                    return
        finally:
            log.close_reader()

    async def _terminal_ack(
        self, ctx: RpcContext, generation: int, id: str, epoch: int, offset: int
    ) -> None:
        self._terminal(ctx, generation, id)._log.ack(epoch, offset)  # pyright: ignore[reportPrivateUsage]

    async def _terminal_input(self, ctx: RpcContext, generation: int, id: str, data: str) -> None:
        term = self._terminal(ctx, generation, id)
        try:
            await asyncio.to_thread(term._handle_input, data)  # pyright: ignore[reportPrivateUsage]
        except ValidationError as err:
            raise RpcError("INVALID_PARAMS", str(err)) from None

    async def _terminal_resize(
        self, ctx: RpcContext, generation: int, id: str, cols: int, rows: int
    ) -> None:
        term = self._terminal(ctx, generation, id)
        try:
            await asyncio.to_thread(term._handle_resize, cols, rows)  # pyright: ignore[reportPrivateUsage]
        except ValidationError as err:
            raise RpcError("INVALID_PARAMS", str(err)) from None

    # ------------------------------------ streaming text (F02C wire v1)
    async def _text_stream(
        self, ctx: RpcContext, generation: int, id: str, epoch: int, **params: Any
    ) -> AsyncIterator[dict[str, Any]]:
        """New text from code-point offset ``from``; see TextLog.next_item.
        Caught up, it waits TEXT_INTERVAL before the next item, so several
        appends travel together (about 30 items per second at most)."""
        from .components._streaming import StreamingTextRuntime  # no import cycle at load

        start = params.get("from", 0)
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            raise RpcError("INVALID_PARAMS", "from must be an offset >= 0")
        session = self._session_for(ctx, generation)
        with TREE_LOCK:
            comp = session.nodes.get(id)
        if not isinstance(comp, StreamingTextRuntime):
            raise RpcError("INVALID_PARAMS", "unknown streaming text")
        log = comp._log  # pyright: ignore[reportPrivateUsage]
        if epoch == log.epoch and start > log.length:
            raise RpcError("INVALID_PARAMS", "from is beyond the text")
        position = start
        while True:
            item, position = await asyncio.to_thread(
                log.next_item, epoch, position, TERMINAL_HEARTBEAT
            )
            if item is None:
                if log.closed:
                    return
                yield {"hb": True}
                continue
            if "reset" in item:
                epoch = int(item["epoch"])
            yield item
            if "finish" in item:
                return
            if "t" in item and position >= log.length:
                await asyncio.sleep(TEXT_INTERVAL)

    # ----------------------------------------- log viewer (F02C wire v1)
    async def _log_query(
        self,
        ctx: RpcContext,
        generation: int,
        id: str,
        start: int,
        count: int,
        levels: list[str] | None = None,
        sources: list[str] | None = None,
        search: str = "",
    ) -> dict[str, Any]:
        from .components._logviewer import LogViewerRuntime  # no import cycle at load

        session = self._session_for(ctx, generation)
        with TREE_LOCK:
            comp = session.nodes.get(id)
        if not isinstance(comp, LogViewerRuntime):
            raise RpcError("INVALID_PARAMS", "unknown log viewer")
        store = comp._store  # pyright: ignore[reportPrivateUsage]
        try:
            return await asyncio.to_thread(
                store.query, start, count, levels=levels, sources=sources, search=search
            )
        except ValidationError as err:
            raise RpcError("INVALID_PARAMS", str(err)) from None

    def _session_for(self, ctx: RpcContext, generation: Any) -> WindowSession:
        endpoint = ctx._endpoint  # pyright: ignore[reportPrivateUsage]
        for w in (self.main, *self.windows.values()):
            if w.accepts(endpoint, ctx.peer, generation):
                return w
        raise RpcError("UNSUPPORTED", "stale or unknown UI session", {"stale": True})

    async def _hello(
        self,
        ctx: RpcContext,
        protocol: int,
        renderer: str,
        token: str | None = None,
        capabilities: list[str] | None = None,
    ) -> dict[str, Any]:
        if protocol != PROTOCOL_VERSION:
            raise RpcError(
                "UNSUPPORTED",
                f"renderer speaks UI protocol {protocol}, this backend {PROTOCOL_VERSION}: "
                "reinstall neutralino-python so the renderer matches",
            )
        endpoint: RpcEndpoint = ctx._endpoint  # pyright: ignore[reportPrivateUsage]
        session: WindowSession | None = None
        if token:
            session = self.windows.get(token)
            if (
                session is not None
                and session.endpoint is not None
                and session.endpoint is not endpoint
            ):
                session = None  # a token is bound to its own runtime session only
        elif endpoint is self.native.endpoint:
            session = self.main
        if session is None or session.closed:
            raise RpcError("UNSUPPORTED", "unknown UI window")
        loop = asyncio.get_running_loop()
        snap = session.mount(endpoint, ctx.peer, loop)
        expected = renderer_manifest().get("build")
        if expected and renderer != expected:
            log.warning(
                "renderer build %s differs from the packaged build %s",
                renderer[:16],
                str(expected)[:16],
            )
        snap.update(
            protocol=PROTOCOL_VERSION,
            limits=self.limits.to_json(),
            custom=self.assets.manifest(),
        )
        return snap

    async def _events(
        self, ctx: RpcContext, generation: int, events: Any, revision: int | None = None
    ) -> dict[str, Any]:
        try:
            session = self._session_for(ctx, generation)
        except RpcError:
            return {
                "accepted": 0,
                "rejected": len(cast("list[Any]", events)) if isinstance(events, list) else 0,
                "stale": True,
            }
        try:
            return session.handle_events(events)
        except ValidationError as err:
            raise RpcError("INVALID_PARAMS", str(err)) from None

    async def _submit(
        self,
        ctx: RpcContext,
        generation: int,
        form: str,
        values: dict[str, Any],
        submission: str | None = None,
        revision: int | None = None,
    ) -> dict[str, Any]:
        session = self._session_for(ctx, generation)
        with TREE_LOCK:
            comp = session.nodes.get(form)
        if not isinstance(comp, FormComponent):
            raise RpcError("INVALID_PARAMS", "unknown form")
        try:
            return await comp.handle_submit(values, session)
        except ValidationError as err:
            raise RpcError("INVALID_PARAMS", str(err)) from None

    async def _query(
        self, ctx: RpcContext, generation: int, id: str, query: dict[str, Any]
    ) -> dict[str, Any]:
        session = self._session_for(ctx, generation)
        with TREE_LOCK:
            comp = session.nodes.get(id)
        if not isinstance(comp, TableComponent):
            raise RpcError("INVALID_PARAMS", "unknown table")
        try:
            return await comp.handle_query(query, session)
        except ValidationError as err:
            raise RpcError("INVALID_PARAMS", str(err)) from None
        except Exception as err:
            self.report_error(session, err, "ui:query", notify=False)
            raise RpcError("INTERNAL_ERROR", "data provider failed") from None

    async def _resync(self, ctx: RpcContext, generation: int, reason: str = "") -> dict[str, Any]:
        session = self._session_for(ctx, generation)
        return session.resync(str(reason))

    async def _dispose(self, ctx: RpcContext, generation: int, reason: str = "") -> None:
        with contextlib.suppress(RpcError):
            self._session_for(ctx, generation).unmount()

    # ------------------------------------------------------------- errors
    def report_error(
        self, window: WindowSession | None, err: BaseException, where: str, *, notify: bool = True
    ) -> None:
        """Isolate a callback failure: log it with traceback, show the page a sanitized notice."""
        self.error_count += 1
        log.error("UI callback %s failed", where, exc_info=err)
        if self.on_error is not None:
            try:
                self.on_error(window, err)
            except Exception:
                log.exception("on_error handler failed")
            return
        if notify and window is not None:
            window.notify(
                f"{type(err).__name__} in {where.removeprefix('ui:')} handler",
                title="Error",
                color="red",
            )

    # ------------------------------------------------------------ windows
    def page_handle(self, route: str, session: WindowSession | None = None) -> PageHandle:
        if not ROUTE_RE.fullmatch(route):
            raise ValidationError(f"invalid route {route!r}")
        return PageHandle(self, route, session)

    def new_window(self, route: str) -> WindowSession:
        w = WindowSession(self, main=False, route=route)
        self.windows[w.token] = w
        return w

    def window_url(self, w: WindowSession) -> str:
        return f"/index.html?w={w.token}"

    async def close_windows(self) -> None:
        for w in [self.main, *self.windows.values()]:
            await w.close_session()


class PageHandle:
    """``with app.page("/"):`` builds the main window's page now;
    ``@app.page("/x")`` registers a builder called once per window that shows it."""

    def __init__(self, core: UiCore, route: str, session: WindowSession | None) -> None:
        self._core, self.route, self._session = core, route, session
        self._tokens: list[Any] = []

    def __enter__(self) -> Page:
        session = self._session or self._core.main
        with TREE_LOCK:
            page = session.pages.get(self.route)
            if page is None:
                page = Page(self.route)
                session._own_root(page)  # pyright: ignore[reportPrivateUsage]
        self._tokens.append((_build_stack.set((page,)), _current_window.set(session)))
        return page

    def __exit__(self, *exc: object) -> None:
        tb, tw = self._tokens.pop()
        _current_window.reset(tw)
        _build_stack.reset(tb)

    def __call__(self, fn: F) -> F:
        if self.route in self._core.builders:
            raise ValidationError(f"a page builder for {self.route!r} is already registered")
        self._core.builders[self.route] = fn
        return fn


class Window:
    """Public handle of one logical window (main or secondary)."""

    def __init__(self, session: WindowSession) -> None:
        self._s = session

    @property
    def id(self) -> str:
        return self._s.id

    @property
    def session(self) -> WindowSession:
        return self._s

    @property
    def route(self) -> str:
        return self._s.route

    @property
    def state(self) -> dict[str, Any]:
        """Free per-window storage for application data."""
        return self._s.state

    @property
    def closed(self) -> bool:
        return self._s.closed

    @property
    def native(self) -> Any:
        """The core :class:`~neutralino.ManagedWindow` (secondary windows) or None."""
        return self._s.native

    def close(self) -> Pending[None]:
        """Close this window. A secondary window's runtime stops and its pages
        are disposed; closing the main window stops the application, as if the
        user closed it. Idempotent: closing a closed window does nothing.
        ``await`` it (async callbacks) or call ``.result()`` (sync callbacks)
        to wait until the window is gone."""
        s = self._s
        if s.closed:
            return Pending[None].completed(None)
        if s.main:
            s.core.native.request_stop()
            return Pending[None].completed(None)
        native = s.native
        loop = app_loop(s)
        if native is None or loop is None or loop.is_closed():
            raise ValidationError("the window is not open")

        async def stop() -> None:
            await native.close()
            await native.wait_closed()

        # Not a task of this window: closing the window cancels its own tasks.
        return Pending(asyncio.run_coroutine_threadsafe(stop(), loop), loop)

    def page(self, route: str) -> PageHandle:
        return self._s.core.page_handle(route, self._s)

    def navigate(self, route: str) -> None:
        self._s.navigate(route)

    def set_theme(self, **theme: Any) -> None:
        self._s.set_theme(**theme)

    async def drain(self, timeout: float = 10.0) -> None:
        await self._s.drain(timeout)

    # ------------------------------------------------- environment / idle
    @property
    def environment(self) -> Environment | None:
        """What the page last reported (None until the page has loaded)."""
        return self._s.environment

    def on_environment_change(self, handler: Handler[EnvironmentEvent]) -> Subscription:
        """Call ``handler`` on each environment report (colour scheme, reduced
        motion, visibility, online state, languages, viewport, orientation).
        The page reports when it loads and when something changes (resize is
        debounced ~150 ms)."""
        return self._s.add_window_handler("environment_change", handler)

    @property
    def idle(self) -> bool | None:
        """Last idle state reported by the page (None before any report)."""
        return self._s.idle

    @property
    def idle_timeout(self) -> int | None:
        return self._s.idle_timeout_ms

    def set_idle_timeout(self, ms: int | None) -> None:
        """Report ``idle_change`` (True) after ``ms`` milliseconds without user
        input in this window, and False on the next input; None turns it off.
        Only the idle state is sent, never what the user typed or where."""
        v: Any = ms
        if v is not None and (
            isinstance(v, bool) or not isinstance(v, int) or not 1000 <= v <= 86_400_000
        ):
            raise ValidationError("idle timeout: None or 1000..86400000 milliseconds")
        self._s.idle_timeout_ms = ms
        if ms is None:
            self._s.idle = None
        self._s.command_nowait(None, "idle_timeout", {"ms": ms})

    def on_idle_change(self, handler: Handler[IdleEvent]) -> Subscription:
        return self._s.add_window_handler("idle_change", handler)

    # ------------------------------------------------------ native window
    def _native_window(self) -> Any:
        s = self._s
        if s.main:
            native = s.core.native
            if native.state is not core_app.AppState.RUNNING:
                raise ValidationError("the application is not running")
            return native.window
        if s.native is None:
            raise ValidationError("the window is not open")
        return s.native.window

    def _instance_root(self) -> Path:
        s = self._s
        proc = s.core.native.process if s.main else getattr(s.native, "process", None)
        root = getattr(proc, "root", None)
        if root is None:
            raise ValidationError("the window's runtime is not running")
        return Path(root)

    def set_title(self, title: str) -> Pending[None]:
        """Set the window title: the native title (``window.setTitle``) and
        ``document.title``. Needs ``ui.desktop_routes("set_title")`` in the
        native allow list. Before the application runs only the title is kept."""
        text = check_title(title)
        s = self._s
        with TREE_LOCK:
            s.title = text
            if s.live:
                s._struct.append({"op": "title", "title": text})  # pyright: ignore[reportPrivateUsage]
                s._kick()  # pyright: ignore[reportPrivateUsage]
        if app_loop(s) is None:
            return Pending[None].completed(None)
        api = self._native_window()
        return run_on_window(
            s,
            "set_title",
            lambda: call_native("window.setTitle", "set_title", api.set_title(text)),
        )

    def set_fullscreen(self, fullscreen: bool = True) -> Pending[None]:
        """Enter or leave native full screen (``window.setFullScreen`` /
        ``window.exitFullScreen``; ``ui.desktop_routes("set_fullscreen")``)."""
        flag: Any = fullscreen
        if not isinstance(flag, bool):
            raise ValidationError("fullscreen must be a bool")
        api = self._native_window()
        if fullscreen:
            return run_on_window(
                self._s,
                "set_fullscreen",
                lambda: call_native(
                    "window.setFullScreen", "set_fullscreen", api.set_full_screen()
                ),
            )
        return run_on_window(
            self._s,
            "set_fullscreen",
            lambda: call_native("window.exitFullScreen", "set_fullscreen", api.exit_full_screen()),
        )

    def set_icon(self, path: str | os.PathLike[str]) -> Pending[None]:
        """Set the native window icon from a local PNG/JPEG/ICO/BMP/GIF file
        (at most 4 MiB, content checked). The file is copied into the
        runtime's private instance directory and passed to ``window.setIcon``
        (``ui.desktop_routes("set_icon")``)."""
        data, ext = read_icon(self._s.core.resolve(path))
        api = self._native_window()
        name = stage_icon(self._instance_root(), data, ext)
        return run_on_window(
            self._s,
            "set_icon",
            lambda: call_native("window.setIcon", "set_icon", api.set_icon(name)),
        )

    def scroll_to(self, x: float = 0, y: float = 0, *, smooth: bool = False) -> None:
        """Scroll the page to ``(x, y)`` CSS pixels."""
        for name, v in (("x", x), ("y", y)):
            val: Any = v
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                raise ValidationError(f"{name} must be a number")
            if not math.isfinite(val) or not 0 <= val <= 10_000_000:
                raise ValidationError(f"{name} must be in 0..10000000")
        sm: Any = smooth
        if not isinstance(sm, bool):
            raise ValidationError("smooth must be a bool")
        self._s.command_nowait(None, "scroll_to", {"x": x, "y": y, "smooth": smooth})

    # ------------------------------------------------------------ overlays
    @property
    def modals(self) -> tuple[ModalHandle, ...]:
        """Open modals of this window (oldest first)."""
        with TREE_LOCK:
            return tuple(self._s.modals.values())

    def open_modal(
        self,
        title: str | None,
        content: Component,
        on_close: Callable[..., Any] | None = None,
        *,
        size: str | float | Unset = UNSET,
        centered: bool | Unset = UNSET,
        full_screen: bool | Unset = UNSET,
        close_on_escape: bool | Unset = UNSET,
        close_on_click_outside: bool | Unset = UNSET,
        with_close_button: bool | Unset = UNSET,
    ) -> ModalHandle:
        """Open a modal over the current page showing ``content`` (a ui
        component tree that the modal owns). It stays open across routes until
        the user closes it (Escape, close button, outside click) or
        :meth:`close_modal`; ``on_close`` then runs once."""
        return open_modal(
            self._s,
            title,
            content,
            on_close,
            {
                "size": size,
                "centered": centered,
                "full_screen": full_screen,
                "close_on_escape": close_on_escape,
                "close_on_click_outside": close_on_click_outside,
                "with_close_button": with_close_button,
            },
        )

    def update_modal(
        self,
        handle: ModalHandle,
        *,
        title: str | Unset = UNSET,
        content: Component | None = None,
        size: str | float | Unset = UNSET,
        centered: bool | Unset = UNSET,
        full_screen: bool | Unset = UNSET,
    ) -> None:
        """Change an open modal's title, options or content (the old content
        is disposed)."""
        self._own(handle).update(
            title=title, content=content, size=size, centered=centered, full_screen=full_screen
        )

    def close_modal(self, handle: ModalHandle) -> None:
        self._own(handle).close()

    def close_all_modals(self) -> None:
        for h in self.modals:
            h.close()

    def _own(self, handle: ModalHandle) -> ModalHandle:
        if not isinstance(handle, ModalHandle) or handle.window is not self._s:  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("not a modal of this window")
        return handle

    def confirm(
        self,
        title: str,
        message: str,
        *,
        confirm_label: str = "OK",
        cancel_label: str = "Cancel",
        confirm_color: str | None = None,
    ) -> Pending[bool]:
        """In-window confirmation modal: True for the confirm button, False for
        cancel or closing it. ``await window.confirm(...)`` in async callbacks,
        ``window.confirm(...).result()`` in sync ones. (The native dialog is
        ``app.confirm``.)"""
        return confirm(self._s, title, message, confirm_label, cancel_label, confirm_color)

    # ------------------------------------------------------- notifications
    def notify(
        self,
        message: str,
        *,
        title: str | None = None,
        color: str | None = None,
        id: str | None = None,
        auto_close: int | bool | None = None,
        loading: bool | None = None,
        with_close_button: bool | None = None,
    ) -> NotificationHandle:
        """Show an in-window notification (toast). ``auto_close``: milliseconds,
        False to keep it, None for the default; ``loading`` shows a spinner.
        Returns a handle to update or hide it (``id`` picks the id)."""
        return self._s.notify(
            message,
            title=title,
            color=color,
            id=id,
            auto_close=auto_close,
            loading=loading,
            with_close_button=with_close_button,
        )

    def update_notification(
        self,
        notification: NotificationHandle | str,
        *,
        message: str | Unset = UNSET,
        title: str | Unset | None = UNSET,
        color: str | Unset | None = UNSET,
        auto_close: int | bool | Unset | None = UNSET,
        loading: bool | Unset = UNSET,
        with_close_button: bool | Unset = UNSET,
    ) -> None:
        self._notification(notification).update(
            message=message,
            title=title,
            color=color,
            auto_close=auto_close,
            loading=loading,
            with_close_button=with_close_button,
        )

    def hide_notification(self, notification: NotificationHandle | str) -> None:
        self._notification(notification).hide()

    def clean_notifications(self) -> None:
        """Hide every notification of this window (and drop queued ones)."""
        self._s.command_nowait(None, "clean_notifications", {})

    def _notification(self, n: NotificationHandle | str) -> NotificationHandle:
        if isinstance(n, NotificationHandle):
            return NotificationHandle(self._s, n.id)
        return NotificationHandle(self._s, notification_id(n))

    @property
    def navigation_progress(self) -> NavigationProgress:
        """The window's top progress bar: start/stop/set/increment/decrement/complete/reset."""
        return NavigationProgress(self._s)

    def __repr__(self) -> str:
        return f"<ui.Window {self._s.id}>"


@contextlib.contextmanager
def _batch(core: UiCore) -> Generator[None]:
    from ._session import batch

    with batch(core.batches):
        yield


N = TypeVar("N")


class _Native(Generic[N]):
    """Read-only view of an attribute of the core application (``app.native``).

    ``app.storage`` is ``app.native.storage`` and so on, so facade code reads
    like the core API. On the class it is the API class (documentation and
    introspection); on an instance it is the live core object.
    """

    def __init__(self, cls: type[N]) -> None:
        self._cls = cls
        self._name = ""

    def __set_name__(self, owner: type, name: str) -> None:
        self._name = name

    @overload
    def __get__(self, obj: None, owner: type) -> type[N]: ...
    @overload
    def __get__(self, obj: object, owner: type) -> N: ...
    def __get__(self, obj: object | None, owner: type) -> type[N] | N:
        if obj is None:
            return self._cls
        native: Any = getattr(obj, "native")  # noqa: B009
        return cast("N", getattr(native, self._name))


class _FacadeMixin:
    _core: UiCore
    app_id: str
    """Application id used for :attr:`paths` (see ``docs/desktop-helpers.md``)."""
    paths: AppPaths
    """Per-application data/config/cache/log/state directories (created on first use)."""
    _desktop: DesktopHelpers
    _geometry: GeometryTracker | None
    _settings: Settings | None
    _settings_lock: threading.Lock
    native_profile: NativeProfile | None
    """The native permission profile (``None``: the core SDK's allow-list rules)."""

    def _init_desktop(
        self,
        *,
        app_id: str | None,
        title: str | None,
        width: int | None,
        height: int | None,
        native_allow_list: Sequence[str] | str | None,
        remember_geometry: bool,
        core_options: dict[str, Any],
        origin: Path | None,
        profile: NativeProfile | None = None,
    ) -> tuple[int | None, int | None, Sequence[str] | str | None]:
        """Resolve the application id, paths and geometry restore before the
        core application is built; returns the (possibly restored) width,
        height and the native allow list."""
        cfg_arg = core_options.get("config")
        try:
            cfg = config_mapping(cfg_arg, origin)
        except ValidationError:
            if app_id is not None:
                raise
            cfg = None  # the core reports the broken config at start(), as before
        native_allow_list = resolve_native_profile(profile, native_allow_list, cfg)
        self.native_profile = profile
        self.app_id = resolve_app_id(app_id, title, cfg, origin)
        if app_id is not None and (cfg is None or "applicationId" not in cfg):
            # One id for app.paths and the runtime's applicationId.
            core_options["config"] = {**(cfg or {}), "applicationId": app_id}
        env = core_options.get("env")
        runtime_env: dict[str, str] = dict(os.environ if env is None else env)
        self.paths = AppPaths(self.app_id, env=runtime_env)
        self._settings = None
        self._settings_lock = threading.Lock()
        self._geometry = None
        if not remember_geometry:
            return width, height, native_allow_list
        tracker = GeometryTracker(
            Settings(self.paths.location("state") / GEOMETRY_FILE),
            position=not is_wayland(runtime_env),
        )
        self._geometry = tracker
        opts = dict(cast("Mapping[str, Any]", core_options.get("window_options") or {}))
        # The runtime's own saved state would fight the restored geometry.
        opts.setdefault("useSavedState", False)
        restore = geometry_window_options(tracker.saved)
        width = restore.pop("width", width)
        height = restore.pop("height", height)
        opts.update(restore)
        core_options["window_options"] = opts
        return width, height, _with_geometry_routes(native_allow_list, cfg)

    def expose(self, *args: Any, **kwargs: Any) -> Any:
        """Expose a Python function to the page's ``backend.invoke`` (see
        ``neutralino.Application.expose``): ``@app.expose()``,
        ``@app.expose("name", stream=True, timeout=30)``."""
        native: Any = getattr(self, "native")  # noqa: B009
        return native.expose(*args, **kwargs)

    @property
    def desktop(self) -> DesktopHelpers:
        """Async native helpers (also usable from async callbacks of ``ui.Application``)."""
        return self._desktop

    @property
    def settings(self) -> Settings:
        """Atomic JSON settings in ``paths.config_dir / "settings.json"``."""
        with self._settings_lock:
            if self._settings is None:
                self._settings = Settings(self.paths.config_dir / "settings.json")
            return self._settings

    @property
    def remember_geometry(self) -> bool:
        return self._geometry is not None

    @overload
    def page(self, route: str) -> PageHandle: ...
    @overload
    def page(self, route: Callable[[], Any]) -> Callable[[], Any]: ...
    def page(self, route: str | Callable[[], Any] = "/") -> PageHandle | Callable[[], Any]:
        """``with app.page("/"):`` or ``@app.page("/route")`` (builder per window)."""
        if callable(route):
            return self._core.page_handle("/")(route)
        return self._core.page_handle(route)

    @property
    def main_window(self) -> Window:
        return Window(self._core.main)

    @property
    def windows(self) -> list[Window]:
        return [
            Window(self._core.main),
            *(Window(w) for w in self._core.windows.values() if not w.closed),
        ]

    def batch(self) -> contextlib.AbstractContextManager[None]:
        """Apply several component changes as one patch: no window of this
        application is sent changes until its outermost batch ends (other
        applications in the process are not held back). The tree lock is not
        held across the body, so blocking calls inside it still work."""
        return _batch(self._core)

    def add_css_file(self, path: str | os.PathLike[str]) -> str:
        """Load a trusted local stylesheet in every window (copied at start).

        Paths are the application's own files: relative paths start at the
        directory of the file that created the application (no ``..``); the
        real path (symlinks followed) must be inside that directory or one of
        ``asset_roots`` and not inside the installed neutralino package.
        Raises ``ValidationError`` otherwise.
        """
        return self._core.assets.add_css(path)

    def add_js_module(self, path: str | os.PathLike[str]) -> str:
        """Load a trusted local ES module (custom components / adapters).

        Same path rules as :meth:`add_css_file`; ``.js``/``.mjs`` only.
        """
        return self._core.assets.add_js(path)

    def add_asset(self, path: str | os.PathLike[str], name: str | None = None) -> str:
        """Ship a local file (image, font, data); returns its page-relative URL.

        Same path rules as :meth:`add_css_file`.
        """
        return self._core.assets.add_file(path, name)

    def add_asset_dir(self, path: str | os.PathLike[str], prefix: str = "") -> list[str]:
        """Ship a directory of the application (hidden files and symlinks skipped)."""
        return self._core.assets.add_dir(path, prefix)

    @property
    def theme(self) -> dict[str, Any]:
        return dict(self._core.theme)

    def set_theme(self, theme: Mapping[str, Any] | str | None = None, **tokens: Any) -> None:
        """Change the application theme (windows without their own override update live)."""
        base = normalize_theme(theme) if theme is not None else self._core.theme
        with TREE_LOCK:
            self._core.theme = normalize_theme({**base, **tokens})
            for w in [self._core.main, *self._core.windows.values()]:
                if w.theme is None and w.live:
                    w._struct.append({"op": "theme", "theme": w.theme_json()})  # pyright: ignore[reportPrivateUsage]
                    w._kick()  # pyright: ignore[reportPrivateUsage]

    def on_error(
        self, fn: Callable[[WindowSession | None, BaseException], Any]
    ) -> Callable[[WindowSession | None, BaseException], Any]:
        """Replace the default error notice for failed callbacks."""
        self._core.on_error = fn
        return fn

    @property
    def limits(self) -> UiLimits:
        return self._core.limits


def _with_geometry_routes(
    allow: Sequence[str] | str | None, cfg: Mapping[str, Any] | None
) -> Sequence[str] | str | None:
    """Add the window routes remember_geometry needs (an explicit opt-in)."""
    if allow == "*" or isinstance(allow, str):
        return allow  # "*" allows them; another string is rejected by the core
    if allow is None:
        if cfg is not None and config_mod._has_user_lists(cfg):  # pyright: ignore[reportPrivateUsage]
            log.info(
                "remember_geometry: the config sets its own native allow/block list; it must "
                "allow %s",
                ", ".join(GEOMETRY_ROUTES),
            )
            return None
        return list(GEOMETRY_ROUTES)
    return [*allow, *(r for r in GEOMETRY_ROUTES if r not in allow)]


def _core_kwargs(kw: dict[str, Any]) -> dict[str, Any]:
    if "resources" in kw:
        raise ValidationError(
            "ui.Application composes its own resources; use add_css_file/add_js_module"
        )
    return kw


class AsyncApplication(_FacadeMixin):
    """Async facade: mirrors :class:`neutralino.AsyncApplication` lifecycle.

    ``profile`` selects the native permission profile: ``"restricted"`` (what
    the UI engine needs, the template default), ``"trusted"`` (plus every typed
    desktop helper) or ``"custom"`` (``native_allow_list=``). ``None`` keeps the
    core SDK's rules. The same list applies to the page and to Python's own
    native calls (ADR-006); it is not a sandbox. See ``docs/security.md``.
    """

    def __init__(
        self,
        *,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        theme: Mapping[str, Any] | str | None = "system",
        ui_limits: UiLimits | None = None,
        native_allow_list: Sequence[str] | str | None = None,
        app_id: str | None = None,
        remember_geometry: bool = False,
        profile: NativeProfile | None = None,
        asset_roots: Sequence[str | os.PathLike[str]] = (),
        **core_options: Any,
    ) -> None:
        origin = _caller_dir(2)
        core_options = _core_kwargs(core_options)
        width, height, native_allow_list = self._init_desktop(
            app_id=app_id,
            title=title,
            width=width,
            height=height,
            native_allow_list=native_allow_list,
            remember_geometry=remember_geometry,
            core_options=core_options,
            origin=origin,
            profile=profile,
        )
        self.native = core_app.AsyncApplication(
            None,
            title=title,
            width=width,
            height=height,
            native_allow_list=native_allow_list,
            **core_options,
        )
        self._core = UiCore(
            self.native,
            theme=theme,
            limits=ui_limits,
            origin=origin,
            asset_roots=asset_roots,
        )
        self._core.main.title = title
        self._desktop = DesktopHelpers(lambda: self.native)

    storage = _Native(StorageApi)
    """Native ``storage`` API (``await app.storage.set_data(key, text)``)."""
    events = _Native(EventBus)
    """Native event bus (``await app.events.broadcast(name, data)``)."""

    async def start(self) -> AsyncApplication:
        self.native._resources_arg = self._core.stage_resources()  # pyright: ignore[reportPrivateUsage]
        await self.native.start()
        if self._geometry is not None:
            self._geometry.start(lambda: self.native.window)
        return self

    async def run(self) -> int | None:
        if self.native.state is core_app.AppState.CREATED:
            await self.start()
        if self._geometry is not None:
            try:
                stop = self.native._stop_requested  # pyright: ignore[reportPrivateUsage]
                if stop is not None:
                    await stop.wait()
                # Save once more while the runtime may still answer (orderly stop).
                await self._geometry.stop(lambda: self.native.window)
            except BaseException:
                await self.shutdown()
                raise
        try:
            return await self.native.run()
        finally:
            await self._core.close_windows()

    async def shutdown(self) -> int | None:
        if self._geometry is not None:
            await self._geometry.stop(lambda: self.native.window)
        code = await self.native.shutdown()
        await self._core.close_windows()
        return code

    # ------------------------------------------------------ desktop helpers
    @overload
    async def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: Literal[False] = False,
        default_path: str | os.PathLike[str] | None = None,
    ) -> str | None: ...
    @overload
    async def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: Literal[True],
        default_path: str | os.PathLike[str] | None = None,
    ) -> list[str]: ...
    async def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: bool = False,
        default_path: str | os.PathLike[str] | None = None,
    ) -> str | list[str] | None:
        """Native open dialog (``os.showOpenDialog``): a path or None (cancelled);
        with ``multiple=True`` a list. ``filters=[("Images", ["png", "jpg"])]``."""
        if multiple:
            return await self._desktop.open_file(
                title, filters=filters, multiple=True, default_path=default_path
            )
        return await self._desktop.open_file(title, filters=filters, default_path=default_path)

    async def save_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        default_path: str | os.PathLike[str] | None = None,
        force_overwrite: bool = False,
    ) -> str | None:
        """Native save dialog (``os.showSaveDialog``): a path or None."""
        return await self._desktop.save_file(
            title, filters=filters, default_path=default_path, force_overwrite=force_overwrite
        )

    async def select_folder(
        self, title: str | None = None, *, default_path: str | os.PathLike[str] | None = None
    ) -> str | None:
        """Native folder dialog (``os.showFolderDialog``): a path or None."""
        return await self._desktop.select_folder(title, default_path=default_path)

    async def message_box(
        self,
        title: str,
        message: str,
        *,
        buttons: MessageChoice = "OK",
        icon: MessageIcon = "INFO",
    ) -> str:
        """Native message box (``os.showMessageBox``); returns the pressed button."""
        return await self._desktop.message_box(title, message, buttons=buttons, icon=icon)

    async def confirm(self, title: str, message: str, *, icon: MessageIcon = "QUESTION") -> bool:
        """Native Yes/No question; True for Yes."""
        return await self._desktop.confirm(title, message, icon=icon)

    async def notify_native(self, title: str, body: str, *, icon: MessageIcon = "INFO") -> None:
        """Desktop notification (``os.showNotification``)."""
        await self._desktop.notify_native(title, body, icon=icon)

    async def clipboard_text(self) -> str:
        """Clipboard text (``clipboard.readText``; '' when it holds no text)."""
        return await self._desktop.clipboard_text()

    async def set_clipboard_text(self, text: str) -> None:
        """Put ``text`` on the clipboard (``clipboard.writeText``)."""
        await self._desktop.set_clipboard_text(text)

    async def open_url(self, url: str) -> None:
        """Open an http/https/mailto URL with the user's default handler (``os.open``)."""
        await self._desktop.open_url(url)

    def request_stop(self) -> None:
        self.native.request_stop()

    async def __aenter__(self) -> AsyncApplication:
        return await self.start()

    async def __aexit__(self, *exc: object) -> None:
        await self.shutdown()

    async def window(
        self,
        route: str = "/",
        *,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        options: Mapping[str, Any] | None = None,
        state: Mapping[str, Any] | None = None,
    ) -> Window:
        """Open another native window showing ``route`` (its own session and tree).

        ``state`` is copied into the new window's ``Window.state`` before its
        page is built, so the page builder can read it with
        ``ui.current_window().state`` (routes carry no parameters).
        """
        w = self._core.new_window(route)
        w.title = title
        w.state.update(state or {})
        try:
            mw = await self.native.windows.create(
                self._core.window_url(w), title=title, width=width, height=height, options=options
            )
        except BaseException:
            self._core.windows.pop(w.token, None)
            await w.close_session()
            raise
        w.native = mw

        async def watch() -> None:
            await mw.wait_closed()
            await w.close_session()
            self._core.windows.pop(w.token, None)

        task = asyncio.ensure_future(watch())
        w._track(task)  # pyright: ignore[reportPrivateUsage]
        return Window(w)

    async def wait_for_window(self, window: Window | None = None, timeout: float = 30.0) -> Window:
        """Wait until the window's page has applied its first tree.

        Returns once the page has connected, committed the first tree to the
        DOM, rendered a frame and then reported its environment back, so it is
        past the loading spinner (WebKitGTK may put that frame on screen up to
        about 0.3 s later; screenshot code should wait for the screen): the point an
        updated app can call ``confirm_healthy()``. Raises ``StartupError`` if
        the window closes first and ``TimeoutError`` after ``timeout`` seconds.
        """
        s = (window or self.main_window).session
        deadline = asyncio.get_running_loop().time() + timeout
        while not (s.live and s.environment is not None):
            if s.closed:
                raise StartupError("window closed")
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("window did not mount")
            await asyncio.sleep(0.01)
        return Window(s)


class Application(_FacadeMixin):
    """Blocking facade over :class:`neutralino.Application`.

    ``app.run()`` blocks; callbacks run on worker threads (sync) or the
    application's event loop (async). ``native`` is the core application.

    ``profile`` selects the native permission profile: ``"restricted"`` (what
    the UI engine needs, the template default), ``"trusted"`` (plus every typed
    desktop helper) or ``"custom"`` (``native_allow_list=``). ``None`` keeps the
    core SDK's rules. The same list applies to the page and to Python's own
    native calls (ADR-006); it is not a sandbox. See ``docs/security.md``.
    """

    def __init__(
        self,
        *,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        theme: Mapping[str, Any] | str | None = "system",
        ui_limits: UiLimits | None = None,
        native_allow_list: Sequence[str] | str | None = None,
        app_id: str | None = None,
        remember_geometry: bool = False,
        profile: NativeProfile | None = None,
        asset_roots: Sequence[str | os.PathLike[str]] = (),
        **core_options: Any,
    ) -> None:
        origin = _caller_dir(2)
        core_options = _core_kwargs(core_options)
        width, height, native_allow_list = self._init_desktop(
            app_id=app_id,
            title=title,
            width=width,
            height=height,
            native_allow_list=native_allow_list,
            remember_geometry=remember_geometry,
            core_options=core_options,
            origin=origin,
            profile=profile,
        )
        self.native = core_app.Application(
            None,
            title=title,
            width=width,
            height=height,
            native_allow_list=native_allow_list,
            **core_options,
        )
        self._core = UiCore(
            self.native.async_app,
            theme=theme,
            limits=ui_limits,
            origin=origin,
            asset_roots=asset_roots,
        )
        self._core.main.title = title
        self._desktop = DesktopHelpers(lambda: self.native.async_app)
        self._pending_windows: list[tuple[str, dict[str, Any]]] = []
        self._lock = threading.Lock()

    storage = _Native(SyncStorageApi)
    """Native ``storage`` API (``app.storage.set_data(key, text)``)."""
    events = _Native(SyncEvents)
    """Native event bus (``app.events.broadcast(name, data)``)."""

    def start(self) -> Application:
        self.native.async_app._resources_arg = self._core.stage_resources()  # pyright: ignore[reportPrivateUsage]
        self.native.start()
        geometry = self._geometry
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        if geometry is not None and runner is not None:

            async def start_geometry() -> None:
                geometry.start(self._main_window_api)

            runner.run(start_geometry(), 10)
        for route, kw in self._pending_windows:
            self.window(route, **kw)
        self._pending_windows.clear()
        return self

    def _main_window_api(self) -> Any:
        return self.native.async_app.window

    def run(self) -> int | None:
        if self.native.state is core_app.AppState.CREATED:
            try:
                self.start()
            except KeyboardInterrupt:
                return self.native.exit_code
        if self._geometry is not None:
            try:
                self._save_geometry_on_stop()
            except KeyboardInterrupt:
                log.info("interrupted; shutting down")
                self.shutdown()
                return self.native.exit_code
        try:
            return self.native.run()
        finally:
            self._close_windows()

    def _save_geometry_on_stop(self) -> None:
        """Wait (Ctrl-C responsive) for the stop request, then save the
        geometry once more while the runtime may still answer."""
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        geometry = self._geometry
        if runner is None or geometry is None:
            return

        async def wait() -> None:
            stop = self.native.async_app._stop_requested  # pyright: ignore[reportPrivateUsage]
            if stop is not None:
                await stop.wait()
            await geometry.stop(self._main_window_api)

        fut = asyncio.run_coroutine_threadsafe(wait(), runner.loop)
        try:
            while True:
                try:
                    fut.result(0.2)
                    return
                except TimeoutError:
                    continue
        except BaseException:
            fut.cancel()
            raise

    def _close_windows(self) -> None:
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        if runner is not None:
            with contextlib.suppress(Exception):
                runner.run(self._core.close_windows(), 10)
        else:
            asyncio.run(self._core.close_windows())

    def shutdown(self) -> int | None:
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        if runner is not None:
            if self._geometry is not None:
                with contextlib.suppress(Exception):
                    runner.run(self._geometry.stop(self._main_window_api), 10)
            with contextlib.suppress(Exception):
                runner.run(self._core.close_windows(), 10)
        return self.native.shutdown()

    # ------------------------------------------------------ desktop helpers
    def _blocking(self, name: str, coro: Coroutine[Any, Any, T]) -> T:
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        try:
            running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            coro.close()
            raise RuntimeError(
                f"{name}() blocks: call it from a sync callback, or use "
                f"'await app.desktop.{name}(...)' in async code"
            )
        if runner is None:
            coro.close()
            raise StartupError("application is not running")
        return runner.run(coro, None)

    @overload
    def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: Literal[False] = False,
        default_path: str | os.PathLike[str] | None = None,
    ) -> str | None: ...
    @overload
    def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: Literal[True],
        default_path: str | os.PathLike[str] | None = None,
    ) -> list[str]: ...
    def open_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        multiple: bool = False,
        default_path: str | os.PathLike[str] | None = None,
    ) -> str | list[str] | None:
        """Blocking native open dialog (refuses the event-loop thread); see
        :meth:`AsyncApplication.open_file`."""
        if multiple:
            return self._blocking(
                "open_file",
                self._desktop.open_file(
                    title, filters=filters, multiple=True, default_path=default_path
                ),
            )
        return self._blocking(
            "open_file",
            self._desktop.open_file(title, filters=filters, default_path=default_path),
        )

    def save_file(
        self,
        title: str | None = None,
        *,
        filters: Sequence[FilterSpec] | None = None,
        default_path: str | os.PathLike[str] | None = None,
        force_overwrite: bool = False,
    ) -> str | None:
        return self._blocking(
            "save_file",
            self._desktop.save_file(
                title, filters=filters, default_path=default_path, force_overwrite=force_overwrite
            ),
        )

    def select_folder(
        self, title: str | None = None, *, default_path: str | os.PathLike[str] | None = None
    ) -> str | None:
        return self._blocking(
            "select_folder", self._desktop.select_folder(title, default_path=default_path)
        )

    def message_box(
        self,
        title: str,
        message: str,
        *,
        buttons: MessageChoice = "OK",
        icon: MessageIcon = "INFO",
    ) -> str:
        return self._blocking(
            "message_box",
            self._desktop.message_box(title, message, buttons=buttons, icon=icon),
        )

    def confirm(self, title: str, message: str, *, icon: MessageIcon = "QUESTION") -> bool:
        return self._blocking("confirm", self._desktop.confirm(title, message, icon=icon))

    def notify_native(self, title: str, body: str, *, icon: MessageIcon = "INFO") -> None:
        self._blocking("notify_native", self._desktop.notify_native(title, body, icon=icon))

    def clipboard_text(self) -> str:
        return self._blocking("clipboard_text", self._desktop.clipboard_text())

    def set_clipboard_text(self, text: str) -> None:
        self._blocking("set_clipboard_text", self._desktop.set_clipboard_text(text))

    def open_url(self, url: str) -> None:
        self._blocking("open_url", self._desktop.open_url(url))

    def request_stop(self) -> None:
        self.native.request_stop()

    def __enter__(self) -> Application:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.shutdown()

    def window(
        self,
        route: str = "/",
        *,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        options: Mapping[str, Any] | None = None,
        state: Mapping[str, Any] | None = None,
    ) -> Window | None:
        """Open another window. Before ``run()`` it opens at start (returns None).

        ``state`` is in the window's ``Window.state`` before its page is built
        (see :meth:`AsyncApplication.window`).
        """
        kw: dict[str, Any] = {"title": title, "width": width, "height": height, "options": options}
        if self.native.state is core_app.AppState.CREATED:
            self._pending_windows.append((route, {**kw, "state": dict(state or {})}))
            return None
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        if runner is None:
            raise StartupError("application is not running")
        try:
            on_loop = asyncio.get_running_loop() is runner.loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            raise RuntimeError(
                "window() blocks: call it from a sync callback, or use the async facade"
            )
        w = self._core.new_window(route)
        w.title = title
        w.state.update(state or {})

        async def create() -> Window:
            try:
                mw = await self.native.async_app.windows.create(self._core.window_url(w), **kw)
            except BaseException:
                self._core.windows.pop(w.token, None)
                await w.close_session()
                raise
            w.native = mw

            async def watch() -> None:
                await mw.wait_closed()
                await w.close_session()
                self._core.windows.pop(w.token, None)

            w._track(asyncio.ensure_future(watch()))  # pyright: ignore[reportPrivateUsage]
            return Window(w)

        return runner.run(create(), self.native.async_app.limits.startup_timeout + 10)

    def wait_for_window(self, window: Window | None = None, timeout: float = 30.0) -> Window:
        """Block until the window's page has applied its first tree (see
        :meth:`AsyncApplication.wait_for_window`)."""
        s = (window or self.main_window).session
        runner = self.native._runner  # pyright: ignore[reportPrivateUsage]
        if runner is None:
            raise StartupError("application is not running")

        async def wait() -> Window:
            deadline = asyncio.get_running_loop().time() + timeout
            while not (s.live and s.environment is not None):
                if s.closed:
                    raise StartupError("window closed")
                if asyncio.get_running_loop().time() > deadline:
                    raise TimeoutError("window did not mount")
                await asyncio.sleep(0.01)
            return Window(s)

        return runner.run(wait(), timeout + 5)


def current_window() -> Window | None:
    """The window whose callback or page builder is running."""
    s = _current_window.get()
    return Window(s) if s is not None else None

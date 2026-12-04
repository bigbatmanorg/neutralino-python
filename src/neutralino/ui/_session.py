"""Per-window UI session: tree ownership, revisions, patches and events.

A :class:`WindowSession` is one logical window. It survives page reloads: a
new page load sends ``hello`` and gets a fresh *generation* with a snapshot of
the authoritative Python tree; events of older generations are rejected.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import inspect
import logging
import secrets
from collections import OrderedDict
from collections.abc import Callable, Generator, Hashable, Mapping
from typing import TYPE_CHECKING, Any, ClassVar, cast

from ..errors import RpcError, ValidationError
from ..protocol import redact_reason
from ._bases import CustomBase
from ._component import (
    TREE_LOCK,
    Component,
    Container,
    EventSpec,
    PropSpec,
    _build_stack,  # pyright: ignore[reportPrivateUsage]
)
from ._protocol import (
    COMMANDS,
    EVENT_NAME_RE,
    ID_RE,
    M_COMMAND,
    M_PATCH,
    ROUTE_RE,
)

if TYPE_CHECKING:
    from ..rpc import RpcEndpoint
    from ._app import UiCore
    from ._behaviours import Environment, ModalHandle, NotificationHandle
    from ._component import _Handler  # pyright: ignore[reportPrivateUsage]
    from ._events import Event

log = logging.getLogger("neutralino.ui")

__all__ = ["Page", "WindowSession", "current_window"]

_current_window: contextvars.ContextVar[WindowSession | None] = contextvars.ContextVar(
    "neutralino_ui_window", default=None
)


def current_window() -> WindowSession | None:
    """The window whose callback (or page builder) is running, if any."""
    return _current_window.get()


class Page(Container):
    """Root of one route of one window (created by ``app.page(...)``).

    The ``overlays`` slot holds the window's imperative overlays (modals of
    ``Window.open_modal``/``confirm``); they follow the window across routes.
    """

    TYPE: ClassVar[str] = "Page"
    SLOTS: ClassVar[tuple[str, ...]] = ("overlays",)
    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        # Page-initiated navigation (hash change, back/forward, "#/route" links).
        "navigate": EventSpec("navigate", payload=PropSpec("value", "value", "string")),
        # Window behaviour reports (ADR-018 Amendment 2); the renderer always sends them.
        "environment_change": EventSpec("environment_change", "EnvironmentEvent", always=True),
        "idle_change": EventSpec(
            "idle_change", "IdleEvent", always=True, payload=PropSpec("value", "value", "boolean")
        ),
    }

    def __init__(self, route: str) -> None:
        super().__init__()
        self.route = route

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        from ._behaviours import ENVIRONMENT_FIELDS, parse_environment
        from ._events import EnvironmentEvent, IdleEvent

        if name in ("environment_change", "idle_change"):
            extra = set(payload) - {"value"}
            if extra:
                raise ValidationError(f"Page.{name}: unexpected payload keys {sorted(extra)}")
        if name == "environment_change":
            env = parse_environment(payload.get("value"))
            return EnvironmentEvent(
                name=name,
                sender=self,
                payload={"value": env.to_json()},
                environment=env,
                changed=ENVIRONMENT_FIELDS,
            )
        if name == "idle_change":
            idle = payload.get("value")
            if not isinstance(idle, bool):
                raise ValidationError("Page.idle_change: value must be a bool")
            return IdleEvent(name=name, sender=self, payload={"value": idle}, idle=idle)
        return super()._on_client_event(name, payload)


class BatchScope:
    """``app.batch()`` state of one application: while a batch is open, that
    application's windows do not send patches; the changes queue up and go
    out together when its outermost batch closes. Other applications in the
    same process are not affected. The tree lock is not held across the
    batch body, so blocking calls inside it (which need the loop) still
    work. Both fields are guarded by TREE_LOCK."""

    def __init__(self) -> None:
        self.open = 0
        self.deferred: set[WindowSession] = set()


@contextlib.contextmanager
def batch(scope: BatchScope) -> Generator[None]:
    with TREE_LOCK:
        scope.open += 1
    try:
        yield
    finally:
        with TREE_LOCK:
            scope.open -= 1
            if scope.open == 0:
                waiting = list(scope.deferred)
                scope.deferred.clear()
                for s in waiting:
                    s._kick()  # pyright: ignore[reportPrivateUsage]


class NotFoundPage(Page):
    def __init__(self, route: str) -> None:
        super().__init__(route)
        from .components import Text, Title

        with self:
            Title("Page not found", order=3)
            Text(f"No page is registered for {route!r}.")


class WindowSession:
    """One logical window: pages, generation, revision and the patch queue."""

    def __init__(self, core: UiCore, *, main: bool, route: str = "/") -> None:
        if not ROUTE_RE.fullmatch(route):
            raise ValidationError(f"invalid route {route!r}")
        self.core = core
        self.main = main
        self.token = secrets.token_urlsafe(18)
        self.id = "main" if main else "w-" + secrets.token_hex(4)
        self.pages: dict[str, Page] = {}
        self.route = route
        self.nodes: dict[str, Component] = {}
        self.generation = 0
        self.revision = 0
        self.endpoint: RpcEndpoint | None = None
        self.peer: str | None = None
        self.loop: asyncio.AbstractEventLoop | None = None
        # last queued handler call per order key (see run_handler / call_soon)
        self._order_tails: dict[Hashable, asyncio.Future[None]] = {}
        self.closed = False
        self.theme: dict[str, Any] | None = None  # None -> application theme
        self.state: dict[str, Any] = {}
        self.native: Any = None  # ManagedWindow for secondary windows
        self.title: str | None = None
        # behaviours (P03.06): last page reports, Python-side settings, overlays
        self.environment: Environment | None = None
        self.idle: bool | None = None
        self.idle_timeout_ms: int | None = None
        self.modals: dict[str, ModalHandle] = {}
        self.window_handlers: dict[str, list[_Handler]] = {}
        self._reported_gen = 0
        self._close_callbacks: list[Callable[[], Any]] = []
        self._cmd_lock: asyncio.Lock | None = None
        self._struct: list[dict[str, Any]] = []
        self._sets: dict[str, dict[str, Any]] = {}
        self._appends: dict[str, list[dict[str, Any]]] = {}
        self._need_snapshot = False
        self._scheduled = False
        self._send_lock: asyncio.Lock | None = None
        self._batches: BatchScope = core.batches
        # Patch recovery: consecutive failed attempts, the pending backoff
        # wait (woken early by a page load/resync) and the stall cause.
        self._failures = 0
        self._retry_waiter: asyncio.Future[None] | None = None
        self._stalled: str | None = None
        self._seen: OrderedDict[str, None] = OrderedDict()
        self._tasks: set[asyncio.Future[Any]] = set()
        self._closed_waiters: list[asyncio.Future[None]] = []
        self.stats = {
            "patches": 0,
            "ops": 0,
            "events": 0,
            "rejected": 0,
            "snapshots": 0,
            "patch_failures": 0,
            "stalls": 0,
        }

    def __repr__(self) -> str:
        return f"<Window {self.id} gen={self.generation} rev={self.revision}>"

    # ------------------------------------------------------------- pages
    @property
    def live(self) -> bool:
        return self.generation > 0 and self.peer is not None and not self.closed

    @property
    def stalled(self) -> bool:
        """Patches failed ``UiLimits.patch_retries`` times in a row: the
        window stopped sending (changes are kept as one pending snapshot)
        until the next page load or resync."""
        return self._stalled is not None

    @property
    def patch_state(self) -> str:
        """``"ok"``, ``"retrying"`` (waiting out a backoff after a failed
        patch) or ``"stalled"`` (see :attr:`stalled`)."""
        if self._stalled is not None:
            return "stalled"
        return "retrying" if self._failures else "ok"

    def page(self, route: str) -> Page:
        """The page of ``route`` (built on first use from a registered builder)."""
        if not ROUTE_RE.fullmatch(route):
            raise ValidationError(f"invalid route {route!r}")
        with TREE_LOCK:
            p = self.pages.get(route)
            if p is not None:
                return p
            builder = self.core.builders.get(route)
            p = Page(route) if builder is not None else NotFoundPage(route)
            self._own_root(p)
        if builder is not None:
            self._build(p, builder)
        return p

    def _own_root(self, page: Page) -> None:
        with TREE_LOCK:
            self.pages[page.route] = page
            self._register(page)

    def _build(self, page: Page, builder: Callable[[], Any]) -> None:
        tok_w = _current_window.set(self)
        tok_b = _build_stack.set((page,))
        try:
            result = builder()
            if inspect.isawaitable(result):
                raise ValidationError("page builders must be plain functions (not async)")
        finally:
            _build_stack.reset(tok_b)
            _current_window.reset(tok_w)

    def current_page(self) -> Page:
        return self.page(self.route)

    def navigate(self, route: str, *, _force: bool = False) -> None:
        """Show another route in this window (keeps every page's state)."""
        page = self.page(route)
        with TREE_LOCK:
            if route == self.route and not _force:
                return
            old = self.pages.get(self.route)
            if old is not None and old is not page:
                # Window-owned overlays (open modals) follow the window to the new route.
                for c in old.slot("overlays"):
                    c.move_to(page, slot="overlays")
            self.route = route
            if self.live:
                self._struct.append(
                    {
                        "op": "route",
                        "route": route,
                        "root": page.to_node(),
                        "theme": self.theme_json(),
                    }
                )
                self._sets.clear()
                self._appends.clear()
                self._kick()

    def theme_json(self) -> dict[str, Any]:
        return dict(self.theme if self.theme is not None else self.core.theme)

    def set_theme(self, **theme: Any) -> None:
        """Override the application theme for this window."""
        from ._theme import normalize_theme

        with TREE_LOCK:
            self.theme = normalize_theme({**self.theme_json(), **theme})
            if self.live:
                self._struct.append({"op": "theme", "theme": self.theme_json()})
                self._kick()

    # ------------------------------------------------------ registration
    def _register(self, comp: Component) -> None:
        for c in comp.walk():
            if c._window is not None and c._window is not self:  # pyright: ignore[reportPrivateUsage]
                raise ValidationError("a component cannot move between windows")
        count = sum(1 for _ in comp.walk())
        if len(self.nodes) + count > self.core.limits.max_nodes:
            raise ValidationError(
                f"window would exceed {self.core.limits.max_nodes} components (UiLimits.max_nodes)"
            )
        for c in comp.walk():
            c._window = self  # pyright: ignore[reportPrivateUsage]
            self.nodes[c.id] = c

    def _displayed(self, comp: Component) -> bool:
        root: Component = comp
        while root.parent is not None:
            root = root.parent
        return isinstance(root, Page) and self.pages.get(self.route) is root

    def adopt(self, parent: Component, child: Component, slot: str, index: int) -> None:
        """``child`` was linked under ``parent`` (which this window owns)."""
        try:
            self._register(child)
        except ValidationError:
            # undo the link: keep the tree consistent with the window registry
            lst = parent._slots.get(slot, [])  # pyright: ignore[reportPrivateUsage]
            if child in lst:
                lst.remove(child)
            child._parent = child._slot = None  # pyright: ignore[reportPrivateUsage]
            raise
        if self.live and self._displayed(parent):
            self._push(
                {
                    "op": "insert",
                    "parent": parent.id,
                    "slot": slot,
                    "index": index,
                    "node": child.to_node(),
                }
            )

    def release(self, child: Component, parent: Component) -> None:
        displayed = self.live and self._displayed(parent)
        for c in child.walk():
            self.nodes.pop(c.id, None)
            c._window = None  # pyright: ignore[reportPrivateUsage]
            self._sets.pop(c.id, None)
            self._appends.pop(c.id, None)
        if displayed:
            self._push({"op": "remove", "id": child.id})

    def queue_set(self, comp: Component, changed: Mapping[str, Any]) -> None:
        if not (self.live and self._displayed(comp)):
            return
        self._sets.setdefault(comp.id, {}).update(changed)
        self._kick()

    def queue_events_changed(self, comp: Component) -> None:
        self.queue_set(comp, {"__events": comp.wire_events()})

    def queue_move(self, comp: Component, parent: Component, slot: str, index: int) -> None:
        if self.live and self._displayed(parent):
            self._push(
                {"op": "move", "id": comp.id, "parent": parent.id, "slot": slot, "index": index}
            )

    def queue_append(self, comp: Component, key: str, items: list[Any], max_items: int) -> None:
        if not (self.live and self._displayed(comp)):
            return
        pend = self._appends.setdefault(comp.id, [])
        if pend and pend[-1]["key"] == key:
            merged = pend[-1]["items"] + items
            pend[-1]["items"] = merged[-max_items:]
            pend[-1]["max"] = max_items
        else:
            pend.append(
                {
                    "op": "append",
                    "id": comp.id,
                    "key": key,
                    "items": items[-max_items:],
                    "max": max_items,
                }
            )
        self._kick()

    def _push(self, op: dict[str, Any]) -> None:
        if len(self._struct) >= self.core.limits.max_pending_ops:
            # Backpressure: forget the queue and send one fresh snapshot instead.
            self._need_snapshot = True
            self._struct.clear()
            self._sets.clear()
            self._appends.clear()
        if not self._need_snapshot:
            self._struct.append(op)
        self._kick()

    # ------------------------------------------------------------- flush
    def _kick(self) -> None:
        """Schedule a flush on the loop (callable from any thread, under TREE_LOCK)."""
        if self._stalled is not None:
            # Nothing is sent until a page load/resync; that sends one fresh
            # snapshot, so queued operations are dropped (bounded memory).
            self._struct.clear()
            self._sets.clear()
            self._appends.clear()
            return
        if self._scheduled or self.loop is None or not self.live:
            return
        if self._batches.open:
            self._batches.deferred.add(self)
            return
        self._scheduled = True
        try:
            self.loop.call_soon_threadsafe(self._start_flush)
        except RuntimeError:  # loop closed
            self._scheduled = False

    def _start_flush(self) -> None:
        task = asyncio.ensure_future(self._flush())
        self._track(task)

    def _track(self, task: asyncio.Future[Any]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _take_ops(self) -> list[dict[str, Any]]:
        if self._need_snapshot:
            self._need_snapshot = False
            self._struct.clear()
            self._sets.clear()
            self._appends.clear()
            self.stats["snapshots"] += 1
            return [self._snapshot_op()]
        ops = self._struct
        self._struct = []
        for nid, props in self._sets.items():
            ops.append({"op": "set", "id": nid, "props": props})
        self._sets = {}
        for pend in self._appends.values():
            ops.extend(pend)
        self._appends = {}
        return ops

    def _snapshot_op(self) -> dict[str, Any]:
        return {
            "op": "snapshot",
            "route": self.route,
            "root": self.current_page().to_node(),
            "theme": self.theme_json(),
        }

    async def _flush(self) -> None:
        if self._send_lock is None:
            self._send_lock = asyncio.Lock()
        async with self._send_lock:
            while True:
                with TREE_LOCK:
                    if not self.live or self.endpoint is None or self.peer is None:
                        self._scheduled = False
                        return
                    if self._stalled is not None:
                        self._scheduled = False
                        return
                    if self._batches.open:  # a batch opened after this flush was scheduled
                        self._scheduled = False
                        self._batches.deferred.add(self)
                        return
                    ops = self._take_ops()
                    if not ops:
                        self._scheduled = False
                        return
                    base, gen = self.revision, self.generation
                    endpoint, peer = self.endpoint, self.peer
                rev = base + 1
                try:
                    res = await endpoint.invoke(
                        M_PATCH,
                        {"generation": gen, "base": base, "revision": rev, "ops": ops},
                        peer=peer,
                        timeout=self.core.limits.patch_timeout,
                    )
                except RpcError as err:
                    with TREE_LOCK:
                        if err.code == "DISCONNECTED":
                            if self.peer == peer:
                                self.peer = None
                            self._scheduled = False
                            return
                    cause = f"patch failed ({err.code})"
                else:
                    with TREE_LOCK:
                        if gen != self.generation:
                            continue  # a new page load replaced the peer meanwhile
                        if (
                            isinstance(res, Mapping)
                            and cast("Mapping[str, Any]", res).get("ok") is True
                        ):
                            self.revision = rev
                            self.stats["patches"] += 1
                            self.stats["ops"] += len(ops)
                            self._failures = 0
                            continue
                    cause = "page rejected the patch"
                if not await self._retry_after_failure(gen, cause):
                    return

    async def _retry_after_failure(self, gen: int, cause: str) -> bool:
        """Bounded recovery of a failed/rejected patch: the next attempt is a
        fresh snapshot after an exponential, cancellable backoff. Returns
        False when the window stalled (``UiLimits.patch_retries`` exceeded)."""
        limits = self.core.limits
        with TREE_LOCK:
            if gen != self.generation:
                return True  # the failure belongs to a replaced page load
            self._need_snapshot = True
            self._failures += 1
            self.stats["patch_failures"] += 1
            if self._failures > limits.patch_retries:
                self._stalled = cause
                self.stats["stalls"] += 1
                self._scheduled = False
                self._struct.clear()
                self._sets.clear()
                self._appends.clear()
                log.error(
                    "window %s stalled: %s %d times in a row; UI updates paused until "
                    "the page reloads or resyncs",
                    self.id,
                    cause,
                    self._failures,
                )
                return False
            delay = min(limits.patch_backoff * 2 ** (self._failures - 1), limits.patch_backoff_max)
            loop = asyncio.get_running_loop()
            waiter: asyncio.Future[None] = loop.create_future()
            self._retry_waiter = waiter
        log.warning("window %s: %s; retrying with a fresh snapshot in %.2fs", self.id, cause, delay)
        timer = loop.call_later(delay, _resolve, waiter)
        try:
            await waiter  # cancelled with the window; woken early by mount/resync
        finally:
            timer.cancel()
            with TREE_LOCK:
                if self._retry_waiter is waiter:
                    self._retry_waiter = None
        return True

    def _reset_recovery(self) -> None:
        """A page load or resync sent a fresh snapshot: forget failures, leave
        the stalled state and wake a waiting retry (under TREE_LOCK)."""
        self._failures = 0
        self._stalled = None
        waiter = self._retry_waiter
        if waiter is not None and not waiter.done():
            loop = waiter.get_loop()
            if _on_loop(loop):
                _resolve(waiter)
            else:
                with contextlib.suppress(RuntimeError):  # loop closed
                    loop.call_soon_threadsafe(_resolve, waiter)

    async def drain(self, timeout: float = 10.0) -> None:
        """Wait until every queued change was acknowledged by the page.

        Raises ``TimeoutError`` after ``timeout`` seconds, or at once while
        the window is stalled (see :attr:`stalled`): its changes were not
        delivered and wait for a page load or resync."""
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            with TREE_LOCK:
                if self._stalled is not None and self.live:
                    raise TimeoutError(f"UI updates are stalled ({self._stalled})")
                idle = (
                    not self._scheduled
                    and not self._struct
                    and not self._sets
                    and not self._appends
                )
            if idle or not self.live:
                if self._send_lock is not None:
                    async with self._send_lock:
                        pass
                return
            if asyncio.get_running_loop().time() > deadline:
                raise TimeoutError("UI did not settle")
            await asyncio.sleep(0.005)

    # --------------------------------------------------------- handshake
    def mount(
        self, endpoint: RpcEndpoint, peer: str, loop: asyncio.AbstractEventLoop
    ) -> dict[str, Any]:
        """A page (re)loaded: new generation, snapshot of the current tree."""
        page = self.current_page()
        with TREE_LOCK:
            self.endpoint, self.peer, self.loop = endpoint, peer, loop
            self.generation += 1
            self._struct.clear()
            self._sets.clear()
            self._appends.clear()
            self._need_snapshot = False
            self._scheduled = False
            self._reset_recovery()
            self._seen.clear()
            self.revision += 1
            return {
                "generation": self.generation,
                "revision": self.revision,
                "route": self.route,
                "root": page.to_node(),
                "theme": self.theme_json(),
                "window": self.id,
                "title": self.title,
            }

    def resync(self, reason: str) -> dict[str, Any]:
        log.info("window %s resync requested (%s)", self.id, reason[:64])
        page = self.current_page()
        with TREE_LOCK:
            self._struct.clear()
            self._sets.clear()
            self._appends.clear()
            self._need_snapshot = False
            self._reset_recovery()
            self.revision += 1
            self.stats["snapshots"] += 1
            return {
                "generation": self.generation,
                "revision": self.revision,
                "route": self.route,
                "root": page.to_node(),
                "theme": self.theme_json(),
            }

    def unmount(self) -> None:
        with TREE_LOCK:
            self.peer = None

    def accepts(self, endpoint: Any, peer: str, generation: Any) -> bool:
        return (
            not self.closed
            and endpoint is self.endpoint
            and peer == self.peer
            and type(generation) is int
            and generation == self.generation
        )

    # ------------------------------------------------------------ events
    def handle_events(self, events: Any) -> dict[str, Any]:
        """Validate, commit and dispatch a batch of frontend events (in order)."""
        if not isinstance(events, list):
            raise ValidationError("events must be a list")
        evs = cast("list[Any]", events)
        if len(evs) > self.core.limits.max_events:
            raise ValidationError(f"more than {self.core.limits.max_events} events in one batch")
        accepted = rejected = 0
        for raw in evs:
            try:
                ev = self._accept(raw)
            except ValidationError as err:
                log.debug("rejected UI event: %s", redact_reason(err))
                ev = None
            if ev is None:
                rejected += 1
                continue
            accepted += 1
            comp, event = ev
            self.dispatch(comp, event)
        self.stats["events"] += accepted
        self.stats["rejected"] += rejected
        return {"accepted": accepted, "rejected": rejected}

    def _accept(self, raw: Any) -> tuple[Component, Event] | None:
        if not isinstance(raw, Mapping):
            raise ValidationError("event must be an object")
        m = cast("Mapping[str, Any]", raw)
        unknown = set(m) - {"eid", "id", "name", "payload", "vrev", "seq"}
        if unknown:
            raise ValidationError(f"unknown event keys {sorted(unknown)}")
        eid, nid, name = m.get("eid"), m.get("id"), m.get("name")
        payload = m.get("payload", {})
        if not (isinstance(eid, str) and ID_RE.fullmatch(eid)):
            raise ValidationError("invalid event id")
        if not (isinstance(nid, str) and ID_RE.fullmatch(nid)):
            raise ValidationError("invalid component id")
        if not (isinstance(name, str) and EVENT_NAME_RE.fullmatch(name)):
            raise ValidationError("invalid event name")
        if not isinstance(payload, Mapping):
            raise ValidationError("payload must be an object")
        if eid in self._seen:
            return None  # duplicate delivery
        self._seen[eid] = None
        while len(self._seen) > self.core.limits.event_dedupe:
            self._seen.popitem(last=False)
        with TREE_LOCK:
            comp = self.nodes.get(nid)
            if comp is None or comp.disposed or name not in comp.EVENTS:
                return None
            vrev = m.get("vrev")
            if vrev is not None and (
                type(vrev) is not int or vrev != comp._value_rev  # pyright: ignore[reportPrivateUsage]
            ):
                log.debug("stale edit for %s ignored (vrev %r)", nid, vrev)
                return None
            event = comp._on_client_event(name, cast("Mapping[str, Any]", payload))  # pyright: ignore[reportPrivateUsage]
        if event is None:
            return None
        event.window = self
        if isinstance(comp, Page) and name in ("environment_change", "idle_change"):
            self._page_report(event)
        if isinstance(comp, Page) and name == "navigate":
            route = event.payload["value"]
            if not ROUTE_RE.fullmatch(route):
                self.navigate(self.route, _force=True)  # put the page's hash back
                raise ValidationError(f"invalid route {route!r}")
            self.navigate(route)
        return comp, event

    def _page_report(self, event: Event) -> None:
        from ._behaviours import environment_changes
        from ._events import EnvironmentEvent, IdleEvent

        if isinstance(event, EnvironmentEvent) and event.environment is not None:
            with TREE_LOCK:
                event.changed = environment_changes(self.environment, event.environment)
                self.environment = event.environment
                first = self._reported_gen != self.generation
                self._reported_gen = self.generation
            if first and self.idle_timeout_ms is not None:
                # A new page load: re-apply the window's idle timeout.
                self.command_nowait(None, "idle_timeout", {"ms": self.idle_timeout_ms})
        elif isinstance(event, IdleEvent):
            self.idle = event.idle

    def dispatch(self, comp: Component, event: Event) -> None:
        handlers = comp.handlers(event.name)
        for h in handlers:
            self.run_handler(h, event)
        if not handlers and event.name == "error" and isinstance(comp, CustomBase):
            # A custom component failed in the page: without its own on_error
            # handler the application's on_error (or the log) gets it.
            self.core.report_error(
                self,
                comp._failure(event),  # pyright: ignore[reportPrivateUsage]
                f"ui:custom:{comp.get_prop('component')}",
                notify=False,
            )
        if isinstance(comp, Page):
            with TREE_LOCK:
                window_level = list(self.window_handlers.get(event.name, ()))
            for h in window_level:
                self.run_handler(h, event)

    def add_window_handler(self, event: str, fn: Callable[..., Any]) -> Any:
        """Window-level handler of a page-root event (kept across routes)."""
        from ._component import Subscription, _Handler, handler_arity  # pyright: ignore[reportPrivateUsage]

        if event not in Page.EVENTS:
            raise ValidationError(f"windows have no event {event!r} (has {sorted(Page.EVENTS)})")
        h = _Handler(fn, handler_arity(fn))
        with TREE_LOCK:
            self.window_handlers.setdefault(event, []).append(h)

        def remove() -> None:
            with TREE_LOCK:
                lst = self.window_handlers.get(event, [])
                if h in lst:
                    lst.remove(h)

        return Subscription(remove)

    def on_close(self, fn: Callable[[], Any]) -> Callable[[], None]:
        """Call ``fn()`` when the window closes (runs at once if it is closed)."""
        with TREE_LOCK:
            if not self.closed:
                self._close_callbacks.append(fn)

                def remove() -> None:
                    with TREE_LOCK, contextlib.suppress(ValueError):
                        self._close_callbacks.remove(fn)

                return remove
        fn()
        return lambda: None

    def run_handler(self, h: _Handler, event: Event | None) -> None:
        args: tuple[Any, ...] = (event,) if h.arity == 1 else ()
        # One handler, one sender, one event name: one call at a time, in event
        # order (like a core event subscription); others still run concurrently.
        key = (id(h), id(event.sender), event.name) if event is not None else None
        self.call_soon(h.fn, *args, label=f"ui:{event.name if event else 'call'}", order_key=key)

    def call_soon(
        self,
        fn: Callable[..., Any],
        *args: Any,
        label: str = "ui:call",
        order_key: Hashable | None = None,
    ) -> None:
        """Run a user callback (sync on a worker thread, async on the loop).

        Calls with the same ``order_key`` run one at a time in submission order."""
        loop = self.loop
        if loop is None:
            raise ValidationError("the window is not running")
        ctx = contextvars.copy_context()
        ctx.run(_current_window.set, self)

        async def runner(prev: asyncio.Future[None] | None) -> None:
            if prev is not None:
                with contextlib.suppress(BaseException):
                    await asyncio.shield(prev)  # its outcome was reported by its own runner
            try:
                if inspect.iscoroutinefunction(fn):
                    await ctx.run(fn, *args)
                else:
                    result = await self.core.engine.run_in_thread(label, ctx.run, fn, *args)
                    if inspect.isawaitable(result):
                        await cast("Any", result)
            except asyncio.CancelledError:
                raise
            except Exception as err:
                self.core.report_error(self, err, label)

        def start() -> None:
            if order_key is None:
                self._track(asyncio.ensure_future(runner(None)))
                return
            prev = self._order_tails.get(order_key)
            task = asyncio.ensure_future(runner(prev))
            self._order_tails[order_key] = task

            def done(t: asyncio.Future[None]) -> None:
                if self._order_tails.get(order_key) is t:
                    del self._order_tails[order_key]

            task.add_done_callback(done)
            self._track(task)

        if _on_loop(loop):
            start()
        else:
            loop.call_soon_threadsafe(start)

    # ---------------------------------------------------------- commands
    def command_nowait(self, comp: Component | None, command: str, args: dict[str, Any]) -> None:
        if command not in COMMANDS:
            raise ValidationError(f"unknown page command {command!r}")
        loop = self.loop
        if loop is None or not self.live:
            return

        async def send() -> None:
            # One FIFO lock: fire-and-forget commands reach the page in call order.
            if self._cmd_lock is None:
                self._cmd_lock = asyncio.Lock()
            async with self._cmd_lock:
                with contextlib.suppress(RpcError, ValidationError):
                    await self.command(comp, command, args)

        def start() -> None:
            self._track(asyncio.ensure_future(send()))

        if _on_loop(loop):
            start()
        else:
            loop.call_soon_threadsafe(start)

    async def command(
        self, comp: Component | None, command: str, args: Mapping[str, Any] | None = None
    ) -> Any:
        """Allowlisted frontend command (focus, get_value, ...); waits for pending patches."""
        if command not in COMMANDS:
            raise ValidationError(f"unknown page command {command!r}")
        await self.drain()
        with TREE_LOCK:
            if not self.live or self.endpoint is None or self.peer is None:
                raise RpcError("DISCONNECTED", "window is not mounted")
            endpoint, peer, gen = self.endpoint, self.peer, self.generation
        return await endpoint.invoke(
            M_COMMAND,
            {
                "generation": gen,
                "id": comp.id if comp else None,
                "command": command,
                "args": dict(args or {}),
            },
            peer=peer,
            timeout=self.core.limits.patch_timeout,
        )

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
        """Show an in-window notification (toast); returns its handle."""
        from ._behaviours import NotificationHandle as _Handle
        from ._behaviours import notification_args, notification_id

        nid = notification_id(id)
        args = notification_args(
            message=message,
            title=title,
            color=color,
            auto_close=auto_close,
            loading=loading,
            with_close_button=with_close_button,
        )
        args["id"] = nid
        self.command_nowait(None, "notify", args)
        return _Handle(self, nid)

    # ------------------------------------------------------------ close
    async def close_session(self) -> None:
        """Dispose the window: cancel callbacks, release every component."""
        with TREE_LOCK:
            if self.closed:
                return
            self.closed = True
            self.peer = None
            pages = list(self.pages.values())
            self.pages.clear()
            callbacks, self._close_callbacks = self._close_callbacks, []
            self.modals.clear()
        for fn in callbacks:
            try:
                fn()
            except Exception:
                log.exception("window close callback failed")
        me = asyncio.current_task()
        tasks = [t for t in self._tasks if not t.done() and t is not me]
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        with TREE_LOCK:
            for p in pages:
                p._dispose_tree()  # pyright: ignore[reportPrivateUsage]
            for c in self.nodes.values():
                c._window = None  # pyright: ignore[reportPrivateUsage]
            self.nodes.clear()
        for w in self._closed_waiters:
            if not w.done():
                w.set_result(None)

    @property
    def pending_tasks(self) -> int:
        return sum(1 for t in self._tasks if not t.done())


def _resolve(fut: asyncio.Future[None]) -> None:
    if not fut.done():
        fut.set_result(None)


def _on_loop(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False

"""SDK-managed windows: one owned runtime session per window (ADR-008).

A managed window is a separate runtime process launched by the supervisor
with its own private root, credentials, extension id and connection. It
serves the same resources and the same exposed Python functions. Closing a
secondary window stops only its runtime; stopping the application closes all.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from .client import AsyncClient
from .errors import StartupError
from .rpc import RpcEndpoint
from .supervisor import RuntimeProcess

if TYPE_CHECKING:
    from .api.window import SyncWindowApi, WindowApi
    from .application import AsyncApplication, Frontend, SyncFrontend
    from .events import EventBus
    from .sync_client import LoopThread, SyncEvents

__all__ = ["ManagedWindow", "SyncWindowManager", "WindowManager"]

log = logging.getLogger("neutralino.windows")


class ManagedWindow:
    """Handle of one managed window (its own runtime session)."""

    def __init__(
        self,
        manager: WindowManager,
        wid: str,
        process: RuntimeProcess,
        client: AsyncClient,
        endpoint: RpcEndpoint,
    ) -> None:
        from .application import Frontend

        self.id = wid
        self._manager = manager
        self.process = process
        self.client = client
        self.endpoint = endpoint
        self.frontend: Frontend = Frontend(endpoint)
        self._closed = asyncio.Event()
        self._close_task: asyncio.Task[None] | None = None

    @property
    def window(self) -> WindowApi:
        return self.client.window

    @property
    def events(self) -> EventBus:
        return self.client.events

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def focus(self) -> None:
        await self.client.window.focus()

    async def set_title(self, title: str) -> None:
        await self.client.window.set_title(title)

    async def wait_closed(self) -> None:
        """Wait until this window's runtime has stopped and it is unregistered."""
        await self._closed.wait()
        if self._close_task is not None:
            await asyncio.shield(self._close_task)

    async def close(self) -> None:
        """Stop this window's runtime only. Idempotent; concurrent callers wait
        for the same stop.

        The stop runs in its own task: closing the endpoint cancels running
        handler tasks of this window, and the caller may be one of them (an
        exposed function that closes its own window). The window stays
        registered with the manager until its runtime has stopped, so an
        application shutdown meanwhile still waits for it.
        """
        if self._close_task is None:
            self._closed.set()
            self._close_task = asyncio.get_running_loop().create_task(self._stop())
        await asyncio.shield(self._close_task)

    async def _stop(self) -> None:
        from .application import stop_session

        try:
            with contextlib.suppress(Exception):
                await self.endpoint.close()
            await stop_session(self.client, self.process)
        finally:
            self._manager.forget(self)

    def __repr__(self) -> str:
        return f"ManagedWindow(id={self.id!r}, closed={self.closed})"


class WindowManager:
    """``app.windows``: create and track managed windows of an application."""

    def __init__(self, app: AsyncApplication) -> None:
        self._app = app
        self._windows: dict[str, ManagedWindow] = {}
        self._closing = False
        self._creating = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._watchers: set[asyncio.Task[None]] = set()

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter(list(self._windows.values()))

    def __len__(self) -> int:
        return len(self._windows)

    def get(self, wid: str) -> ManagedWindow | None:
        return self._windows.get(wid)

    async def create(
        self,
        url: str = "/",
        *,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> ManagedWindow:
        """Open another window showing ``url`` from the same resources.

        Only while the application is running; a window still being created
        when the application stops is stopped too (never orphaned).
        """
        from .application import AppState, wait_window_or_exit

        app = self._app
        if app.runtime_info is None or app.state is not AppState.RUNNING or self._closing:
            raise StartupError("application is not running")
        wid = f"{app.extension_id}.w{secrets.token_hex(4)}"
        # A bundle's config (read from inside resources.neu) lists one fixed id;
        # every window is its own runtime, so reusing it is unambiguous (ADR-015).
        ext_id = app.extension_id if app.bundle_mode else wid
        window: dict[str, Any] = dict(options or {})
        for k, v in (("title", title), ("width", width), ("height", height)):
            if v is not None:
                window[k] = v
        window.setdefault("useSavedState", False)
        cfg = app.build_config(ext_id, url=url, window=window, mode="window")
        # Every managed window is another runtime: a fixed user port (top level
        # or per mode) is taken by the main window already.
        cfg["port"] = 0
        for mcfg in cfg.get("modes", {}).values():
            if isinstance(mcfg, dict) and "port" in mcfg:
                mcfg["port"] = 0
        proc = RuntimeProcess(
            app.runtime_info,
            cfg,
            extension_id=ext_id,
            resources=app.resources,
            cwd=app.process.cwd if app.process else None,
            env=app.env,
            # The official client reloads pages on neuDev_reloadApp only with this flag.
            args=(["--neu-dev-auto-reload"] if app.dev_reload else [])
            + (
                app.bundle_args(url=url, window={**app.window_overrides(), **window}, mode="window")
                if app.bundle_mode
                else []
            ),
            limits=app.limits,
            name=f"window:{wid}",
            icon=app.icon,
            program_name=app.program_name(cfg),
        )
        self._creating += 1
        self._idle.clear()
        client: AsyncClient | None = None
        endpoint: RpcEndpoint | None = None
        try:
            creds = await proc.start()
            self._check_open()
            client = await AsyncClient.connect(
                creds, limits=app.limits, window_ready=False, runtime_argv=proc.argv
            )
            proc.remove_auth_file()
            self._check_open()
            endpoint = RpcEndpoint(client, app.registry, limits=app.rpc_limits, engine=app.engine)
            endpoint.start()
            await wait_window_or_exit(client, proc, app.limits.startup_timeout)
            self._check_open()
        except BaseException:
            if endpoint is not None:
                with contextlib.suppress(Exception):
                    await endpoint.close()
            from .application import stop_session

            await stop_session(client, proc)
            raise
        finally:
            self._creating -= 1
            if self._creating == 0:
                self._idle.set()
        assert client is not None and endpoint is not None
        win = ManagedWindow(self, wid, proc, client, endpoint)
        self._windows[wid] = win
        task = asyncio.get_running_loop().create_task(self._watch(win))
        self._watchers.add(task)
        task.add_done_callback(self._watchers.discard)
        return win

    def _check_open(self) -> None:
        if self._closing:
            raise StartupError("application stopped while the window was being created")

    async def _watch(self, win: ManagedWindow) -> None:
        await win.process.wait_exit()
        if not win.closed:
            log.info("window %s closed by the user", win.id)
            await win.close()

    def forget(self, win: ManagedWindow) -> None:
        """Drop a closed window from the registry (used by ManagedWindow.close)."""
        self._windows.pop(win.id, None)

    async def close_all(self) -> None:
        """Close every managed window, including ones still being created; no
        new window can be created afterwards."""
        self._closing = True
        await asyncio.gather(
            *(w.close() for w in list(self._windows.values())), return_exceptions=True
        )
        if not self._idle.is_set():
            # In-flight create() calls notice _closing and stop their runtime.
            await self._idle.wait()


class SyncWindowManager:
    """Blocking view of :class:`WindowManager`."""

    def __init__(self, manager: WindowManager, runner: LoopThread) -> None:
        self._m = manager
        self._runner = runner

    def create(
        self,
        url: str = "/",
        *,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        options: Mapping[str, Any] | None = None,
    ) -> SyncManagedWindow:
        win = self._runner.run(
            self._m.create(url, title=title, width=width, height=height, options=options)
        )
        return SyncManagedWindow(win, self._runner)

    def get(self, wid: str) -> SyncManagedWindow | None:
        win = self._m.get(wid)
        return SyncManagedWindow(win, self._runner) if win is not None else None

    def __iter__(self):  # type: ignore[no-untyped-def]
        return iter([SyncManagedWindow(w, self._runner) for w in self._m])

    def __len__(self) -> int:
        return len(self._m)

    def close_all(self) -> None:
        self._runner.run(self._m.close_all())


class SyncManagedWindow:
    def __init__(self, win: ManagedWindow, runner: LoopThread) -> None:
        from .sync_client import Client

        self._w = win
        self._runner = runner
        self.client = Client(win.client, runner, owns_runner=False)
        self.id = win.id

    @property
    def window(self) -> SyncWindowApi:
        return self.client.window

    @property
    def events(self) -> SyncEvents:
        return self.client.events

    @property
    def frontend(self) -> SyncFrontend:
        from .application import SyncFrontend

        return SyncFrontend(self._w.frontend, self._runner)

    @property
    def closed(self) -> bool:
        return self._w.closed

    def wait_closed(self, timeout: float | None = None) -> None:
        self._runner.run(self._w.wait_closed(), timeout)

    def focus(self) -> None:
        self._runner.run(self._w.focus())

    def set_title(self, title: str) -> None:
        self._runner.run(self._w.set_title(title))

    def close(self) -> None:
        self._runner.run(self._w.close())

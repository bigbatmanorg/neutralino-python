"""Backend-owned applications: the Python program launches and owns the runtime.

Readiness, in order: the runtime exported credentials into the private
instance root; the extension socket is READY (``extensions.getStats`` lists
our id); the RPC endpoint listens; in window mode the window exists (page
connected or window mapped, ADR-011) or the startup deadline passed.
"""

from __future__ import annotations

import asyncio
import contextlib
import enum
import logging
import os
import secrets
import signal
import sys
import threading
from collections.abc import AsyncIterator, Callable, Coroutine, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, Any, TypeVar, cast, overload

from . import config as config_mod
from ._icon import (
    ICON_MAX_BYTES,
    PNG_SIGNATURE,
    RUNTIME_MIN_BYTES,
    check_icon_option,
    icon_cache_dir,
    pad_png,
    resolve_app_icon,
    window_icon,
)
from ._platform import announce_reload_ready, is_windows
from .bundle import read_bundle_config
from .client import AsyncClient
from .errors import ConnectionLostError, StartupError, ValidationError
from .execution import ExecutionEngine
from .rpc import MethodInfo, Registry, RpcEndpoint, RpcLimits, RpcStream
from .runtime import RuntimeInfo, resolve_binary
from .supervisor import (
    RESOURCES_MOUNT,
    RuntimeProcess,
    install_signal_cleanup,
    restore_signal_handlers,
)
from .types import JSONValue, Limits

if TYPE_CHECKING:
    from .api.app import AppApi, SyncAppApi
    from .api.clipboard import ClipboardApi, SyncClipboardApi
    from .api.computer import ComputerApi, SyncComputerApi
    from .api.custom import CustomApi, SyncCustomApi
    from .api.debug import DebugApi, SyncDebugApi
    from .api.extensions import ExtensionsApi, SyncExtensionsApi
    from .api.filesystem import FilesystemApi, SyncFilesystemApi
    from .api.net import NetApi, SyncNetApi
    from .api.os import OsApi, SyncOsApi
    from .api.resources import ResourcesApi
    from .api.server import ServerApi, SyncServerApi
    from .api.storage import StorageApi, SyncStorageApi
    from .api.updater import SyncUpdaterApi, UpdaterApi
    from .api.window import SyncWindowApi, WindowApi
    from .events import EventBus
    from .sync_client import Client, LoopThread, SyncEvents
    from .windows import SyncWindowManager, WindowManager

__all__ = ["AppState", "Application", "AsyncApplication", "Exposer", "Frontend"]

log = logging.getLogger("neutralino.application")
F = TypeVar("F", bound=Callable[..., Any])
T = TypeVar("T")

# Runtime CLI flags that would undo what the SDK sets up for its own
# runtimes (settings.cpp cliMappings and --path/--config-file/--res-mode in
# main.cpp): they override the private instance config after it was checked.
_REFUSED_RUNTIME_ARGS: dict[str, str] = {
    "--path": "the SDK sets the private instance directory itself",
    "--config-file": "it would load a config the SDK did not check (use config=)",
    "--res-mode": "the SDK chooses directory or bundle mode from resources=",
    "--document-root": "the SDK serves resources= at its own document root",
    "--data-location": "it would move the auth export out of the private instance directory",
    "--storage-location": "it would move storage into or out of the private instance directory",
    "--enable-server": "the SDK needs the runtime's server",
    "--enable-native-api": "the SDK needs the native API",
    "--enable-extensions": "the SDK backend is an extension",
    "--export-auth-info": "the SDK reads the exported credentials",
    "--mode": "use the mode= parameter (cloud mode is checked there)",
    "--url": "use the url= parameter (it is checked against the URL policy)",
}


class AppState(enum.Enum):
    CREATED = "CREATED"
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    STOPPING = "STOPPING"
    STOPPED = "STOPPED"


class Exposer:
    """Shared ``expose``/``register`` for applications and extensions."""

    registry: Registry

    @overload
    def expose(self, fn: F, /) -> F: ...
    @overload
    def expose(
        self,
        name: str | None = None,
        *,
        stream: bool = False,
        schema: Mapping[str, Any] | None = None,
        description: str | None = None,
        timeout: float | None = None,
    ) -> Callable[[F], F]: ...

    def expose(
        self,
        name: Any = None,
        *,
        stream: bool = False,
        schema: Mapping[str, Any] | None = None,
        description: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        """Expose a function to frontends: ``@app.expose()`` or ``@app.expose("name")``.

        Only explicitly exposed functions are callable. Plain functions run on a
        worker thread, coroutines on the loop; generators need ``stream=True``.
        """
        if callable(name):
            fn = name
            self.register(fn.__name__, fn)
            return fn

        def deco(fn: F) -> F:
            self.register(
                name or fn.__name__,
                fn,
                stream=stream,
                schema=schema,
                # Discovery shows only what is explicitly exposed (spec 05): a
                # docstring is not published unless passed as ``description``.
                description=description,
                timeout=timeout,
            )
            return fn

        return deco

    def register(
        self,
        name: str,
        fn: Callable[..., Any],
        *,
        stream: bool = False,
        schema: Mapping[str, Any] | None = None,
        description: str | None = None,
        timeout: float | None = None,
    ) -> Callable[[], None]:
        """Register explicitly; returns an unregister function. Safe at any time."""
        return self.registry.register(
            name, fn, stream=stream, schema=schema, description=description, timeout=timeout
        )

    def methods(self) -> list[MethodInfo]:
        return self.registry.discover()


class Frontend:
    """Calls into the pages of one session (reverse RPC)."""

    def __init__(self, endpoint: RpcEndpoint) -> None:
        self._ep = endpoint

    @property
    def peers(self) -> list[str]:
        return self._ep.ready_peers()

    async def wait_for_peer(self, timeout: float | None = None) -> str:
        """Wait until a page completed the RPC handshake; returns its peer id."""
        return await self._ep.wait_for_peer(timeout)

    async def invoke(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        peer: str | None = None,
        timeout: float | None = None,
        on_progress: Callable[[Any], Any] | None = None,
    ) -> JSONValue:
        """Call a page function registered with ``backend.register(name, fn)``.

        ``peer`` is required when several pages are connected.
        """
        return await self._ep.invoke(
            method, params, peer=peer, timeout=timeout, on_progress=on_progress
        )

    def stream(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        peer: str | None = None,
        timeout: float | None = None,
    ) -> RpcStream:
        """Consume a page stream; ``.result`` holds its terminal value afterwards."""
        return self._ep.stream(method, params, peer=peer, timeout=timeout)

    async def notify(
        self, method: str, params: Mapping[str, Any] | None = None, *, peer: str | None = None
    ) -> None:
        await self._ep.notify(method, params, peer=peer)

    async def discover(
        self, *, peer: str | None = None, timeout: float | None = None
    ) -> list[dict[str, Any]]:
        return await self._ep.discover(peer=peer, timeout=timeout)


def _caller_dir() -> Path | None:
    """Directory of the first stack frame outside this package (the app's file)."""
    pkg = Path(__file__).resolve().parent
    frame = sys._getframe(1)  # pyright: ignore[reportPrivateUsage]
    while frame is not None:
        fname = frame.f_code.co_filename
        if fname and not fname.startswith("<") and not Path(fname).resolve().is_relative_to(pkg):
            return Path(fname).resolve().parent
        frame = frame.f_back
    return None


@dataclass(frozen=True)
class AppMetadata:
    """The application's id, name and version (:func:`app_metadata`)."""

    id: str
    name: str
    version: str
    path: Path
    """The ``app.toml`` they were read from, or the package's
    ``_app_metadata.json`` in an installed wheel."""


def app_metadata(start: str | os.PathLike[str] | None = None) -> AppMetadata:
    """Id, name and version of the calling app, from its ``app.toml`` (and the
    ``pyproject.toml`` next to it, spec 23 D2/D3).

    ``app.toml`` is looked up in the folder of the calling file, or of
    ``start``, and, when that folder is a package (the uv layout), in its
    parent. This works the same in a source checkout, under ``uv run`` and in
    portable and managed builds. An app installed from its wheel has no
    ``app.toml``: its package carries ``_app_metadata.json`` (generated from
    ``app.toml``, which must agree with it) and the version is the installed
    distribution's."""
    from ._appconfig import (
        find_app_toml,
        find_package_metadata,
        load_app_toml,
        load_package_metadata,
        package_metadata_problem,
    )

    origin = Path(start).resolve() if start is not None else _caller_dir()
    found = find_app_toml(origin)
    packaged = find_package_metadata(origin)
    if found is not None:
        cfg = load_app_toml(found)
        if packaged is not None:
            problem = package_metadata_problem(load_package_metadata(packaged), cfg, found)
            if problem:
                raise ValidationError(problem)
        return AppMetadata(cfg.id, cfg.name, cfg.version, found)
    if packaged is not None:
        meta = load_package_metadata(packaged)
        return AppMetadata(meta.id, meta.name, _installed_version(meta.distribution), packaged)
    tried = [] if origin is None else [origin]
    if origin is not None and (origin / "__init__.py").is_file():
        tried.append(origin.parent)
    where = " or ".join(str(t) for t in tried) or "(no calling file)"
    raise ValidationError(f"no app.toml in {where}; neutralino init writes one")


def _installed_version(distribution: str) -> str:
    from importlib import metadata

    try:
        return metadata.version(distribution)
    except metadata.PackageNotFoundError:
        raise ValidationError(
            f"the distribution {distribution!r} named in _app_metadata.json is not "
            "installed; install the app's wheel, or run it from its project (with app.toml)"
        ) from None


def _resolve_resources(
    resources: str | os.PathLike[str] | None, origin: Path | None = None
) -> Path | None:
    """Absolute paths as given; relative ones against the cwd, then against the
    directory of the file that created the application."""
    if resources is None:
        return None
    p = Path(resources).expanduser()
    if not p.is_absolute() and not p.exists() and origin is not None:
        alt = origin / p
        if alt.exists():
            p = alt
    if not p.exists():
        raise ValidationError(f"resources path {resources!s} does not exist")
    p = p.resolve()
    if p.is_file() and p.suffix != ".neu":
        raise ValidationError("resources must be a directory or a resources.neu bundle")
    return p


async def wait_window_or_exit(
    client: AsyncClient, process: RuntimeProcess | None, timeout: float
) -> None:
    """Wait until the runtime's window exists (ADR-011), failing if the runtime
    exits first. A window that is merely slow is not an error: window.* calls
    keep waiting for it."""
    ready: asyncio.Future[Any] = asyncio.ensure_future(client.wait_window_ready(timeout))
    exited: asyncio.Future[Any] | None = (
        asyncio.ensure_future(process.wait_exit()) if process is not None else None
    )
    waiters: set[asyncio.Future[Any]] = {ready}
    if exited is not None:
        waiters.add(exited)
    try:
        done, _ = await asyncio.wait(waiters, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for w in waiters:
            w.cancel()
    if exited is not None and exited in done and not ready.done():
        raise StartupError(
            f"runtime exited with code {process.exit_code if process else None} before its "
            "window was created",
            exit_code=process.exit_code if process else None,
            log_tail=process.log_tail() if process else "",
        )
    if ready in done and ready.exception() is not None:
        log.warning(
            "window did not report readiness within the startup timeout; "
            "window.* calls will wait for it"
        )


async def _exit_once_window_exists(client: AsyncClient, process: RuntimeProcess) -> None:
    """Windows graceful stop: ``app.exit``, but not while the window is being created.

    The pinned runtime drops ``app.exit`` sent during WebView2 setup (its setup
    loop discards the thread message that closes the window), so a hidden window,
    which ``start()`` does not wait for, would be killed after the grace instead.
    ``RuntimeProcess.stop`` gives this whole coroutine one grace, so the wait for
    the window takes at most half of it: a window that never reports readiness
    (a page without the client library) still gets ``app.exit``.
    """
    with contextlib.suppress(Exception):
        await client.wait_window_ready(process.limits.shutdown_grace / 2)
    await client.app.exit()


async def stop_session(client: AsyncClient | None, process: RuntimeProcess | None) -> None:
    """Close one owned runtime session (ADR-005).

    POSIX: close the socket, then SIGTERM -> bounded wait -> SIGKILL.
    Windows: ``app.exit`` over the still-open socket first (graceful), then
    TerminateProcess after the grace period; the socket is closed after.
    """
    if is_windows() and client is not None and not client.closed and process is not None:
        await process.stop(graceful=_exit_once_window_exists(client, process))
        with contextlib.suppress(Exception):
            await client.close()
        return
    if client is not None:
        with contextlib.suppress(Exception):
            await client.close()
    if process is not None:
        await process.stop()


class AsyncApplication(Exposer):
    """A backend-owned Neutralino application (async API).

    ``async with AsyncApplication(resources="./frontend/dist") as app: ...``
    """

    def __init__(
        self,
        resources: str | os.PathLike[str] | None = None,
        *,
        config: Mapping[str, Any] | str | os.PathLike[str] | None = None,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        mode: str | None = None,
        url: str | None = None,
        runtime: str | os.PathLike[str] | RuntimeInfo | None = None,
        limits: Limits | None = None,
        rpc_limits: RpcLimits | None = None,
        workers: int = 4,
        extension_id: str | None = None,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        args: Sequence[str] = (),
        window_options: Mapping[str, Any] | None = None,
        native_allow_list: Sequence[str] | str | None = None,
        allow_remote_url: bool = False,
        icon: str | os.PathLike[str] | bool | None = None,
    ) -> None:
        check_icon_option(icon)
        self.registry = Registry()
        self._origin = _caller_dir()
        self._icon_arg = icon
        self.icon: bytes | None = None
        """The window icon (PNG bytes) the runtimes start with, once started."""
        self.limits = limits or Limits()
        self.rpc_limits = rpc_limits or RpcLimits()
        self.engine = ExecutionEngine(workers)
        self._resources_arg = resources
        self._config_arg = config
        self._runtime_arg = runtime
        self._title, self._width, self._height = title, width, height
        self._mode = mode
        self._url = url
        self._cwd = Path(cwd) if cwd is not None else None
        self._env = env
        self._args = list(args)
        self._window_options = dict(window_options or {})
        self._native_allow_list = native_allow_list
        self._allow_remote_url = allow_remote_url
        self._explicit_extension_id = extension_id is not None
        self.extension_id = extension_id or f"org.neutralinopython.{secrets.token_hex(6)}"
        self.state = AppState.CREATED
        self.process: RuntimeProcess | None = None
        self._client: AsyncClient | None = None
        self._endpoint: RpcEndpoint | None = None
        self._frontend: Frontend | None = None
        self._windows: WindowManager | None = None
        self._stop_requested = asyncio.Event() if _has_loop() else None
        self.exit_code: int | None = None
        self.exit_cause: str | None = None
        self.base_config: dict[str, Any] = {}
        self.dev_reload = False
        self._bg_tasks: set[asyncio.Task[None]] = set()
        self._detached_tasks: set[asyncio.Task[Any]] = set()
        self._reload_signal_loop: asyncio.AbstractEventLoop | None = None
        self._restart_lock = asyncio.Lock()
        self.resources: Path | None = None
        self.runtime_info: RuntimeInfo | None = None
        self._shutdown_lock: asyncio.Lock | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._restarting: asyncio.Future[None] | None = None

    # ----------------------------------------------------------- building
    def _load_base_config(self) -> dict[str, Any]:
        cfg = self._config_arg
        if cfg is None:
            base: dict[str, Any] = {}
        elif isinstance(cfg, Mapping):
            base = dict(cfg)
        else:
            path = Path(cfg)
            if not path.is_absolute() and not path.exists() and self._origin is not None:
                path = self._origin / path
            base = config_mod.load_config(path)
        return base

    def window_overrides(self) -> dict[str, Any]:
        w: dict[str, Any] = dict(self._window_options)
        if self._title is not None:
            w["title"] = self._title
        if self._width is not None:
            w["width"] = self._width
        if self._height is not None:
            w["height"] = self._height
        return w

    def _resolve_icon(self, cfg: Mapping[str, Any]) -> bytes | None:
        """The window icon for this application's runtimes (spec 24 D1-D3):
        none with ``icon=False`` or in bundle mode (the bundled config
        decides). An icon the config names (``modes.window.icon``, the stock
        Neutralino way) is a path in the project, which the instance root
        does not have: its file is read here and staged like any other."""
        if self._icon_arg is False or self.bundle_mode:
            return None
        modes = cfg.get("modes")
        window = cast("dict[str, Any]", modes).get("window") if isinstance(modes, dict) else None
        named = cast("dict[str, Any]", window).get("icon") if isinstance(window, dict) else None
        if isinstance(named, str) and named:
            return self._config_icon(named)
        return resolve_app_icon(
            self._icon_arg,
            origin=self._origin,
            app_id=str(cfg["applicationId"]),
            title=self._title,
            cache=icon_cache_dir(),
        )

    def program_name(self, cfg: Mapping[str, Any]) -> str | None:
        """The runtime's ``argv[0]`` name (spec 24 D4): the app id when the
        config sets one; None (the binary's own name) for a derived id."""
        return str(cfg["applicationId"]) if "applicationId" in self.base_config else None

    def _config_icon(self, named: str) -> bytes | None:
        """The bytes of ``modes.window.icon``: the path as the runtime reads it
        from the app folder (the config's folder), else under the resources
        folder when it starts with ``cli.resourcesPath``; None when neither
        exists (the config entry is then passed on unchanged)."""
        rel = named.strip("/")
        places: list[Path] = []
        if isinstance(self._config_arg, (str, os.PathLike)):
            path = Path(self._config_arg)
            if not path.is_absolute() and not path.exists() and self._origin is not None:
                path = self._origin / path
            places.append(path.resolve().parent / rel)
        if self._origin is not None:
            places.append(self._origin / rel)
        cli = (self.base_config or {}).get("cli")
        res = cast("dict[str, Any]", cli).get("resourcesPath") if isinstance(cli, dict) else None
        if self.resources is not None and isinstance(res, str) and res.strip("/"):
            prefix = res.strip("/") + "/"
            if rel.startswith(prefix):
                places.append(self.resources / rel[len(prefix) :])
        for place in places:
            if place.is_file() and place.stat().st_size <= ICON_MAX_BYTES:
                data = place.read_bytes()
                if not data.startswith(PNG_SIGNATURE):
                    if len(data) >= RUNTIME_MIN_BYTES:
                        return data  # another format: the runtime decodes it
                    log.warning(
                        "%s: the runtime ignores icon files under %d bytes on Linux and only "
                        "PNGs can be padded; starting without this icon (use a PNG)",
                        place,
                        RUNTIME_MIN_BYTES,
                    )
                    return None
                try:
                    return pad_png(window_icon(data, icon_cache_dir()))  # checked now, not at stage
                except ValidationError as e:
                    log.warning("%s: %s; starting without this icon", place, e)
                    return None
        return None

    def _default_application_id(self) -> str:
        """Stable per project, different between projects (independent audit A17)."""
        anchor = self._origin or self.resources or Path.cwd()
        return config_mod.derive_application_id(anchor)

    def build_config(
        self,
        extension_id: str,
        *,
        url: str | None = None,
        window: Mapping[str, Any] | None = None,
        mode: str | None = None,
    ) -> dict[str, Any]:
        """The checked instance config for one runtime of this application.

        ``mode`` overrides the application's mode (managed windows always run
        in window mode, and are checked for it)."""
        cfg = config_mod.build_instance_config(
            self.base_config,
            extension_id=extension_id,
            resources_mount=RESOURCES_MOUNT if self.resources and self.resources.is_dir() else None,
            mode=mode or self._mode,
            window={**self.window_overrides(), **(window or {})},
            global_variables={"PYTHON_EXTENSION_ID": extension_id},
            url=url,
            native_allow_list=self._native_allow_list,
            allow_remote_url=self._allow_remote_url,
            default_application_id=self._default_application_id(),
        )
        page_blocked = config_mod.blocked_page_rpc_methods(cfg, cfg["defaultMode"])
        if page_blocked:
            log.warning(
                "nativeAllowList/nativeBlockList blocks %s: pages cannot call Python over RPC "
                "(Python -> page calls still work)",
                page_blocked,
            )
        if "applicationId" not in self.base_config:
            log.info(
                "no applicationId in the config: using %s (derived from the project path; "
                "storage is kept per id, set applicationId to keep it if the project moves)",
                cfg["applicationId"],
            )
        return cfg

    # ---------------------------------------------------------- lifecycle
    async def start(self) -> AsyncApplication:
        """Launch the runtime and return once the session is READY."""
        if self.state is not AppState.CREATED:
            raise StartupError(f"application already {self.state.value}")
        self.state = AppState.STARTING
        # Keep the event run() may already be waiting on (restart()).
        if self._stop_requested is None or self._stop_requested.is_set():
            self._stop_requested = asyncio.Event()
        self._loop = asyncio.get_running_loop()
        self._shutdown_lock = asyncio.Lock()
        try:
            for arg in self._args:
                name = arg.split("=", 1)[0]
                if name in _REFUSED_RUNTIME_ARGS:
                    raise ValidationError(
                        f"runtime argument {name} is not supported for SDK-launched runtimes: "
                        f"{_REFUSED_RUNTIME_ARGS[name]}"
                    )
            self.dev_reload = os.environ.get("NEUTRALINO_DEV_RELOAD") == "1"
            if self.dev_reload and "--neu-dev-auto-reload" not in self._args:
                # The official client reloads the page on neuDev_reloadApp when NL_ARGS
                # contains this flag (src/api/init.ts).
                self._args.append("--neu-dev-auto-reload")
            rt = self._runtime_arg
            self.runtime_info = rt if isinstance(rt, RuntimeInfo) else resolve_binary(rt)
            # A packaged app's launcher points at its bundle (ADR-015).
            self.resources = _resolve_resources(
                os.environ.get("NEUTRALINO_RESOURCES") or self._resources_arg, self._origin
            )
            if self.bundle_mode and not self._explicit_extension_id:
                self.extension_id = config_mod.BUNDLE_EXTENSION_ID
            self.base_config = self._load_base_config()
            cfg = self.build_config(self.extension_id, url=self._url)
            self.mode = cfg["defaultMode"]
            args = list(self._args)
            if self.bundle_mode:
                self.mode = self._check_bundle()
                args += self.bundle_args(url=self._url, window=self.window_overrides())
            self.icon = await asyncio.to_thread(self._resolve_icon, cfg)
            self.process = RuntimeProcess(
                self.runtime_info,
                cfg,
                extension_id=self.extension_id,
                resources=self.resources,
                cwd=self._cwd,
                env=self._env,
                args=args,
                limits=self.limits,
                name="main",
                icon=self.icon,
                program_name=self.program_name(cfg),
            )
            try:
                creds = await self.process.start()
            except StartupError as e:
                raise self._bundle_hint(e) from e
            try:
                client = await AsyncClient.connect(
                    creds,
                    limits=self.limits,
                    window_ready=self.mode != "window",
                    runtime_argv=self.process.argv,
                    app_path=str(self.resources)
                    if self.resources and self.resources.is_file()
                    else None,
                )
            except (StartupError, ConnectionLostError) as e:
                raise self._bundle_hint(e) from e
            self._client = client
            self.process.remove_auth_file()
            self._endpoint = RpcEndpoint(
                self._client, self.registry, limits=self.rpc_limits, engine=self.engine
            )
            self._endpoint.start()
            self._frontend = Frontend(self._endpoint)
            from .windows import WindowManager

            self._windows = WindowManager(self)
            hidden = bool(cfg.get("modes", {}).get("window", {}).get("hidden"))
            if self.mode == "window" and not hidden:
                await wait_window_or_exit(self._client, self.process, self.limits.startup_timeout)
            self._spawn_bg(self._watch_exit())
            if self.dev_reload and hasattr(signal, "SIGUSR1"):
                try:
                    asyncio.get_running_loop().add_signal_handler(
                        signal.SIGUSR1, self.request_reload
                    )
                except (RuntimeError, NotImplementedError, ValueError):
                    pass  # loop not on the main thread: the sync facade installs it
                else:
                    self._reload_signal_loop = asyncio.get_running_loop()
                    announce_reload_ready()
            self.state = AppState.RUNNING
            return self
        except BaseException as e:
            self.exit_cause = f"startup failed: {type(e).__name__}"
            await self._teardown()
            self.state = AppState.STOPPED
            raise

    @property
    def bundle_mode(self) -> bool:
        """True when the resources are a packed ``*.neu`` bundle."""
        return self.resources is not None and self.resources.is_file()

    def _check_bundle(self) -> str:
        """Check the config inside the bundle before launching (independent
        audit A03): the runtime uses it as is, not the SDK's instance config.
        Returns the mode the runtime will start in."""
        assert self.resources is not None
        try:
            bundled = read_bundle_config(self.resources)
            config_mod.check_bundle_config(
                bundled, self.extension_id, allow_remote_url=self._allow_remote_url
            )
        except ValidationError as e:
            raise self._bundle_hint(StartupError(str(e))) from None
        mode = self._mode or str(bundled.get("defaultMode") or "window")
        missing = config_mod.routes_not_allowed(bundled, mode, self._native_allow_list)
        if missing:
            # The packed config decides; the same app.py must not silently lose
            # routes it declares when it runs from its bundle.
            raise ValidationError(
                f"the bundled config does not allow native_allow_list routes {missing}: add "
                "them to nativeAllowList in neutralino.config.json before `neutralino build "
                "--bundle` (in bundle mode the runtime reads the packed config)"
            )
        return mode

    def bundle_args(
        self, *, url: str | None, window: Mapping[str, Any], mode: str | None = None
    ) -> list[str]:
        """Runtime flags that carry url=, mode= and window options in bundle
        mode, where the config is read from the bundle (settings.cpp CLI
        overrides apply after the bundled config is loaded)."""
        out: list[str] = []
        if (mode or self._mode) is not None:
            out.append(f"--mode={mode or self._mode}")
        if url is not None:
            config_mod.check_url(url, "url=", allow_remote=self._allow_remote_url)
            out.append(f"--url={url}")
        for key, value in window.items():
            if value is None:
                continue
            flag = config_mod.WINDOW_CLI_FLAGS.get(key)
            if flag is None:
                raise ValidationError(
                    f"window option {key!r} cannot be set for a bundled app (the runtime has no "
                    "command-line override for it); set it in the bundled config"
                )
            if isinstance(value, bool):
                out.append(f"{flag}={'true' if value else 'false'}")
            else:
                out.append(f"{flag}={value}")
        return out

    def _bundle_hint(self, err: BaseException) -> BaseException:
        if not self.bundle_mode or self.resources is None:
            return err
        return StartupError(
            f"{err}. In bundle mode the runtime reads neutralino.config.json from inside "
            f"{self.resources.name}, not the SDK's instance config: the bundled config must "
            "set enableServer, enableNativeAPI, enableExtensions and exportAuthInfo to true "
            f"and list the extension id {self.extension_id!r}. `neutralino build --bundle` "
            "packs such a config (ADR-015).",
            exit_code=getattr(err, "exit_code", None),
            log_tail=getattr(err, "log_tail", "") or "",
        )

    def _spawn_bg(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def _watch_exit(self) -> None:
        proc = self.process
        if proc is None:
            return
        await proc.wait_exit()
        # Only the current runtime counts (an old one exits during restart()).
        if self.process is proc and self.state is AppState.RUNNING:
            self.exit_cause = proc.exit_reason
            assert self._stop_requested is not None
            self._stop_requested.set()

    async def run(self) -> int | None:
        """Start (if needed) and block until the runtime exits or shutdown()
        is called; Ctrl-C / task cancellation shut down cleanly."""
        if self.state is AppState.CREATED:
            await self.start()
        assert self._stop_requested is not None
        try:
            await self._stop_requested.wait()
        finally:
            if self._restarting is not None:
                await self._restarting  # a restart() wakes us only if it failed
            await self.shutdown()
        return self.exit_code

    async def _detached(self, coro: Coroutine[Any, Any, T]) -> T:
        """Run ``coro`` in its own task and wait for it.

        Shutdown and restart close the RPC endpoint, which cancels every
        running handler task. When one of those handlers is the caller (a
        "Quit" button's exposed function), cancelling the caller must not
        abandon the teardown half-way: it runs in its own task.
        """
        task = asyncio.get_running_loop().create_task(coro)
        self._detached_tasks.add(task)
        task.add_done_callback(self._detached_tasks.discard)
        return await asyncio.shield(task)

    async def shutdown(self) -> int | None:
        """Stop everything this application owns. Idempotent and safe after a
        partial start, and safe to call from an exposed handler."""
        return await self._detached(self._shutdown(wake_run=True))

    async def _shutdown(self, *, wake_run: bool) -> int | None:
        if self.state in (AppState.STOPPED, AppState.CREATED):
            self.state = AppState.STOPPED
            return self.exit_code
        assert self._shutdown_lock is not None
        async with self._shutdown_lock:
            if self._stopped_by_other_caller():
                return self.exit_code
            self.state = AppState.STOPPING
            if self.exit_cause is None:
                self.exit_cause = "shutdown requested"
            await self._teardown()
            self.state = AppState.STOPPED
            if wake_run and self._stop_requested is not None:
                self._stop_requested.set()
        return self.exit_code

    def _stopped_by_other_caller(self) -> bool:
        # Another coroutine may have finished shutdown while we waited for the lock.
        return self.state is AppState.STOPPED

    def request_reload(self) -> None:
        """Ask every page (main and managed windows) to reload (dev mode)."""
        task = asyncio.get_running_loop().create_task(self.reload_pages())
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def reload_pages(self) -> None:
        clients = [self.client] + [w.client for w in self.windows]
        for c in clients:
            with contextlib.suppress(Exception):
                await c.app.broadcast("neuDev_reloadApp")

    def request_stop(self) -> None:
        """Ask :meth:`run` to return. Thread-safe: may be called from any
        thread (e.g. a plain-function handler on a worker thread)."""
        event = self._stop_requested
        if event is None:
            return
        loop = self._loop
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is None or running is loop:
            event.set()
        else:
            with contextlib.suppress(RuntimeError):  # loop already closed
                loop.call_soon_threadsafe(event.set)

    async def _teardown(self) -> None:
        if self._reload_signal_loop is not None:
            with contextlib.suppress(Exception):  # SIGUSR1 back to its default
                self._reload_signal_loop.remove_signal_handler(signal.SIGUSR1)
            self._reload_signal_loop = None
        if self._windows is not None:
            with contextlib.suppress(Exception):
                await self._windows.close_all()
        if self._endpoint is not None:
            with contextlib.suppress(Exception):
                await self._endpoint.close()
        await stop_session(self._client, self.process)
        if self.process is not None:
            self.exit_code = self.process.exit_code
        remaining = await self.engine.shutdown(self.limits.shutdown_grace)
        if remaining:
            log.warning("handlers still running at shutdown: %s", remaining)

    async def restart(self) -> AsyncApplication:
        """Supervised restart (hot reload): new runtime, new session/generation;
        pending calls fail, registrations are kept, no state is migrated.

        Safe while :meth:`run` is waiting: it keeps waiting on the new runtime
        (and returns if the restart fails). Concurrent restarts run one after
        the other; safe to call from an exposed handler.
        """
        await self._detached(self._restart())
        return self

    async def _restart(self) -> None:
        async with self._restart_lock:
            await self._restart_locked()

    async def _restart_locked(self) -> None:
        loop = asyncio.get_running_loop()
        done: asyncio.Future[None] = loop.create_future()
        self._restarting = done
        try:
            await self._shutdown(wake_run=False)
            self.engine = ExecutionEngine(self.engine.workers)
            self.state = AppState.CREATED
            self.exit_code = None
            self.exit_cause = None
            await self.start()
        except BaseException:
            if self._stop_requested is not None:
                self._stop_requested.set()  # run() must not wait for a dead app
            raise
        finally:
            self._restarting = None
            done.set_result(None)

    async def __aenter__(self) -> AsyncApplication:
        if self.state is AppState.CREATED:
            await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.shutdown()

    # ---------------------------------------------------------- accessors
    @property
    def env(self) -> Mapping[str, str] | None:
        """Environment given to owned runtimes (None = inherit)."""
        return self._env

    @property
    def client(self) -> AsyncClient:
        if self._client is None:
            raise StartupError("application is not started")
        return self._client

    @property
    def frontend(self) -> Frontend:
        if self._frontend is None:
            raise StartupError("application is not started")
        return self._frontend

    @property
    def windows(self) -> WindowManager:
        if self._windows is None:
            raise StartupError("application is not started")
        return self._windows

    @property
    def endpoint(self) -> RpcEndpoint:
        if self._endpoint is None:
            raise StartupError("application is not started")
        return self._endpoint

    @property
    def events(self) -> EventBus:
        return self.client.events

    @property
    def app(self) -> AppApi:
        return self.client.app

    @property
    def window(self) -> WindowApi:
        return self.client.window

    @property
    def computer(self) -> ComputerApi:
        return self.client.computer

    @property
    def debug(self) -> DebugApi:
        return self.client.debug

    @property
    def filesystem(self) -> FilesystemApi:
        return self.client.filesystem

    @property
    def os(self) -> OsApi:
        return self.client.os

    @property
    def storage(self) -> StorageApi:
        return self.client.storage

    @property
    def extensions(self) -> ExtensionsApi:
        return self.client.extensions

    @property
    def clipboard(self) -> ClipboardApi:
        return self.client.clipboard

    @property
    def resources_api(self) -> ResourcesApi:
        return self.client.resources

    @property
    def server(self) -> ServerApi:
        return self.client.server

    @property
    def net(self) -> NetApi:
        return self.client.net

    @property
    def custom(self) -> CustomApi:
        return self.client.custom

    @property
    def updater(self) -> UpdaterApi:
        return self.client.updater


async def _next_item(it: AsyncIterator[Any]) -> Any:
    return await anext(it)


def _has_loop() -> bool:
    try:
        asyncio.get_running_loop()
        return True
    except RuntimeError:
        return False


class Application(Exposer):
    """Blocking counterpart of :class:`AsyncApplication`.

    ``Application(resources=...).run()`` blocks until the window closes or
    Ctrl-C. ``start()`` returns once ready; namespaces are blocking facades.
    """

    def __init__(
        self,
        resources: str | os.PathLike[str] | None = None,
        *,
        config: Mapping[str, Any] | str | os.PathLike[str] | None = None,
        title: str | None = None,
        width: int | None = None,
        height: int | None = None,
        mode: str | None = None,
        url: str | None = None,
        runtime: str | os.PathLike[str] | RuntimeInfo | None = None,
        limits: Limits | None = None,
        rpc_limits: RpcLimits | None = None,
        workers: int = 4,
        extension_id: str | None = None,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        args: Sequence[str] = (),
        window_options: Mapping[str, Any] | None = None,
        native_allow_list: Sequence[str] | str | None = None,
        allow_remote_url: bool = False,
        icon: str | os.PathLike[str] | bool | None = None,
    ) -> None:
        self._async = AsyncApplication(
            resources,
            config=config,
            title=title,
            width=width,
            height=height,
            mode=mode,
            url=url,
            runtime=runtime,
            limits=limits,
            rpc_limits=rpc_limits,
            workers=workers,
            extension_id=extension_id,
            cwd=cwd,
            env=env,
            args=args,
            window_options=window_options,
            native_allow_list=native_allow_list,
            allow_remote_url=allow_remote_url,
            icon=icon,
        )
        self.registry = self._async.registry
        self._runner: LoopThread | None = None
        self._client: Client | None = None
        self._reload_handler: Callable[[int, Any], None] | None = None
        self._previous_reload_handler: Any = None

    @property
    def async_app(self) -> AsyncApplication:
        return self._async

    def _run(self, coro: Coroutine[Any, Any, T], timeout: float | None = None) -> T:
        if self._runner is None:
            coro.close()
            raise StartupError("application is not started")
        return self._runner.run(coro, timeout)

    def start(self) -> Application:
        """Launch and return once READY. Ctrl-C during startup stops what was
        launched and raises KeyboardInterrupt."""
        from .sync_client import LoopThread

        if self._async.state is AppState.RUNNING:
            raise StartupError("application already RUNNING")
        if self._async.state is not AppState.CREATED:
            raise StartupError(f"application already {self._async.state.value}")
        # The runtime is spawned on the loop thread; signal handlers can only be
        # installed from here (the main thread).
        install_signal_cleanup()
        if self._runner is None:
            self._runner = LoopThread("neutralino-app")
        try:
            self._finish(self._async.start(), interruptible=True)
        except BaseException:
            # Failure or Ctrl-C mid-start: the async start already tore down what
            # it launched; make sure, then stop the loop thread.
            with contextlib.suppress(BaseException):
                self._finish(self._async.shutdown())
            self._runner.stop()
            self._runner = None
            restore_signal_handlers()
            raise
        self._client = None  # built on first use for the current session
        if self._async.dev_reload and hasattr(signal, "SIGUSR1"):
            runner = self._runner
            handler = self._make_reload_handler(runner)
            try:
                previous = signal.signal(signal.SIGUSR1, handler)
            except ValueError:
                pass  # only possible on the main thread
            else:
                self._reload_handler, self._previous_reload_handler = handler, previous
                announce_reload_ready()
        return self

    def run(self) -> int | None:
        """Start and block until the runtime exits; Ctrl-C shuts down cleanly
        (also during startup)."""
        # One try for startup and waiting: a Ctrl-C right after start() returned
        # must still shut down. A start() interrupted mid-way has already torn
        # down what it launched (then shutdown() finds no runner).
        try:
            if self._runner is None:
                self.start()
            assert self._runner is not None
            stop = asyncio.run_coroutine_threadsafe(self._wait_stop(), self._runner.loop)
            while True:
                try:
                    stop.result(0.2)
                    break
                except TimeoutError:
                    continue
        except KeyboardInterrupt:
            log.info("interrupted; shutting down")
        finally:
            self.shutdown()
        return self._async.exit_code

    def restart(self) -> Application:
        """Blocking :meth:`AsyncApplication.restart` (safe while run() waits)."""
        self._finish(self._async.restart())
        return self

    def request_stop(self) -> None:
        """Make :meth:`run` return (thread-safe)."""
        self._async.request_stop()

    @property
    def exit_code(self) -> int | None:
        return self._async.exit_code

    @property
    def exit_cause(self) -> str | None:
        return self._async.exit_cause

    def _make_reload_handler(self, runner: LoopThread) -> Callable[[int, Any], None]:
        def handler(signum: int, frame: Any) -> None:
            runner.call_soon(self._async.request_reload)

        return handler

    async def _wait_stop(self) -> None:
        assert self._async._stop_requested is not None  # pyright: ignore[reportPrivateUsage]
        await self._async._stop_requested.wait()  # pyright: ignore[reportPrivateUsage]

    def _finish(self, coro: Coroutine[Any, Any, T], *, interruptible: bool = False) -> T:
        """Run ``coro`` on the loop thread to completion.

        Ctrl-C does not abandon it half-way: with ``interruptible`` the
        coroutine is cancelled (it cleans up) and KeyboardInterrupt is raised
        once it has finished; otherwise it is waited for. Calling this from the
        loop's own thread (an async handler) raises instead of deadlocking.
        """
        runner = self._runner
        if runner is None:
            coro.close()
            raise StartupError("application is not started")
        try:
            self._check_blocking_context(runner)
        except RuntimeError:
            coro.close()
            raise
        finished = threading.Event()

        async def tracked() -> T:
            try:
                return await coro
            finally:
                finished.set()

        fut = asyncio.run_coroutine_threadsafe(tracked(), runner.loop)
        interrupted = False
        while True:
            try:
                return fut.result()
            except KeyboardInterrupt:
                if interrupted:
                    log.warning("still shutting down the runtime; please wait")
                interrupted = True
                if interruptible:
                    fut.cancel()
                    while True:
                        try:
                            finished.wait()
                            break
                        except KeyboardInterrupt:
                            log.warning("still shutting down the runtime; please wait")
                    raise KeyboardInterrupt from None

    @staticmethod
    def _check_blocking_context(runner: LoopThread) -> None:
        """Raise (without side effects) where a blocking call would deadlock."""
        if runner.in_loop_thread():
            raise RuntimeError(
                "blocking Application.start()/shutdown()/restart() called on the application's "
                "own loop thread (an async handler) would deadlock; use app.request_stop() or "
                "the AsyncApplication API there"
            )
        if _has_loop():
            raise RuntimeError(
                "blocking Application methods cannot run in a thread that runs an asyncio "
                "event loop; use AsyncApplication there"
            )

    def shutdown(self) -> int | None:
        runner = self._runner
        if runner is None:
            return self._async.exit_code
        self._check_blocking_context(runner)
        try:
            self._finish(self._async.shutdown())
        finally:
            runner.stop()
            self._runner = None
            self._restore_signals()
        return self._async.exit_code

    def _restore_signals(self) -> None:
        """Undo this facade's process-global signal handlers (main thread)."""
        handler, self._reload_handler = self._reload_handler, None
        if handler is not None and signal.getsignal(signal.SIGUSR1) is handler:
            with contextlib.suppress(ValueError, TypeError):
                signal.signal(signal.SIGUSR1, self._previous_reload_handler)
        restore_signal_handlers()

    def __enter__(self) -> Application:
        if self._async.state is AppState.RUNNING:
            return self
        return self.start()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.shutdown()

    @property
    def client(self) -> Client:
        """Blocking client of the *current* session (a new one after restart())."""
        from .sync_client import Client

        runner = self._runner
        if runner is None:
            raise StartupError("application is not started")
        current = self._async.client
        if self._client is None or self._client_for is not current:
            self._client = Client(current, runner, owns_runner=False)
            self._client_for = current
        return self._client

    _client_for: AsyncClient | None = None

    # Namespace aliases (blocking facades of the current session).
    @property
    def app(self) -> SyncAppApi:
        return self.client.app

    @property
    def window(self) -> SyncWindowApi:
        return self.client.window

    @property
    def computer(self) -> SyncComputerApi:
        return self.client.computer

    @property
    def debug(self) -> SyncDebugApi:
        return self.client.debug

    @property
    def filesystem(self) -> SyncFilesystemApi:
        return self.client.filesystem

    @property
    def os(self) -> SyncOsApi:
        return self.client.os

    @property
    def storage(self) -> SyncStorageApi:
        return self.client.storage

    @property
    def extensions(self) -> SyncExtensionsApi:
        return self.client.extensions

    @property
    def clipboard(self) -> SyncClipboardApi:
        return self.client.clipboard

    @property
    def server(self) -> SyncServerApi:
        return self.client.server

    @property
    def net(self) -> SyncNetApi:
        return self.client.net

    @property
    def custom(self) -> SyncCustomApi:
        return self.client.custom

    @property
    def updater(self) -> SyncUpdaterApi:
        return self.client.updater

    @property
    def events(self) -> SyncEvents:
        return self.client.events

    @property
    def frontend(self) -> SyncFrontend:
        if self._runner is None:
            raise StartupError("application is not started")
        return SyncFrontend(self._async.frontend, self._runner)

    @property
    def windows(self) -> SyncWindowManager:
        from .windows import SyncWindowManager

        if self._runner is None:
            raise StartupError("application is not started")
        return SyncWindowManager(self._async.windows, self._runner)

    @property
    def state(self) -> AppState:
        return self._async.state


class SyncFrontend:
    def __init__(self, fe: Frontend, runner: LoopThread) -> None:
        self._fe = fe
        self._runner = runner

    @property
    def peers(self) -> list[str]:
        return self._fe.peers

    def wait_for_peer(self, timeout: float | None = None) -> str:
        return self._runner.run(self._fe.wait_for_peer(timeout))

    def invoke(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        peer: str | None = None,
        timeout: float | None = None,
        on_progress: Callable[[Any], Any] | None = None,
    ) -> JSONValue:
        """Blocking reverse call. ``on_progress`` runs on the loop thread: keep it short."""
        return self._runner.run(
            self._fe.invoke(method, params, peer=peer, timeout=timeout, on_progress=on_progress)
        )

    def stream(
        self,
        method: str,
        params: Mapping[str, Any] | None = None,
        *,
        peer: str | None = None,
        timeout: float | None = None,
    ) -> Iterator[Any]:
        """Blocking iteration over a page stream; leaving the loop early cancels it."""
        handle = self._fe.stream(method, params, peer=peer, timeout=timeout)
        it = aiter(handle)
        try:
            while True:
                try:
                    yield self._runner.run(_next_item(it))
                except StopAsyncIteration:
                    return
        finally:
            with contextlib.suppress(Exception):
                self._runner.run(handle.aclose())

    def notify(
        self, method: str, params: Mapping[str, Any] | None = None, *, peer: str | None = None
    ) -> None:
        self._runner.run(self._fe.notify(method, params, peer=peer))

    def discover(self, *, peer: str | None = None) -> list[dict[str, Any]]:
        return self._runner.run(self._fe.discover(peer=peer))

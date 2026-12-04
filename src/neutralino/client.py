"""Async native client: one session = one runtime connection."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import stat
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import IO, Any, cast

from . import protocol
from .api.app import AppApi
from .api.clipboard import ClipboardApi
from .api.computer import ComputerApi
from .api.custom import CustomApi
from .api.debug import DebugApi
from .api.extensions import ExtensionsApi
from .api.filesystem import FilesystemApi
from .api.net import NetApi
from .api.os import OsApi
from .api.resources import ResourcesApi
from .api.server import ServerApi
from .api.storage import StorageApi
from .api.updater import UpdaterApi
from .api.window import WindowApi
from .errors import (
    ConnectionLostError,
    CredentialsError,
    NativeError,
    NotReadyError,
    StartupError,
)
from .events import Event, EventBus
from .protocol import NativeResponse
from .transport import SessionState, Transport
from .types import UNSET, Credentials, Limits, Unset

__all__ = ["AsyncClient"]

log = logging.getLogger("neutralino.client")

# Upstream codes for a method refused by nativeAllowList/nativeBlockList
# (router.cpp): the native API as a whole, or this one method.
_PERMISSION_CODES = frozenset({"NE_RT_NATPRME", "NE_RT_APIPRME"})

# Events proving the native window exists (ADR-011).
WINDOW_READY_EVENTS = frozenset(
    {
        "appClientConnect",
        "windowShow",
        "windowFocus",
        "windowBlur",
        "windowMaximize",
        "windowMinimize",
        "windowRestore",
        "windowFullScreenEnter",
        "windowFullScreenExit",
    }
)


class AsyncClient:
    """Typed async access to one Neutralino runtime over its extension socket.

    Create with :meth:`connect`, :meth:`from_stdin` or :meth:`from_auth_file`;
    use as an async context manager or call :meth:`close`.
    """

    app: AppApi
    window: WindowApi
    computer: ComputerApi
    debug: DebugApi
    filesystem: FilesystemApi
    os: OsApi
    storage: StorageApi
    extensions: ExtensionsApi
    clipboard: ClipboardApi
    resources: ResourcesApi
    server: ServerApi
    net: NetApi
    custom: CustomApi
    updater: UpdaterApi

    def __init__(
        self,
        transport: Transport,
        *,
        limits: Limits,
        window_ready: bool = True,
        runtime_argv: Sequence[str] | None = None,
        app_path: str | None = None,
    ) -> None:
        self._transport = transport
        self.limits = limits
        self._events = EventBus(self, queue_size=limits.event_queue)
        transport.set_event_sink(self._events.feed_native)
        self._window_ready = asyncio.Event()
        if window_ready:
            self._window_ready.set()
        self._events.add_internal_hook(self._watch_window)
        transport.add_state_listener(self._on_transport_state)
        self._runtime_argv = list(runtime_argv) if runtime_argv else None
        self._app_path = app_path
        self.app = AppApi(self)
        self.window = WindowApi(self)
        self.computer = ComputerApi(self)
        self.debug = DebugApi(self)
        self.filesystem = FilesystemApi(self)
        self.os = OsApi(self)
        self.storage = StorageApi(self)
        self.extensions = ExtensionsApi(self)
        self.clipboard = ClipboardApi(self)
        self.resources = ResourcesApi(self)
        self.server = ServerApi(self)
        self.net = NetApi(self)
        self.custom = CustomApi(self)
        self.updater = UpdaterApi(self)

    # ---------------------------------------------------------- construction
    @classmethod
    async def connect(
        cls,
        credentials: Credentials,
        *,
        extension_id: str | None = None,
        limits: Limits | None = None,
        window_ready: bool | None = None,
        runtime_argv: Sequence[str] | None = None,
        app_path: str | None = None,
    ) -> AsyncClient:
        """Connect with ``credentials`` and wait until the session is READY.

        ``extension_id`` defaults to ``credentials.extension_id``. READY means the
        socket is open and ``extensions.getStats`` lists this id as connected.

        ``window.*`` calls are gated until the runtime's window exists, because
        calling them earlier crashes the pinned runtime (ADR-011, ADR-012).
        ``window_ready=None`` (default) decides automatically: not window mode ->
        open; a page already connected -> open; otherwise wait for page/window
        events. If the app's ``nativeAllowList``/``nativeBlockList`` refuses
        ``app.getConfig``, the mode is unknown and the gate stays closed until a
        window event arrives (logged once). ``True``/``False`` force the
        initial state.
        """
        ext = extension_id or credentials.extension_id
        if not ext:
            raise CredentialsError("an extension id is required (credentials or extension_id=)")
        limits = limits or Limits()
        transport = Transport(credentials, ext, limits=limits)
        client = cls(
            transport,
            limits=limits,
            window_ready=bool(window_ready),
            runtime_argv=runtime_argv,
            app_path=app_path,
        )
        first_count: list[int] = []

        def count_hook(ev: Event) -> None:
            if ev.name == "clientConnect" and isinstance(ev.data, int) and not first_count:
                first_count.append(ev.data)

        remove = client.events.add_internal_hook(count_hook)
        try:
            await transport.open()
            if window_ready is None:
                await client._auto_window_gate(first_count)
        except BaseException:
            await client.close()
            raise
        finally:
            remove()
        return client

    async def _auto_window_gate(self, first_count: list[int]) -> None:
        try:
            config: Any = await self._transport.call("app.getConfig")
        except NativeError as e:
            if e.code not in _PERMISSION_CODES:
                raise
            # The app's allow/block list refuses app.getConfig: the mode is unknown,
            # so take the safe choice (as in window mode) instead of failing connect.
            log.warning(
                "app.getConfig is not allowed (%s); window.* calls wait for a window "
                "event (allow app.getConfig, or pass window_ready=True outside window mode)",
                e.code,
            )
            config = None
        mode: Any = (
            cast(dict[str, Any], config).get("defaultMode", "window")
            if isinstance(config, dict)
            else "window"
        )
        if mode != "window":
            self._window_ready.set()  # window.* are answered "Discarded" outside window mode
            return
        stats: Any = await self._transport.call("extensions.getStats")
        connected: Any = (
            cast(dict[str, Any], stats).get("connected", []) if isinstance(stats, dict) else []
        )
        extensions = len(cast(list[Any], connected)) if isinstance(connected, list) else 0
        # Our own clientConnect counts apps + extensions at connect time; more than
        # the extensions means a page is connected, so the window exists.
        if first_count and first_count[0] > extensions:
            self._window_ready.set()

    @classmethod
    async def from_stdin(
        cls,
        stream: IO[bytes] | None = None,
        *,
        limits: Limits | None = None,
    ) -> AsyncClient:
        """Adopt the bootstrap JSON the runtime writes to an extension's stdin.

        Reads bounded input until EOF within ``limits.startup_timeout``.
        """
        limits = limits or Limits()
        # No local holds the bootstrap bytes (they carry the tokens) while connecting.
        credentials = protocol.parse_stdin_bootstrap(
            await read_stdin(stream or sys.stdin.buffer, limits.startup_timeout)
        )
        return await cls.connect(credentials, limits=limits)

    @classmethod
    async def from_auth_file(
        cls,
        path: str | os.PathLike[str],
        extension_id: str,
        *,
        limits: Limits | None = None,
    ) -> AsyncClient:
        """Connect using an exported ``.tmp/auth_info.json`` and a configured extension id.

        The file is checked like the SDK's own launches do (spec 08): it must be
        a regular file (a symlink is not followed), owned by the current user,
        not writable by others, and not group-writable unless its directory is
        private to the user. Violations raise :class:`CredentialsError` before
        anything is sent. The file is not deleted: whoever started the runtime
        owns it and removes it.
        """
        credentials = await asyncio.to_thread(_read_auth_file, Path(path), extension_id)
        return await cls.connect(credentials, limits=limits)

    # ------------------------------------------------------------- properties
    @property
    def events(self) -> EventBus:
        return self._events

    @property
    def transport(self) -> Transport:
        return self._transport

    @property
    def state(self) -> SessionState:
        return self._transport.state

    @property
    def extension_id(self) -> str:
        return self._transport.extension_id

    @property
    def runtime_argv(self) -> list[str] | None:
        return self._runtime_argv

    @property
    def app_path(self) -> str | None:
        return self._app_path

    @property
    def closed(self) -> bool:
        return self._transport.state in (SessionState.CLOSED, SessionState.FAILED)

    # ------------------------------------------------------------------ calls
    async def invoke_native(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> Any:
        """Raw escape hatch: call any native ``method`` with ``data``.

        Returns the decoded ``returnValue`` (``None`` for void) and raises
        :class:`NativeError` with the upstream code. Does not count as typed parity.
        """
        return await self._transport.call(method, data, timeout=timeout)

    async def invoke_native_raw(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> NativeResponse:
        """Like :meth:`invoke_native` but returns the raw response frame."""
        return await self._transport.call_raw(method, data, timeout=timeout)

    async def send_no_reply(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> None:
        await self._transport.send_no_reply(method, data, timeout=timeout)

    def _on_transport_state(self, state: SessionState) -> None:
        if state not in (SessionState.CLOSED, SessionState.FAILED):
            return
        if self._transport.close_requested:
            self._events.end()  # closed by its owner: streams simply end
            return
        cause = self._transport.close_cause
        self._events.fail(
            cause
            if isinstance(cause, ConnectionLostError)
            else ConnectionLostError("the runtime connection closed")
        )

    # ------------------------------------------------------- window readiness
    def _watch_window(self, ev: Event) -> None:
        # Only the runtime proves the window exists; a local dispatch() does not.
        if ev.source == "native" and ev.name in WINDOW_READY_EVENTS:
            self._window_ready.set()

    def mark_window_ready(self) -> None:
        """Declare that the runtime window exists (SDK internal / advanced use)."""
        self._window_ready.set()

    @property
    def window_ready(self) -> bool:
        return self._window_ready.is_set()

    async def wait_window_ready(self, timeout: float | None = None) -> None:
        if self._window_ready.is_set():
            return
        if self.closed:
            raise ConnectionLostError("the runtime connection is closed")
        effective = self.limits.startup_timeout if timeout is None else timeout
        ready = asyncio.ensure_future(self._window_ready.wait())
        closed = asyncio.ensure_future(self._transport.wait_closed())
        try:
            done, _ = await asyncio.wait(
                {ready, closed}, timeout=effective, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            ready.cancel()
            closed.cancel()
        if ready in done:
            return
        if closed in done:
            raise ConnectionLostError("the runtime connection closed before its window existed")
        raise NotReadyError(
            "the runtime has not created its window yet; window.* calls before that "
            "crash the pinned runtime (ADR-011)"
        )

    # -------------------------------------------------------------- lifecycle
    async def close(self) -> None:
        """Close the connection and stop event subscriptions. Idempotent."""
        await self._transport.close()
        await self._events.aclose()

    async def wait_closed(self) -> None:
        await self._transport.wait_closed()

    async def __aenter__(self) -> AsyncClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()

    def __repr__(self) -> str:
        return f"AsyncClient({self._transport!r})"


def _read_auth_file(path: Path, extension_id: str) -> Credentials:
    """Open ``path`` without following a symlink, check it, parse it (spec 08)."""
    # O_NOFOLLOW/O_NONBLOCK/O_CLOEXEC are POSIX; on Windows the symlink check
    # below and O_NOINHERIT stand in (Windows paths are unverified, see docs).
    flags = os.O_RDONLY
    for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC", "O_NOINHERIT"):
        flags |= getattr(os, name, 0)
    if not hasattr(os, "O_NOFOLLOW") and path.is_symlink():
        raise CredentialsError("auth file is a symlink; refusing to follow it")
    try:
        fd = os.open(path, flags)
    except OSError as e:
        if e.errno == errno.ELOOP:
            raise CredentialsError("auth file is a symlink; refusing to follow it") from None
        if path.is_dir():  # Windows cannot open a directory (EACCES)
            raise CredentialsError("auth file is not a regular file") from None
        raise
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise CredentialsError("auth file is not a regular file")
        if hasattr(os, "getuid"):  # POSIX owner/mode bits (Windows uses ACLs)
            if st.st_uid != os.getuid():
                raise CredentialsError("auth file is owned by another user")
            if st.st_mode & stat.S_IWOTH:
                raise CredentialsError("auth file is writable by other users")
            if st.st_mode & stat.S_IWGRP:
                parent = path.parent.stat()
                if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
                    raise CredentialsError(
                        "auth file is group-writable in a directory others can reach"
                    )
        try:
            return protocol.parse_auth_file(
                os.read(fd, protocol.MAX_CREDENTIALS_BYTES + 1), extension_id
            )
        except CredentialsError as e:
            raise e.with_traceback(None) from None  # no frame holding the file contents
    finally:
        os.close(fd)


def read_bounded(stream: IO[bytes], limit: int = protocol.MAX_CREDENTIALS_BYTES) -> bytes:
    """Read ``stream`` to EOF, failing once more than ``limit`` bytes arrive."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = stream.read(4096)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise CredentialsError(f"stdin bootstrap exceeds {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


async def read_stdin(stream: IO[bytes], timeout: float) -> bytes:
    """:func:`read_bounded` on a daemon thread with a deadline.

    A blocked read cannot be interrupted portably; on timeout the daemon thread
    is abandoned (it never delays interpreter exit) and :class:`StartupError`
    is raised.
    """
    loop = asyncio.get_running_loop()
    fut: asyncio.Future[bytes] = loop.create_future()

    def settle(result: bytes | None, error: BaseException | None) -> None:
        if fut.done():
            return
        if error is not None:
            fut.set_exception(error)
        else:
            fut.set_result(result or b"")

    def reader() -> None:
        try:
            data = read_bounded(stream)
        except BaseException as e:
            result: tuple[bytes | None, BaseException | None] = (None, e)
        else:
            result = (data, None)
        # An abandoned reader (timed out) may finish after its loop closed.
        with contextlib.suppress(RuntimeError):
            loop.call_soon_threadsafe(settle, *result)

    threading.Thread(target=reader, name="neutralino-stdin", daemon=True).start()
    try:
        return await asyncio.wait_for(fut, timeout)
    except TimeoutError:
        raise StartupError(
            f"no extension bootstrap on stdin within {timeout:g}s (the runtime writes it and "
            "closes stdin when it starts the extension)"
        ) from None


def read_stdin_blocking(stream: IO[bytes], timeout: float) -> bytes:
    """Blocking variant of :func:`read_stdin` (no event loop needed)."""
    done = threading.Event()
    box: list[Any] = []

    def reader() -> None:
        try:
            box.append(read_bounded(stream))
        except BaseException as e:
            box.append(e)
        finally:
            done.set()

    threading.Thread(target=reader, name="neutralino-stdin", daemon=True).start()
    if not done.wait(timeout):
        raise StartupError(
            f"no extension bootstrap on stdin within {timeout:g}s (the runtime writes it and "
            "closes stdin when it starts the extension)"
        )
    result = box[0]
    if isinstance(result, BaseException):
        raise result
    return cast(bytes, result)

"""Base classes for native namespaces (async and blocking)."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine, Sequence
from typing import TYPE_CHECKING, Any, Generic, Protocol, TypeVar

from ..errors import UnsupportedError
from ..types import UNSET, Limits, Unset

if TYPE_CHECKING:
    from ..events import EventBus

__all__ = ["NamespaceBase", "NativeHost", "SyncNamespaceBase", "SyncRunner"]

T = TypeVar("T")


class NativeHost(Protocol):
    """What a namespace needs from its client (implemented by AsyncClient)."""

    limits: Limits

    @property
    def events(self) -> EventBus: ...

    @property
    def runtime_argv(self) -> Sequence[str] | None: ...

    @property
    def app_path(self) -> str | None: ...

    async def invoke_native(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> Any: ...

    async def send_no_reply(
        self, method: str, data: Any | Unset = UNSET, *, timeout: float | None = None
    ) -> None: ...

    async def wait_window_ready(self, timeout: float | None = None) -> None: ...


class SyncRunner(Protocol):
    def run(self, coro: Coroutine[Any, Any, T], timeout: float | None = None) -> T: ...


class NamespaceBase:
    """Async namespace: every method is a coroutine bound to one session."""

    def __init__(self, host: NativeHost) -> None:
        self._host = host

    async def _call(
        self,
        method: str,
        data: Any,
        timeout: float | None,
        *,
        window: bool = False,
        value: bool = False,
    ) -> Any:
        """Call ``method``. ``window`` routes first wait for the runtime's window
        (ADR-011) within the same ``timeout``; ``value`` marks a window getter,
        whose missing result means the runtime discarded the call (not window
        mode) and raises :class:`UnsupportedError` instead of returning None."""
        if window:
            loop = asyncio.get_running_loop()
            started = loop.time()
            await self._host.wait_window_ready(timeout)
            if timeout is not None:
                timeout = max(0.001, timeout - (loop.time() - started))
        result = await self._host.invoke_native(method, data, timeout=timeout)
        if value and result is None:
            raise UnsupportedError(
                f"{method} is only available in window mode (the runtime discarded the call)"
            )
        return result

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"


A = TypeVar("A", bound=NamespaceBase)


class SyncNamespaceBase(Generic[A]):
    """Blocking namespace: runs the async method on the client's loop thread."""

    def __init__(self, api: A, runner: SyncRunner) -> None:
        self._api = api
        self._runner = runner

    def _run(self, coro: Coroutine[Any, Any, T]) -> T:
        return self._runner.run(coro)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}>"

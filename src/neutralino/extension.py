"""Extension-hosted mode: the runtime launches the Python program.

Configure in ``neutralino.config.json``::

    "enableExtensions": true,
    "extensions": [{"id": "org.example.backend",
                    "command": "python3 \"${NL_PATH}/backend/main.py\""}]

The runtime writes the bootstrap JSON to the program's stdin and closes it.
The extension adopts those credentials, serves exposed functions and returns
from ``run()`` when the runtime connection closes. It never kills the runtime;
``client.app.exit()`` remains available explicitly.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import IO, Any

from . import protocol
from .application import Exposer, Frontend
from .client import AsyncClient, read_stdin_blocking
from .errors import CredentialsError
from .execution import ExecutionEngine
from .rpc import Registry, RpcEndpoint, RpcLimits
from .types import Credentials, Limits

__all__ = ["AsyncExtension", "Extension"]

log = logging.getLogger("neutralino.extension")


class AsyncExtension(Exposer):
    """Async extension backend. Create with :meth:`from_stdin`."""

    def __init__(
        self,
        credentials: Credentials,
        *,
        limits: Limits | None = None,
        rpc_limits: RpcLimits | None = None,
        workers: int = 4,
    ) -> None:
        if not credentials.extension_id:
            raise CredentialsError("extension credentials need an extension id")
        self.credentials = credentials
        self.limits = limits or Limits()
        self.rpc_limits = rpc_limits or RpcLimits()
        self.registry = Registry()
        self.engine = ExecutionEngine(workers)
        self._client: AsyncClient | None = None
        self._endpoint: RpcEndpoint | None = None

    @classmethod
    def from_stdin(cls, stream: IO[bytes] | None = None, **kw: Any) -> AsyncExtension:
        """Read the runtime's bootstrap JSON from stdin (bounded, until EOF,
        within ``limits.startup_timeout``; raises :class:`StartupError`)."""
        limits: Limits = kw.get("limits") or Limits()
        raw = read_stdin_blocking(stream or sys.stdin.buffer, limits.startup_timeout)
        return cls(protocol.parse_stdin_bootstrap(raw), **kw)

    @property
    def client(self) -> AsyncClient:
        if self._client is None:
            raise CredentialsError("extension is not connected")
        return self._client

    @property
    def frontend(self) -> Frontend:
        assert self._endpoint is not None
        return Frontend(self._endpoint)

    async def start(self) -> AsyncExtension:
        self._client = await AsyncClient.connect(self.credentials, limits=self.limits)
        self._endpoint = RpcEndpoint(
            self._client, self.registry, limits=self.rpc_limits, engine=self.engine
        )
        self._endpoint.start()
        return self

    async def run(self) -> None:
        """Connect, serve, and return when the runtime closes the connection."""
        if self._client is None:
            await self.start()
        assert self._client is not None
        try:
            await self._client.wait_closed()
        finally:
            await self.close()

    async def close(self) -> None:
        if self._endpoint is not None:
            await self._endpoint.close()
        if self._client is not None:
            await self._client.close()
        await self.engine.shutdown(self.limits.shutdown_grace)


class Extension(Exposer):
    """Blocking extension backend (spec example)::

    ext = Extension.from_stdin()

    @ext.expose()
    def calculate(a: int, b: int):
        return a + b

    ext.run()
    """

    def __init__(self, credentials: Credentials, **kw: Any) -> None:
        self._async = AsyncExtension(credentials, **kw)
        self.registry: Registry = self._async.registry

    @classmethod
    def from_stdin(cls, stream: IO[bytes] | None = None, **kw: Any) -> Extension:
        """Read the runtime's bootstrap JSON from stdin (bounded, until EOF,
        within ``limits.startup_timeout``; raises :class:`StartupError`)."""
        limits: Limits = kw.get("limits") or Limits()
        raw = read_stdin_blocking(stream or sys.stdin.buffer, limits.startup_timeout)
        return cls(protocol.parse_stdin_bootstrap(raw), **kw)

    @property
    def async_extension(self) -> AsyncExtension:
        return self._async

    def run(self) -> None:
        """Serve until the runtime closes the connection (or Ctrl-C)."""
        try:
            asyncio.run(self._async.run())
        except KeyboardInterrupt:
            log.info("interrupted")

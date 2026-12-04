"""Test-only fake of the Neutralino extension endpoint.

It reproduces the captured wire contract (ADR-002) closely enough for fault
injection: admission by connect token + extension id, `{"id","method","data"}`
responses, `{"event","data"}` events, silent drop of malformed frames. It is
never used as evidence for native behaviour.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlparse

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.datastructures import Headers
from websockets.http11 import Request, Response

from neutralino.types import Credentials

Handler = Callable[[dict[str, Any], "FakeRuntime", ServerConnection], Awaitable[Any] | Any]

NO_REPLY = object()


@dataclass
class FakeRuntime:
    token: str = "tok1234567890.CONNECT987654321"
    extension_ids: set[str] = field(default_factory=lambda: {"org.test.ext"})
    handlers: dict[str, Handler] = field(default_factory=dict)
    received: list[dict[str, Any]] = field(default_factory=list)
    connections: list[ServerConnection] = field(default_factory=list)
    server: Server | None = None
    port: int = 0

    @property
    def connect_token(self) -> str:
        return self.token.split(".", 1)[1]

    def credentials(self, extension_id: str | None = "org.test.ext") -> Credentials:
        return Credentials(self.port, self.token, self.connect_token, extension_id)

    async def start(self) -> FakeRuntime:
        self.server = await serve(
            self._handler,
            "127.0.0.1",
            0,
            process_request=self._admit,
            compression=None,
            max_size=64 * 1024 * 1024,
        )
        sock = next(iter(self.server.sockets))
        self.port = sock.getsockname()[1]
        self.handlers.setdefault("extensions.getStats", self._stats)
        return self

    async def stop(self) -> None:
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()

    async def __aenter__(self) -> FakeRuntime:
        return await self.start()

    async def __aexit__(self, *exc: object) -> None:
        await self.stop()

    def _admit(self, conn: ServerConnection, request: Request) -> Response | None:
        q = parse_qs(urlparse(request.path).query)
        ok = (
            q.get("connectToken", [""])[0] == self.connect_token
            and q.get("extensionId", [""])[0] in self.extension_ids
        )
        if ok:
            return None
        return Response(400, "Bad Request", Headers(), b"")

    def _stats(self, data: Any, rt: FakeRuntime, ws: ServerConnection) -> Any:
        connected = []
        for c in self.connections:
            q = parse_qs(urlparse(c.request.path).query) if c.request else {}
            connected.append(q.get("extensionId", [""])[0])
        return {
            "success": True,
            "returnValue": {"loaded": sorted(self.extension_ids), "connected": connected},
        }

    async def _handler(self, ws: ServerConnection) -> None:
        self.connections.append(ws)
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                    rid = msg["id"]
                    method = msg["method"]
                    token = msg["accessToken"]
                    if not isinstance(rid, str) or not isinstance(method, str):
                        raise TypeError
                except (ValueError, KeyError, TypeError):
                    continue  # the real runtime drops these silently
                self.received.append(msg)
                if token != self.token:
                    await self.reply(
                        ws,
                        rid,
                        method,
                        {
                            "error": {
                                "code": "NE_RT_INVTOKN",
                                "message": "Invalid or expired NL_TOKEN value from client",
                            }
                        },
                    )
                    continue
                handler = self.handlers.get(method)
                if handler is None:
                    await self.reply(
                        ws,
                        rid,
                        method,
                        {
                            "error": {
                                "code": "NE_RT_NATNTIM",
                                "message": f"{method} is not implemented in the Neutralinojs server",
                            }
                        },
                    )
                    continue
                asyncio.create_task(self._run(handler, msg, ws))
        finally:
            with contextlib.suppress(ValueError):
                self.connections.remove(ws)

    async def _run(self, handler: Handler, msg: dict[str, Any], ws: ServerConnection) -> None:
        result = handler(msg.get("data"), self, ws)
        if asyncio.iscoroutine(result):
            result = await result
        if result is NO_REPLY:
            return
        with contextlib.suppress(Exception):
            await self.reply(ws, msg["id"], msg["method"], result)

    @staticmethod
    async def reply(ws: ServerConnection, rid: str, method: str, data: Any) -> None:
        await ws.send(json.dumps({"id": rid, "method": method, "data": data}))

    async def event(self, name: str, data: Any = None) -> None:
        for ws in list(self.connections):
            with contextlib.suppress(Exception):
                await ws.send(json.dumps({"event": name, "data": data}))


def ok(value: Any = None, *, has_value: bool = True) -> dict[str, Any]:
    return {"success": True, "returnValue": value} if has_value else {"success": True}


class MutePeer:
    """A raw TCP peer that completes the WebSocket upgrade and then reads and
    ignores every frame: it never answers the closing handshake (a busy or hung
    runtime). ``eof`` is set once the client's socket is really closed."""

    GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    def __init__(self) -> None:
        self.server: asyncio.Server | None = None
        self.port = 0
        self.eof = asyncio.Event()
        self._writers: list[asyncio.StreamWriter] = []

    def credentials(self) -> Credentials:
        return Credentials(self.port, "tok.CONN", "CONN", "org.test.ext")

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        import base64
        import hashlib

        request = await reader.readuntil(b"\r\n\r\n")
        key = next(
            line.split(b":", 1)[1].strip()
            for line in request.split(b"\r\n")
            if line.lower().startswith(b"sec-websocket-key")
        )
        accept = base64.b64encode(hashlib.sha1(key + self.GUID).digest())
        writer.write(
            b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n"
        )
        await writer.drain()
        self._writers.append(writer)
        with contextlib.suppress(ConnectionError):
            while await reader.read(65536):
                pass
        self.eof.set()

    async def __aenter__(self) -> MutePeer:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        for w in self._writers:
            w.close()
        if self.server is not None:
            self.server.close()

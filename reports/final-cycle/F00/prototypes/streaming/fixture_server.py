"""Deterministic local HTTP/1.1 fixture for the streaming prototype (stdlib asyncio).

Listens on 127.0.0.1, port 0, one request per connection, chunked responses.
Runs its own event loop in a background thread so sync and async clients can
use it. `stats` records what the server saw (request counts, Last-Event-ID
headers, connection close times on the time.monotonic() clock).

Routes (method, path, query):
  GET|POST /sse?n=5&delay_ms=0     n events "i:<method>:<k>" with id k
  GET  /idle                       one event, then nothing until the client closes
  GET  /abrupt?n=2                 n events, then the socket is aborted mid-body
  POST /abrupt?n=2                 same, for POST
  GET  /status?code=500&size=1048576   error status with a text body of `size` bytes
  GET  /wrongtype                  200 text/html with SSE-looking content
  GET  /auth                       401 unless "Authorization: Bearer test-token"
  GET  /ndjson?n=5                 application/x-ndjson records
  GET  /reconnect?per=3&total=9&retry=50   per events per connection, then abort;
                                   resumes after Last-Event-ID; 204 when done
  GET  /corpus?n=10000&seed=20261205&frag=97   corpus.py stream in random fragments
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import random
import sys
import threading
import time
from collections import Counter
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from corpus import make_sse_corpus

TOKEN = "Bearer test-token"  # noqa: S105 - fixture value, not a secret


class FixtureServer:
    def __init__(self) -> None:
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="fixture", daemon=True)
        self.lock = threading.Lock()
        self.requests: Counter[str] = Counter()
        self.last_event_ids: list[tuple[float, str | None]] = []
        self.closed_at: dict[str, float] = {}  # connection label -> monotonic time
        self.port = 0
        self._server: asyncio.Server | None = None
        self._conn = 0

    # -- lifecycle
    def __enter__(self) -> FixtureServer:
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self._start(), self.loop).result(10)
        return self

    def __exit__(self, *exc: object) -> None:
        asyncio.run_coroutine_threadsafe(self._stop(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.loop.close()

    async def _start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def _stop(self) -> None:
        assert self._server is not None
        self._server.close()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._server.wait_closed(), 5)

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def count(self, key: str) -> int:
        with self.lock:
            return self.requests[key]

    def wait_closed(self, label: str, timeout: float = 5.0) -> float | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self.lock:
                if label in self.closed_at:
                    return self.closed_at[label]
            time.sleep(0.001)
        return None

    # -- HTTP plumbing
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._conn += 1
        conn = f"c{self._conn}"
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            body = b""
            if "content-length" in headers:
                body = await reader.readexactly(int(headers["content-length"]))
            u = urlsplit(target)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            with self.lock:
                self.requests[f"{method} {u.path}"] += 1
            await self._route(method, u.path, q, headers, body, reader, writer, conn)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            with self.lock:
                self.closed_at.setdefault(conn, time.monotonic())
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    @staticmethod
    async def _start_response(
        writer: asyncio.StreamWriter, status: int, ctype: str, chunked: bool = True, length: int = 0
    ) -> None:
        reason = {200: "OK", 204: "No Content", 401: "Unauthorized"}.get(status, "Status")
        hdr = f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nConnection: close\r\n"
        hdr += "Transfer-Encoding: chunked\r\n" if chunked else f"Content-Length: {length}\r\n"
        writer.write(hdr.encode() + b"Cache-Control: no-store\r\n\r\n")
        await writer.drain()

    @staticmethod
    async def _chunk(writer: asyncio.StreamWriter, data: bytes) -> None:
        if data:
            writer.write(b"%x\r\n" % len(data) + data + b"\r\n")
            await writer.drain()

    @staticmethod
    async def _end(writer: asyncio.StreamWriter) -> None:
        writer.write(b"0\r\n\r\n")
        await writer.drain()

    async def _route(
        self,
        method: str,
        path: str,
        q: dict[str, str],
        headers: dict[str, str],
        body: bytes,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        conn: str,
    ) -> None:
        sse = "text/event-stream; charset=utf-8"
        if path == "/sse":
            n, delay = int(q.get("n", 5)), int(q.get("delay_ms", 0)) / 1000
            await self._start_response(writer, 200, sse)
            for k in range(n):
                await self._chunk(
                    writer, f"id: {k}\ndata: {q.get('tag', 'x')}:{method}:{k}\n\n".encode()
                )
                if delay:
                    await asyncio.sleep(delay)
            await self._end(writer)
        elif path == "/idle":
            label = q.get("label", conn)
            await self._start_response(writer, 200, sse)
            await self._chunk(writer, b"data: ready\n\n")
            # wait for the client to go away: read() returns b"" on FIN, raises on RST
            with contextlib.suppress(ConnectionError):
                await reader.read(1)
            with self.lock:
                self.closed_at[label] = time.monotonic()
        elif path == "/abrupt":
            await self._start_response(writer, 200, sse)
            for k in range(int(q.get("n", 2))):
                await self._chunk(writer, f"id: {k}\ndata: {k}\n\n".encode())
            writer.write(b"40\r\ndata: partial")  # chunk header promises 64 bytes
            await writer.drain()
            # FIN inside an unfinished chunk: the body breaks off mid-stream. Not an
            # RST (transport.abort()): on Windows an incoming RST discards the data the
            # client has not read yet, so the client would never see the events above.
            writer.close()
        elif path == "/status":
            code, size = int(q.get("code", 500)), int(q.get("size", 1024))
            await self._start_response(writer, code, "text/plain; charset=utf-8")
            sent = 0
            with contextlib.suppress(ConnectionError):
                while sent < size:
                    part = b"E" * min(65536, size - sent)
                    await self._chunk(writer, part)
                    sent += len(part)
                await self._end(writer)
        elif path == "/huge":
            label = q.get("label", conn)
            await self._start_response(writer, 200, sse)
            sent = 0
            try:
                await self._chunk(writer, b"data: ")
                for _ in range(int(q.get("mib", 64)) * 16):
                    await self._chunk(writer, b"a" * 65536)
                    sent += 65536
                await self._end(writer)
            except ConnectionError:
                pass
            with self.lock:
                self.closed_at[label] = time.monotonic()
                self.requests[f"huge-sent {label}"] = sent
        elif path == "/wrongtype":
            await self._start_response(writer, 200, "text/html; charset=utf-8")
            await self._chunk(writer, b"data: not-sse\n\n")
            await self._end(writer)
        elif path == "/auth":
            if headers.get("authorization") != TOKEN:
                await self._start_response(writer, 401, "application/json")
                await self._chunk(writer, b'{"error":"unauthorized"}')
                await self._end(writer)
                return
            await self._start_response(writer, 200, sse)
            await self._chunk(writer, b"data: authorized\n\n")
            await self._end(writer)
        elif path == "/ndjson":
            await self._start_response(writer, 200, "application/x-ndjson")
            for k in range(int(q.get("n", 5))):
                await self._chunk(writer, json.dumps({"k": k}).encode() + b"\n")
            await self._end(writer)
        elif path == "/reconnect":
            per, total = int(q.get("per", 3)), int(q.get("total", 9))
            last = headers.get("last-event-id")
            with self.lock:
                self.last_event_ids.append((time.monotonic(), last))
            start = int(last) + 1 if last is not None and last.isdigit() else 0
            if start >= total:
                await self._start_response(writer, 204, sse, chunked=False)
                return
            await self._start_response(writer, 200, sse)
            await self._chunk(writer, f"retry: {q.get('retry', '50')}\n".encode())
            for k in range(start, min(start + per, total)):
                await self._chunk(writer, f"id: {k}\ndata: r{k}\n\n".encode())
            await writer.drain()
            writer.close()  # no terminating chunk: a network error, not a clean end (see /abrupt)
        elif path == "/corpus":
            data, _ = make_sse_corpus(int(q.get("n", 10000)), int(q.get("seed", 20261205)))
            rng = random.Random(int(q.get("frag_seed", 3)))  # noqa: S311 - test data
            frag = int(q.get("frag", 97))
            await self._start_response(writer, 200, sse)
            i = 0
            while i < len(data):
                k = rng.randint(1, frag)
                await self._chunk(writer, data[i : i + k])
                i += k
            await self._end(writer)
        else:
            await self._start_response(writer, 404, "text/plain")
            await self._chunk(writer, b"not found")
            await self._end(writer)


def _demo() -> Any:
    with FixtureServer() as s:
        print("fixture on", s.url("/"))


if __name__ == "__main__":
    _demo()

"""Deterministic local HTTP/1.1 server for the streaming tests (stdlib asyncio).

Ported from the F00 prototype (``reports/final-cycle/F00/prototypes/streaming``).
Listens on 127.0.0.1, port 0, one request per connection, chunked responses, in
its own event-loop thread (joined on exit) so sync and async clients can use it.
``ssl`` serves HTTPS with the given server context.

Requests in absolute form (``GET http://host/path``) are served as a forward
proxy would and counted in ``proxied`` with the requested host: a client that
uses this server as its proxy can reach a host name that does not resolve.

Routes (method, path, query):
  GET|POST /sse?n=5&delay_ms=0&tag=x   n events "<tag>:<method>:<k>" with id k
  GET  /idle?label=L                    one event, then nothing until the client closes
  GET  /stall?delay_ms=500              one event, a pause, then one more event
  GET  /heartbeat?n=3&delay_ms=50       n comment lines with pauses, then one event
  GET  /abrupt?n=2                      n events, then FIN inside an unfinished chunk
  GET  /status?code=500&size=1048576    error status with a text body of ``size`` bytes
  GET  /statuses?seq=500,503&total=3    per connection the next status of ``seq``;
                                        after them, events resumed by Last-Event-ID
                                        and 204 once all ``total`` were sent
  GET  /wrongtype                       200 text/html with SSE-looking content
  GET  /auth                            401 unless "Authorization: Bearer test-token"
  GET  /echo                            one event whose data is JSON of the request
                                        headers that matter (authorization, cookie, ...)
  GET  /redirect?to=URL&code=302        a redirect to URL
  GET  /loop                            a redirect to itself, for ever
  GET  /gzip?mib=64                     gzip body that inflates to a ``mib`` MiB line
  GET  /ndjson?n=5                      application/x-ndjson records
  GET  /text                            text/plain with a multi-byte character split
                                        across chunks
  GET  /huge?mib=64&label=L             one ``data:`` line of ``mib`` MiB
  GET  /reconnect?per=3&total=9&retry=50   per events per connection, then a broken
                                        body; resumes after Last-Event-ID; 204 at the end;
                                        ``torn=1``: the break comes after the ``id:`` line
                                        of the next, never finished, event
  GET  /corpus?n=10000&seed=20261205&frag=97   the corpus stream in random fragments
"""

from __future__ import annotations

import asyncio
import contextlib
import gzip
import json
import random
import ssl as _ssl
import threading
import time
from collections import Counter
from typing import Any
from urllib.parse import parse_qs, urlsplit

TOKEN = "Bearer test-token"
SSE = "text/event-stream; charset=utf-8"


class StreamServer:
    def __init__(self, *, ssl: _ssl.SSLContext | None = None) -> None:
        self.ssl = ssl
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, name="stream-server")
        self.cond = threading.Condition()
        self.requests: Counter[str] = Counter()
        self.last_event_ids: list[tuple[float, str | None]] = []
        self.seen_headers: list[dict[str, str]] = []
        self.proxied: list[str] = []
        self.closed_at: dict[str, float] = {}  # connection label -> monotonic time
        self.port = 0
        self._server: asyncio.Server | None = None
        self._conn = 0

    # -- lifecycle
    def __enter__(self) -> StreamServer:
        self.thread.start()
        asyncio.run_coroutine_threadsafe(self._start(), self.loop).result(10)
        return self

    def __exit__(self, *exc: object) -> None:
        asyncio.run_coroutine_threadsafe(self._stop(), self.loop).result(10)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.loop.close()

    async def _start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0, ssl=self.ssl)
        self.port = self._server.sockets[0].getsockname()[1]

    async def _stop(self) -> None:
        assert self._server is not None
        self._server.close()
        for task in asyncio.all_tasks(self.loop):
            if task is not asyncio.current_task():
                task.cancel()
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._server.wait_closed(), 5)

    @property
    def origin(self) -> str:
        return f"{'https' if self.ssl else 'http'}://127.0.0.1:{self.port}"

    def url(self, path: str) -> str:
        return self.origin + path

    def count(self, key: str) -> int:
        with self.cond:
            return self.requests[key]

    def wait_closed(self, label: str, timeout: float = 10.0) -> float | None:
        """The monotonic time the server saw connection ``label`` end, or None."""
        with self.cond:
            self.cond.wait_for(lambda: label in self.closed_at, timeout)
            return self.closed_at.get(label)

    def wait_all_closed(self, timeout: float = 10.0) -> int:
        """Wait until every connection the server accepted has ended; returns how
        many are still open (0 on success)."""

        def still_open() -> int:
            return sum(f"c{i}" not in self.closed_at for i in range(1, self._conn + 1))

        with self.cond:
            self.cond.wait_for(lambda: still_open() == 0, timeout)
            return still_open()

    def _closed(self, label: str) -> None:
        with self.cond:
            self.closed_at.setdefault(label, time.monotonic())
            self.cond.notify_all()

    # -- HTTP plumbing
    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._conn += 1
        conn = f"c{self._conn}"
        try:
            head = await reader.readuntil(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            method, target, _ = lines[0].split(" ", 2)
            headers: dict[str, str] = {}
            for ln in lines[1:]:
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    headers[k.strip().lower()] = v.strip()
            body = b""
            if "content-length" in headers:
                body = await reader.readexactly(int(headers["content-length"]))
            u = urlsplit(target)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            with self.cond:
                self.requests[f"{method} {u.path}"] += 1
                self.seen_headers.append(headers)
                if u.scheme:
                    self.proxied.append(u.netloc)
            await self._route(method, u.path, q, headers, body, reader, writer, conn)
        except (ConnectionError, asyncio.IncompleteReadError, _ssl.SSLError):
            pass
        finally:
            self._closed(conn)
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()

    @staticmethod
    async def _start_response(
        writer: asyncio.StreamWriter,
        status: int,
        ctype: str,
        *,
        chunked: bool = True,
        length: int = 0,
        extra: str = "",
    ) -> None:
        reason = {200: "OK", 204: "No Content", 401: "Unauthorized"}.get(status, "Status")
        hdr = f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nConnection: close\r\n"
        hdr += "Transfer-Encoding: chunked\r\n" if chunked else f"Content-Length: {length}\r\n"
        writer.write(hdr.encode() + extra.encode() + b"Cache-Control: no-store\r\n\r\n")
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

    async def _wait_gone(self, reader: asyncio.StreamReader, label: str) -> None:
        """Wait for the client to go away: read() returns b"" on FIN, raises on RST."""
        with contextlib.suppress(ConnectionError, _ssl.SSLError):
            await reader.read(1)
        self._closed(label)

    async def _broken_end(self, writer: asyncio.StreamWriter) -> None:
        # FIN inside an unfinished chunk: the body breaks off mid-stream. Not an RST
        # (transport.abort()): on Windows an incoming RST discards the data the client
        # has not read yet, so the client would never see the events before it.
        writer.write(b"40\r\ndata: partial")  # the chunk header promises 64 bytes
        await writer.drain()
        writer.close()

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
        if path == "/sse":
            n, delay = int(q.get("n", 5)), int(q.get("delay_ms", 0)) / 1000
            await self._start_response(writer, 200, SSE)
            for k in range(n):
                await self._chunk(
                    writer, f"id: {k}\ndata: {q.get('tag', 'x')}:{method}:{k}\n\n".encode()
                )
                if delay:
                    await asyncio.sleep(delay)
            await self._end(writer)
        elif path == "/post-echo":
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, b"data: " + body.replace(b"\n", b" ") + b"\n\n")
            await self._end(writer)
        elif path == "/idle":
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, b"data: ready\n\n")
            await self._wait_gone(reader, q.get("label", conn))
        elif path == "/stall":
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, b"data: first\n\n")
            await asyncio.sleep(int(q.get("delay_ms", 500)) / 1000)
            with contextlib.suppress(ConnectionError):
                await self._chunk(writer, b"data: second\n\n")
                await self._end(writer)
        elif path == "/heartbeat":
            n, delay = int(q.get("n", 3)), int(q.get("delay_ms", 50)) / 1000
            await self._start_response(writer, 200, SSE)
            for _ in range(n):
                await self._chunk(writer, b": keep-alive\n")
                await asyncio.sleep(delay)
            await self._chunk(writer, b"data: done\n\n")
            await self._end(writer)
        elif path == "/abrupt":
            await self._start_response(writer, 200, SSE)
            for k in range(int(q.get("n", 2))):
                await self._chunk(writer, f"id: {k}\ndata: {k}\n\n".encode())
            await self._broken_end(writer)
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
        elif path == "/statuses":
            seq = [int(s) for s in q.get("seq", "").split(",") if s]
            with self.cond:
                n = self.requests["GET /statuses"] - 1
                self.last_event_ids.append((time.monotonic(), headers.get("last-event-id")))
            if n < len(seq):
                await self._start_response(writer, seq[n], "text/plain")
                await self._chunk(writer, b"try again")
                await self._end(writer)
                return
            total = int(q.get("total", 3))
            last = headers.get("last-event-id")
            start = int(last) + 1 if last is not None and last.isdigit() else 0
            if start >= total:
                await self._start_response(writer, 204, SSE, chunked=False)
                return
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, b"retry: 10\n")
            for k in range(start, total):
                await self._chunk(writer, f"id: {k}\ndata: s{k}\n\n".encode())
            await self._end(writer)
        elif path == "/huge":
            label = q.get("label", conn)
            await self._start_response(writer, 200, SSE)
            sent = 0
            try:
                await self._chunk(writer, b"data: ")
                for _ in range(int(q.get("mib", 64)) * 16):
                    await self._chunk(writer, b"a" * 65536)
                    sent += 65536
                await self._end(writer)
            except ConnectionError:
                pass
            with self.cond:
                self.requests[f"huge-sent {label}"] = sent
            self._closed(label)
        elif path == "/gzip":
            raw = b"data: " + b"a" * (int(q.get("mib", 64)) << 20) + b"\n\n"
            packed = gzip.compress(raw, compresslevel=9)
            await self._start_response(
                writer, 200, SSE, chunked=False, length=len(packed),
                extra="Content-Encoding: gzip\r\n",
            )  # fmt: skip
            with contextlib.suppress(ConnectionError):
                writer.write(packed)
                await writer.drain()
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
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, b"data: authorized\n\n")
            await self._end(writer)
        elif path == "/echo":
            keep = ("authorization", "cookie", "proxy-authorization", "accept-encoding", "x-test")
            seen = {k: headers[k] for k in keep if k in headers}
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, b"data: " + json.dumps(seen).encode() + b"\n\n")
            await self._end(writer)
        elif path == "/redirect":
            to, code = q.get("to", "/sse"), int(q.get("code", 302))
            await self._start_response(
                writer, code, "text/plain", chunked=False, length=0, extra=f"Location: {to}\r\n"
            )
        elif path == "/loop":
            await self._start_response(
                writer, 302, "text/plain", chunked=False, length=0, extra="Location: /loop\r\n"
            )
        elif path == "/ndjson":
            await self._start_response(writer, 200, "application/x-ndjson")
            for k in range(int(q.get("n", 5))):
                await self._chunk(writer, json.dumps({"k": k}).encode() + b"\n")
            await self._end(writer)
        elif path == "/text":
            await self._start_response(writer, 200, "text/plain; charset=utf-8")
            data = "größe €\n".encode()
            await self._chunk(writer, data[:3])  # "gr" + the first byte of "ö"
            await self._chunk(writer, data[3:])
            await self._end(writer)
        elif path == "/reconnect":
            per, total = int(q.get("per", 3)), int(q.get("total", 9))
            last = headers.get("last-event-id")
            with self.cond:
                self.last_event_ids.append((time.monotonic(), last))
            start = int(last) + 1 if last is not None and last.isdigit() else 0
            if start >= total:
                await self._start_response(writer, 204, SSE, chunked=False)
                return
            await self._start_response(writer, 200, SSE)
            await self._chunk(writer, f"retry: {q.get('retry', '50')}\n".encode())
            for k in range(start, min(start + per, total)):
                await self._chunk(writer, f"id: {k}\ndata: r{k}\n\n".encode())
            if q.get("torn") and start + per < total:
                # the next block starts (its id is read) but never completes
                await self._chunk(writer, f"id: {start + per}\n".encode())
            await self._broken_end(writer)  # a network error, not a clean end
        elif path == "/corpus":
            from tests.unit.streaming.corpus import make_sse_corpus

            data, _ = make_sse_corpus(int(q.get("n", 10000)), int(q.get("seed", 20261205)))
            rng = random.Random(int(q.get("frag_seed", 3)))
            frag = int(q.get("frag", 97))
            await self._start_response(writer, 200, SSE)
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


def demo() -> Any:  # pragma: no cover - manual use
    with StreamServer() as s:
        print("stream server on", s.url("/"))

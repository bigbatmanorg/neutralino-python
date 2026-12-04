"""Loopback HTTP server for net/updater tests (never contacts external hosts)."""

from __future__ import annotations

import base64
import contextlib
import json
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


@dataclass
class Route:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    # Trickle the body: ``chunk_size`` bytes, then sleep ``chunk_delay`` seconds.
    chunk_size: int = 0
    chunk_delay: float = 0.0


@dataclass
class Loopback:
    port: int
    routes: dict[str, Route]
    requests: list[dict[str, Any]]

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"


@contextlib.contextmanager
def loopback_server(
    routes: dict[str, Route] | None = None,
    dynamic: Callable[[dict[str, Any]], Route | None] | None = None,
) -> Iterator[Loopback]:
    table = dict(routes or {})
    seen: list[dict[str, Any]] = []

    class Handler(BaseHTTPRequestHandler):
        def _handle(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            req = {
                "method": self.command,
                "path": self.path,
                "headers": dict(self.headers),
                "body": body.decode("utf-8", "replace"),
            }
            seen.append(req)
            route = (dynamic(req) if dynamic else None) or table.get(self.path.split("?")[0])
            if route is None:
                route = Route(404, b"not found")
            self.send_response(route.status)
            for k, v in route.headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(route.body)))
            self.end_headers()
            if self.command == "HEAD":
                return
            if not route.chunk_size:
                self.wfile.write(route.body)
                return
            for i in range(0, len(route.body), route.chunk_size):
                try:
                    self.wfile.write(route.body[i : i + route.chunk_size])
                    self.wfile.flush()
                except OSError:  # the client gave up
                    return
                time.sleep(route.chunk_delay)

        do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = _handle

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Loopback(server.server_address[1], table, seen)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5)


def echo_route(req: dict[str, Any]) -> Route | None:
    if not req["path"].startswith("/echo"):
        return None
    payload = json.dumps(
        {
            "method": req["method"],
            "path": req["path"],
            "auth": req["headers"].get("Authorization"),
            "x": req["headers"].get("X-Test"),
            "ctype": req["headers"].get("Content-Type"),
            "body": req["body"],
        }
    ).encode()
    return Route(201, payload, {"Content-Type": "application/json", "Set-Cookie": "a=b"})


def basic(user: str, pw: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()

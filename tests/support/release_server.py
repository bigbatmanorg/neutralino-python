"""Local release servers for update tests (loopback only, no external network).

* :class:`FakeServer` - threaded HTTP(S) server with static routes, ETag/304,
  Range (206), redirects, custom handlers and a log of every request's headers.
* :func:`publish_github` - a fake GitHub REST API (``/repos/o/r/releases/...``)
  whose asset endpoint redirects to a separate storage server, optionally
  private (only ``Authorization: Bearer <token>`` sees it).
* :func:`self_signed_context` - a certificate for 127.0.0.1 made with the
  ``openssl`` binary (None if it is missing).
"""

from __future__ import annotations

import hashlib
import http.server
import json
import shutil
import ssl
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

Handler = Callable[["_Req"], None]


@dataclass
class Recorded:
    method: str
    path: str
    headers: dict[str, str]
    server: str


@dataclass
class Route:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)
    etag: str | None = None
    ranges: bool = True
    truncate_at: int | None = None  # send only this many bytes, then drop the connection
    handler: Handler | None = None


class _Req(http.server.BaseHTTPRequestHandler):
    server_ref: FakeServer
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        hdrs = {"Content-Length": str(len(body)), **(headers or {})}
        for k, v in hdrs.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_GET(self) -> None:
        srv = self.server_ref
        srv.requests.append(
            Recorded(
                self.command, self.path, {k.lower(): v for k, v in self.headers.items()}, srv.name
            )
        )
        route = srv.routes.get(self.path) or srv.routes.get(self.path.split("?", 1)[0])
        if route is None:
            self.send(404, b'{"message":"Not Found"}', {"Content-Type": "application/json"})
            return
        if route.handler is not None:
            route.handler(self)
            return
        body = route.body
        if route.etag and self.headers.get("If-None-Match") == route.etag:
            self.send(304, b"", {"ETag": route.etag})
            return
        headers = dict(route.headers)
        if route.etag:
            headers["ETag"] = route.etag
        status = route.status
        rng = self.headers.get("Range")
        if (
            rng
            and route.ranges
            and status == 200
            and rng.startswith("bytes=")
            and rng.endswith("-")
        ):
            start = int(rng[6:-1])
            if start < len(body):
                headers["Content-Range"] = f"bytes {start}-{len(body) - 1}/{len(body)}"
                body = body[start:]
                status = 206
        if route.truncate_at is not None and route.truncate_at < len(body):
            self.send_response(status)
            for k, v in {"Content-Length": str(len(body)), **headers}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body[: route.truncate_at])
            self.wfile.flush()
            self.close_connection = True
            return
        self.send(status, body, headers)


class FakeServer:
    def __init__(self, name: str = "server", *, tls: ssl.SSLContext | None = None) -> None:
        self.name = name
        self.routes: dict[str, Route] = {}
        self.requests: list[Recorded] = []
        handler = type("H", (_Req,), {"server_ref": self})
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.httpd.daemon_threads = True
        if tls is not None:
            self.httpd.socket = tls.wrap_socket(self.httpd.socket, server_side=True)
        scheme = "https" if tls else "http"
        self.url = f"{scheme}://127.0.0.1:{self.httpd.server_address[1]}"
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def __enter__(self) -> FakeServer:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def add(self, path: str, body: bytes | str | Any = b"", **kw: Any) -> Route:
        if isinstance(body, str):
            body = body.encode()
        elif not isinstance(body, bytes):
            body = json.dumps(body).encode()
            kw.setdefault("headers", {}).setdefault("Content-Type", "application/json")
        route = Route(body=body, **kw)
        self.routes[path] = route
        return route

    def redirect(self, path: str, location: str, status: int = 302) -> None:
        self.routes[path] = Route(status=status, headers={"Location": location})

    def handle(self, path: str, fn: Handler) -> None:
        self.routes[path] = Route(handler=fn)

    def publish_dir(self, directory: Path, prefix: str = "") -> None:
        for p in sorted(directory.iterdir()):
            if p.is_file():
                self.add(f"{prefix}/{p.name}", p.read_bytes())

    def headers_seen(self) -> list[dict[str, str]]:
        return [r.headers for r in self.requests]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def publish_github(
    api: FakeServer,
    storage: FakeServer,
    repo: str,
    tag: str,
    files: dict[str, bytes],
    *,
    token: str | None = None,
    prerelease: bool = False,
    extra_releases: list[dict[str, Any]] | None = None,
) -> None:
    """Serve ``files`` as the latest release ``tag`` of ``repo``.

    With ``token`` the repository is private: without ``Authorization: Bearer
    <token>`` every endpoint answers 404 (as GitHub does), a wrong token 401.
    """

    def allowed(req: _Req) -> bool:
        if token is None:
            return True
        auth = req.headers.get("Authorization")
        if auth is None:
            req.send(404, b'{"message":"Not Found"}')
            return False
        if auth != f"Bearer {token}":
            req.send(401, b'{"message":"Bad credentials"}')
            return False
        return True

    assets = []
    for i, (name, data) in enumerate(sorted(files.items()), start=1):
        asset_path = f"/repos/{repo}/releases/assets/{i}"
        assets.append({"id": i, "name": name, "url": api.url + asset_path, "size": len(data)})
        storage.add(f"/storage/{i}/{name}", data)

        def asset(req: _Req, i: int = i, name: str = name) -> None:
            if allowed(req):
                req.send(302, b"", {"Location": f"{storage.url}/storage/{i}/{name}?sig=abc"})

        api.handle(asset_path, asset)
    release = {"tag_name": tag, "draft": False, "prerelease": prerelease, "assets": assets}
    listing = [release, *(extra_releases or [])]

    def json_route(doc: Any, etag: str | None = None) -> Handler:
        body = json.dumps(doc).encode()

        def h(req: _Req) -> None:
            if not allowed(req):
                return
            if etag and req.headers.get("If-None-Match") == etag:
                req.send(304, b"", {"ETag": etag})
                return
            req.send(
                200, body, {"Content-Type": "application/json", **({"ETag": etag} if etag else {})}
            )

        return h

    api.handle(f"/repos/{repo}", json_route({"full_name": repo, "private": token is not None}))
    if not prerelease:
        api.handle(f"/repos/{repo}/releases/latest", json_route(release, etag=f'"{tag}"'))
    api.handle(f"/repos/{repo}/releases", json_route(listing))


def self_signed_context(directory: Path) -> tuple[ssl.SSLContext, ssl.SSLContext] | None:
    """(server context, client context trusting it) or None without openssl."""
    openssl = shutil.which("openssl")
    if openssl is None:
        return None
    key, cert = directory / "key.pem", directory / "cert.pem"
    r = subprocess.run(
        [openssl, "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1,DNS:localhost"],
        capture_output=True, timeout=60, check=False,
    )  # fmt: skip
    if r.returncode != 0:
        return None
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    client = ssl.create_default_context(cafile=str(cert))
    return server, client

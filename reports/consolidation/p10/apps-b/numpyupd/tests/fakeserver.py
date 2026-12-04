"""Loopback release server: a static release site plus a fake GitHub REST API.

Binds 127.0.0.1 port 0. Every request is recorded (method, path, headers) so tests can
assert what the updater sent, including the Authorization header.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class ReleaseServer:
    def __init__(self, site: Path, *, token: str | None = None, repo: str = "owner/app",
                 private: bool = False, storage: "ReleaseServer | None" = None):
        self.site = site
        self.token = token
        self.repo = repo
        self.private = private
        self.storage = storage  # where API asset downloads redirect (a different origin)
        self.requests: list[dict] = []
        self.releases: list[dict] = []  # GitHub view: [{"tag": ..., "dir": Path}]
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # quiet
                pass

            def do_GET(self):
                outer.requests.append({"method": "GET", "path": self.path,
                                       "headers": {k.lower(): v for k, v in self.headers.items()}})
                outer.handle(self)

            do_HEAD = do_GET

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(10)

    # -- helpers -----------------------------------------------------------------------------
    def authorized(self, h) -> bool | None:
        got = h.headers.get("Authorization")
        if got is None:
            return None
        return got == f"Bearer {self.token}"

    def send(self, h, code: int, body: bytes = b"", ctype="application/json", extra=None):
        h.send_response(code)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Length", str(len(body)))
        for k, v in (extra or {}).items():
            h.send_header(k, v)
        h.end_headers()
        if h.command != "HEAD":
            h.wfile.write(body)

    def send_file(self, h, path: Path):
        if not path.is_file():
            return self.send(h, 404, b'{"message": "Not Found"}')
        self.send(h, 200, path.read_bytes(), "application/octet-stream")

    def handle(self, h):
        path = h.path.split("?")[0]
        if path.startswith("/site/"):
            return self.send_file(h, self.site / path[len("/site/"):])
        if path.startswith("/storage/"):  # the "storage host" asset downloads redirect to
            return self.send_file(h, self.site / path[len("/storage/"):])
        if path.startswith(f"/repos/{self.repo}/"):
            return self.github(h, path[len(f"/repos/{self.repo}/"):])
        return self.send(h, 404, b'{"message": "Not Found"}')

    def github(self, h, rest: str):
        auth = self.authorized(h)
        if auth is False:
            return self.send(h, 401, b'{"message": "Bad credentials"}')
        if self.private and auth is None:
            # GitHub answers 404 for private repositories without credentials
            return self.send(h, 404, b'{"message": "Not Found"}')
        if rest == "releases/latest":
            if not self.releases:
                return self.send(h, 404, b'{"message": "Not Found"}')
            return self.send(h, 200, json.dumps(self.release_json(self.releases[-1])).encode())
        if rest == "releases" or rest.startswith("releases?"):
            return self.send(h, 200, json.dumps([self.release_json(r) for r in reversed(self.releases)]).encode())
        if rest.startswith("releases/tags/"):
            tag = rest[len("releases/tags/"):]
            for r in self.releases:
                if r["tag"] == tag:
                    return self.send(h, 200, json.dumps(self.release_json(r)).encode())
            return self.send(h, 404, b'{"message": "Not Found"}')
        if rest.startswith("releases/assets/"):
            # API asset download: 302 to the storage origin (which must never see the token)
            name = rest[len("releases/assets/"):]
            target = (self.storage or self).base + "/storage/" + name
            return self.send(h, 302, b"", extra={"Location": target})
        return self.send(h, 404, b'{"message": "Not Found"}')

    def release_json(self, r: dict) -> dict:
        assets = []
        for i, f in enumerate(sorted(r["dir"].iterdir())):
            rel = f"{r['dir'].name}/{f.name}"
            assets.append({
                "id": i + 1, "name": f.name, "size": f.stat().st_size, "state": "uploaded",
                "url": f"{self.base}/repos/{self.repo}/releases/assets/{rel}",
                "browser_download_url": f"{(self.storage or self).base}/storage/{rel}",
                "content_type": "application/octet-stream",
            })
        return {"tag_name": r["tag"], "name": r["tag"], "draft": False, "prerelease": False,
                "assets": assets}

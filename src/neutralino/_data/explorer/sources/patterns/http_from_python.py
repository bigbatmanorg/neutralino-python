"""HTTP from Python: the page asks, Python calls the API and adds the secret.

Run: uv run python examples/patterns/http_from_python.py

The page never talks to the service: no CORS, no key in the page. A form (or
``backend.invoke("quote", {symbol})``) calls the exposed function ``quote``;
Python validates the input, adds the ``Authorization`` header and sends the
request through the runtime (``app.native.net.get``) with a hard timeout, then
returns only the fields the page needs. Failures come back as ``RpcError``
with a stable code (``UPSTREAM_TIMEOUT``, ``UPSTREAM_ERROR`` with the HTTP
status, ``BAD_SYMBOL``); the secret and the raw upstream body never leave Python.

For safety the demo service is ``QuoteServer``, a tiny HTTP server the example
starts itself on 127.0.0.1 with a free port: nothing else is contacted.
"""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from neutralino import NativeError, RpcError, ui

ROUTES = ["net.request"]
TIMEOUT_MS = 400
SYMBOL = re.compile(r"[A-Z]{1,6}")


class QuoteServer:
    """A local demo API: ``/quote?symbol=X`` needs ``Authorization: Bearer <secret>``.
    ``SLOW`` answers after 2 s, ``FAIL`` with HTTP 500."""

    def __init__(self, secret: str) -> None:
        self.secret = secret
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                url = urlsplit(self.path)
                symbol = parse_qs(url.query).get("symbol", [""])[0]
                authorized = self.headers.get("Authorization") == f"Bearer {outer.secret}"
                outer.requests.append({"path": self.path, "authorized": authorized})
                if symbol == "SLOW":
                    time.sleep(2)
                if not authorized:
                    status, body = 401, {"error": "unauthorized"}
                elif symbol == "FAIL":
                    status, body = 500, {"error": "internal", "trace": "never show this"}
                else:
                    status, body = (
                        200,
                        {"symbol": symbol, "price": 100 + sum(map(ord, symbol)) % 50},
                    )
                data = json.dumps(body).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:  # the caller gave up (timeout)
                    pass

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def start(self) -> QuoteServer:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def build(
    app: ui.AsyncApplication, server: QuoteServer, api_key: str | None = None
) -> dict[str, Any]:
    key = api_key or server.secret  # lives in this closure only, never in a component

    @app.expose()
    async def quote(symbol: str) -> dict[str, Any]:
        """Page-callable: ``backend.invoke('quote', {symbol: 'ACME'})``."""
        if not isinstance(symbol, str) or not SYMBOL.fullmatch(symbol):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise RpcError("BAD_SYMBOL", "a symbol is 1 to 6 capital letters")
        try:
            reply = await app.native.net.get(
                f"{server.base_url}/quote",
                params={"symbol": symbol},
                headers={"Authorization": f"Bearer {key}"},
                timeout_ms=TIMEOUT_MS,
            )
        except NativeError as err:  # no answer in time, connection refused, ...
            raise RpcError("UPSTREAM_TIMEOUT", "the service did not answer in time") from err
        if reply["status"] != 200:
            raise RpcError(
                "UPSTREAM_ERROR",
                f"the service answered {reply['status']}",
                {"status": reply["status"]},
            )
        data = json.loads(reply["body"])
        return {"symbol": data["symbol"], "price": data["price"]}  # only what the page needs

    async def submit(ev: ui.SubmitEvent) -> None:
        try:
            answer = await quote(str(ev.values["symbol"]))
        except RpcError as err:
            result.update(text=f"{err.code}: {err.message}")
        else:
            result.update(text=f"{answer['symbol']} costs {answer['price']}")

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Quotes", order=3)
        with ui.Form(on_submit=submit) as form:
            symbol = ui.TextInput(name="symbol", label="Symbol", required=True)
            button = ui.Button("Get quote", type="submit")
        result = ui.Text("enter a symbol, e.g. ACME (SLOW and FAIL show the error paths)")
    return {"form": form, "symbol": symbol, "button": button, "result": result, "quote": quote}


async def main() -> None:
    server = QuoteServer(secrets.token_urlsafe(16)).start()
    app = ui.AsyncApplication(
        title="HTTP from Python", width=480, height=300, profile="custom", native_allow_list=ROUTES
    )
    build(app, server)
    try:
        await app.run()
    finally:
        server.stop()


if __name__ == "__main__":
    import asyncio

    asyncio.run(main())

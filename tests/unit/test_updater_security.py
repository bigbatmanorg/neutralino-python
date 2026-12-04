"""Updater integrity and robustness (independent audit A05, A08, A09, A10).

Everything runs against a loopback HTTP server and a fake native host whose
filesystem routes act on a temporary directory. Connections to anything but
loopback are refused by an autouse fixture, so no test touches the network.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging
import os
import socket
import threading
import time
import urllib.request
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.api import _custom
from neutralino.api.updater import UpdaterApi
from neutralino.errors import ConnectionLostError, NativeError
from neutralino.types import UNSET, Limits
from tests.support import sdk_bundle_bytes

SDK_BUNDLE = sdk_bundle_bytes()

APP_ID = "org.x"
NEW = SDK_BUNDLE + b"\x00\xff" * 14000  # ~48 KiB, several write frames below
OLD = b"OLD-BUNDLE"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ------------------------------------------------------------------ no network
@pytest.fixture(autouse=True)
def _loopback_only(monkeypatch: pytest.MonkeyPatch) -> None:
    real = socket.create_connection

    def guarded(address: Any, *args: Any, **kwargs: Any) -> socket.socket:
        if address[0] not in {"127.0.0.1", "::1", "localhost"}:
            raise OSError(f"test: connection to non-loopback host {address[0]!r} blocked")
        return real(address, *args, **kwargs)

    monkeypatch.setattr(socket, "create_connection", guarded)


# ------------------------------------------------------------- raw HTTP server
Handler = Callable[[str, socket.socket], None]


def ok_head(length: int | None, extra: str = "") -> bytes:
    cl = f"Content-Length: {length}\r\n" if length is not None else ""
    return f"HTTP/1.1 200 OK\r\n{cl}{extra}Connection: close\r\n\r\n".encode()


def body(data: bytes) -> Handler:
    def h(path: str, conn: socket.socket) -> None:
        conn.sendall(ok_head(len(data)) + data)

    return h


def redirect(location: str) -> Handler:
    def h(path: str, conn: socket.socket) -> None:
        conn.sendall(
            f"HTTP/1.1 302 Found\r\nLocation: {location}\r\nContent-Length: 0\r\n"
            "Connection: close\r\n\r\n".encode()
        )

    return h


class Server:
    def __init__(self) -> None:
        self.routes: dict[str, Handler] = {}
        self.requests: list[str] = []
        self.closed = threading.Event()  # set when a handler saw the peer go away
        self._srv = socket.socket()
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(16)
        self.port = self._srv.getsockname()[1]
        self._threads: list[threading.Thread] = []
        self._stop = threading.Event()

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def _conn(self, conn: socket.socket) -> None:
        with conn:
            head = b""
            while b"\r\n\r\n" not in head:
                piece = conn.recv(65536)
                if not piece:
                    return
                head += piece
            path = head.split(b" ")[1].decode()
            self.requests.append(path)
            handler = self.routes.get(path)
            try:
                if handler is None:
                    conn.sendall(b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n")
                else:
                    handler(path, conn)
            except OSError:
                self.closed.set()

    def serve(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except OSError:
                return
            t = threading.Thread(target=self._conn, args=(conn,), daemon=True)
            t.start()
            self._threads.append(t)

    def close(self) -> None:
        self._stop.set()
        with contextlib.suppress(OSError):
            self._srv.shutdown(socket.SHUT_RDWR)
        self._srv.close()


@pytest.fixture
def server() -> Iterator[Server]:
    srv = Server()
    t = threading.Thread(target=srv.serve, daemon=True)
    t.start()
    try:
        yield srv
    finally:
        srv.close()
        t.join(5)


# ------------------------------------------------------- fake native host
class FsHost:
    """Stands in for AsyncClient; filesystem routes act on real local paths."""

    def __init__(self, tmp: Path, version: str | None = "1.0.0") -> None:
        self.calls: list[tuple[str, Any]] = []
        self.limits = Limits(max_message_bytes=16 * 1024)  # forces several frames
        self.app_path: str | None = None
        root = tmp / "instance"
        root.mkdir(parents=True, exist_ok=True)
        cfg: dict[str, Any] = {"applicationId": APP_ID}
        if version is not None:
            cfg["version"] = version
        (root / "neutralino.config.json").write_text(json.dumps(cfg))
        self.runtime_argv: list[str] | None = [
            "/bin/neutralino",
            f"--path={root}",
            "--res-mode=directory",
        ]
        self.block: dict[str, asyncio.Event] = {}  # method -> released when set
        self.entered: dict[str, asyncio.Event] = {}
        self.fail: dict[str, BaseException] = {}
        self.first_write = threading.Event()

    async def invoke_native(self, method: str, data: Any = UNSET, *, timeout: Any = None) -> Any:
        self.calls.append((method, data))
        self.entered.setdefault(method, asyncio.Event()).set()
        if method in self.block:
            await self.block[method].wait()
        if method in self.fail:
            raise self.fail[method]
        if method == "filesystem.writeBinaryFile":
            Path(data["path"]).write_bytes(base64.b64decode(data["data"]))
            self.first_write.set()
        elif method == "filesystem.appendBinaryFile":
            with open(data["path"], "ab") as f:
                f.write(base64.b64decode(data["data"]))
        elif method == "filesystem.move":
            os.replace(data["source"], data["destination"])
        elif method == "filesystem.remove":
            with contextlib.suppress(FileNotFoundError):
                os.remove(data["path"])
        elif method == "app.getConfig":
            return {"applicationId": APP_ID}
        return None

    def methods(self) -> list[str]:
        return [m for m, _ in self.calls]


def bundle_dir(tmp: Path) -> Path:
    d = tmp / "build"
    d.mkdir(exist_ok=True)
    (d / "app.neu").write_bytes(OLD)
    return d


def leftovers(d: Path) -> list[str]:
    return sorted(p.name for p in d.iterdir() if p.name != "app.neu")


def manifest(
    srv: Server, *, version: str = "2.0.0", digest: str | None = None, **extra: Any
) -> None:
    m: dict[str, Any] = {
        "applicationId": APP_ID,
        "version": version,
        "resourcesURL": srv.url("/r.neu"),
        **extra,
    }
    if digest is not None:
        m["resourcesSHA256"] = digest
    srv.routes["/m.json"] = body(json.dumps(m).encode())


async def checked(host: FsHost, srv: Server) -> UpdaterApi:
    up = UpdaterApi(host)  # type: ignore[arg-type]
    await up.check_for_updates(srv.url("/m.json"), timeout=5)
    return up


# ======================================================================= A05
def test_install_routes_include_remove() -> None:
    assert "filesystem.remove" in _custom.INSTALL_ROUTES


async def test_plain_http_manifest_to_a_remote_host_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetched: list[str] = []

    def fake(url: str, limit: int, timeout: float) -> bytes:
        fetched.append(url)
        return json.dumps(
            {"applicationId": APP_ID, "version": "2", "resourcesURL": "https://h/r.neu"}
        ).encode()

    monkeypatch.setattr(_custom, "_fetch", fake)
    up = UpdaterApi(FsHost(tmp_path))  # type: ignore[arg-type]
    with pytest.raises(NativeError) as ei:
        await up.check_for_updates("http://updates.example.test/m.json")
    assert ei.value.code == "NE_UP_CUPDERR"
    assert fetched == []
    # https is accepted (the fetch itself is faked: no network).
    m = await up.check_for_updates("https://updates.example.test/m.json")
    assert m["resourcesURL"] == "https://h/r.neu"


@pytest.mark.parametrize(
    "url",
    [
        "http://updates.example.test/r.neu",
        "ftp://127.0.0.1/r.neu",
        "file:///etc/passwd",
        "r.neu",
        "https:///r.neu",
    ],
)
async def test_insecure_resources_url_is_an_invalid_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str
) -> None:
    raw = json.dumps({"applicationId": APP_ID, "version": "2", "resourcesURL": url}).encode()
    monkeypatch.setattr(_custom, "_fetch", lambda u, limit, timeout: raw)
    up = UpdaterApi(FsHost(tmp_path))  # type: ignore[arg-type]
    with pytest.raises(NativeError) as ei:
        await up.check_for_updates("https://h/m.json")
    assert ei.value.code == "NE_UP_CUPDMER"
    assert up._snapshot is None


@pytest.mark.parametrize(
    "url,ok",
    [
        ("https://example.test/x", True),
        ("http://127.0.0.1:8/x", True),
        ("http://[::1]:8/x", True),
        ("http://localhost/x", True),
        ("http://LOCALHOST/x", True),
        ("http://127.0.0.2/x", True),
        ("http://example.test/x", False),
        ("http://127.0.0.1.example.test/x", False),
        ("http://10.0.0.1/x", False),
        ("ftp://example.test/x", False),
        ("data:,x", False),
    ],
)
def test_url_policy(url: str, ok: bool) -> None:
    if ok:
        _custom._check_url(url)
    else:
        with pytest.raises(ValueError):
            _custom._check_url(url)


def test_redirect_from_https_to_plain_http_is_refused() -> None:
    handler = _custom._SafeRedirect()
    req = urllib.request.Request("https://example.test/m.json")
    for target in ("http://127.0.0.1/m.json", "http://example.test/m.json", "file:///x"):
        with pytest.raises(ValueError):
            handler.redirect_request(req, None, 302, "Found", {}, target)  # type: ignore[arg-type]
    assert handler.redirect_request(req, None, 302, "Found", {}, "https://cdn.test/m") is not None  # type: ignore[arg-type]


async def test_redirect_from_loopback_to_remote_http_is_refused(
    tmp_path: Path, server: Server
) -> None:
    server.routes["/m.json"] = redirect("http://updates.example.test/m.json")
    with pytest.raises(ValueError, match="https"):
        await asyncio.to_thread(_custom._fetch, server.url("/m.json"), 4096, 5)
    up = UpdaterApi(FsHost(tmp_path))  # type: ignore[arg-type]
    with pytest.raises(NativeError) as ei:
        await up.check_for_updates(server.url("/m.json"), timeout=5)
    assert ei.value.code == "NE_UP_CUPDERR"


async def test_loopback_redirect_and_verified_install(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/m0.json"] = redirect(server.url("/m.json"))
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW).upper())  # hex case does not matter
    host = FsHost(tmp_path)
    up = UpdaterApi(host)  # type: ignore[arg-type]
    m: dict[str, Any] = dict(await up.check_for_updates(server.url("/m0.json"), timeout=5))
    assert m["resourcesSHA256"] == sha(NEW).upper()  # returned as published
    await up.install(app_path=d / "app.neu", timeout=5)
    assert (d / "app.neu").read_bytes() == NEW
    assert leftovers(d) == []
    frames = [d_ for m_, d_ in host.calls if "Binary" in m_]
    assert len(frames) > 1


async def test_wrong_digest_is_refused_and_bundle_kept(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(b"something else"))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    assert ei.value.code == "NE_UP_UPDINER"
    assert "SHA-256" in ei.value.details["cause"]
    assert "filesystem.move" not in host.methods()
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


async def test_missing_digest_is_refused_before_download(
    tmp_path: Path, server: Server, caplog: pytest.LogCaptureFixture
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server)
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    assert ei.value.code == "NE_UP_UPDINER"
    assert "allow_unverified" in ei.value.details["cause"]
    assert "/r.neu" not in server.requests
    assert host.calls == []
    # The explicit, clearly named opt-in installs and warns.
    with caplog.at_level(logging.WARNING, logger="neutralino.updater"):
        await up.install(app_path=d / "app.neu", timeout=5, allow_unverified=True)
    assert (d / "app.neu").read_bytes() == NEW
    assert any("without integrity verification" in r.getMessage() for r in caplog.records)


async def test_caller_digest_is_used_and_must_match_the_manifest(
    tmp_path: Path, server: Server
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server)
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError):
        await up.install(app_path=d / "app.neu", sha256="zz", timeout=5)
    await up.install(app_path=d / "app.neu", sha256=sha(NEW), timeout=5)
    assert (d / "app.neu").read_bytes() == NEW
    # A manifest digest that disagrees with the caller's is refused.
    manifest(server, digest=sha(NEW))
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", sha256=sha(b"other"), timeout=5)
    assert "does not match" in ei.value.details["cause"]


@pytest.mark.parametrize(
    "payload",
    [
        ok_head(4096) + b"N" * 1000,  # truncated (connection closed early)
        ok_head(None, "Transfer-Encoding: chunked\r\n") + b"1000\r\n" + b"N" * 100,
        ok_head(0),  # empty
        b"GARBAGE\r\n\r\n",  # corrupt response
    ],
    ids=["truncated", "truncated-chunked", "empty", "corrupt"],
)
async def test_broken_payload_never_replaces_the_bundle(
    tmp_path: Path, server: Server, payload: bytes
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = lambda p, c: c.sendall(payload)
    manifest(server)
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        # Digest of what was sent: only the transfer error can stop it.
        await up.install(app_path=d / "app.neu", sha256=sha(b""), timeout=5)
    assert ei.value.code == "NE_UP_UPDINER"
    assert "filesystem.move" not in host.methods()
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


async def test_corrupt_payload_with_published_digest_is_refused(
    tmp_path: Path, server: Server
) -> None:
    d = bundle_dir(tmp_path)
    corrupt = bytearray(NEW)
    corrupt[1000] ^= 0xFF
    server.routes["/r.neu"] = body(bytes(corrupt))
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError):
        await up.install(app_path=d / "app.neu", timeout=5)
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


@pytest.mark.parametrize(
    "payload,why",
    [
        (b"a correctly hashed file that is not a bundle", "not a resources.neu"),
        ("unsafe-token", "tokenSecurity"),
        ("foreign", "SDK backend"),
    ],
)
async def test_hashed_but_unusable_bundle_is_refused(
    tmp_path: Path, server: Server, payload: Any, why: str
) -> None:
    """Independent audit A03/A05: the runtime loads the downloaded bundle's packed
    config as is, so it must pass the launch checks before it replaces anything."""
    if isinstance(payload, str):
        payload = (
            Path(__file__).parents[1] / "fixtures" / "bundles" / f"{payload}.neu"
        ).read_bytes()
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(payload)
    manifest(server, digest=sha(payload))
    host = FsHost(tmp_path)
    host.extension_id = "org.neutralinopython.backend"
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    assert why in str(ei.value.__cause__)
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


# ======================================================================= A09
@pytest.mark.parametrize(
    "fields",
    [
        {"version": 123},
        {"version": ""},
        {"version": ["2"]},
        {"resourcesURL": True},
        {"resourcesURL": ""},
        {"applicationId": [APP_ID]},
        {"applicationId": None},
        {"resourcesSHA256": "abc"},
        {"resourcesSHA256": "g" * 64},
        {"resourcesSHA256": 12},
        {"resourcesSHA256": None},
    ],
)
async def test_manifest_fields_are_strictly_typed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fields: dict[str, Any]
) -> None:
    m = {"applicationId": APP_ID, "version": "2", "resourcesURL": "https://h/r.neu", **fields}
    monkeypatch.setattr(_custom, "_fetch", lambda u, limit, timeout: json.dumps(m).encode())
    up = UpdaterApi(FsHost(tmp_path))  # type: ignore[arg-type]
    with pytest.raises(NativeError) as ei:
        await up.check_for_updates("https://h/m.json")
    assert ei.value.code == "NE_UP_CUPDMER"


async def test_wrong_application_id_is_refused(tmp_path: Path, server: Server) -> None:
    server.routes["/m.json"] = body(
        json.dumps(
            {"applicationId": "org.other", "version": "2", "resourcesURL": server.url("/r")}
        ).encode()
    )
    with pytest.raises(NativeError) as ei:
        await UpdaterApi(FsHost(tmp_path)).check_for_updates(server.url("/m.json"))  # type: ignore[arg-type]
    assert ei.value.code == "NE_UP_CUPDMER"


async def test_malformed_manifest_json_is_a_fetch_error(tmp_path: Path, server: Server) -> None:
    server.routes["/m.json"] = body(b'{"applicationId": ')
    with pytest.raises(NativeError) as ei:
        await UpdaterApi(FsHost(tmp_path)).check_for_updates(server.url("/m.json"))  # type: ignore[arg-type]
    assert ei.value.code == "NE_UP_CUPDERR"


async def test_returned_manifest_is_a_copy(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW), notes={"lines": ["a"]})
    host = FsHost(tmp_path)
    up = UpdaterApi(host)  # type: ignore[arg-type]
    m: dict[str, Any] = dict(await up.check_for_updates(server.url("/m.json"), timeout=5))
    assert m["notes"] == {"lines": ["a"]}  # extra keys are kept for the caller
    m["resourcesURL"] = "http://127.0.0.1:1/evil.neu"
    m["resourcesSHA256"] = sha(b"evil")
    m["notes"]["lines"].append("b")
    await up.install(app_path=d / "app.neu", timeout=5)
    assert (d / "app.neu").read_bytes() == NEW
    assert server.requests[-1] == "/r.neu"


async def test_extra_manifest_keys_never_influence_install(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW), app_path=str(tmp_path / "elsewhere.neu"), sha256="0" * 64)
    host = FsHost(tmp_path)
    up = await checked(host, server)
    await up.install(app_path=d / "app.neu", timeout=5)
    assert (d / "app.neu").read_bytes() == NEW
    assert not (tmp_path / "elsewhere.neu").exists()


async def test_failed_check_invalidates_the_previous_manifest(
    tmp_path: Path, server: Server
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError):
        await up.check_for_updates(server.url("/missing.json"), timeout=5)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    assert ei.value.code == "NE_UP_UPDNOUF"
    assert (d / "app.neu").read_bytes() == OLD


async def test_concurrent_checks_keep_the_latest_started(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gate = threading.Event()

    def fake(url: str, limit: int, timeout: float) -> bytes:
        if "slow" in url:
            gate.wait(5)
        return json.dumps(
            {"applicationId": APP_ID, "version": "2", "resourcesURL": f"https://h/{url[-6:]}"}
        ).encode()

    monkeypatch.setattr(_custom, "_fetch", fake)
    up = UpdaterApi(FsHost(tmp_path))  # type: ignore[arg-type]
    slow = asyncio.create_task(up.check_for_updates("https://h/slow.j"))
    await asyncio.sleep(0.05)
    await up.check_for_updates("https://h/fast.j")
    gate.set()
    await slow  # finished last, but started first: must not replace the newer result
    assert up._snapshot is not None
    assert up._snapshot.resources_url == "https://h/fast.j"


@pytest.mark.parametrize(
    "running,offered,ok",
    [
        ("1.0.0", "2.0.0", True),
        ("1.0.0", "1.0.1", True),
        ("1.9", "1.10", True),
        ("1.0.0", "1.0.0", False),
        ("1.0", "1.0.0", False),
        ("1.0.0", "0.9.9", False),
        ("1.0.0", "1.1.0-beta", False),
        ("1.0.0", "v2", False),
        ("dev", "2.0.0", False),
        (None, "2.0.0", False),
    ],
)
async def test_version_policy(
    tmp_path: Path, server: Server, running: str | None, offered: str, ok: bool
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, version=offered, digest=sha(NEW))
    host = FsHost(tmp_path, version=running)
    up = await checked(host, server)
    if ok:
        await up.install(app_path=d / "app.neu", timeout=5)
    else:
        with pytest.raises(NativeError) as ei:
            await up.install(app_path=d / "app.neu", timeout=5)
        assert ei.value.code == "NE_UP_UPDINER"
        assert "allow_downgrade" in ei.value.details["cause"]
        assert host.calls == [] and "/r.neu" not in server.requests
        await up.install(app_path=d / "app.neu", timeout=5, allow_downgrade=True)
    assert (d / "app.neu").read_bytes() == NEW


def test_version_comparison() -> None:
    v = _custom._parse_version
    assert v("1.2.3") == (1, 2, 3)
    assert v("1.0") is not None and v("x") is None and v("") is None and v("1..2") is None
    assert v(" 1.0") is None and v("1.0.0.0.0.0.0.0.0.0.0") is None


# ======================================================================= A10
async def test_download_streams_to_the_temp_file(
    tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server holds back the rest of the body until the first native write:
    an implementation that reads the whole body first would hang here."""
    d = bundle_dir(tmp_path)
    host = FsHost(tmp_path)
    first, rest = NEW[:20000], NEW[20000:]

    def h(path: str, conn: socket.socket) -> None:
        conn.sendall(ok_head(len(NEW)) + first)
        assert host.first_write.wait(5), "no write before the body completed"
        conn.sendall(rest)

    server.routes["/r.neu"] = h
    manifest(server, digest=sha(NEW))
    up = await checked(host, server)
    await up.install(app_path=d / "app.neu", timeout=5)
    assert (d / "app.neu").read_bytes() == NEW
    sizes = [len(base64.b64decode(x["data"])) for m, x in host.calls if "Binary" in m]
    assert max(sizes) <= _custom._write_chunk(host.limits.max_message_bytes, str(d / "app.neu.x"))


async def test_oversize_stream_is_stopped(
    tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_custom, "MAX_RESOURCES_BYTES", 30000)
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = lambda p, c: c.sendall(ok_head(None) + NEW)  # no length
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    assert "too large" in ei.value.details["cause"]
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


async def test_slow_trickle_cannot_extend_the_deadline(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    stop = threading.Event()

    def trickle(path: str, conn: socket.socket) -> None:
        conn.sendall(ok_head(100_000))
        while not stop.is_set():
            conn.sendall(b"x")  # always faster than the per-read timeout
            time.sleep(0.02)

    server.routes["/r.neu"] = trickle
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    started = time.monotonic()
    try:
        with pytest.raises(NativeError) as ei:
            await up.install(app_path=d / "app.neu", timeout=5, deadline=0.5)
    finally:
        stop.set()
    assert time.monotonic() - started < 3
    assert "deadline" in ei.value.details["cause"]
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


# ======================================================================= A08
async def test_cancel_during_download_writes_nothing_and_closes(
    tmp_path: Path, server: Server
) -> None:
    d = bundle_dir(tmp_path)
    sent = threading.Event()
    release = threading.Event()

    def stall(path: str, conn: socket.socket) -> None:
        conn.sendall(ok_head(len(NEW)) + NEW[:10])
        sent.set()
        release.wait(5)
        for _ in range(500):  # the client is gone: sending fails soon
            conn.sendall(b"x" * 1024)
            time.sleep(0.01)

    server.routes["/r.neu"] = stall
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    task = asyncio.create_task(up.install(app_path=d / "app.neu", timeout=5))
    assert await asyncio.to_thread(sent.wait, 5)
    await asyncio.sleep(0.1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert host.calls == []
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []
    # The worker closed the response at its next step: the server sees the peer gone.
    assert await asyncio.to_thread(server.closed.wait, 5)
    # The target is free again.
    server.routes["/r.neu"] = body(NEW)
    await up.install(app_path=d / "app.neu", timeout=5)
    assert (d / "app.neu").read_bytes() == NEW


@pytest.mark.parametrize("phase", ["filesystem.appendBinaryFile", "filesystem.move"])
async def test_cancel_during_write_removes_the_temp_file(
    tmp_path: Path, server: Server, phase: str
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    host.block[phase] = asyncio.Event()  # never released
    up = await checked(host, server)
    task = asyncio.create_task(up.install(app_path=d / "app.neu", timeout=5))
    await asyncio.wait_for(host.entered.setdefault(phase, asyncio.Event()).wait(), 5)
    assert leftovers(d)  # the temp file exists now
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    temps = {x["path"] for m, x in host.calls if m == "filesystem.writeBinaryFile"}
    assert ("filesystem.remove", {"path": temps.pop()}) in host.calls
    assert (d / "app.neu").read_bytes() == OLD
    assert leftovers(d) == []


async def test_lost_connection_cleanup_is_bounded(
    tmp_path: Path, server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_custom, "_CLEANUP_TIMEOUT", 0.2)
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    lost = ConnectionLostError("connection lost")
    host.fail["filesystem.appendBinaryFile"] = lost
    host.block["filesystem.remove"] = asyncio.Event()  # never answers
    up = await checked(host, server)
    started = time.monotonic()
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    assert time.monotonic() - started < 2
    assert ei.value.code == "NE_UP_UPDINER" and ei.value.__cause__ is lost
    assert host.methods()[-1] == "filesystem.remove"
    assert (d / "app.neu").read_bytes() == OLD


async def test_temp_files_are_unique_per_install(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    up = await checked(host, server)
    await up.install(app_path=d / "app.neu", timeout=5)
    await up.install(app_path=d / "app.neu", timeout=5)
    temps = [x["path"] for m, x in host.calls if m == "filesystem.writeBinaryFile"]
    assert len(set(temps)) == 2
    for t in temps:
        assert Path(t).parent == d and t != str(d / "app.neu.download")


async def test_concurrent_installs_to_one_bundle_do_not_interleave(
    tmp_path: Path, server: Server
) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW))
    # Two windows/sessions: separate clients, same bundle file.
    h1, h2 = FsHost(tmp_path / "a"), FsHost(tmp_path / "b")
    h1.block["filesystem.move"] = asyncio.Event()
    up1, up2 = await checked(h1, server), await checked(h2, server)
    t1 = asyncio.create_task(up1.install(app_path=d / "app.neu", timeout=5))
    await asyncio.wait_for(h1.entered.setdefault("filesystem.move", asyncio.Event()).wait(), 5)
    with pytest.raises(NativeError) as ei:
        await up2.install(app_path=str(d) + "/./app.neu", timeout=5)
    assert ei.value.code == "NE_UP_UPDINER"
    assert "in progress" in ei.value.details["cause"]
    assert h2.calls == []
    h1.block["filesystem.move"].set()
    await t1
    assert (d / "app.neu").read_bytes() == NEW
    assert leftovers(d) == []
    await up2.install(app_path=d / "app.neu", timeout=5)  # free again afterwards


async def test_native_permission_error_names_all_routes(tmp_path: Path, server: Server) -> None:
    d = bundle_dir(tmp_path)
    server.routes["/r.neu"] = body(NEW)
    manifest(server, digest=sha(NEW))
    host = FsHost(tmp_path)
    host.fail["filesystem.move"] = NativeError(
        "NE_RT_NATPRME", "Missing permission", method="filesystem.move"
    )
    up = await checked(host, server)
    with pytest.raises(NativeError) as ei:
        await up.install(app_path=d / "app.neu", timeout=5)
    for route in _custom.INSTALL_ROUTES:
        assert route in ei.value.message
    assert leftovers(d) == []

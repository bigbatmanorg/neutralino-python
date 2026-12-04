"""An update flow over the real updater API, against a release this example serves itself.

Run: uv run python examples/patterns/updater.py

The page shows the running version, a "Check for updates" button, a progress bar and
"Install". Everything goes through ``app.native.updater``: ``check_for_updates``
fetches and validates the manifest (application id, version, ``resourcesURL``,
``resourcesSHA256``), ``install`` streams the download, verifies its SHA-256 and the
bundle's packed config, and only then moves it over the target. The progress bar
follows the bytes the release server has delivered while ``install`` runs.

Nothing real is touched or contacted:

* ``ReleaseServer`` is a small HTTP server the example starts on 127.0.0.1 (port 0)
  that serves a manifest and a generated ``resources.neu`` bundle, slowly enough
  for the progress to be visible;
* the install target is ``installed/app.neu`` inside a temporary directory, an
  isolated copy: the running application is never replaced (``install(app_path=...)``).

The "Serve a tampered release" switch makes the manifest announce a wrong hash, so
the download is rejected and the copy stays as it was.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import struct
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from neutralino import NativeError, ui
from neutralino.config import bundle_config

ROUTES = [
    "filesystem.writeBinaryFile",
    "filesystem.appendBinaryFile",
    "filesystem.move",
    "filesystem.remove",
]
APP_ID = "neutralino_updater_demo"
RUNNING_VERSION = "1.0.0"
NEW_VERSION = "2.0.0"
CHUNK = 32 * 1024


def app_options() -> dict[str, Any]:
    """What the application needs: an id the manifest names, its version, the exact routes."""
    return {
        "app_id": APP_ID,
        "config": {"version": RUNNING_VERSION},
        "profile": "custom",
        "native_allow_list": ROUTES,
    }


def pack(files: dict[str, bytes]) -> bytes:
    """A ``resources.neu`` archive (asar layout: a JSON file tree, then the file data)."""
    tree: dict[str, Any] = {}
    data = bytearray()
    for name, blob in files.items():
        tree[name] = {"size": len(blob), "offset": str(len(data))}
        data += blob
    header = json.dumps({"files": tree}, separators=(",", ":")).encode()
    padded = header + b"\0" * (-len(header) % 4)
    prefix = struct.pack("<4I", 4, len(padded) + 8, len(padded) + 4, len(header))
    return prefix + padded + bytes(data)


def make_bundle(extension_id: str, version: str, payload_bytes: int) -> bytes:
    config = bundle_config(
        {"applicationId": APP_ID, "version": version, "defaultMode": "window", "url": "/"},
        extension_id,
        native_allow_list=["events.broadcast"],
    )
    payload = hashlib.sha256(version.encode()).digest() * (payload_bytes // 32)
    return pack({"neutralino.config.json": json.dumps(config).encode(), "payload.bin": payload})


class ReleaseServer:
    """``/manifest.json`` and ``/app.neu`` of a pretend release, on a free loopback port."""

    def __init__(self, extension_id: str, payload_bytes: int = 640 * 1024) -> None:
        self.bundle = make_bundle(extension_id, NEW_VERSION, payload_bytes)
        self.sha256 = hashlib.sha256(self.bundle).hexdigest()
        self.tampered = False
        self.served = 0  # bytes of the bundle delivered so far (this download)
        self.downloads = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                if self.path == "/manifest.json":
                    body = json.dumps(outer.manifest()).encode()
                    self._send(body, "application/json")
                elif self.path == "/app.neu":
                    outer.served, outer.downloads = 0, outer.downloads + 1
                    self._send(outer.bundle, "application/octet-stream", throttle=True)
                else:
                    self.send_error(404)

            def _send(self, body: bytes, kind: str, *, throttle: bool = False) -> None:
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", kind)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    for i in range(0, len(body), CHUNK):
                        self.wfile.write(body[i : i + CHUNK])
                        if throttle:
                            outer.served += len(body[i : i + CHUNK])
                            time.sleep(0.015)  # slow enough for the progress bar to show
                except OSError:  # the client stopped reading
                    pass

            def log_message(self, format: str, *args: Any) -> None:
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def manifest(self) -> dict[str, Any]:
        digest = "0" * 64 if self.tampered else self.sha256
        return {
            "applicationId": APP_ID,
            "version": NEW_VERSION,
            "resourcesURL": f"{self.url}/app.neu",
            "resourcesSHA256": digest,
        }

    def start(self) -> ReleaseServer:
        self.thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)


def build(
    app: ui.AsyncApplication, server: ReleaseServer, workdir: Path | None = None
) -> dict[str, Any]:
    workdir = workdir or Path(tempfile.mkdtemp(prefix="neutralino-updater-"))
    target = workdir / "installed" / "app.neu"  # the isolated copy that install() replaces
    target.parent.mkdir(parents=True, exist_ok=True)
    old_bundle = make_bundle(app.native.extension_id, RUNNING_VERSION, 4096)
    target.write_bytes(old_bundle)
    progress_log: list[float] = []
    checks = [0]

    async def check(ev: ui.Event) -> None:
        install_button.update(disabled=True)
        status.update(text="checking...")
        checks[0] += 1
        try:
            manifest = await app.native.updater.check_for_updates(f"{server.url}/manifest.json")
        except NativeError as err:
            status.update(text=f"check failed: {err.code}")
            return
        status.update(text=f"version {manifest['version']} is available (checked {checks[0]}x)")
        install_button.update(disabled=False)

    async def install(ev: ui.Event) -> None:
        install_button.update(disabled=True)
        status.update(text="downloading...")
        server.served = 0  # the bar follows this download, not the last one
        set_progress(0)
        poll = asyncio.ensure_future(follow())
        try:
            await app.native.updater.install(app_path=target)
        except NativeError as err:
            why = err.details.get("cause") or err.details.get("cause_code") or err.message
            status.update(text=f"rejected: {why}")
            set_progress(0)
            return
        finally:
            poll.cancel()
            await asyncio.gather(poll, return_exceptions=True)
        set_progress(100)
        status.update(text=f"installed {NEW_VERSION} into {target.name} (a copy)")

    def set_progress(value: float) -> None:
        progress_log.append(value)
        bar.update(value=value)

    async def follow() -> None:
        while True:
            set_progress(round(100 * min(server.served, len(server.bundle)) / len(server.bundle)))
            await asyncio.sleep(0.02)

    def tamper(ev: ui.ChangeEvent[bool]) -> None:
        server.tampered = bool(ev.value)

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Updates", order=3)
        ui.Text(f"Running version {RUNNING_VERSION}")
        status = ui.Text("not checked yet")
        bar = ui.Progress(value=0, size="lg", animated=True)
        with ui.Group():
            check_button = ui.Button("Check for updates", on_click=check)
            install_button = ui.Button("Install into a copy", on_click=install, disabled=True)
        tampered = ui.Switch(label="Serve a tampered release (wrong hash)", on_change=tamper)
    return {
        "server": server, "target": target, "old_bundle": old_bundle, "status": status,
        "bar": bar, "check": check_button, "install": install_button, "tampered": tampered,
        "progress_log": progress_log,
    }  # fmt: skip


async def main() -> None:
    app = ui.AsyncApplication(title="Updates", width=520, height=320, **app_options())
    server = ReleaseServer(app.native.extension_id).start()
    build(app, server)
    try:
        await app.run()
    finally:
        server.stop()


if __name__ == "__main__":
    asyncio.run(main())

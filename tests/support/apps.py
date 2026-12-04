"""Helpers for native API tests: a connected AsyncClient on a disposable runtime."""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import struct
import subprocess
import zlib
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.client import AsyncClient
from tests.support import native

ECHO_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>native tests</title>
<script src="/neutralino.js"></script></head>
<body><input id="field" autofocus>
<script>
Neutralino.init();
Neutralino.events.on('testAppBroadcast', (e) =>
  Neutralino.events.broadcast('pageSawAppBroadcast', e.detail));
document.addEventListener('keydown', (e) =>
  Neutralino.events.broadcast('pageKey', {key: e.key, code: e.code}));
document.addEventListener('mousemove', (e) =>
  Neutralino.events.broadcast('pageMouse', {x: e.screenX, y: e.screenY}));
</script></body></html>"""


def tiny_png(width: int = 2, height: int = 2) -> bytes:
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


@contextlib.asynccontextmanager
async def connected(
    sb: native.Sandbox,
    *,
    mode: str = "window",
    config: dict[str, Any] | None = None,
    index_html: str | None = ECHO_PAGE,
    extra_files: dict[str, str | bytes] | None = None,
    stdin: int | None = None,
    wait_window: bool = True,
    extension_id: str = native.EXT_ID,
) -> AsyncIterator[tuple[native.RuntimeInstance, AsyncClient]]:
    files = {
        "resources/icon.png": tiny_png(),
        "resources/data/a.txt": "resource ✓\n",
        "resources/data/sub/b.bin": b"\x00\x01\x02\xff",
    }
    files.update(extra_files or {})
    async with native.runtime(
        sb,
        mode=mode,
        config=config,
        index_html=index_html,
        extra_files=files,
        stdin=stdin,
        extension_id=extension_id,
    ) as rt:
        client = await AsyncClient.connect(rt.credentials(), window_ready=(mode != "window"))
        try:
            if mode == "window" and wait_window:
                await client.wait_window_ready(20)
            yield rt, client
        finally:
            await client.close()


def x11_tools_available() -> bool:
    return shutil.which("xwininfo") is not None and shutil.which("xprop") is not None


def _x11_env(display: str) -> dict[str, str]:
    # Only the private Xvfb display: never the developer's session.
    return {"DISPLAY": display, "PATH": os.environ.get("PATH", "/usr/bin:/bin")}


def x11_window_ids(display: str, title: str) -> list[str]:
    """Ids of the windows named exactly ``title`` on ``display`` (xwininfo)."""
    out = subprocess.run(
        ["xwininfo", "-root", "-tree"],
        env=_x11_env(display),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    ).stdout
    pat = re.compile(r"^\s*(0x[0-9a-fA-F]+) " + re.escape(f'"{title}"'))
    return [m.group(1) for line in out.splitlines() if (m := pat.match(line))]


def x11_property(display: str, wid: str, name: str) -> str:
    """``xprop -id wid name`` output on ``display``."""
    return subprocess.run(
        ["xprop", "-id", wid, name],
        env=_x11_env(display),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    ).stdout


NEU_PACKAGE = "@neutralinojs/neu@" + native.LOCK["build_tools"]["neu"]["version"]


def build_bundle(project: Path) -> Path:
    """Pack ``project`` (neutralino.config.json + cli.resourcesPath) into a genuine
    resources.neu with the pinned official ``neu`` from the local npm cache.

    Strictly offline (``npx --offline`` and npm_config_offline): nothing is
    downloaded. Skips the calling test with the reason when npx or the cached
    package is unavailable; the SDK never writes the archive format itself.
    """
    npx = shutil.which("npx")
    if npx is None:
        pytest.skip(f"BLOCKED: npx not installed; cannot pack resources.neu with {NEU_PACKAGE}")
    env = dict(os.environ, npm_config_offline="true", npm_config_update_notifier="false")
    r = subprocess.run(
        [npx, "--offline", "--yes", NEU_PACKAGE, "build"],
        cwd=project,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    produced = sorted((project / "dist").rglob("resources.neu"))
    if r.returncode != 0 or not produced:
        pytest.skip(
            f"BLOCKED: {NEU_PACKAGE} not usable offline from the npm cache "
            f"(exit {r.returncode}): {(r.stdout + r.stderr)[-300:]}"
        )
    return produced[0]

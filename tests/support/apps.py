"""Helpers for native API tests: a connected AsyncClient on a disposable runtime."""

from __future__ import annotations

import asyncio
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

from neutralino._icon import pad_png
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
        # Padded to 4096 bytes: the pinned runtime ignores smaller icon files
        # on Linux (spec 24 I4), and the raw client API passes paths as given.
        "resources/icon.png": pad_png(tiny_png()),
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


def x11_icon_property(display: str, wid: str) -> str:
    """``_NET_WM_ICON`` of ``wid`` as plain cardinals."""
    return subprocess.run(
        # -len: xprop reads only 250000 bytes of a property by default.
        ["xprop", "-id", wid, "-len", "16777216", "-f", "_NET_WM_ICON", "32c", "_NET_WM_ICON"],
        env=_x11_env(display),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    ).stdout


def x11_icon_sizes(text: str) -> list[tuple[int, int]]:
    """The (width, height) of each image in ``xprop -f _NET_WM_ICON 32c``
    output: a flat list of width, height, then width x height pixels, per
    image. (xprop's default art format prints nothing for large icons.)"""
    head, _, body = text.partition("=")
    if "_NET_WM_ICON" not in head or "not found" in text:
        return []
    values = [int(v) for v in re.findall(r"\d+", body)]
    sizes: list[tuple[int, int]] = []
    pos = 0
    while pos + 2 <= len(values):
        w, h = values[pos], values[pos + 1]
        if w == 0 or h == 0 or pos + 2 + w * h > len(values):
            break
        sizes.append((w, h))
        pos += 2 + w * h
    return sizes


def x11_icon_center_pixel(text: str) -> int | None:
    """The ARGB cardinal at the centre of the first image of ``xprop -f
    _NET_WM_ICON 32c`` output (None when there is no image)."""
    sizes = x11_icon_sizes(text)
    if not sizes:
        return None
    w, h = sizes[0]
    values = [int(v) for v in re.findall(r"\d+", text.partition("=")[2])]
    return values[2 + (h // 2) * w + w // 2]


async def wait_x11_icon(
    display: str,
    title: str,
    timeout: float = 5.0,
    want: list[tuple[int, int]] | None = None,
) -> list[tuple[int, int]]:
    """Icon sizes of the toplevel named ``title`` once _NET_WM_ICON is set,
    or [] when it is not set within ``timeout`` seconds. With ``want``, wait
    until the sizes are exactly that (an icon changed after the window
    started with another one) and return the last sizes seen."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    seen: list[tuple[int, int]] = []
    while True:
        for wid in await asyncio.to_thread(x11_window_ids, display, title):
            prop = await asyncio.to_thread(x11_icon_property, display, wid)
            if sizes := x11_icon_sizes(prop):
                if want is None or sizes == want:
                    return sizes
                seen = sizes
        if loop.time() > deadline:
            return seen
        await asyncio.sleep(0.05)


async def wait_x11_class(display: str, title: str, timeout: float = 5.0) -> str:
    """WM_CLASS of the toplevel named ``title`` ("" when there is none in time)."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        for wid in await asyncio.to_thread(x11_window_ids, display, title):
            prop = await asyncio.to_thread(x11_property, display, wid, "WM_CLASS")
            if "=" in prop:
                return prop.split("=", 1)[1].strip()
        if loop.time() > deadline:
            return ""
        await asyncio.sleep(0.05)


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

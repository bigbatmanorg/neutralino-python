"""Clipboard image (``clipboard.writeImage`` and ``clipboard.readImage``).

Run: uv run python examples/native/image.py

"Write gradient" generates a small RGBA gradient in Python and puts it on the
system clipboard (``clipboard.writeImage``); "Read image" reads whatever image
the clipboard holds (``clipboard.readImage``, converted to RGBA), encodes it as
a PNG with the standard library and shows it in the page as a data URI. The
clipboard is shared with every other program, so writing is off until "Allow
overwriting my clipboard" is switched on, and reading an image copied from
another program works as well.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import base64
import struct
import zlib
from pathlib import Path

from neutralino import NativeError, ui
from neutralino.api.types import ClipboardImageInput

ROUTES = ["clipboard.writeImage", "clipboard.readImage"]
SIZE = 16


def gradient_bgra(size: int = SIZE) -> bytes:
    """``size`` x ``size`` pixels, red grows to the right, green downwards, blue fixed."""
    out = bytearray()
    for y in range(size):
        for x in range(size):
            out += bytes((128, y * 255 // (size - 1), x * 255 // (size - 1), 255))  # B G R A
    return bytes(out)


def png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    """A PNG (8-bit RGBA) built with ``zlib`` and ``struct``."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + rgba[y * width * 4 : (y + 1) * width * 4] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Clipboard image", order=3)
        allow = ui.Switch(label="Allow overwriting my clipboard", checked=False)
        status = ui.Text("ready")
        preview = ui.Image(alt="clipboard image", w=96, h=96)

        async def write(ev: ui.Event) -> None:
            if allow.checked is not True:
                status.update(text="writing is off: switch on 'Allow overwriting my clipboard'")
                return
            image: ClipboardImageInput = {
                "width": SIZE,
                "height": SIZE,
                "bpp": 32,
                "bpr": SIZE * 4,
                "redMask": 0xFF0000,
                "greenMask": 0xFF00,
                "blueMask": 0xFF,
                "alphaMask": 0xFF000000,
                "redShift": 16,
                "greenShift": 8,
                "blueShift": 0,
                "alphaShift": 24,
                "data": gradient_bgra(),
            }
            try:
                await app.native.clipboard.write_image(image)
            except NativeError as err:
                status.update(text=f"write failed: {err.code}")
                return
            status.update(text=f"wrote a {SIZE}x{SIZE} image")

        async def read(ev: ui.Event) -> None:
            try:
                image = await app.native.clipboard.read_image("rgba")
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")
                return
            if image is None:
                status.update(text="the clipboard holds no image")
                return
            png = png_rgba(image["width"], image["height"], image["data"])
            preview.update(src="data:image/png;base64," + base64.b64encode(png).decode())
            status.update(text=f"read a {image['width']}x{image['height']} image")

        with ui.Group(gap="xs"):
            write_b = ui.Button("Write gradient", on_click=write)
            read_b = ui.Button("Read image", on_click=read, variant="light")
    return {"allow": allow, "status": status, "preview": preview, "write": write_b, "read": read_b}


def main() -> None:
    app = ui.AsyncApplication(
        title="Clipboard image", width=420, height=380, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

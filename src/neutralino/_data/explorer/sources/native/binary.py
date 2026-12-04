"""Binary files through the runtime: write, append and read bytes exactly.

Run: uv run python examples/native/binary.py

Writes the bytes 0..255 and a small PNG generated with the standard library
into a sandbox directory the example creates, appends to the first file, reads
both back with ``filesystem.readBinaryFile`` and compares them with what was
written (byte fidelity). The PNG is also shown in the page as a data URI.

``ROUTES`` is the exact native allow list this example needs.
"""

from __future__ import annotations

import asyncio
import base64
import struct
import tempfile
import zlib
from pathlib import Path

from neutralino import NativeError, ui

ROUTES = [
    "filesystem.writeBinaryFile",
    "filesystem.readBinaryFile",
    "filesystem.appendBinaryFile",
]
ALL_BYTES = bytes(range(256))
TAIL = b"\x00\xff\x00\xff"


def make_png(width: int = 16, height: int = 16) -> bytes:
    """A gradient PNG (8-bit RGB) built with ``zlib`` and ``struct``."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(
        b"\x00"
        + b"".join(
            bytes((x * 255 // (width - 1), y * 255 // (height - 1), 128)) for x in range(width)
        )
        for y in range(height)
    )
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def build(
    app: ui.AsyncApplication, root: Path | None = None, route: str = "/"
) -> dict[str, ui.Component]:
    root = root or Path(tempfile.mkdtemp(prefix="neutralino-binary-"))
    expected = bytearray()

    with app.page(route), ui.Stack(gap="xs"):
        ui.Title("Binary files", order=3)
        ui.Text(f"Sandbox: {root}", size="xs", dimmed=True)
        status = ui.Text("ready")
        preview = ui.Image(alt="generated PNG", w=64, h=64)

        async def write_bytes(ev: ui.Event) -> None:
            try:
                await app.native.filesystem.write_binary_file(root / "bytes.bin", ALL_BYTES)
            except NativeError as err:
                status.update(text=f"write failed: {err.code}")
                return
            expected[:] = ALL_BYTES
            status.update(text="wrote 256 bytes")

        async def append_bytes(ev: ui.Event) -> None:
            try:
                await app.native.filesystem.append_binary_file(root / "bytes.bin", TAIL)
            except NativeError as err:
                status.update(text=f"append failed: {err.code}")
                return
            expected.extend(TAIL)
            status.update(text=f"appended {len(TAIL)} bytes")

        async def read_back(ev: ui.Event) -> None:
            try:
                got = await app.native.filesystem.read_binary_file(root / "bytes.bin")
            except NativeError as err:
                status.update(text=f"read failed: {err.code}")
                return
            status.update(text=f"read {len(got)} bytes, identical: {got == bytes(expected)}")

        async def png(ev: ui.Event) -> None:
            data = make_png()
            try:
                await app.native.filesystem.write_binary_file(root / "gradient.png", data)
                got = await app.native.filesystem.read_binary_file(root / "gradient.png")
            except NativeError as err:
                status.update(text=f"png failed: {err.code}")
                return
            preview.update(src="data:image/png;base64," + base64.b64encode(got).decode())
            status.update(text=f"png {len(got)} bytes, identical: {got == data}")

        with ui.Group(gap="xs"):
            write_b = ui.Button("Write 0..255", on_click=write_bytes)
            append_b = ui.Button("Append 4 bytes", on_click=append_bytes, variant="light")
            read_b = ui.Button("Read back", on_click=read_back, variant="light")
            png_b = ui.Button("Write PNG and show", on_click=png, variant="default")
    return {
        "status": status, "preview": preview, "write": write_b, "append": append_b,
        "read": read_b, "png": png_b,
    }  # fmt: skip


def main() -> None:
    app = ui.AsyncApplication(
        title="Binary files", width=520, height=420, profile="custom", native_allow_list=ROUTES
    )
    build(app)
    asyncio.run(app.run())


if __name__ == "__main__":
    main()

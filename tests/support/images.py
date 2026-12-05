"""Small PNG fixtures built in code (no binary files in the repository)."""

from __future__ import annotations

import struct
import zlib


def png_chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def make_png(width: int, height: int | None = None, rgba: bytes = b"\x10\x20\x30\xff") -> bytes:
    """A flat RGBA PNG of width x height pixels (small after compression)."""
    height = width if height is None else height
    raw = b"".join(b"\0" + rgba * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
        + png_chunk(b"IDAT", zlib.compress(raw, 9))
        + png_chunk(b"IEND", b"")
    )

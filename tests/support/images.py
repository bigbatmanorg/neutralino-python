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


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c


def encode_png(
    width: int,
    height: int,
    samples: bytes,
    *,
    ctype: int = 6,
    depth: int = 8,
    filters: tuple[int, ...] = (0, 1, 2, 3, 4),
    extra: bytes = b"",
) -> bytes:
    """A PNG of already packed scanlines ``samples`` (``height`` rows, no
    filter bytes); row y uses ``filters[y % len(filters)]``. ``extra`` is
    inserted before IDAT (PLTE, tRNS chunks)."""
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[ctype]
    bits = channels * depth
    row_bytes = (width * bits + 7) // 8
    bpp = max(1, bits // 8)
    raw = bytearray()
    prev = bytes(row_bytes)
    for y in range(height):
        cur = samples[y * row_bytes : (y + 1) * row_bytes]
        f = filters[y % len(filters)]
        out = bytearray()
        for i, x in enumerate(cur):
            a = cur[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            pred = (0, a, b, (a + b) >> 1, _paeth(a, b, c))[f] if f <= 4 else 0
            out.append((x - pred) & 0xFF)
        raw += bytes((f,)) + out
        prev = cur
    return (
        b"\x89PNG\r\n\x1a\n"
        + png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, ctype, 0, 0, 0))
        + extra
        + png_chunk(b"IDAT", zlib.compress(bytes(raw)))
        + png_chunk(b"IEND", b"")
    )

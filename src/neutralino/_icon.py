"""Application icons: PNG checks, the runtime size workaround and the
generated default icon (spec 24). Standard library only.

* :func:`png_size` reads width and height from a PNG's ``IHDR`` without
  decoding the image.
* :func:`pad_png` works around the pinned runtime on Linux, which ignores
  icon files under 4096 bytes: ``window.setIcon`` feeds the bytes to a
  gdk-pixbuf loader that keeps the first 4096 bytes to sniff the format and
  is never closed (spec 24 I4, probed 2026-12-05). One ancillary ``tEXt``
  chunk before ``IDAT`` brings a small PNG to 4096 bytes; the image is
  unchanged.
* :func:`check_app_icon` validates a declared app icon: a square PNG of
  256 to 1024 pixels, at most 4 MiB.
* :func:`generate_icon` draws the default icon: a rounded square with a
  vertical gradient (hue chosen from the app id) and a white monogram of the
  app name's first letter or digit. Deterministic for the same inputs.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import os
import struct
import unicodedata
import zlib
from collections.abc import Iterable, Sequence
from pathlib import Path

from .errors import ValidationError

__all__ = [
    "APP_ICON_MAX",
    "APP_ICON_MIN",
    "GENERATOR_VERSION",
    "ICON_MAX_BYTES",
    "RUNTIME_MIN_BYTES",
    "check_app_icon",
    "generate_icon",
    "monogram",
    "pad_png",
    "png_size",
]

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
ICON_MAX_BYTES = 4 * 1024 * 1024
RUNTIME_MIN_BYTES = 4096
APP_ICON_MIN = 256
APP_ICON_MAX = 1024
GENERATOR_VERSION = 1


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png_size(data: bytes, where: str = "icon") -> tuple[int, int]:
    """(width, height) from the PNG signature and ``IHDR`` chunk."""
    if not data.startswith(PNG_SIGNATURE):
        raise ValidationError(f"{where} is not a PNG file")
    if len(data) < 33 or data[12:16] != b"IHDR":
        raise ValidationError(f"{where} is not a valid PNG file (no IHDR chunk)")
    width, height = struct.unpack(">II", data[16:24])
    if width == 0 or height == 0:
        raise ValidationError(f"{where} is not a valid PNG file (empty image)")
    return width, height


def _first_idat(data: bytes) -> int:
    pos = len(PNG_SIGNATURE)
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos : pos + 4])
        if data[pos + 4 : pos + 8] == b"IDAT":
            return pos
        pos += 12 + length
    raise ValidationError("icon is not a valid PNG file (no IDAT chunk)")


def pad_png(data: bytes, size: int = RUNTIME_MIN_BYTES) -> bytes:
    """``data`` unchanged when it has at least ``size`` bytes; otherwise the
    same image with one ``tEXt`` chunk inserted before the first ``IDAT`` so
    the file has exactly ``size`` bytes."""
    if len(data) >= size:
        return data
    png_size(data)
    at = _first_idat(data)
    key = b"Comment\0"
    fill = size - len(data) - 12 - len(key)
    if fill < 0:  # a PNG this close to the limit gets a minimal chunk
        fill = 0
    return data[:at] + _chunk(b"tEXt", key + b" " * fill) + data[at:]


def check_app_icon(path: str | os.PathLike[str]) -> bytes:
    """The bytes of a declared app icon, checked: a regular file, at most
    4 MiB, a square PNG of APP_ICON_MIN to APP_ICON_MAX pixels."""
    p = Path(path)
    if "://" in os.fspath(path):
        raise ValidationError(f"app icon {path} must be a local file, not a URL")
    try:
        st = p.stat()
    except OSError:
        raise ValidationError(f"app icon {p} does not exist") from None
    if not p.is_file():
        raise ValidationError(f"app icon {p} is not a regular file")
    if not 0 < st.st_size <= ICON_MAX_BYTES:
        raise ValidationError(f"app icon {p} must be 1 byte to {ICON_MAX_BYTES} bytes")
    data = p.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise ValidationError(f"app icon {p} must be a PNG file")
    w, h = png_size(data, f"app icon {p}")
    if w != h:
        raise ValidationError(f"app icon {p} must be square (it is {w} x {h} pixels)")
    if not APP_ICON_MIN <= w <= APP_ICON_MAX:
        raise ValidationError(
            f"app icon {p} must be {APP_ICON_MIN} to {APP_ICON_MAX} pixels wide "
            f"(it is {w} x {h}); 512 x 512 is a good size"
        )
    return data


# ------------------------------------------------------------- the generator
# Gradient pairs (top, bottom); white text has at least 3:1 contrast on the
# bottom colour of each (large text, WCAG 2.2 1.4.3).
_PALETTE: tuple[tuple[tuple[int, int, int], tuple[int, int, int]], ...] = (
    ((0x63, 0x66, 0xF1), (0x43, 0x38, 0xCA)),  # indigo
    ((0x3B, 0x82, 0xF6), (0x1D, 0x4E, 0xD8)),  # blue
    ((0x0E, 0xA5, 0xE9), (0x03, 0x69, 0xA1)),  # sky
    ((0x14, 0xB8, 0xA6), (0x0F, 0x76, 0x6E)),  # teal
    ((0x10, 0xB9, 0x81), (0x04, 0x78, 0x57)),  # emerald
    ((0x84, 0xCC, 0x16), (0x3F, 0x62, 0x12)),  # lime
    ((0xF9, 0x73, 0x16), (0xC2, 0x41, 0x0C)),  # orange
    ((0xEF, 0x44, 0x44), (0xB9, 0x1C, 0x1C)),  # red
    ((0xF4, 0x3F, 0x5E), (0xBE, 0x12, 0x3C)),  # rose
    ((0xEC, 0x48, 0x99), (0xBE, 0x18, 0x5D)),  # pink
    ((0xA8, 0x55, 0xF7), (0x7E, 0x22, 0xCE)),  # purple
    ((0x64, 0x74, 0x8B), (0x33, 0x41, 0x55)),  # slate
)

Point = tuple[float, float]
Stroke = list[Point]


def _arc(
    cx: float, cy: float, rx: float, ry: float, a0: float, a1: float, step: float = 6.0
) -> Stroke:
    """Points on an elliptical arc from angle a0 to a1 (degrees, maths
    orientation: 0 = right, 90 = up; y grows downwards in glyph space)."""
    n = max(2, math.ceil(abs(a1 - a0) / step))
    return [
        (
            cx + rx * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
            cy - ry * math.sin(math.radians(a0 + (a1 - a0) * i / n)),
        )
        for i in range(n + 1)
    ]


def _glyph(ch: str) -> tuple[float, list[Stroke]]:
    """(advance width, strokes) of ``ch`` in a box whose cap height is 1."""
    w = 0.72
    m = 0.5 * w
    g: dict[str, tuple[float, list[Stroke]]] = {
        "A": (w, [[(0, 1), (m, 0), (w, 1)], [(0.17 * w, 0.66), (0.83 * w, 0.66)]]),
        "B": (
            w,
            [
                [(0, 0), (0, 1)],
                [(0, 0), (0.5 * w, 0), *_arc(0.5 * w, 0.24, 0.24, 0.24, 90, -90), (0, 0.48)],
                [(0, 0.48), (0.55 * w, 0.48), *_arc(0.55 * w, 0.74, 0.26, 0.26, 90, -90), (0, 1)],
            ],
        ),
        "C": (w, [_arc(m, 0.5, m, 0.5, 42, 318)]),
        "D": (
            w,
            [
                [(0, 0), (0, 1)],
                [(0, 0), (0.3 * w, 0), *_arc(0.3 * w, 0.5, 0.7 * w, 0.5, 90, -90), (0, 1)],
            ],
        ),
        "E": (0.62, [[(0.62, 0), (0, 0), (0, 1), (0.62, 1)], [(0, 0.5), (0.52, 0.5)]]),
        "F": (0.6, [[(0.6, 0), (0, 0), (0, 1)], [(0, 0.5), (0.5, 0.5)]]),
        "G": (w, [[*_arc(m, 0.5, m, 0.5, 42, 360), (0.55 * w, 0.5)]]),
        "H": (w, [[(0, 0), (0, 1)], [(w, 0), (w, 1)], [(0, 0.5), (w, 0.5)]]),
        "I": (0.0, [[(0, 0), (0, 1)]]),
        "J": (0.55, [[(0.55, 0), (0.55, 0.72), *_arc(0.275, 0.72, 0.275, 0.28, 0, -180)]]),
        "K": (0.66, [[(0, 0), (0, 1)], [(0.66, 0), (0, 0.62)], [(0.22, 0.45), (0.66, 1)]]),
        "L": (0.58, [[(0, 0), (0, 1), (0.58, 1)]]),
        "M": (0.86, [[(0, 1), (0, 0), (0.43, 0.68), (0.86, 0), (0.86, 1)]]),
        "N": (w, [[(0, 1), (0, 0), (w, 1), (w, 0)]]),
        "O": (0.86, [_arc(0.43, 0.5, 0.43, 0.5, 0, 360)]),
        "P": (
            0.64,
            [[(0, 1), (0, 0), (0.36, 0), *_arc(0.36, 0.27, 0.27, 0.27, 90, -90), (0, 0.54)]],
        ),
        "Q": (0.86, [_arc(0.43, 0.5, 0.43, 0.5, 0, 360), [(0.56, 0.72), (0.9, 1.06)]]),
        "R": (
            0.66,
            [
                [(0, 1), (0, 0), (0.37, 0), *_arc(0.37, 0.27, 0.27, 0.27, 90, -90), (0, 0.54)],
                [(0.33, 0.54), (0.66, 1)],
            ],
        ),
        "S": (
            0.62,
            [[*_arc(0.31, 0.26, 0.29, 0.26, 25, 270), *_arc(0.31, 0.76, 0.31, 0.24, 90, -155)]],
        ),
        "T": (w, [[(0, 0), (w, 0)], [(m, 0), (m, 1)]]),
        "U": (w, [[(0, 0), (0, 0.62), *_arc(m, 0.62, m, 0.38, 180, 360), (w, 0)]]),
        "V": (0.78, [[(0, 0), (0.39, 1), (0.78, 0)]]),
        "W": (1.0, [[(0, 0), (0.24, 1), (0.5, 0.3), (0.76, 1), (1.0, 0)]]),
        "X": (w, [[(0, 0), (w, 1)], [(w, 0), (0, 1)]]),
        "Y": (0.76, [[(0, 0), (0.38, 0.5), (0.76, 0)], [(0.38, 0.5), (0.38, 1)]]),
        "Z": (0.66, [[(0, 0), (0.66, 0), (0, 1), (0.66, 1)]]),
        "0": (0.66, [_arc(0.33, 0.5, 0.33, 0.5, 0, 360)]),
        "1": (0.42, [[(0, 0.2), (0.36, 0), (0.36, 1)]]),
        "2": (0.64, [[*_arc(0.32, 0.29, 0.31, 0.29, 160, -35), (0, 1), (0.64, 1)]]),
        "3": (
            0.62,
            [[*_arc(0.3, 0.25, 0.29, 0.25, 150, -90), *_arc(0.3, 0.74, 0.32, 0.26, 90, -155)]],
        ),
        "4": (0.7, [[(0.52, 1), (0.52, 0), (0, 0.7), (0.7, 0.7)]]),
        "5": (
            0.62,
            [[(0.6, 0), (0.06, 0), (0.02, 0.46), *_arc(0.3, 0.68, 0.32, 0.32, 135, -150)]],
        ),
        "6": (
            0.64,
            [[*_arc(0.64, 0.68, 0.64, 0.68, 100, 180)], _arc(0.32, 0.68, 0.32, 0.32, 0, 360)],
        ),
        "7": (0.62, [[(0, 0), (0.62, 0), (0.2, 1)]]),
        "8": (
            0.64,
            [_arc(0.32, 0.25, 0.27, 0.25, 0, 360), _arc(0.32, 0.73, 0.32, 0.27, 0, 360)],
        ),
        "9": (
            0.64,
            [_arc(0.32, 0.32, 0.32, 0.32, 0, 360), [*_arc(0.0, 0.32, 0.64, 0.68, 0, -80)]],
        ),
    }
    if ch in g:
        return g[ch]
    # Anything else: a small application window.
    return (
        1.0,
        [[(0, 0.05), (1, 0.05), (1, 0.95), (0, 0.95), (0, 0.05)], [(0, 0.32), (1, 0.32)]],
    )


def monogram(name: str) -> str:
    """The character the default icon shows: the first ASCII letter or
    digit of ``name`` after folding accents, upper-cased; "" for none."""
    folded = unicodedata.normalize("NFKD", name)
    for c in folded:
        if c.isascii() and c.isalnum():
            return c.upper()
    return ""


def _palette(app_id: str) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    digest = hashlib.sha256(app_id.encode("utf-8")).digest()
    return _PALETTE[int.from_bytes(digest[:4], "big") % len(_PALETTE)]


def _segments(strokes: Iterable[Sequence[Point]]) -> list[tuple[Point, Point]]:
    out: list[tuple[Point, Point]] = []
    for s in strokes:
        if len(s) == 1:
            out.append((s[0], s[0]))
        out.extend(itertools.pairwise(s))
    return out


def _glyph_coverage(
    segs: list[tuple[Point, Point]], radius: float, size: int
) -> list[dict[int, float]]:
    """Per row, x -> coverage of the union of round-capped strokes of the
    given radius (pixels). Only pixels near a stroke are evaluated."""
    rows: list[dict[int, float]] = [{} for _ in range(size)]
    reach = radius + 1.0
    for (x0, y0), (x1, y1) in segs:
        dx, dy = x1 - x0, y1 - y0
        ll = dx * dx + dy * dy
        top = max(0, math.floor(min(y0, y1) - reach))
        bottom = min(size - 1, math.ceil(max(y0, y1) + reach))
        for y in range(top, bottom + 1):
            py = y + 0.5
            # The part of the segment within `reach` of this row, widened by reach.
            if abs(dy) < 1e-9:
                if abs(py - y0) > reach:
                    continue
                xa, xb = min(x0, x1), max(x0, x1)
            else:
                ta = (py - reach - y0) / dy
                tb = (py + reach - y0) / dy
                lo, hi = max(0.0, min(ta, tb)), min(1.0, max(ta, tb))
                if lo > hi:
                    continue
                xa, xb = sorted((x0 + dx * lo, x0 + dx * hi))
            row = rows[y]
            for x in range(max(0, math.floor(xa - reach)), min(size, math.ceil(xb + reach) + 1)):
                px = x + 0.5
                along = ((px - x0) * dx + (py - y0) * dy) / ll if ll else 0.0
                t = min(1.0, max(0.0, along))
                ex, ey = px - (x0 + dx * t), py - (y0 + dy * t)
                c = radius + 0.5 - math.sqrt(ex * ex + ey * ey)
                if c > 0.0:
                    c = min(c, 1.0)
                    if c > row.get(x, 0.0):
                        row[x] = c
    return rows


def _rounded_square_coverage(px: float, py: float, lo: float, hi: float, r: float) -> float:
    """Coverage of the pixel centred at (px, py) by the square [lo, hi]^2 with
    corner radius r (signed distance, 1-pixel ramp)."""
    cx = min(max(px, lo + r), hi - r)
    cy = min(max(py, lo + r), hi - r)
    ddx, ddy = px - cx, py - cy
    d = math.sqrt(ddx * ddx + ddy * ddy) - r
    return min(1.0, max(0.0, 0.5 - d))


def generate_icon(app_id: str, name: str, size: int = 512) -> bytes:
    """The default icon of an app as PNG bytes (``size`` x ``size`` RGBA)."""
    if not 16 <= size <= 1024:
        raise ValidationError("icon size must be 16 to 1024 pixels")
    (t_r, t_g, t_b), (b_r, b_g, b_b) = _palette(app_id)
    margin = size * 0.06
    lo, hi = margin, size - margin
    radius = (hi - lo) * 0.22

    adv, strokes = _glyph(monogram(name))
    cap = size * 0.40
    stroke_r = cap * 0.075
    ox = (size - adv * cap) / 2
    oy = (size - cap) / 2
    placed = [[(ox + x * cap, oy + y * cap) for x, y in s] for s in strokes]
    glyph = _glyph_coverage(_segments(placed), stroke_r, size)

    raw = bytearray()
    span = hi - lo
    for y in range(size):
        py = y + 0.5
        t = min(1.0, max(0.0, (py - lo) / span))
        cr = round(t_r + (b_r - t_r) * t)
        cg = round(t_g + (b_g - t_g) * t)
        cb = round(t_b + (b_b - t_b) * t)
        raw.append(0)  # filter type None
        gl = glyph[y]
        inner = lo + radius <= py <= hi - radius
        for x in range(size):
            px = x + 0.5
            if inner and lo + 1.0 <= px <= hi - 1.0:
                a = 1.0
            elif px < lo - 1.0 or px > hi + 1.0 or py < lo - 1.0 or py > hi + 1.0:
                raw += b"\0\0\0\0"
                continue
            else:
                a = _rounded_square_coverage(px, py, lo, hi, radius)
                if a == 0.0:
                    raw += b"\0\0\0\0"
                    continue
            g = gl.get(x, 0.0)
            if g:
                raw += bytes(
                    (
                        round(cr + (255 - cr) * g),
                        round(cg + (255 - cg) * g),
                        round(cb + (255 - cb) * g),
                        round(255 * a),
                    )
                )
            else:
                raw += bytes((cr, cg, cb, round(255 * a)))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    text = b"Software\0neutralino-python default icon v%d" % GENERATOR_VERSION
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"tEXt", text)
        + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
        + _chunk(b"IEND", b"")
    )

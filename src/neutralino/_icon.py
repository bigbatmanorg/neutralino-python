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

import contextlib
import hashlib
import itertools
import math
import os
import struct
import unicodedata
import zlib
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from .errors import ValidationError

if TYPE_CHECKING:
    from ._appconfig import AppConfig

__all__ = [
    "APP_ICON_MAX",
    "APP_ICON_MIN",
    "GENERATOR_VERSION",
    "ICON_MAX_BYTES",
    "PNG_SIGNATURE",
    "RUNTIME_MIN_BYTES",
    "WINDOW_ICON_SIZE",
    "check_app_icon",
    "check_icon_option",
    "decode_png",
    "default_icon",
    "generate_icon",
    "icon_cache_dir",
    "monogram",
    "pad_png",
    "png_size",
    "project_icon",
    "resolve_app_icon",
    "scale_icon",
    "window_icon",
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
    return _png(ihdr, text, bytes(raw))


def _png(ihdr: bytes, text: bytes, raw: bytes) -> bytes:
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", ihdr)
        + _chunk(b"tEXt", text)
        + _chunk(b"IDAT", zlib.compress(raw, 9))
        + _chunk(b"IEND", b"")
    )


# ------------------------------------------------- decoding and downscaling
def _unfilter(raw: bytes, width: int, height: int, bpp: int, row_bytes: int) -> list[bytearray]:
    """The scanlines of a non-interlaced PNG image, filters undone."""
    rows: list[bytearray] = []
    prev = bytearray(row_bytes)
    stride = row_bytes + 1
    if len(raw) < stride * height:
        raise ValidationError("icon is not a valid PNG file (image data too short)")
    for y in range(height):
        f = raw[y * stride]
        cur = bytearray(raw[y * stride + 1 : (y + 1) * stride])
        if f == 1:
            for i in range(bpp, row_bytes):
                cur[i] = (cur[i] + cur[i - bpp]) & 0xFF
        elif f == 2:
            cur = bytearray((a + b) & 0xFF for a, b in zip(cur, prev, strict=True))
        elif f == 3:
            for i in range(row_bytes):
                left = cur[i - bpp] if i >= bpp else 0
                cur[i] = (cur[i] + ((left + prev[i]) >> 1)) & 0xFF
        elif f == 4:
            for i in range(row_bytes):
                a = cur[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if pa <= pb and pa <= pc else b if pb <= pc else c
                cur[i] = (cur[i] + pred) & 0xFF
        elif f != 0:
            raise ValidationError(f"icon is not a valid PNG file (unknown filter {f})")
        rows.append(cur)
        prev = cur
    return rows


def decode_png(data: bytes) -> tuple[int, int, bytes]:
    """(width, height, RGBA bytes) of a non-interlaced PNG of any colour type
    and bit depth. Standard library only; used to scale declared icons."""
    width, height = png_size(data)
    depth, ctype, _comp, _filt, interlace = data[24:29]
    if interlace:
        raise ValidationError("icon must not be an interlaced PNG; save it without interlacing")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype)
    if channels is None or depth not in {1, 2, 4, 8, 16} or (ctype in {2, 4, 6} and depth < 8):
        raise ValidationError("icon is not a valid PNG file (unsupported colour type or depth)")
    palette = b""
    trns = b""
    idat = bytearray()
    pos = len(PNG_SIGNATURE)
    while pos + 8 <= len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        kind = data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + n]
        if kind == b"PLTE":
            palette = body
        elif kind == b"tRNS":
            trns = body
        elif kind == b"IDAT":
            idat += body
        elif kind == b"IEND":
            break
        pos += 12 + n
    bits = channels * depth
    row_bytes = (width * bits + 7) // 8
    need = (row_bytes + 1) * height
    try:
        inflater = zlib.decompressobj()
        raw = inflater.decompress(bytes(idat), need)  # never more than the image needs
        if inflater.unconsumed_tail and inflater.decompress(inflater.unconsumed_tail, 1):
            raise ValidationError(
                f"icon is not a valid PNG file (more image data than {width} x {height} pixels)"
            )
    except zlib.error as e:
        raise ValidationError(f"icon is not a valid PNG file ({e})") from None
    rows = _unfilter(raw, width, height, max(1, bits // 8), row_bytes)
    out = bytearray()
    # tRNS keys are 16-bit samples; 8-bit images use their low byte, 16-bit
    # images are reduced to their high byte below.
    key_at = 1 if depth <= 8 else 0
    if depth == 16:
        rows = [r[0::2] for r in rows]  # the high byte of each sample
        depth = 8
    if ctype == 6:
        for r in rows:
            out += r
    elif ctype == 2:
        key = bytearray(trns[key_at:6:2]) if len(trns) == 6 else None
        for r in rows:
            for i in range(0, len(r), 3):
                px = r[i : i + 3]
                out += px + (b"\0" if px == key else b"\xff")
    elif ctype == 4:
        for r in rows:
            for i in range(0, len(r), 2):
                out += bytes((r[i], r[i], r[i], r[i + 1]))
    else:  # grey (0) or palette (3), possibly below 8 bits per pixel
        per = 8 // depth if depth < 8 else 1
        mask = (1 << depth) - 1
        scale = 255 // mask if ctype == 0 else 1
        grey_key = trns[key_at] if len(trns) >= 2 else None
        for r in rows:
            for x in range(width):
                if depth < 8:
                    shift = 8 - depth * (x % per + 1)
                    v = (r[x // per] >> shift) & mask
                else:
                    v = r[x]
                if ctype == 3:
                    if 3 * v + 3 > len(palette):
                        raise ValidationError("icon is not a valid PNG file (bad palette index)")
                    a = trns[v] if v < len(trns) else 255
                    out += palette[3 * v : 3 * v + 3] + bytes((a,))
                else:
                    g = v * scale
                    out += bytes((g, g, g, 0 if grey_key is not None and v == grey_key else 255))
    return width, height, bytes(out)


def _downscale(width: int, height: int, rgba: bytes, size: int) -> bytes:
    """``rgba`` scaled to ``size`` x ``size`` by area averaging with alpha
    weighting (no dark fringes at transparent edges)."""

    def spans(n: int) -> list[list[tuple[int, float]]]:
        f = n / size
        out: list[list[tuple[int, float]]] = []
        for i in range(size):
            a, b = i * f, (i + 1) * f
            out.append(
                [
                    (j, min(b, j + 1) - max(a, j))
                    for j in range(math.floor(a), min(n, math.ceil(b)))
                    if min(b, j + 1) > max(a, j)
                ]
            )
        return out

    xs, ys = spans(width), spans(height)
    # Premultiplied rows scaled horizontally first.
    hrows: list[list[tuple[float, float, float, float]]] = []
    for y in range(height):
        base = y * width * 4
        row: list[tuple[float, float, float, float]] = []
        for sx in xs:
            r = g = b = a = 0.0
            for j, w in sx:
                k = base + 4 * j
                al = rgba[k + 3] * w
                r += rgba[k] * al
                g += rgba[k + 1] * al
                b += rgba[k + 2] * al
                a += al
            row.append((r, g, b, a))
        hrows.append(row)
    out = bytearray()
    area = (width / size) * (height / size)
    for sy in ys:
        for x in range(size):
            r = g = b = a = 0.0
            for j, w in sy:
                pr, pg, pb, pa = hrows[j][x]
                r += pr * w
                g += pg * w
                b += pb * w
                a += pa * w
            if a <= 0.0:
                out += b"\0\0\0\0"
            else:
                out += bytes(
                    (
                        min(255, round(r / a)),
                        min(255, round(g / a)),
                        min(255, round(b / a)),
                        min(255, round(a / area)),
                    )
                )
    return bytes(out)


def scale_icon(data: bytes, size: int) -> bytes:
    """A PNG of ``size`` x ``size`` pixels made from the square PNG ``data``
    (returned unchanged when it is not larger)."""
    w, h = png_size(data)
    if w <= size and h <= size:
        return data
    width, height, rgba = decode_png(data)
    small = _downscale(width, height, rgba, size)
    raw = b"".join(b"\0" + small[y * size * 4 : (y + 1) * size * 4] for y in range(size))
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    return _png(ihdr, b"Software\0neutralino-python scaled icon", raw)


# ---------------------------------------------------------- which icon to use
DEFAULT_SIZE = 512
# The window icon the runtime gets. GTK on X11 does not set _NET_WM_ICON for
# icons of 512 x 512 pixels or more (probed 2026-12-05 on Xvfb: 511 set,
# 512 not); 256 is what desktops show at their largest window-icon size.
WINDOW_ICON_SIZE = 256


def check_icon_option(icon: object) -> None:
    """``icon=`` is a path, None (the declared or generated icon) or False."""
    if icon is None or icon is False or isinstance(icon, (str, os.PathLike)):
        return
    raise ValidationError(
        "icon must be a path to a PNG file, None (the app.toml icon or the generated "
        "default) or False (no icon)"
    )


def icon_cache_dir() -> Path:
    """Where generated default icons are kept (the package's user cache)."""
    from ._platform import user_cache_dir

    return user_cache_dir() / "icons"


def _cached(cache: Path | None, ident: bytes, make: Callable[[], bytes]) -> bytes:
    """``make()``, kept in ``cache`` under a hash of ``ident``. A cache that
    cannot be read or written only costs the work."""
    if cache is None:
        return make()
    key = hashlib.sha256(ident).hexdigest()[:24]
    path = cache / f"{key}.png"
    try:
        data = path.read_bytes()
        if data.startswith(PNG_SIGNATURE):
            return data
    except OSError:
        pass
    data = make()
    tmp = path.with_name(f".{key}.{os.getpid()}.tmp")
    try:
        cache.mkdir(parents=True, exist_ok=True)
        tmp.write_bytes(data)
        tmp.replace(path)
    except OSError:
        with contextlib.suppress(OSError):
            tmp.unlink()
    return data


def default_icon(app_id: str, name: str, cache: Path | None, size: int = WINDOW_ICON_SIZE) -> bytes:
    """The generated icon at ``size`` pixels, from ``cache`` when it was
    generated before."""
    ident = f"v{GENERATOR_VERSION}\0{size}\0{app_id}\0{name}".encode()
    return _cached(cache, ident, lambda: generate_icon(app_id, name, size))


def window_icon(data: bytes, cache: Path | None) -> bytes:
    """A declared icon as the runtime gets it: at most WINDOW_ICON_SIZE
    pixels (scaled once, then from ``cache``)."""
    w, _ = png_size(data)
    if w <= WINDOW_ICON_SIZE:
        return data
    ident = b"scaled\0%d\0" % WINDOW_ICON_SIZE + hashlib.sha256(data).digest()
    return _cached(cache, ident, lambda: scale_icon(data, WINDOW_ICON_SIZE))


def resolve_app_icon(
    icon: str | os.PathLike[str] | bool | None,
    *,
    origin: Path | None,
    app_id: str,
    title: str | None,
    cache: Path | None,
) -> bytes | None:
    """The window icon an application starts with (spec 24 D1/D3), at most
    WINDOW_ICON_SIZE pixels.

    ``False``: none. A path: that file (relative paths against the app's
    directory), checked by :func:`check_app_icon`. ``None``: ``[app].icon`` of
    the ``app.toml`` next to the app, else the generated default for the app
    id and name (``[app].name``, else the title, else the id)."""
    check_icon_option(icon)
    if icon is False or icon is True:
        return None
    if icon is not None:
        p = Path(icon)
        if not p.is_absolute() and not p.exists() and origin is not None:
            p = origin / p
        return window_icon(check_app_icon(p), cache)
    from ._appconfig import (
        declared_icon,
        find_app_toml,
        find_package_metadata,
        load_package_metadata,
    )

    name = None
    toml = find_app_toml(origin)
    if toml is not None:
        declared, name = declared_icon(toml)
        if declared:
            return window_icon(check_app_icon(toml.parent.joinpath(*declared.split("/"))), cache)
    else:  # an installed wheel: the package carries its identity (PKG-INIT-UV-001)
        packaged = find_package_metadata(origin)
        if packaged is not None:
            meta = load_package_metadata(packaged)
            name = meta.name
            if meta.icon:
                return window_icon(
                    check_app_icon(packaged.parent.joinpath(*meta.icon.split("/"))), cache
                )
    return default_icon(app_id, name or title or app_id, cache)


def project_icon(project: Path, cfg: AppConfig) -> bytes:
    """The icon packaged with a project (menu entries, bundles): its
    ``[app].icon`` at full size, else the generated default at DEFAULT_SIZE."""
    if cfg.icon:
        return check_app_icon(project.joinpath(*cfg.icon.split("/")))
    return generate_icon(cfg.id, cfg.name, DEFAULT_SIZE)

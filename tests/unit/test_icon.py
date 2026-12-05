"""neutralino._icon: PNG checks, the 4096-byte runtime workaround, the
default icon generator (spec 24 D1-D3)."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

from neutralino._icon import (
    APP_ICON_MAX,
    APP_ICON_MIN,
    RUNTIME_MIN_BYTES,
    check_app_icon,
    generate_icon,
    monogram,
    pad_png,
    png_size,
)
from neutralino.errors import ValidationError
from tests.support.images import make_png


def chunks(data: bytes) -> list[tuple[bytes, bytes]]:
    out: list[tuple[bytes, bytes]] = []
    pos = 8
    while pos < len(data):
        (n,) = struct.unpack(">I", data[pos : pos + 4])
        kind, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + n]
        (crc,) = struct.unpack(">I", data[pos + 8 + n : pos + 12 + n])
        assert crc == zlib.crc32(kind + body), kind
        out.append((kind, body))
        pos += 12 + n
    assert pos == len(data)
    return out


def pixels(data: bytes) -> bytes:
    """Raw scanlines of an unfiltered (filter 0) RGBA PNG from this module."""
    return zlib.decompress(b"".join(b for k, b in chunks(data) if k == b"IDAT"))


def test_png_size_reads_ihdr() -> None:
    assert png_size(make_png(3, 5)) == (3, 5)
    for bad in (b"GIF89a", b"\x89PNG\r\n\x1a\n", b"\x89PNG\r\n\x1a\n" + b"\0" * 40):
        with pytest.raises(ValidationError):
            png_size(bad)


def test_pad_png_reaches_the_runtime_minimum_and_keeps_the_image() -> None:
    small = make_png(1)
    assert len(small) < RUNTIME_MIN_BYTES
    padded = pad_png(small)
    assert len(padded) == RUNTIME_MIN_BYTES
    kinds = [k for k, _ in chunks(padded)]
    assert kinds == [b"IHDR", b"tEXt", b"IDAT", b"IEND"]  # before IDAT, valid CRCs
    assert [c for c in chunks(padded) if c[0] != b"tEXt"] == chunks(small)
    assert pad_png(padded) is padded  # files of 4096 bytes or more stay as they are
    large = generate_icon("org.example.app", "x")
    assert len(large) > RUNTIME_MIN_BYTES and pad_png(large) is large


def test_pad_png_refuses_what_is_not_a_png() -> None:
    with pytest.raises(ValidationError):
        pad_png(b"\x89PNG\r\n\x1a\nabc")


def test_check_app_icon_accepts_square_pngs_in_range(tmp_path: Path) -> None:
    for size in (APP_ICON_MIN, 512, APP_ICON_MAX):
        p = tmp_path / f"{size}.png"
        p.write_bytes(make_png(size))
        assert check_app_icon(p) == p.read_bytes()


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (make_png(255), "256 to 1024 pixels"),
        (make_png(1025), "256 to 1024 pixels"),
        (make_png(300, 256), "must be square"),
        (b"GIF89a" + b"\0" * 100, "must be a PNG"),
        (b"\x89PNG\r\n\x1a\n" + b"\0" * 10, "not a valid PNG"),
    ],
)
def test_check_app_icon_names_the_problem(tmp_path: Path, content: bytes, message: str) -> None:
    p = tmp_path / "icon.png"
    p.write_bytes(content)
    with pytest.raises(ValidationError, match=message) as e:
        check_app_icon(p)
    assert str(p) in str(e.value)


def test_check_app_icon_refuses_missing_dirs_urls_and_empty(tmp_path: Path) -> None:
    empty = tmp_path / "empty.png"
    empty.write_bytes(b"")
    for bad, message in (
        (tmp_path / "missing.png", "does not exist"),
        (tmp_path, "not a regular file"),
        ("https://example.test/icon.png", "not a URL"),
        (empty, "1 byte to"),
    ):
        with pytest.raises(ValidationError, match=message):
            check_app_icon(bad)


def test_monogram_folds_accents_and_skips_symbols() -> None:
    assert monogram("éclair") == "E"
    assert monogram("  3D viewer") == "3"
    assert monogram("★ Ångström") == "A"
    assert monogram("★ — ✓") == ""
    assert monogram("") == ""


def test_generated_icon_is_a_valid_deterministic_rgba_png() -> None:
    a = generate_icon("org.example.app", "My App")
    assert a == generate_icon("org.example.app", "My App")
    assert png_size(a) == (512, 512)
    ihdr = chunks(a)[0][1]
    assert ihdr[8:10] == bytes((8, 6))  # 8-bit RGBA
    texts = [b for k, b in chunks(a) if k == b"tEXt"]
    assert texts == [b"Software\0neutralino-python default icon v1"]
    raw = pixels(a)
    assert len(raw) == 512 * (1 + 512 * 4)


def _rgba(raw: bytes, size: int, x: int, y: int) -> tuple[int, ...]:
    off = y * (1 + size * 4) + 1 + x * 4
    return tuple(raw[off : off + 4])


def test_generated_icon_layout() -> None:
    size = 256
    raw = pixels(generate_icon("org.example.app", "Hello", size))
    assert _rgba(raw, size, 0, 0)[3] == 0  # transparent corner outside the rounded square
    assert _rgba(raw, size, size - 1, size - 1)[3] == 0
    edge = {_rgba(raw, size, x, size // 2)[3] for x in range(0, 20)}
    assert 0 in edge and 255 in edge and edge - {0, 255}, "the edge is anti-aliased"
    # H: a vertical stroke on the left of the centre and the bar in the middle are white.
    whites = [x for x in range(size) if _rgba(raw, size, x, size // 2)[:3] == (255, 255, 255)]
    assert whites, "the monogram's bar crosses the middle row"
    top = _rgba(raw, size, size // 2, 30)
    bottom = _rgba(raw, size, size // 2, size - 30)
    assert top[3] == bottom[3] == 255 and top[:3] != bottom[:3], "vertical gradient"


def test_generated_icon_colour_follows_the_app_id() -> None:
    def colour(app_id: str) -> tuple[int, ...]:
        return _rgba(pixels(generate_icon(app_id, "x", 64)), 64, 32, 8)[:3]

    seen = {colour(f"org.example.app{i}") for i in range(40)}
    assert len(seen) >= 6, "ids spread over the palette"
    assert colour("org.example.same") == colour("org.example.same")


@pytest.mark.parametrize("name", [*"ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", "★"])
def test_every_monogram_draws_white_pixels_inside_the_square(name: str) -> None:
    size = 128
    raw = pixels(generate_icon("org.example.app", name, size))
    white = 0
    for y in range(size):
        for x in range(size):
            r, g, b, a = _rgba(raw, size, x, y)
            if (r, g, b) == (255, 255, 255):
                white += 1
                assert a == 255 and 10 < x < size - 10 and 10 < y < size - 10
    assert white > 40


def test_generate_icon_refuses_bad_sizes() -> None:
    for bad in (8, 2048):
        with pytest.raises(ValidationError):
            generate_icon("org.example.app", "x", bad)

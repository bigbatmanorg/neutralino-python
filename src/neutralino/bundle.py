"""Read-only access to the config inside a ``resources.neu`` bundle.

In bundle mode the runtime loads ``neutralino.config.json`` from inside the
archive (ADR-015), so the SDK must check *that* config before it launches
the runtime (independent audit A03). This module reads exactly what the
pinned runtime reads (``resources.cpp::__makeBundleFileTree`` and
``__getFileFromBundle`` at v6.11.0): an asar archive whose header is a
pickled JSON file tree, followed by the file data. It never writes the
format; packing stays with the official ``neu`` (ADR-015).

Layout (little-endian uint32 words): ``[4][pickle size][string pickle size]
[json length]`` then the JSON header, NUL-padded to 4 bytes; file data
starts at ``16 + pickle size - 8``. Offsets in the tree are decimal strings.
The ``neu``-written per-file ``integrity`` (SHA-256 of the content) is
checked when present.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path
from typing import Any, BinaryIO, cast

from .errors import ValidationError

__all__ = ["MAX_HEADER_BYTES", "ConfigCollector", "read_bundle_config", "read_bundle_file"]

MAX_HEADER_BYTES = 64 * 1024 * 1024
CONFIG_PATH = "/neutralino.config.json"


def _sizes(head: bytes, where: str) -> tuple[int, int]:
    if len(head) < 16:
        raise ValidationError(f"{where} is not a resources.neu bundle (too short)")
    first, pickle_size, _string_pickle, json_len = struct.unpack("<4I", head[:16])
    if first != 4 or pickle_size < 8:
        raise ValidationError(f"{where} is not a resources.neu bundle (bad header)")
    size = pickle_size - 8  # the bytes the runtime reads after offset 16
    if size > MAX_HEADER_BYTES or json_len > size or size - json_len > 4:
        raise ValidationError(f"{where} is not a resources.neu bundle (bad header size)")
    return size, json_len


def _tree(raw: bytes, size: int, json_len: int, where: str) -> dict[str, Any]:
    if len(raw) != size or raw[json_len:].strip(b"\0"):
        raise ValidationError(f"{where} is not a resources.neu bundle (truncated header)")
    try:
        tree: Any = json.loads(raw[:json_len].decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise ValidationError(f"{where} has an unreadable bundle header") from None
    if not isinstance(tree, dict):
        raise ValidationError(f"{where} has an unreadable bundle header")
    return cast(dict[str, Any], tree)


def _header(f: BinaryIO, where: str) -> tuple[dict[str, Any], int]:
    size, json_len = _sizes(f.read(16), where)
    return _tree(f.read(size), size, json_len, where), 16 + size


def _entry(tree: dict[str, Any], name: str, where: str, max_bytes: int) -> tuple[int, int, Any]:
    """(offset, size, integrity) of ``name``, resolved like ``__seekFilePos``."""
    node: Any = tree
    for seg in name.split("/"):
        if not seg:
            continue
        files: Any = cast(dict[str, Any], node).get("files") if isinstance(node, dict) else None
        node = cast(dict[str, Any], files).get(seg) if isinstance(files, dict) else None
        if node is None:
            raise ValidationError(f"{where} does not contain {name}")
    entry = cast(dict[str, Any], node) if isinstance(node, dict) else {}
    size, offset = entry.get("size"), entry.get("offset")
    if (
        not isinstance(size, int)
        or isinstance(size, bool)
        or size < 0
        or not isinstance(offset, str)
        or not offset.isdigit()
    ):
        raise ValidationError(f"{where}: {name} is not a file in the bundle")
    if size > max_bytes:
        raise ValidationError(f"{where}: {name} is larger than {max_bytes} bytes")
    return int(offset), size, entry.get("integrity")


def _check_integrity(data: bytes, integrity: Any, where: str, name: str) -> None:
    if isinstance(integrity, dict):
        algorithm = cast(dict[str, Any], integrity).get("algorithm")
        expected = cast(dict[str, Any], integrity).get("hash")
        if (
            algorithm == "SHA256"
            and isinstance(expected, str)
            and hashlib.sha256(data).hexdigest() != expected.lower()
        ):
            raise ValidationError(f"{where}: {name} does not match its integrity hash")


def read_bundle_file(path: str | os.PathLike[str], name: str, *, max_bytes: int) -> bytes:
    """Return file ``name`` (e.g. ``/neutralino.config.json``) from the bundle,
    resolved like the runtime's ``__seekFilePos`` (empty segments skipped)."""
    p = Path(path)
    where = str(p)
    with p.open("rb") as f:
        tree, base = _header(f, where)
        offset, size, integrity = _entry(tree, name, where, max_bytes)
        f.seek(base + offset)
        data = f.read(size)
    if len(data) != size:
        raise ValidationError(f"{where}: {name} is truncated")
    _check_integrity(data, integrity, where, name)
    return data


class ConfigCollector:
    """Pick the packed config out of a bundle while it streams past (the
    updater checks a download without holding it). Memory: the header plus
    the config, both bounded."""

    def __init__(self, where: str = "download") -> None:
        self._where = where
        self._pos = 0
        self._head = bytearray()
        self._base: int | None = None
        self._span: tuple[int, int, Any] | None = None
        self._data = bytearray()
        self._error: ValidationError | None = None

    def feed(self, chunk: bytes | bytearray) -> None:
        """Never raises: a malformed stream is reported by :meth:`config`, so
        transfer errors (truncation, deadline) keep precedence."""
        if self._error is None:
            try:
                self._feed(chunk)
            except ValidationError as e:
                self._error = e
                self._head = bytearray()

    def _feed(self, chunk: bytes | bytearray) -> None:
        from .config import MAX_CONFIG_BYTES

        start = self._pos
        self._pos += len(chunk)
        if self._base is None:
            self._head += chunk
            if len(self._head) < 16:
                return
            size, json_len = _sizes(bytes(self._head[:16]), self._where)
            if len(self._head) < 16 + size:
                return
            tree = _tree(bytes(self._head[16 : 16 + size]), size, json_len, self._where)
            self._base = 16 + size
            offset, length, integrity = _entry(tree, CONFIG_PATH, self._where, MAX_CONFIG_BYTES)
            self._span = (self._base + offset, length, integrity)
            chunk, start = bytes(self._head), 0
            self._head = bytearray()
        assert self._span is not None
        lo, length, _ = self._span
        hi = lo + length
        a, b = max(lo, start), min(hi, start + len(chunk))
        if a < b:
            self._data += chunk[a - start : b - start]

    def config(self) -> dict[str, Any]:
        from .config import parse_config_bytes

        if self._error is not None:
            raise self._error
        if self._span is None:
            raise ValidationError(f"{self._where} is not a resources.neu bundle (too short)")
        _, length, integrity = self._span
        if len(self._data) != length:
            raise ValidationError(f"{self._where}: {CONFIG_PATH} is truncated")
        data = bytes(self._data)
        _check_integrity(data, integrity, self._where, CONFIG_PATH)
        return parse_config_bytes(data, f"{self._where}:{CONFIG_PATH}")


def read_bundle_config(path: str | os.PathLike[str]) -> dict[str, Any]:
    """The ``neutralino.config.json`` the runtime will load from the bundle,
    parsed strictly (:func:`neutralino.config.parse_config_bytes`)."""
    from .config import MAX_CONFIG_BYTES, parse_config_bytes

    raw = read_bundle_file(path, CONFIG_PATH, max_bytes=MAX_CONFIG_BYTES)
    return parse_config_bytes(raw, f"{Path(path).name}:{CONFIG_PATH}")

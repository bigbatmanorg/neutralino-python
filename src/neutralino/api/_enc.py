"""Argument encoders shared by generated wrappers.

They validate cheaply and locally so that a wrong Python type fails with a
ValidationError naming the argument, instead of a frame the runtime would
answer with an anonymous NE_RT_NATRTER (or not at all).
"""

from __future__ import annotations

import base64
import os
from collections.abc import Mapping
from typing import Any, cast

from ..errors import ValidationError
from ..protocol import check_json

__all__ = ["b64", "bool_", "float_", "int_", "json_", "object_", "opt_str", "path", "str_"]


def str_(value: Any, name: str) -> str:
    if not isinstance(value, str):
        raise ValidationError(f"{name} must be str, not {type(value).__name__}")
    return value


def opt_str(value: Any, name: str) -> str | None:
    return None if value is None else str_(value, name)


def path(value: Any, name: str) -> str:
    if not isinstance(value, (str, os.PathLike)):
        raise ValidationError(f"{name} must be a path (str or os.PathLike[str])")
    try:
        p: object = os.fspath(cast("str | os.PathLike[str] | os.PathLike[bytes]", value))
    except TypeError:
        raise ValidationError(f"{name} must be a path (str or os.PathLike[str])") from None
    if not isinstance(p, str):
        raise ValidationError(f"{name} must be a text path, not bytes")
    return p


def int_(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{name} must be int, not {type(value).__name__}")
    check_json(value, max_depth=1, path=name)
    return value


def float_(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(f"{name} must be a number")
    check_json(value, max_depth=1, path=name)
    return value


def bool_(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        raise ValidationError(f"{name} must be bool, not {type(value).__name__}")
    return value


def b64(value: Any, name: str) -> str:
    if not isinstance(value, (bytes, bytearray, memoryview)):
        raise ValidationError(f"{name} must be bytes-like, not {type(value).__name__}")
    raw: bytes = bytes(cast("bytes | bytearray | memoryview", value))
    return base64.b64encode(raw).decode("ascii")


def json_(value: Any, name: str) -> Any:
    check_json(value, max_depth=64, path=name)
    return value


def object_(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise ValidationError(f"{name} must be a mapping")
    out: dict[str, Any] = dict(value)  # type: ignore[arg-type]
    check_json(out, max_depth=64, path=name)
    return out

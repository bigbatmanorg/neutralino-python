"""Result decoders shared by generated wrappers."""

from __future__ import annotations

import base64
import binascii
from typing import Any

from ..errors import ProtocolError

__all__ = ["b64"]


def b64(value: Any, method: str) -> bytes:
    """Decode a base64 ``returnValue`` exactly like the client's base64ToBytesArray."""
    if not isinstance(value, str):
        raise ProtocolError(f"{method} returned {type(value).__name__}, expected base64 text")
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ProtocolError(f"{method} returned invalid base64") from None

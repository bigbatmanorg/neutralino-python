"""Shared public types: JSON aliases, the UNSET sentinel, limits and credentials."""

from __future__ import annotations

import enum
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal, TypeAlias

__all__ = [
    "UNSET",
    "BytesLike",
    "Credentials",
    "JSONObject",
    "JSONValue",
    "Limits",
    "StrPath",
    "Unset",
]

JSONValue: TypeAlias = (
    "bool | int | float | str | Sequence[JSONValue] | Mapping[str, JSONValue] | None"
)
"""Any JSON-compatible value (inputs may be any sequence/mapping)."""

JSONObject: TypeAlias = "dict[str, JSONValue]"

StrPath: TypeAlias = "str | os.PathLike[str]"
"""A path argument; converted with :func:`os.fspath`, never normalised."""

BytesLike: TypeAlias = "bytes | bytearray | memoryview"


class Unset(enum.Enum):
    """Type of :data:`UNSET`: marks an optional argument that was not given.

    ``UNSET`` arguments are omitted from the wire payload. ``None`` is sent as
    JSON ``null``, which the runtime treats like an absent field for native
    calls but which keeps its meaning for storage (``storage.set_data(k, None)``
    removes ``k``).
    """

    UNSET = "UNSET"

    def __repr__(self) -> str:
        return "UNSET"

    def __bool__(self) -> Literal[False]:  # type checkers narrow ``x or default``
        return False


UNSET: Final = Unset.UNSET


@dataclass(frozen=True)
class Limits:
    """Bounds for one runtime session. All durations are seconds (monotonic)."""

    startup_timeout: float = 15.0
    request_timeout: float = 30.0
    shutdown_grace: float = 5.0
    max_outstanding: int = 256
    max_message_bytes: int = 8 * 1024 * 1024
    event_queue: int = 512
    max_json_depth: int = 64

    def __post_init__(self) -> None:
        for name in ("startup_timeout", "request_timeout", "shutdown_grace"):
            if not getattr(self, name) > 0:
                raise ValueError(f"Limits.{name} must be > 0")
        for name in ("max_outstanding", "max_message_bytes", "event_queue", "max_json_depth"):
            if getattr(self, name) < 1:
                raise ValueError(f"Limits.{name} must be >= 1")


@dataclass(frozen=True)
class Credentials:
    """Runtime connection credentials.

    ``token`` and ``connect_token`` are secrets: they are excluded from ``repr``
    and never logged.
    """

    port: int
    token: str = field(repr=False)
    connect_token: str = field(repr=False)
    extension_id: str | None = None

    def __str__(self) -> str:
        return (
            f"Credentials(port={self.port}, extension_id={self.extension_id!r}, token=<redacted>)"
        )

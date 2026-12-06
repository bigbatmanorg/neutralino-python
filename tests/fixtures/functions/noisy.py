"""Dynamic inspection fixture: prints a lot while importing (stdout, stderr
and the raw file descriptor 1) and defines functions with resolved types."""

from __future__ import annotations

import enum
import functools
import os
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

print("noise " * 200_000)
print("err noise " * 20_000, file=sys.stderr)
os.write(1, b"raw fd noise\n")


class Mode(enum.Enum):
    FAST = "fast"
    SLOW = "slow"


@dataclass
class Settings:
    root: str
    depth: int = 2


def logged(fn: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(fn)
    def wrapper(*args: Any, **kw: Any) -> Any:
        return fn(*args, **kw)

    return wrapper


@logged
def wrapped(path: Path, mode: Mode = Mode.FAST, *, kind: Literal["a", "b"] = "a") -> list[str]:
    """Wrapped by a decorator that keeps the signature."""
    return []


def configure(settings: Settings, limit: int | None = None) -> dict[str, int]:
    return {}


def _make() -> Callable[[int], int]:
    def made(x: int) -> int:
        return x

    return made


made = _make()

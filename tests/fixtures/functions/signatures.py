"""Discovery fixture: signature edge cases (never imported by the tests)."""
# pyright: reportWildcardImportFromLibrary=false, reportUnusedFunction=false
# pyright: reportRedeclaration=false

from __future__ import annotations

import enum
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from enum import Enum
from os.path import *  # noqa: F403
from pathlib import Path
from typing import Any, Literal

DEFAULT_LIMIT = 10


class Color(Enum):
    RED = "red"
    GREEN = "green"


class Level(enum.IntEnum):
    LOW = 1
    HIGH = 2


class Auto(Enum):
    A = enum.auto()
    B = enum.auto()


@dataclass
class Options:
    root: str
    depth: int = 2
    tags: list[str] = field(default_factory=list)


class Tool:
    def run(self, x: int) -> int:
        return x


def positional(a: int, b: str = "x", /, c: float = 1.5, *, d: bool = False) -> None:
    """Positional-only, normal and keyword-only."""


def variadic(*args: int, **kw: str) -> None:
    pass


def defaults(
    limit: int = DEFAULT_LIMIT,
    when: object = None,
    items: tuple[int, ...] = (1, 2),
    mapping: dict[str, Any] = {"a": 1},  # noqa: B006
    neg: int = -3,
    big: float = float("inf"),
) -> None:
    pass


def annotated(
    mode: Literal["fast", "slow"],
    color: Color,
    level: Level | None,
    auto: Auto,
    options: Options,
    where: Path,
    later: "Color",  # noqa: UP037
    missing,
) -> dict[str, int]:
    return {}


async def fetch(url: str) -> bytes:
    return b""


async def stream(n: int) -> AsyncIterator[str]:
    for i in range(n):
        yield str(i)


def lines(path: Path) -> Iterator[str]:
    def inner() -> Iterator[int]:
        yield 1

    return iter(["a"])


def counter(n: int) -> Iterator[tuple[int, int]]:
    for i in range(n):
        yield i, n


def with_ctx(path: str, *, ctx: Any = None) -> str:
    return path


def _private() -> None:
    pass


if DEFAULT_LIMIT:

    def conditional() -> None:
        pass


def twice() -> int:
    return 1


def twice(x: int) -> int:  # noqa: F811
    return x

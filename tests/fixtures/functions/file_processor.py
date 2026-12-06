"""Quick GUI fixture: a small file processor (plain Python, no neutralino import)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal


@dataclass
class FileInfo:
    name: str
    size: int
    lines: int


def summarize(
    folder: Path, pattern: str = "*.txt", *, min_size: int = 0, ctx: Any = None
) -> list[FileInfo]:
    """List the matching files of a folder with their sizes.

    Stops early when the call is cancelled."""
    rows: list[FileInfo] = []
    for p in sorted(folder.glob(pattern)):
        if ctx is not None and ctx.cancelled:
            break
        if p.is_file() and p.stat().st_size >= min_size:
            text = p.read_text("utf-8")
            rows.append(FileInfo(p.name, p.stat().st_size, len(text.splitlines())))
    return rows


def follow(path: Path, delay: float = 0.0) -> Iterator[str]:
    """Yield the lines of a file one by one."""
    for line in path.read_text("utf-8").splitlines():
        if delay:
            time.sleep(delay)
        yield line


def count(text: str, mode: Literal["words", "chars"] = "words") -> int:
    """Count the words or characters of a text."""
    return len(text.split()) if mode == "words" else len(text)

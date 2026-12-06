"""Discovery fixture: importing or running this module has visible effects.

Static discovery must describe its functions without any of them happening:
the marker file is never written, the process never exits, the decorator
never runs.
"""

from __future__ import annotations

import os
import pathlib
import sys

_MARKER = os.environ.get("F05_IMPORT_MARKER")
if _MARKER:
    pathlib.Path(_MARKER).write_text("imported\n", encoding="utf-8")
print("side_effects imported", file=sys.stderr)


def register(fn):
    if _MARKER:
        pathlib.Path(_MARKER + ".decorator").write_text("decorated\n", encoding="utf-8")
    return fn


@register
def greet(name: str, times: int = 1) -> str:
    """Greet someone."""
    return " ".join([f"hello {name}"] * times)


def total(values: list[float]) -> float:
    return sum(values)


if os.environ.get("F05_EXIT_ON_IMPORT"):
    raise SystemExit(3)

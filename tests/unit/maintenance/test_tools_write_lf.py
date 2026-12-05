"""Every text file the tools write has LF line ends on every platform.

Generated files are committed and compared byte for byte (CI checks out LF on
Windows too). Text mode without ``newline="\\n"`` writes CRLF on Windows, so a
generator run there rewrote every generated file (found 2026-12-05).
"""

from __future__ import annotations

import ast
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[3] / "tools"


def _mode(call: ast.Call, pos: int) -> str | None:
    """The literal mode argument of open()/Path.open(), or None if not given."""
    if len(call.args) > pos and isinstance(call.args[pos], ast.Constant):
        return str(call.args[pos].value)
    for kw in call.keywords:
        if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
            return str(kw.value.value)
    return None


def _text_writes_without_newline(source: str) -> list[int]:
    lines: list[int] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call) or any(k.arg == "newline" for k in node.keywords):
            continue
        f = node.func
        if isinstance(f, ast.Attribute) and f.attr == "write_text":
            lines.append(node.lineno)
        elif (isinstance(f, ast.Name) and f.id == "open") or (
            isinstance(f, ast.Attribute) and f.attr == "open"
        ):
            mode = _mode(node, 1 if isinstance(f, ast.Name) else 0)
            if mode and any(c in mode for c in "wax") and "b" not in mode:
                lines.append(node.lineno)
    return lines


def test_scanner_finds_text_writes() -> None:
    src = (
        "p.write_text(s)\n"
        "p.write_text(s, newline='\\n')\n"
        "open(p, 'w')\n"
        "open(p, 'wb')\n"
        "p.open('a', encoding='utf-8')\n"
        "p.open('w', newline='\\n')\n"
        "open(p)\n"
    )
    assert _text_writes_without_newline(src) == [1, 3, 5]


def test_tools_write_text_with_lf() -> None:
    found = {
        f"{p.relative_to(TOOLS.parent).as_posix()}:{n}"
        for p in sorted(TOOLS.rglob("*.py"))
        for n in _text_writes_without_newline(p.read_text(encoding="utf-8"))
    }
    assert not found, f'pass newline="\\n" to these text writes: {sorted(found)}'

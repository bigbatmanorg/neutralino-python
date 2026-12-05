"""PEP 508 environment markers for a managed build's target (spec 23 D4).

A small evaluator for what ``uv export`` writes (spec 23 M0,
``reports/sweep/m0/uv.md``): ``and``, ``or``, parentheses and the comparisons
``== != < <= > >=`` between a marker variable and a quoted string (either
side, either quote style). Version comparison for ``python_version`` and
``python_full_version``; exact string comparison for the others.

The target is a CPython ``3.Y`` on Linux. Its patch version is unknown, so a
``python_full_version`` comparison whose result depends on it is refused
rather than guessed, unless the rest of the marker decides the result
(``or`` with a true side, ``and`` with a false side). ``extra``, unknown
variables and other operators (``in``, ``~=``, ``===``) are refused with an
error that names them.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping

from .errors import ValidationError

__all__ = ["MARKER_VARIABLES", "evaluate_marker", "linux_environment"]

MARKER_VARIABLES = (
    "sys_platform",
    "platform_system",
    "os_name",
    "platform_machine",
    "implementation_name",
    "platform_python_implementation",
    "python_version",
    "python_full_version",
)
_VERSION_VARS = {"python_version", "python_full_version"}
_TOKEN = re.compile(
    r"""\s*(?:
        (?P<str>'[^']*'|"[^"]*")
      | (?P<op>===|==|!=|<=|>=|~=|<|>)
      | (?P<paren>[()])
      | (?P<word>[A-Za-z_][A-Za-z0-9_.]*)
    )""",
    re.VERBOSE,
)
_OPS: dict[str, Callable[[object, object], bool]] = {
    "==": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<": lambda a, b: a < b,  # type: ignore[operator]
    "<=": lambda a, b: a <= b,  # type: ignore[operator]
    ">": lambda a, b: a > b,  # type: ignore[operator]
    ">=": lambda a, b: a >= b,  # type: ignore[operator]
}


def linux_environment(python: str, machine: str) -> dict[str, str]:
    """Marker values of CPython ``python`` (``3.Y``) on Linux ``machine``.
    ``python_full_version`` is ``3.Y`` (patch unknown; see the module doc)."""
    return {
        "sys_platform": "linux",
        "platform_system": "Linux",
        "os_name": "posix",
        "platform_machine": machine,
        "implementation_name": "cpython",
        "platform_python_implementation": "CPython",
        "python_version": python,
        "python_full_version": python,
    }


def _version(text: str, where: str) -> tuple[int, ...]:
    m = re.fullmatch(r"(\d+(?:\.\d+)*)(?:\.\*)?", text.strip())
    if m is None:
        raise ValidationError(f"{where}: {text!r} is not a plain version (like 3.12 or 3.12.4)")
    return tuple(int(p) for p in m.group(1).split("."))


class _Parser:
    def __init__(self, text: str, env: Mapping[str, str], where: str) -> None:
        self.where = where
        self.env = env
        self.tokens: list[tuple[str, str]] = []
        pos = 0
        text = text.rstrip()
        while pos < len(text):
            m = _TOKEN.match(text, pos)
            if m is None or m.end() == pos:
                raise ValidationError(f"{where}: cannot read the marker at {text[pos:][:20]!r}")
            kind = m.lastgroup
            assert kind is not None
            self.tokens.append((kind, m.group(kind)))
            pos = m.end()
        self.i = 0
        self.undecided = ""  # why a comparison could not be decided

    def _peek(self) -> tuple[str, str] | None:
        return self.tokens[self.i] if self.i < len(self.tokens) else None

    def _take(self) -> tuple[str, str]:
        tok = self._peek()
        if tok is None:
            raise ValidationError(f"{self.where}: the marker ends too early")
        self.i += 1
        return tok

    def parse(self) -> bool:
        value = self._or()
        if self._peek() is not None:
            raise ValidationError(f"{self.where}: unexpected {self._peek()[1]!r} in the marker")  # type: ignore[index]
        if value is None:
            raise ValidationError(self.undecided)
        return value

    # Three-valued: None is "depends on what the build cannot know".
    def _or(self) -> bool | None:
        value = self._and()
        while self._peek() == ("word", "or"):
            self.i += 1
            right = self._and()  # parse both sides: every clause is checked
            value = True if (value or right) else (None if None in (value, right) else False)
        return value

    def _and(self) -> bool | None:
        value = self._atom()
        while self._peek() == ("word", "and"):
            self.i += 1
            right = self._atom()
            value = False if False in (value, right) else (None if None in (value, right) else True)
        return value

    def _atom(self) -> bool | None:
        if self._peek() == ("paren", "("):
            self.i += 1
            value = self._or()
            if self._peek() != ("paren", ")"):
                raise ValidationError(f"{self.where}: missing ')' in the marker")
            self.i += 1
            return value
        left = self._operand()
        kind, op = self._take()
        if kind == "word" and op in ("in", "not"):
            raise ValidationError(f"{self.where}: the marker operator {op!r} is not supported")
        if kind != "op":
            raise ValidationError(f"{self.where}: expected a comparison, found {op!r}")
        if op not in _OPS:
            raise ValidationError(f"{self.where}: the marker operator {op!r} is not supported")
        right = self._operand()
        return self._compare(left, op, right)

    def _operand(self) -> tuple[str, str]:
        kind, text = self._take()
        if kind == "str":
            return "str", text[1:-1]
        if kind == "word":
            if text == "extra":
                raise ValidationError(
                    f"{self.where}: 'extra' markers are not supported; export the lock "
                    "without extras (uv export --no-dev)"
                )
            if text not in self.env:
                raise ValidationError(
                    f"{self.where}: the marker variable {text!r} is not supported "
                    f"(supported: {', '.join(MARKER_VARIABLES)})"
                )
            return "var", text
        raise ValidationError(f"{self.where}: expected a variable or a string, found {text!r}")

    def _compare(self, left: tuple[str, str], op: str, right: tuple[str, str]) -> bool | None:
        if (left[0] == "var") == (right[0] == "var"):
            raise ValidationError(
                f"{self.where}: a marker comparison needs one variable and one quoted string"
            )
        var = left[1] if left[0] == "var" else right[1]
        if var not in _VERSION_VARS:
            if op not in ("==", "!="):
                raise ValidationError(f"{self.where}: {var} can only be compared with == or !=")
            a = self.env[left[1]] if left[0] == "var" else left[1]
            b = self.env[right[1]] if right[0] == "var" else right[1]
            return _OPS[op](a, b)
        target = _version(self.env[var], self.where)
        other = _version(left[1] if left[0] == "str" else right[1], self.where)
        if var == "python_version":
            target, other = target[:2], other[:2]
            return self._ordered(left, op, target, other)
        # python_full_version: the target's patch level is unknown; the answer
        # must be the same for every 3.Y.Z.
        n = max(len(other), 3)
        low = (*target, *(0,) * (n - len(target)))
        high = (*target, *(999,) * (n - len(target)))
        pad = (*other, *(0,) * (n - len(other)))
        a, b = self._ordered(left, op, low, pad), self._ordered(left, op, high, pad)
        if a != b:
            self.undecided = (
                f"{self.where}: python_full_version {op} {'.'.join(map(str, other))} depends on "
                f"the patch version of Python {self.env[var]}, which the build cannot know"
            )
            return None
        return a

    @staticmethod
    def _ordered(
        left: tuple[str, str], op: str, target: tuple[int, ...], other: tuple[int, ...]
    ) -> bool:
        return _OPS[op](target, other) if left[0] == "var" else _OPS[op](other, target)


def evaluate_marker(marker: str, env: Mapping[str, str], where: str = "marker") -> bool:
    """Whether ``marker`` (the text after ``;``) holds in ``env``."""
    if not marker.strip():
        raise ValidationError(f"{where}: empty environment marker after ';'")
    return _Parser(marker, env, where).parse()

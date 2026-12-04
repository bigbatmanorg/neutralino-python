"""Reusable field validators with typed errors (``ui.validators``).

Every factory returns a :class:`Rule`: a callable ``rule(value)`` (or
``rule(value, values)`` for cross-field rules) that returns ``None`` when the
value is valid and a :class:`FieldError` otherwise. Pass rules as an input's
``validator=`` (several with :func:`all_of`) or name them in a server-driven
form schema. Validation is authoritative in Python; nothing here runs in the
page::

    from neutralino.ui import validators as v

    ui.TextInput(name="email", validator=v.all_of(v.required(), v.email()))
    ui.PasswordInput(name="again", validator=v.matches_field("password"))

Rules are plain data (``code`` + ``params``), so they can be built from a
validated schema (:func:`from_spec`) without executing any user code.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, cast

from ..errors import ValidationError

__all__ = [
    "FieldError",
    "Rule",
    "all_of",
    "email",
    "from_spec",
    "integer",
    "is_number",
    "length",
    "matches",
    "matches_field",
    "not_empty",
    "one_of",
    "range",
    "required",
    "url",
]

MAX_PATTERN: Final = 200
MAX_TEXT: Final = 10_000


@dataclass(frozen=True)
class FieldError:
    """A typed validation error: ``code`` names the failed rule (``required``,
    ``email``, ``length``, ...), ``message`` is shown to the user and
    ``params`` carries the rule's parameters (``{"min": 3}``)."""

    code: str
    message: str
    params: Mapping[str, Any] = field(default_factory=dict[str, Any])

    def __str__(self) -> str:
        return self.message

    @classmethod
    def of(cls, value: Any) -> FieldError | None:
        """Normalise a validator result (``None``/``""``, ``str`` or ``FieldError``)."""
        if value is None or value == "" or value is False:
            return None
        if isinstance(value, FieldError):
            return value
        return cls("invalid", str(value))


def _empty(v: Any) -> bool:
    return v is None or (isinstance(v, (str, list, tuple, dict)) and len(cast("Any", v)) == 0)


def _text(v: Any) -> str:
    return v if isinstance(v, str) else ""


class Rule:
    """A named, parameterised validator. ``rule(value)`` or
    ``rule(value, values)`` (``values``: the form's values by path, for
    cross-field rules) returns ``None`` or a :class:`FieldError`."""

    def __init__(
        self,
        code: str,
        check: Callable[[Any, Mapping[str, Any]], bool],
        message: str,
        params: Mapping[str, Any] | None = None,
        *,
        skip_empty: bool = True,
    ) -> None:
        self.code = code
        self.message = message
        self.params: dict[str, Any] = dict(params or {})
        self._check = check
        self._skip_empty = skip_empty

    def __call__(self, value: Any, values: Mapping[str, Any] | None = None) -> FieldError | None:
        if self._skip_empty and _empty(value):
            return None  # emptiness is the job of required()/not_empty()
        try:
            ok = self._check(value, values or {})
        except (TypeError, ValueError):
            ok = False
        if ok:
            return None
        return FieldError(self.code, self.message.format(**self.params), dict(self.params))

    def __repr__(self) -> str:
        return f"validators.{self.code}({self.params})"


def required(message: str = "Required") -> Rule:
    """The value must be present (not ``None``, ``""``, ``[]`` or ``False``)."""
    return Rule(
        "required", lambda v, _: not _empty(v) and v is not False, message, skip_empty=False
    )


def not_empty(message: str = "Must not be empty") -> Rule:
    """Like :func:`required` but whitespace-only text also fails."""

    def check(v: Any, _: Mapping[str, Any]) -> bool:
        return not _empty(v) and not (isinstance(v, str) and not v.strip())

    return Rule("not_empty", check, message, skip_empty=False)


_EMAIL = re.compile(
    r"^[^\s@<>()\[\],;:\"]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,62}\.)+[A-Za-z]{2,63}$"
)
_URL = re.compile(r"^https?://[^\s/$.?#][^\s<>\"'`]{0,2000}$", re.IGNORECASE)


def email(message: str = "Invalid email") -> Rule:
    """A plausible e-mail address (``name@domain.tld``)."""
    return Rule("email", lambda v, _: bool(_EMAIL.fullmatch(_text(v))), message)


def url(message: str = "Invalid URL") -> Rule:
    """An ``http(s)://`` URL."""
    return Rule("url", lambda v, _: bool(_URL.fullmatch(_text(v))), message)


def length(min: int | None = None, max: int | None = None, message: str | None = None) -> Rule:
    """Text (or list) length within ``min``..``max`` (inclusive)."""
    for n in (min, max):
        if n is not None and (isinstance(n, bool) or not isinstance(n, int) or n < 0):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("length bounds must be ints >= 0")
    if min is None and max is None:
        raise ValidationError("length needs min and/or max")
    if message is None:
        if min is not None and max is not None:
            message = "Must be {min} to {max} characters"
        elif min is not None:
            message = "Must be at least {min} characters"
        else:
            message = "Must be at most {max} characters"

    def check(v: Any, _: Mapping[str, Any]) -> bool:
        n = len(v)
        return (min is None or n >= min) and (max is None or n <= max)

    return Rule("length", check, message, {"min": min, "max": max})


def matches(pattern: str, message: str = "Invalid format") -> Rule:
    """The whole text matches ``pattern`` (Python ``re``; at most 200
    characters; checked text is capped at 10 000 characters)."""
    if not isinstance(pattern, str) or not pattern or len(pattern) > MAX_PATTERN:  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError(f"pattern must be a non-empty string of at most {MAX_PATTERN} chars")
    try:
        rx = re.compile(pattern)
    except re.error as err:
        raise ValidationError(f"invalid pattern: {err}") from None

    def check(v: Any, _: Mapping[str, Any]) -> bool:
        t = _text(v)
        return len(t) <= MAX_TEXT and rx.fullmatch(t) is not None

    return Rule("matches", check, message, {"pattern": pattern})


def _num(v: Any) -> float:
    if isinstance(v, bool):
        raise TypeError("bool")
    if isinstance(v, str):
        v = float(v)
    if not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ValueError("not a finite number")
    return float(v)


def is_number(message: str = "Must be a number") -> Rule:
    """A finite number (or numeric text)."""
    return Rule("number", lambda v, _: _num(v) == _num(v), message)


def integer(message: str = "Must be a whole number") -> Rule:
    """A whole number (or integral numeric text)."""
    return Rule("integer", lambda v, _: _num(v).is_integer(), message)


def range(
    min: float | None = None,
    max: float | None = None,
    message: str | None = None,
) -> Rule:
    """A number within ``min``..``max`` (inclusive)."""
    for n in (min, max):
        if n is not None and (
            isinstance(n, bool) or not isinstance(n, (int, float)) or not math.isfinite(n)  # pyright: ignore[reportUnnecessaryIsInstance]
        ):
            raise ValidationError("range bounds must be finite numbers")
    if min is None and max is None:
        raise ValidationError("range needs min and/or max")
    if message is None:
        if min is not None and max is not None:
            message = "Must be between {min} and {max}"
        elif min is not None:
            message = "Must be at least {min}"
        else:
            message = "Must be at most {max}"

    def check(v: Any, _: Mapping[str, Any]) -> bool:
        x = _num(v)
        return (min is None or x >= min) and (max is None or x <= max)

    return Rule("range", check, message, {"min": min, "max": max})


def one_of(values: Sequence[Any], message: str = "Not an allowed value") -> Rule:
    """The value (or every item of a list value) is one of ``values``."""
    allowed = list(values)

    def check(v: Any, _: Mapping[str, Any]) -> bool:
        items = cast("list[Any]", v) if isinstance(v, list) else [v]
        return all(i in allowed for i in items)

    return Rule("one_of", check, message, {"values": allowed})


def matches_field(other: str, message: str = "Does not match") -> Rule:
    """Cross-field: equal to the form value at path ``other``."""
    if not isinstance(other, str) or not other:  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValidationError("matches_field needs a field path")

    def check(v: Any, values: Mapping[str, Any]) -> bool:
        return v == _lookup(values, other)

    return Rule("matches_field", check, message, {"field": other}, skip_empty=False)


def _lookup(values: Mapping[str, Any], path: str) -> Any:
    cur: Any = values
    for part in path.split("."):
        if isinstance(cur, Mapping) and part in cur:
            cur = cast("Mapping[str, Any]", cur)[part]
        elif isinstance(cur, list) and part.isdigit() and int(part) < len(cast("list[Any]", cur)):
            cur = cast("list[Any]", cur)[int(part)]
        else:
            return None
    return cur


class _AllOf(Rule):
    def __init__(self, rules: Sequence[Callable[..., Any]]) -> None:
        super().__init__("all_of", lambda v, _: True, "", skip_empty=False)
        self.rules = list(rules)

    def __call__(self, value: Any, values: Mapping[str, Any] | None = None) -> FieldError | None:
        for r in self.rules:
            got = r(value, values or {}) if isinstance(r, Rule) else r(value)
            err = FieldError.of(got)
            if err is not None:
                return err
        return None


def all_of(*rules: Callable[..., Any]) -> Rule:
    """Run rules in order and return the first error (sync callables only;
    use an async ``validator=`` for I/O such as availability checks)."""
    if not rules:
        raise ValidationError("all_of needs at least one rule")
    return _AllOf(rules)


# ----------------------------------------------------------- from a schema
_SPEC_KEYS: Final = {
    "required",
    "not_empty",
    "email",
    "url",
    "number",
    "integer",
    "min_length",
    "max_length",
    "min",
    "max",
    "pattern",
    "pattern_message",
    "one_of",
    "matches_field",
    "message",
}


def from_spec(spec: Mapping[str, Any]) -> Rule | None:
    """Build rules from declarative data (server-driven forms), e.g.
    ``{"required": true, "min_length": 3, "pattern": "^[a-z]+$"}``.

    Only the keys above are accepted; values are type-checked; nothing is
    evaluated. Returns ``None`` when the spec has no rule."""
    unknown = set(spec) - _SPEC_KEYS
    if unknown:
        raise ValidationError(f"unknown validation keys {sorted(unknown)}")
    msg = spec.get("message")
    if msg is not None and not isinstance(msg, str):
        raise ValidationError("message must be a string")
    rules: list[Rule] = []

    def flag(key: str) -> bool:
        v = spec.get(key, False)
        if not isinstance(v, bool):
            raise ValidationError(f"{key} must be a boolean")
        return v

    if flag("required"):
        rules.append(required(msg or "Required"))
    if flag("not_empty"):
        rules.append(not_empty(msg or "Must not be empty"))
    if flag("email"):
        rules.append(email(msg or "Invalid email"))
    if flag("url"):
        rules.append(url(msg or "Invalid URL"))
    if flag("number"):
        rules.append(is_number())
    if flag("integer"):
        rules.append(integer())
    if "min_length" in spec or "max_length" in spec:
        rules.append(length(spec.get("min_length"), spec.get("max_length")))
    if "min" in spec or "max" in spec:
        rules.append(range(spec.get("min"), spec.get("max")))
    if "pattern" in spec:
        pm = spec.get("pattern_message", "Invalid format")
        if not isinstance(pm, str):
            raise ValidationError("pattern_message must be a string")
        rules.append(matches(spec["pattern"], pm))
    if "one_of" in spec:
        ov = spec["one_of"]
        if not isinstance(ov, list):
            raise ValidationError("one_of must be a list")
        rules.append(one_of(cast("list[Any]", ov)))
    if "matches_field" in spec:
        rules.append(matches_field(spec["matches_field"]))
    if not rules:
        return None
    return rules[0] if len(rules) == 1 else all_of(*rules)

"""Semantic Versioning 2.0.0: strict parsing and precedence.

Only the grammar of semver.org is accepted (no ``v`` prefix, no leading zeros
in numeric identifiers, no empty identifiers), so a version is always safe as
a directory name: it never contains ``/``, ``\\`` or ``..``.
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass

__all__ = ["Version", "is_newer", "parse_version"]

_NUM = r"0|[1-9]\d{0,17}"
_PRE_ID = r"0|[1-9]\d{0,17}|\d*[A-Za-z-][0-9A-Za-z-]*"
_RE = re.compile(
    rf"(?P<major>{_NUM})\.(?P<minor>{_NUM})\.(?P<patch>{_NUM})"
    rf"(?:-(?P<pre>(?:{_PRE_ID})(?:\.(?:{_PRE_ID}))*))?"
    r"(?:\+(?P<build>[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)
MAX_LENGTH = 128


@functools.total_ordering
@dataclass(frozen=True, eq=False)
class Version:
    major: int
    minor: int
    patch: int
    prerelease: tuple[str, ...] = ()
    build: tuple[str, ...] = ()

    @property
    def is_prerelease(self) -> bool:
        return bool(self.prerelease)

    def _key(self) -> tuple[object, ...]:
        # A release ranks above any of its prereleases; numeric identifiers
        # rank below alphanumeric ones and compare numerically (semver 11.4).
        pre: tuple[tuple[int, int | str], ...] = tuple(
            (0, int(p)) if p.isdigit() else (1, p) for p in self.prerelease
        )
        return (self.major, self.minor, self.patch, 0 if pre else 1, pre)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Version):
            return NotImplemented
        return self._key() == other._key()  # build metadata is ignored (semver 10)

    def __hash__(self) -> int:
        return hash(self._key())

    def __lt__(self, other: Version) -> bool:
        if not isinstance(other, Version):  # pyright: ignore[reportUnnecessaryIsInstance]
            return NotImplemented
        return self._key() < other._key()

    def __str__(self) -> str:
        s = f"{self.major}.{self.minor}.{self.patch}"
        if self.prerelease:
            s += "-" + ".".join(self.prerelease)
        if self.build:
            s += "+" + ".".join(self.build)
        return s


def parse_version(text: str) -> Version:
    """Parse a strict SemVer 2.0.0 string; ``ValueError`` if malformed."""
    if not isinstance(text, str) or len(text) > MAX_LENGTH:  # pyright: ignore[reportUnnecessaryIsInstance]
        raise ValueError("version must be a SemVer string of at most 128 characters")
    m = _RE.fullmatch(text)
    if m is None:
        raise ValueError(f"invalid SemVer 2.0.0 version {text[:64]!r}")
    pre = tuple(m["pre"].split(".")) if m["pre"] else ()
    build = tuple(m["build"].split(".")) if m["build"] else ()
    return Version(int(m["major"]), int(m["minor"]), int(m["patch"]), pre, build)


def is_newer(candidate: str | Version, current: str | Version) -> bool:
    c = candidate if isinstance(candidate, Version) else parse_version(candidate)
    r = current if isinstance(current, Version) else parse_version(current)
    return c > r

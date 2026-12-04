"""Typed update errors.

Every failure of the update path is an :class:`UpdateError`; each kind has its
own subclass so a manual "check for updates" can tell the user what to do.
Messages never contain credentials (tokens are not formatted into any message,
URL or log record).
"""

from __future__ import annotations

from ..errors import NeutralinoError, ValidationError

__all__ = [
    "ConfigError",
    "GhMissingError",
    "IntegrityError",
    "InvalidManifestError",
    "LockedError",
    "NetworkError",
    "NoReleaseError",
    "NotFoundError",
    "RateLimitedError",
    "UnauthorizedError",
    "UnsafeArchiveError",
    "UnsafeUrlError",
    "UpdateError",
    "WrongApplicationError",
    "WrongPlatformError",
]


class UpdateError(NeutralinoError):
    """Base class of update failures. ``hint`` is an actionable next step."""

    def __init__(self, message: str, *, hint: str = "") -> None:
        super().__init__(f"{message} ({hint})" if hint else message)
        self.hint = hint


class ConfigError(UpdateError, ValidationError):
    """``app.toml`` is missing, malformed or has unknown/invalid keys."""


class NoReleaseError(UpdateError):
    """The repository exists but has no (matching) published release."""


class NotFoundError(UpdateError):
    """The repository or manifest does not exist, or this account cannot see it."""


class GhMissingError(UpdateError):
    """Access needs credentials but none are available (no token, no ``gh``)."""


class UnauthorizedError(UpdateError):
    """Credentials were rejected or do not grant read access."""


class RateLimitedError(UpdateError):
    """The API rate limit is exhausted; checks are paused until ``retry_at``."""

    def __init__(self, message: str, *, retry_at: float, hint: str = "") -> None:
        super().__init__(message, hint=hint)
        self.retry_at = retry_at


class NetworkError(UpdateError):
    """Connection, timeout, TLS or unexpected HTTP failure."""


class UnsafeUrlError(UpdateError):
    """A URL is not https (plain http is accepted for loopback hosts only)."""


class InvalidManifestError(UpdateError):
    """The manifest is not valid JSON or violates the schema."""


class WrongApplicationError(InvalidManifestError):
    """The manifest (or archive) belongs to another application id."""


class WrongPlatformError(UpdateError):
    """The release has no asset for this platform."""


class IntegrityError(UpdateError):
    """Downloaded bytes do not match the manifest's size or SHA-256."""


class UnsafeArchiveError(UpdateError):
    """An archive member escapes the target, is a link/device, duplicates or bombs."""


class LockedError(UpdateError):
    """Another process holds the per-application lock."""

"""Optional per-application updates from GitHub Releases or a manifest URL.

Distinct from the native runtime updater (``Application.updater``, the
Neutralino ``updater.*`` API): this package installs complete application
versions side by side and switches between them at launch.

Typical use inside an application::

    from neutralino.updates import UpdateManager, load_config, start_background_checks

    updates = UpdateManager(load_config("app.toml"))
    # ... once the backend and the page are ready:
    updates.confirm_healthy()
    start_background_checks(app, updates)

See ``docs/updates.md`` for configuration, layout, security policy and
rollback semantics.
"""

from __future__ import annotations

from .archive import ArchiveLimits, extract_archive
from .config import AppConfig, AppSection, PackageSection, UpdatesConfig, load_config, parse_config
from .errors import (
    ConfigError,
    GhMissingError,
    IntegrityError,
    InvalidManifestError,
    LockedError,
    NetworkError,
    NoReleaseError,
    NotFoundError,
    RateLimitedError,
    UnauthorizedError,
    UnsafeArchiveError,
    UnsafeUrlError,
    UpdateError,
    WrongApplicationError,
    WrongPlatformError,
)
from .manager import (
    BackgroundChecker,
    InstallPaths,
    UpdateManager,
    UpdateResult,
    UpdateStatus,
    confirm_healthy,
    start_background_checks,
)
from .manifest import PLATFORMS, Asset, Manifest, current_platform, parse_manifest
from .semver import Version, is_newer, parse_version
from .sources import GitHubSource, UrlSource, find_github_token

__all__ = [
    "PLATFORMS",
    "AppConfig",
    "AppSection",
    "ArchiveLimits",
    "Asset",
    "BackgroundChecker",
    "ConfigError",
    "GhMissingError",
    "GitHubSource",
    "InstallPaths",
    "IntegrityError",
    "InvalidManifestError",
    "LockedError",
    "Manifest",
    "NetworkError",
    "NoReleaseError",
    "NotFoundError",
    "PackageSection",
    "RateLimitedError",
    "UnauthorizedError",
    "UnsafeArchiveError",
    "UnsafeUrlError",
    "UpdateError",
    "UpdateManager",
    "UpdateResult",
    "UpdateStatus",
    "UpdatesConfig",
    "UrlSource",
    "Version",
    "WrongApplicationError",
    "WrongPlatformError",
    "confirm_healthy",
    "current_platform",
    "extract_archive",
    "find_github_token",
    "is_newer",
    "load_config",
    "parse_config",
    "parse_manifest",
    "parse_version",
    "start_background_checks",
]

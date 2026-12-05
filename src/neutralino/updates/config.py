"""Typed loader for the per-application ``app.toml`` (P07 shared contract).

See ``reports/consolidation/p07/app-config-schema.md`` and ``docs/updates.md``.
Unknown sections and keys are errors; every value is type-checked (a TOML
boolean is never accepted where a number is expected and vice versa).
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, Literal, cast

from .. import _appconfig
from ..errors import ValidationError
from .errors import ConfigError, UnsafeUrlError

__all__ = [
    "AppConfig",
    "AppSection",
    "PackageSection",
    "UpdatesConfig",
    "load_config",
    "parse_config",
]

MAX_CONFIG_BYTES = 256 * 1024

Provider = Literal["github", "url"]
Auth = Literal["auto", "public", "private"]
Channel = Literal["stable", "prerelease"]
Activation = Literal["next-start", "prompt"]


@dataclass(frozen=True)
class AppSection:
    id: str
    name: str
    version: str
    entry: str = "app.py"


@dataclass(frozen=True)
class UpdatesConfig:
    enabled: bool = False
    provider: Provider = "github"
    repository: str | None = None
    url: str | None = None
    github_url: str = "https://github.com"  # GitHub Enterprise: its web address
    auth: Auth = "auto"
    channel: Channel = "stable"
    check_on_startup: bool = True
    check_interval_hours: float = 24
    silent_on_failure: bool = True
    activation: Activation = "next-start"
    keep_versions: int = 2


@dataclass(frozen=True)
class PackageSection:
    requirements: str | None = None
    python: str | None = None


@dataclass(frozen=True)
class AppConfig:
    app: AppSection
    updates: UpdatesConfig = field(default_factory=UpdatesConfig)
    package: PackageSection | None = None
    path: Path | None = None


def _err(msg: str) -> ConfigError:
    return ConfigError(f"app.toml: {msg}")


def _str(section: str, t: Mapping[str, Any], key: str, default: str | None = None) -> str:
    v = t.get(key, default)
    if v is None:
        raise _err(f"[{section}] {key} is required")
    if not isinstance(v, str) or not v or len(v) > 1024 or any(ord(c) < 32 for c in v):
        raise _err(f"[{section}] {key} must be a non-empty single-line string")
    return v


def _bool(section: str, t: Mapping[str, Any], key: str, default: bool) -> bool:
    v = t.get(key, default)
    if not isinstance(v, bool):
        raise _err(f"[{section}] {key} must be true or false")
    return v


def _choice(
    section: str, t: Mapping[str, Any], key: str, default: str, allowed: tuple[str, ...]
) -> str:
    v = t.get(key, default)
    if v not in allowed:
        raise _err(f"[{section}] {key} must be one of {', '.join(allowed)}")
    return cast("str", v)


def _relative(section: str, key: str, value: str) -> str:
    p = PurePosixPath(value)
    if (
        "\\" in value
        or p.is_absolute()
        or re.match(r"^[A-Za-z]:", value)
        or any(part in ("..", "") for part in value.split("/"))
    ):
        raise _err(f"[{section}] {key} must be a relative path inside the project")
    return value


def parse_config(text: str, *, source: str = "app.toml", path: Path | None = None) -> AppConfig:
    """Validate ``app.toml`` text into an :class:`AppConfig`.

    Structure, unknown keys and value types are checked by the shared loader
    (``neutralino._appconfig.load_app_toml_text``, also used by ``init`` and the
    managed packager); this adds the update-specific rules (choices, ranges,
    provider/repository/url consistency, URL policy, relative paths).
    With ``path``, a ``pyproject.toml`` next to it supplies the version and
    Python range that ``app.toml`` leaves out (spec 23 D2).
    """
    try:
        pyproject = _appconfig.read_pyproject(path.parent) if path is not None else None
        base = _appconfig.load_app_toml_text(text, source=source, pyproject=pyproject)
    except ValidationError as e:
        if isinstance(e, ConfigError):
            raise
        raise ConfigError(str(e)) from None
    app = AppSection(
        id=base.id,
        name=base.name,
        version=base.version,
        entry=_relative("app", "entry", _str("app", {"entry": base.entry}, "entry")),
    )
    updates = _parse_updates(base.updates) if base.updates else UpdatesConfig()
    package = None
    if base.package:
        p = base.package
        package = PackageSection(
            requirements=_relative("package", "requirements", _str("package", p, "requirements"))
            if "requirements" in p
            else None,
            python=_str("package", p, "python") if "python" in p else None,
        )
    return AppConfig(app=app, updates=updates, package=package, path=path)


def github_api_base(github_url: str) -> str:
    """REST API base of a GitHub host: ``https://api.github.com`` for github.com,
    ``<url>/api/v3`` for GitHub Enterprise Server (and test fakes)."""
    url = github_url.rstrip("/")
    return "https://api.github.com" if url == "https://github.com" else f"{url}/api/v3"


def _github_url(u: Mapping[str, Any]) -> str:
    import urllib.parse

    from ._http import check_url

    v = u.get("github_url", "https://github.com")
    if not isinstance(v, str):
        raise _err("[updates] github_url must be a string")
    v = v.rstrip("/")
    try:
        check_url(v)
    except UnsafeUrlError as e:
        raise _err(f"[updates] github_url: {e}") from None
    parts = urllib.parse.urlsplit(v)
    if parts.path or parts.query or parts.fragment:
        raise _err('[updates] github_url is the host address only, e.g. "https://ghe.example.com"')
    # Canonical form (lower-case scheme and host, no default port), so that any
    # spelling of github.com maps to api.github.com in github_api_base.
    scheme, host, port = parts.scheme.lower(), parts.hostname or "", parts.port
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != {"https": 443, "http": 80}.get(scheme):
        host = f"{host}:{port}"
    return f"{scheme}://{host}"


def _parse_updates(u: Mapping[str, Any]) -> UpdatesConfig:
    from ._http import check_url

    enabled = _bool("updates", u, "enabled", True)
    provider = _choice("updates", u, "provider", "github", ("github", "url"))
    repository: str | None = None
    url: str | None = None
    github_url = "https://github.com"
    if provider == "github":
        if "url" in u:
            raise _err('[updates] url is only valid with provider = "url"')
        github_url = _github_url(u)
        repository = _str("updates", u, "repository")
        try:
            _appconfig.validate_repository(repository)
        except ValidationError:
            raise _err('[updates] repository must be "owner/name"') from None
    else:
        for key in ("repository", "github_url"):
            if key in u:
                raise _err(f'[updates] {key} is only valid with provider = "github"')
        url = _str("updates", u, "url")
        try:
            check_url(url)
        except UnsafeUrlError as e:
            raise _err(f"[updates] url: {e}") from None
    interval = u.get("check_interval_hours", 24)
    if (
        isinstance(interval, bool)
        or not isinstance(interval, (int, float))
        or not math.isfinite(interval)
        or not 0 <= interval <= 24 * 366
    ):
        raise _err("[updates] check_interval_hours must be a number from 0 to 8784")
    keep = u.get("keep_versions", 2)
    if isinstance(keep, bool) or not isinstance(keep, int) or not 1 <= keep <= 20:
        raise _err("[updates] keep_versions must be an integer from 1 to 20")
    return UpdatesConfig(
        enabled=enabled,
        provider=cast("Provider", provider),
        repository=repository,
        url=url,
        github_url=github_url,
        auth=cast("Auth", _choice("updates", u, "auth", "auto", ("auto", "public", "private"))),
        channel=cast(
            "Channel", _choice("updates", u, "channel", "stable", ("stable", "prerelease"))
        ),
        check_on_startup=_bool("updates", u, "check_on_startup", True),
        check_interval_hours=float(interval),
        silent_on_failure=_bool("updates", u, "silent_on_failure", True),
        activation=cast(
            "Activation",
            _choice("updates", u, "activation", "next-start", ("next-start", "prompt")),
        ),
        keep_versions=keep,
    )


def load_config(path: str | os.PathLike[str]) -> AppConfig:
    """Read and validate ``app.toml``."""
    p = Path(path)
    try:
        with p.open("rb") as f:
            raw = f.read(MAX_CONFIG_BYTES + 1)
    except OSError as e:
        raise ConfigError(f"cannot read {p}: {e.strerror or e}") from None
    if len(raw) > MAX_CONFIG_BYTES:
        raise _err(f"larger than {MAX_CONFIG_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise _err("not UTF-8") from None
    return parse_config(text, source=str(p), path=p.resolve())

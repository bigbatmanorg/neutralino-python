"""Release manifest (``manifest.json``) schema and platform names.

Schema version 1::

    {
      "schema_version": 1,
      "applicationId": "org.example.inventory",
      "version": "1.2.0",
      "assets": {
        "linux-x86_64": {"name": "inventory-1.2.0-linux-x86_64.tar.gz",
                          "url": "inventory-1.2.0-linux-x86_64.tar.gz",
                          "sha256": "<64 lowercase hex>", "size": 123456}
      }
    }

``url`` may be relative (resolved against the manifest's URL) or absolute.
The legacy ``update.json`` format (no ``schema_version``, ``linux_x64`` key, no
``name``) is still read: the key is mapped to ``linux-x86_64`` and the name is
the URL's last path segment.
"""

from __future__ import annotations

import json
import platform as _platform
import re
import sys
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, cast

from .errors import InvalidManifestError, WrongApplicationError, WrongPlatformError
from .semver import Version, parse_version

__all__ = [
    "MANIFEST_NAME",
    "MAX_ASSET_BYTES",
    "MAX_MANIFEST_BYTES",
    "PLATFORMS",
    "SCHEMA_VERSION",
    "Asset",
    "Manifest",
    "current_platform",
    "parse_manifest",
]

SCHEMA_VERSION = 1
MANIFEST_NAME = "manifest.json"
LEGACY_MANIFEST_NAME = "update.json"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_ASSET_BYTES = 1 << 30
PLATFORMS = ("linux-x86_64", "windows-x86_64", "macos-arm64", "macos-x86_64")
_LEGACY_PLATFORMS = {"linux_x64": "linux-x86_64"}
ASSET_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,199}")
_SHA_RE = re.compile(r"[0-9a-f]{64}")


def current_platform(system: str | None = None, machine: str | None = None) -> str:
    """This machine's platform key (``linux-x86_64`` ...); ``WrongPlatformError`` if unknown."""
    system = system or sys.platform
    machine = (machine or _platform.machine()).lower()
    arch = {"x86_64": "x86_64", "amd64": "x86_64", "arm64": "arm64", "aarch64": "arm64"}.get(
        machine, machine
    )
    if system.startswith("linux"):
        os_name = "linux"
    elif system.startswith("win"):
        os_name = "windows"
    elif system == "darwin":
        os_name = "macos"
    else:
        os_name = system
    key = f"{os_name}-{arch}"
    if key not in PLATFORMS:
        raise WrongPlatformError(f"no release builds exist for platform {key}")
    return key


@dataclass(frozen=True)
class Asset:
    platform: str
    name: str
    url: str
    sha256: str
    size: int

    @property
    def archive_format(self) -> str:
        return "zip" if self.name.endswith(".zip") else "tar.gz"


@dataclass(frozen=True)
class Manifest:
    application_id: str
    version: str
    assets: Mapping[str, Asset]
    schema_version: int = SCHEMA_VERSION

    @property
    def parsed_version(self) -> Version:
        return parse_version(self.version)

    def asset_for(self, platform: str) -> Asset:
        asset = self.assets.get(platform)
        if asset is None:
            have = ", ".join(sorted(self.assets)) or "none"
            raise WrongPlatformError(
                f"release {self.version} has no build for {platform} (available: {have})"
            )
        return asset

    def to_json(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "applicationId": self.application_id,
            "version": self.version,
            "assets": {
                k: {"name": a.name, "url": a.url, "sha256": a.sha256, "size": a.size}
                for k, a in sorted(self.assets.items())
            },
        }


def _bad(msg: str) -> InvalidManifestError:
    return InvalidManifestError(f"invalid manifest: {msg}")


def _parse_asset(platform: str, raw: Any, legacy: bool, max_size: int) -> Asset:
    if not isinstance(raw, dict):
        raise _bad(f"asset {platform} must be an object")
    a = cast("dict[str, Any]", raw)
    url, sha, size = a.get("url"), a.get("sha256"), a.get("size")
    name = a.get("name")
    if legacy and name is None and isinstance(url, str):
        name = urllib.parse.unquote(urllib.parse.urlsplit(url).path.rsplit("/", 1)[-1])
    if not isinstance(name, str) or not ASSET_NAME_RE.fullmatch(name) or ".." in name:
        raise _bad(f"asset {platform} has a missing or unsafe name")
    if not (name.endswith(".tar.gz") or name.endswith(".zip")):
        raise _bad(f"asset {platform} must be a .tar.gz or .zip archive")
    if not isinstance(url, str) or not url or len(url) > 4096:
        raise _bad(f"asset {platform} has no url")
    if not isinstance(sha, str) or not _SHA_RE.fullmatch(sha):
        raise _bad(f"asset {platform} sha256 must be 64 lowercase hex digits")
    if isinstance(size, bool) or not isinstance(size, int) or not 0 < size <= max_size:
        raise _bad(f"asset {platform} size must be an integer from 1 to {max_size}")
    return Asset(platform, name, url, sha, size)


def parse_manifest(
    data: bytes | str | Mapping[str, Any],
    *,
    application_id: str | None = None,
    max_asset_bytes: int = MAX_ASSET_BYTES,
) -> Manifest:
    """Validate a manifest document. ``application_id`` (if given) must match."""
    if isinstance(data, (bytes, str)):
        if len(data) > MAX_MANIFEST_BYTES:
            raise _bad(f"larger than {MAX_MANIFEST_BYTES} bytes")
        try:
            decoded: Any = json.loads(data)
        except (ValueError, RecursionError):
            raise _bad("not valid JSON") from None
    else:
        decoded = data
    if not isinstance(decoded, dict):
        raise _bad("top level must be an object")
    d = cast("dict[str, Any]", decoded)
    schema = d.get("schema_version")
    legacy = schema is None
    if not legacy and (isinstance(schema, bool) or schema != SCHEMA_VERSION):
        raise _bad(f"unsupported schema_version {schema!r} (this updater reads {SCHEMA_VERSION})")
    app_id = d.get("applicationId")
    if not isinstance(app_id, str) or not app_id:
        raise _bad("applicationId is missing")
    if application_id is not None and app_id != application_id:
        raise WrongApplicationError(
            f"manifest is for application {app_id[:128]!r}, not {application_id!r}"
        )
    version = d.get("version")
    if not isinstance(version, str):
        raise _bad("version is missing")
    try:
        parse_version(version)
    except ValueError as e:
        raise _bad(str(e)) from None
    raw_assets = d.get("assets")
    if not isinstance(raw_assets, dict) or not raw_assets:
        raise _bad("assets must be a non-empty object")
    assets: dict[str, Asset] = {}
    for key, raw in cast("dict[str, Any]", raw_assets).items():
        platform = _LEGACY_PLATFORMS.get(key, key) if legacy else key
        if platform not in PLATFORMS:
            continue  # a platform this updater does not know is ignored, not an error
        assets[platform] = _parse_asset(platform, raw, legacy, max_asset_bytes)
    return Manifest(app_id, version, assets, SCHEMA_VERSION if legacy else schema)

"""Project templates for ``neutralino init --template`` and the shared
per-application ``app.toml`` (reports/consolidation/p07/app-config-schema.md).

Templates live in the wheel under ``neutralino/templates/<name>/``:

* ``python-ui`` - a pure Python ``neutralino.ui`` app (no Node files).
* ``hybrid`` - ``python-ui`` plus a plain-JS custom component and a stylesheet.
* ``react`` - ``python-ui`` plus a React custom component compiled with Vite;
  the compiled module is part of the template, so Node is a development-only
  tool for changing the widget.
* ``vanilla`` - the original scaffold (``neutralino init`` without
  ``--template``: plain HTML/JS frontend and ``python-bridge.mjs``) plus
  ``app.toml``.

Files are written with the scaffold's no-clobber policy (``devtools._write_files``):
existing different files are conflicts unless ``force``; links are never followed.
"""

from __future__ import annotations

import fnmatch
import json
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from importlib import resources as importlib_resources
from pathlib import Path, PurePosixPath
from typing import Any, cast

from .errors import ValidationError

__all__ = [
    "TEMPLATES",
    "AppConfig",
    "load_app_toml",
    "render_app_toml",
    "scaffold_template",
    "validate_repository",
    "validate_semver",
]

TEMPLATES = ("python-ui", "hybrid", "vanilla", "react")
# template -> directories layered in order (a later layer replaces a file of an earlier one)
_LAYERS: dict[str, tuple[str, ...]] = {
    "python-ui": ("python-ui",),
    "hybrid": ("python-ui", "hybrid"),
    "react": ("python-ui", "react"),
}
# Copied byte for byte (compiled or vendored output, never templated).
_VERBATIM = frozenset({"components/widget.mjs", "frontend/neutralino.js"})
_TEXT_SUFFIXES = (".py", ".json", ".html", ".js", ".css", ".txt", ".md", ".toml")

_APP_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]{0,127}")
_REPO_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
_SEMVER_RE = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)


def _template_dir(name: str) -> Path:
    return Path(str(importlib_resources.files("neutralino").joinpath(f"templates/{name}")))


def validate_app_id(app_id: str) -> str:
    """Same rule as ``ui.Application(app_id=)`` (``ui._desktop.validate_app_id``)."""
    from .ui._desktop import validate_app_id as check

    if not _APP_ID_RE.fullmatch(app_id):
        raise ValidationError(
            f"--app-id {app_id!r}: use letters, digits, '_' and '.', starting with a letter or "
            "digit (at most 128 characters), e.g. org.example.myapp"
        )
    return check(app_id)


def validate_repository(repo: str) -> str:
    if not _REPO_RE.fullmatch(repo) or repo.split("/")[1] in (".", ".."):
        raise ValidationError(f"--repo {repo!r}: expected owner/name (a GitHub repository)")
    return repo


def validate_semver(version: str) -> str:
    if not _SEMVER_RE.fullmatch(version):
        raise ValidationError(f"version {version!r} is not SemVer 2.0.0 (e.g. 1.2.0)")
    return version


def _toml_str(text: str) -> str:
    """A TOML basic string (JSON escapes are valid TOML escapes; control
    characters other than tab are escaped by json.dumps, DEL is refused upstream)."""
    return json.dumps(text, ensure_ascii=False)


def render_app_toml(
    *,
    app_id: str,
    name: str,
    version: str = "0.1.0",
    entry: str = "app.py",
    updates_repo: str | None = None,
    package: bool = True,
) -> str:
    lines = [
        "# Application metadata read by neutralino build and neutralino.updates.",
        "# Schema: docs/packaging.md (unknown keys are errors).",
        "[app]",
        f"id = {_toml_str(app_id)}",
        f"name = {_toml_str(name)}",
        f"version = {_toml_str(version)}",
        f"entry = {_toml_str(entry)}",
    ]
    if updates_repo is not None:
        lines += [
            "",
            "[updates]",
            "enabled = true",
            'provider = "github"',
            f"repository = {_toml_str(updates_repo)}",
            'auth = "auto"',
            'channel = "stable"',
            "check_on_startup = true",
            "check_interval_hours = 24",
            "silent_on_failure = true",
            'activation = "next-start"',
            "keep_versions = 2",
        ]
    if package:
        lines += [
            "",
            "[package]",
            'requirements = "requirements.txt"',
            'python = ">=3.11"',
        ]
    text = "\n".join(lines) + "\n"
    load_app_toml_text(text)  # what we write is what we read
    return text


def _escape_for(suffix: str, text: str) -> str:
    """``text`` safe inside a string literal / text node of a ``suffix`` file."""
    from .devtools import _escape_for as escape  # pyright: ignore[reportPrivateUsage]

    if suffix == ".toml":
        return _toml_str(text)[1:-1]
    return escape(suffix, text)


def _check_name(title: str) -> str:
    if not title or len(title) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValidationError("--name must be 1-200 characters without control characters")
    return title


def scaffold_template(
    dest: Path,
    template: str,
    *,
    name: str | None = None,
    app_id: str | None = None,
    updates_repo: str | None = None,
    force: bool = False,
) -> Any:
    """Write ``template`` into ``dest``; returns the ``devtools.WriteReport``."""
    from .devtools import (
        _companion_files,  # pyright: ignore[reportPrivateUsage]
        _write_files,  # pyright: ignore[reportPrivateUsage]
        slugify,
    )

    if template not in TEMPLATES:
        raise ValidationError(f"--template {template!r}: choose one of {', '.join(TEMPLATES)}")
    dest = dest.resolve()
    title = _check_name(name or dest.name.replace("-", " ").replace("_", " ").title() or "App")
    slug = slugify(name or dest.name)
    app_id = validate_app_id(app_id or "org.example." + (re.sub(r"[^a-z0-9]", "", slug) or "app"))
    if updates_repo is not None:
        validate_repository(updates_repo)
    plain = {"__APP_ID__": app_id, "__SLUG__": slug}  # [A-Za-z0-9_.-] only
    files: dict[str, str | bytes] = {}
    layers = _LAYERS.get(template, ("default",))
    for layer in layers:
        root = _template_dir(layer)
        for path in sorted(root.rglob("*")):
            if path.is_dir() or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(root).as_posix()
            if rel == "gitignore.txt":
                rel = ".gitignore"
            if path.suffix in _TEXT_SUFFIXES and rel not in _VERBATIM:
                text = path.read_text("utf-8")
                for k, v in plain.items():
                    text = text.replace(k, v)
                quoted = _escape_for(path.suffix, title)
                text = text.replace("__TITLE__", quoted).replace("__NAME__", quoted)
                files[rel] = text
            else:
                files[rel] = path.read_bytes()
    if template == "vanilla":
        for fname, text in _companion_files().items():
            files[f"frontend/{fname}"] = text
    files["app.toml"] = render_app_toml(
        app_id=app_id,
        name=title,
        updates_repo=updates_repo,
        package=template != "vanilla",
    )
    dest.mkdir(parents=True, exist_ok=True)
    return _write_files(dest, files, force)


# ------------------------------------------------------------------ app.toml
_APP_KEYS = {"id", "name", "version", "entry", "icon"}
_UPDATE_KEYS = {
    "enabled": bool,
    "provider": str,
    "repository": str,
    "url": str,
    "github_url": str,
    "auth": str,
    "channel": str,
    "check_on_startup": bool,
    "check_interval_hours": (int, float),
    "silent_on_failure": bool,
    "activation": str,
    "keep_versions": int,
}
_PACKAGE_KEYS = {"requirements": str, "python": str, "exclude": list}


def exclude_match(rel: str, patterns: Sequence[str]) -> str | None:
    """The first ``[package].exclude`` pattern that matches the project-relative
    POSIX path ``rel`` or one of its parent folders (an excluded folder takes
    everything in it), else None. Patterns are ``fnmatch`` globs matched
    against the whole path (``*`` also matches ``/``), case-sensitively."""
    parts = rel.split("/")
    for i in range(1, len(parts) + 1):
        prefix = "/".join(parts[:i])
        for pattern in patterns:
            if fnmatch.fnmatchcase(prefix, pattern):
                return pattern
    return None


def _check_excludes(value: object, entry: str, source: str) -> None:
    where = f"{source}: [package].exclude"
    if not isinstance(value, list) or not all(
        isinstance(p, str) for p in cast("list[object]", value)
    ):
        raise ValidationError(f"{where} must be a list of strings (glob patterns)")
    for pattern in cast("list[str]", value):
        if not pattern:
            raise ValidationError(f"{where}: empty pattern")
        segments = pattern.split("/")
        if (
            pattern.startswith("/")
            or "\\" in pattern
            or any(s in ("", ".", "..") for s in segments)
        ):
            raise ValidationError(
                f"{where}: {pattern!r} must be a relative POSIX path pattern "
                "(no leading /, no \\, no empty, . or .. parts)"
            )
        if exclude_match("app.toml", [pattern]):
            raise ValidationError(f"{where}: {pattern!r} would exclude app.toml")
        if exclude_match(PurePosixPath(entry).as_posix(), [pattern]):
            raise ValidationError(f"{where}: {pattern!r} would exclude the entry point {entry}")


@dataclass(frozen=True)
class AppConfig:
    id: str
    name: str
    version: str
    entry: str
    updates: dict[str, Any] = field(default_factory=dict[str, Any])
    package: dict[str, Any] = field(default_factory=dict[str, Any])
    icon: str | None = None
    """``[app].icon``: a PNG path relative to app.toml (spec 24 D1)."""


def load_app_toml(path: Path) -> AppConfig:
    try:
        text = path.read_text("utf-8")
    except OSError as e:
        raise ValidationError(f"{path}: {e.strerror or e}") from None
    return load_app_toml_text(text, source=str(path))


def _typed(section: str, data: dict[str, Any], schema: dict[str, Any], source: str) -> None:
    for key, value in data.items():
        if key not in schema:
            raise ValidationError(f"{source}: unknown key [{section}].{key}")
        kind = schema[key]
        if isinstance(value, bool) and kind is not bool:
            raise ValidationError(f"{source}: [{section}].{key} has the wrong type")
        if not isinstance(value, kind):
            raise ValidationError(f"{source}: [{section}].{key} has the wrong type")


def load_app_toml_text(text: str, *, source: str = "app.toml") -> AppConfig:
    """Parse and validate ``app.toml``; unknown sections and keys are errors.
    ``[updates]`` keys are type-checked here; their semantics belong to
    ``neutralino.updates``."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise ValidationError(f"{source}: {e}") from None
    extra = set(data) - {"app", "updates", "package"}
    if extra:
        raise ValidationError(f"{source}: unknown section(s) {', '.join(sorted(extra))}")
    app = data.get("app")
    if not isinstance(app, dict):
        raise ValidationError(f"{source}: the [app] section is required")
    app = cast("dict[str, Any]", app)
    unknown = set(app) - _APP_KEYS
    if unknown:
        raise ValidationError(f"{source}: unknown key(s) in [app]: {', '.join(sorted(unknown))}")
    for key in ("id", "name", "version"):
        if not isinstance(app.get(key), str):
            raise ValidationError(f"{source}: [app].{key} (a string) is required")
    entry = app.get("entry", "app.py")
    if not isinstance(entry, str):
        raise ValidationError(f"{source}: [app].entry must be a string")
    try:
        validate_app_id(app["id"])
        _check_name(app["name"])
        validate_semver(app["version"])
    except ValidationError as e:
        raise ValidationError(f"{source}: {e}") from None
    updates = cast("dict[str, Any]", data.get("updates", {}))
    package = cast("dict[str, Any]", data.get("package", {}))
    for section, value, schema in (
        ("updates", updates, _UPDATE_KEYS),
        ("package", package, _PACKAGE_KEYS),
    ):
        if not isinstance(value, dict):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError(f"{source}: [{section}] must be a table")
        if section == "package" and "exclude" in value:
            _check_excludes(value["exclude"], entry, source)
        _typed(section, value, schema, source)
    if updates.get("provider") == "github" and "repository" in updates:
        validate_repository(updates["repository"])
    icon = app.get("icon")
    if icon is not None:
        _check_icon_path(icon, package.get("exclude", []), source)
    return AppConfig(app["id"], app["name"], app["version"], entry, updates, package, icon)


def _check_icon_path(value: object, excludes: list[str], source: str) -> None:
    where = f"{source}: [app].icon"
    if not isinstance(value, str) or not value:
        raise ValidationError(f'{where} must be a path (a string), e.g. "icon.png"')
    segments = value.split("/")
    if value.startswith("/") or "\\" in value or any(s in ("", ".", "..") for s in segments):
        raise ValidationError(
            f"{where}: {value!r} must be a relative POSIX path inside the project "
            "(no leading /, no \\, no empty, . or .. parts)"
        )
    if not value.lower().endswith(".png"):
        raise ValidationError(f"{where}: {value!r} must be a PNG file (.png)")
    if exclude_match(value, excludes):
        raise ValidationError(f"{where}: {value!r} is excluded by [package].exclude")

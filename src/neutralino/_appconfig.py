"""The per-application ``app.toml`` and the project payload rules: reading and
validating ``app.toml`` (with the version and Python range merged from
``pyproject.toml``), and the one rule set that decides what a build ships.
Used at run time (application metadata, the window icon, updates) and by the
development tools; it imports nothing from ``neutralino.development``.
(reports/consolidation/p07/app-config-schema.md)"""

from __future__ import annotations

import fnmatch
import json
import re
import tomllib
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any, cast

from .errors import ValidationError

_APP_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.]{0,127}")
_REPO_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})/[A-Za-z0-9._-]{1,100}")
_SEMVER_RE = re.compile(
    r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)(?:\.(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*))*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
)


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


def check_name(title: str) -> str:
    if not title or len(title) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValidationError("--name must be 1-200 characters without control characters")
    return title


def validate_semver(version: str) -> str:
    if not _SEMVER_RE.fullmatch(version):
        raise ValidationError(f"version {version!r} is not SemVer 2.0.0 (e.g. 1.2.0)")
    return version


def toml_str(text: str) -> str:
    """A TOML basic string (JSON escapes are valid TOML escapes; control
    characters other than tab are escaped by json.dumps, DEL is refused upstream)."""
    return json.dumps(text, ensure_ascii=False)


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
    return load_app_toml_text(text, source=str(path), pyproject=read_pyproject(path.parent))


@dataclass(frozen=True)
class PyProject:
    """``[project]`` of the ``pyproject.toml`` next to ``app.toml`` (spec 23 D2)."""

    source: str
    version: object = None
    requires_python: object = None
    dynamic: tuple[str, ...] = ()


def read_pyproject(directory: Path) -> PyProject | None:
    """The ``[project]`` table of ``directory/pyproject.toml``; None when there
    is no such file or it has no ``[project]`` table (then nothing changes)."""
    path = directory / "pyproject.toml"
    if not path.is_file():
        return None
    try:
        data = tomllib.loads(path.read_text("utf-8"))
    except OSError as e:
        raise ValidationError(f"{path}: {e.strerror or e}") from None
    except tomllib.TOMLDecodeError as e:
        raise ValidationError(f"{path}: {e}") from None
    project = data.get("project")
    if not isinstance(project, dict):
        return None
    project = cast("dict[str, Any]", project)
    dynamic = project.get("dynamic", [])
    return PyProject(
        str(path),
        project.get("version"),
        project.get("requires-python"),
        tuple(str(d) for d in cast("list[Any]", dynamic)) if isinstance(dynamic, list) else (),
    )


def find_app_toml(start: Path | None) -> Path | None:
    """The ``app.toml`` of the code in ``start``: in that folder, else, when
    ``start`` is a package (the ``init --uv`` layout), in its parent."""
    if start is None:
        return None
    places = [start]
    if (start / "__init__.py").is_file():
        places.append(start.parent)
    for d in places:
        if (d / "app.toml").is_file():
            return d / "app.toml"
    return None


PACKAGE_METADATA = "_app_metadata.json"
_PACKAGE_METADATA_KEYS = {"id", "name", "distribution", "icon"}


@dataclass(frozen=True)
class PackageMetadata:
    """``<package>/_app_metadata.json``: the desktop identity an installed
    wheel carries (it has no ``app.toml``). Generated from ``app.toml``; the
    version is the installed distribution's (F00 decision, PKG-INIT-UV-001)."""

    path: Path
    id: str
    name: str
    distribution: str
    icon: str | None
    """Relative to the package directory, ``/``-separated."""


def find_package_metadata(start: Path | None) -> Path | None:
    """``start/_app_metadata.json`` when ``start`` is a package that has one."""
    if start is None or not (start / "__init__.py").is_file():
        return None
    path = start / PACKAGE_METADATA
    return path if path.is_file() else None


def load_package_metadata(path: Path) -> PackageMetadata:
    try:
        data = json.loads(path.read_text("utf-8"))
    except OSError as e:
        raise ValidationError(f"{path}: {e.strerror or e}") from None
    except ValueError as e:
        raise ValidationError(f"{path}: not valid JSON ({e})") from None
    if not isinstance(data, dict):
        raise ValidationError(f"{path}: must be a JSON object")
    data = cast("dict[str, Any]", data)
    unknown = sorted(set(data) - _PACKAGE_METADATA_KEYS)
    if unknown:
        raise ValidationError(f"{path}: unknown key {unknown[0]!r}")
    for key in ("id", "name", "distribution"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise ValidationError(f"{path}: {key!r} (a string) is required")
    icon = data.get("icon")
    if icon is not None and (
        not isinstance(icon, str)
        or not icon
        or icon.startswith("/")
        or "\\" in icon
        or ".." in icon.split("/")
    ):
        raise ValidationError(f"{path}: 'icon' must be a relative path inside the package")
    validate_app_id(data["id"])
    check_name(data["name"])
    return PackageMetadata(path, data["id"], data["name"], data["distribution"], icon)


def packaged_icon(cfg: AppConfig, toml: Path, package_dir: Path) -> str | None:
    """``[app].icon`` relative to ``package_dir`` when the icon is inside the
    package (so the wheel ships it), else None."""
    if not cfg.icon or not package_dir.is_relative_to(toml.parent):
        return None
    icon = PurePosixPath(cfg.icon)
    pkg = PurePosixPath(package_dir.relative_to(toml.parent).as_posix())
    return icon.relative_to(pkg).as_posix() if under(icon, pkg) and icon != pkg else None


def package_metadata_problem(meta: PackageMetadata, cfg: AppConfig, toml: Path) -> str | None:
    """Why ``meta`` does not match ``app.toml`` (its source), or None."""
    for what, ours, theirs in (
        ("id", meta.id, cfg.id),
        ("name", meta.name, cfg.name),
        ("icon", meta.icon, packaged_icon(cfg, toml, meta.path.parent)),
    ):
        if ours != theirs:
            return (
                f"{meta.path} says {what} {ours!r} but {toml} says {theirs!r}; app.toml is "
                f"the source: run `neutralino generate --project {toml.parent}` to refresh "
                "the package copy"
            )
    return None


def _typed(section: str, data: dict[str, Any], schema: dict[str, Any], source: str) -> None:
    for key, value in data.items():
        if key not in schema:
            raise ValidationError(f"{source}: unknown key [{section}].{key}")
        kind = schema[key]
        if isinstance(value, bool) and kind is not bool:
            raise ValidationError(f"{source}: [{section}].{key} has the wrong type")
        if not isinstance(value, kind):
            raise ValidationError(f"{source}: [{section}].{key} has the wrong type")


def load_app_toml_text(
    text: str, *, source: str = "app.toml", pyproject: PyProject | None = None
) -> AppConfig:
    """Parse and validate ``app.toml``; unknown sections and keys are errors.
    ``[updates]`` keys are type-checked here; their semantics belong to
    ``neutralino.updates``.

    With ``pyproject`` (the ``[project]`` table next to it, spec 23 D2),
    ``[app].version`` and ``[package].python`` may be left out and come from
    ``[project].version`` and ``requires-python``; when both files set one,
    they must agree."""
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
    package_raw = data.get("package", {})
    if pyproject is not None:
        app["version"] = _merged_version(app.get("version"), pyproject, source)
        if isinstance(package_raw, dict):
            python = _merged_python(cast("dict[str, Any]", package_raw), pyproject, source)
            if python is not None:
                data["package"] = {**cast("dict[str, Any]", package_raw), "python": python}
    for key in ("id", "name", "version"):
        if not isinstance(app.get(key), str):
            raise ValidationError(f"{source}: [app].{key} (a string) is required")
    entry = app.get("entry", "app.py")
    if not isinstance(entry, str):
        raise ValidationError(f"{source}: [app].entry must be a string")
    try:
        validate_app_id(app["id"])
        check_name(app["name"])
        validate_semver(app["version"])
    except ValidationError as e:
        where = source if pyproject is None else f"{source} (with {pyproject.source})"
        raise ValidationError(f"{where}: {e}") from None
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


def _merged_version(value: object, pyproject: PyProject, source: str) -> Any:
    theirs = pyproject.version
    if theirs is None:
        if value is None:
            hint = " (it is dynamic there)" if "version" in pyproject.dynamic else ""
            raise ValidationError(
                f"{source}: [app].version is required: set it there or as a static "
                f"[project].version in {pyproject.source}{hint}"
            )
        return value
    if not isinstance(theirs, str):
        raise ValidationError(f"{pyproject.source}: [project].version must be a string")
    if value is not None and value != theirs:
        raise ValidationError(
            f"{source}: [app].version {value} differs from [project].version {theirs} in "
            f"{pyproject.source}; keep it in one place (remove it from app.toml)"
        )
    return theirs


def _merged_python(package: dict[str, Any], pyproject: PyProject, source: str) -> object:
    ours, theirs = package.get("python"), pyproject.requires_python
    if theirs is None:
        return ours
    if not isinstance(theirs, str):
        raise ValidationError(f"{pyproject.source}: [project].requires-python must be a string")
    if ours is not None and (
        not isinstance(ours, str) or ours.replace(" ", "") != theirs.replace(" ", "")
    ):
        raise ValidationError(
            f"{source}: [package].python {ours} differs from [project].requires-python "
            f"{theirs} in {pyproject.source}; keep it in one place (remove it from app.toml)"
        )
    return theirs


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
    rel = PurePosixPath(value)
    # The build's default --frontend folder, where dist/ and build/ ship.
    fe = PurePosixPath("frontend")
    reason = exclusion(rel, fe, is_dir=False) or next(
        (
            why
            for i in range(1, len(rel.parts))
            if (why := exclusion(PurePosixPath(*rel.parts[:i]), fe, is_dir=True))
        ),
        None,
    )
    if reason is not None:
        raise ValidationError(
            f"{where}: {value!r} would be left out of builds ({reason}); "
            "put the icon in a folder that is shipped, e.g. icon.png or assets/icon.png"
        )


def declared_icon(path: Path) -> tuple[str | None, str | None]:
    """``[app].icon`` and ``[app].name`` of ``path``, read without validating
    the rest of the file (the start icon must not depend on, say, a version
    mismatch with pyproject.toml). (None, None) when the file is not readable
    TOML; a declared icon path is checked (spec 24 D1)."""
    try:
        raw = tomllib.loads(path.read_text("utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError):
        return None, None
    app = raw.get("app")
    if not isinstance(app, dict):
        return None, None
    app = cast("dict[str, Any]", app)
    name = app.get("name") if isinstance(app.get("name"), str) else None
    icon = app.get("icon")
    if icon is None:
        return None, name
    package = raw.get("package")
    excludes: object = (
        cast("dict[str, Any]", package).get("exclude", []) if isinstance(package, dict) else []
    )
    items = cast("list[object]", excludes) if isinstance(excludes, list) else []
    _check_icon_path(icon, [p for p in items if isinstance(p, str)], str(path))
    return cast(str, icon), name


# ------------------------------------------------------------ payload rules
_BUILD_SKIP = frozenset({"dist", "build", "venv", "node_modules", "__pycache__"})
# Inside the frontend directory a compiled bundle usually lives in dist/ or build/.
_FRONTEND_SKIP = _BUILD_SKIP - {"dist", "build"}
_SKIP_REASON = {"node_modules": "dependency", "venv": "virtualenv"}  # others: "generated"
NEVER_COPY = (".pyc", ".pyo")
# Key material that is never shipped by accident (dotfiles such as .env, .npmrc
# or .pypirc are already excluded as hidden).
_SECRET_NAMES = (
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "*.jks",
    "*.keystore",
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
)


def under(rel: PurePosixPath, base: PurePosixPath) -> bool:
    return rel.parts[: len(base.parts)] == base.parts


def exclusion(
    rel: PurePosixPath, frontend: PurePosixPath, *, is_dir: bool, patterns: Sequence[str] = ()
) -> str | None:
    """Why ``rel`` (a project path) is left out of a build, or None to ship it.

    The one place that decides what a build ships: the portable build, the
    managed build (``--mode managed``) and release archives all collect their
    files through it. The same rules apply to a directory build and to the
    files handed to neu for ``--bundle``: hidden files and folders (``.env``,
    ``.git``, ``.venv``), compiled bytecode, key files, dependency/generated
    folders (``node_modules``, ``venv``, ``__pycache__``; ``dist``/``build``
    too, except inside the frontend directory, where a compiled frontend
    lives), and what the project's ``[package].exclude`` patterns name.
    """
    parts = rel.parts
    if any(p.startswith(".") for p in parts):
        return "hidden"
    if is_dir and frontend.parts[: len(parts)] == parts:
        return None  # the way to (or the) frontend directory is always walked
    if patterns and exclude_match(rel.as_posix(), patterns):
        return "app.toml exclude"
    inside = under(rel, frontend)
    names = set(parts[len(frontend.parts) :] if inside else parts)
    hit = names & (_FRONTEND_SKIP if inside else _BUILD_SKIP)
    if hit:
        return _SKIP_REASON.get(min(hit), "generated")
    if not is_dir:
        if rel.suffix in NEVER_COPY:
            return "bytecode"
        if any(fnmatch.fnmatchcase(rel.name.lower(), pat) for pat in _SECRET_NAMES):
            return "secret"
    return None

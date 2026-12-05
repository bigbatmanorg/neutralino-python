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
    uv: bool = False,
    icon: str | None = None,
) -> str:
    """``app.toml`` of a new project. ``uv``: no version and no ``[package]``
    (``pyproject.toml`` holds the version and Python range, and the managed
    build takes its requirements from ``uv.lock``; spec 23 D2/D4)."""
    lines = [
        "# Application metadata read by neutralino build and neutralino.updates.",
        "# Schema: docs/packaging.md (unknown keys are errors).",
    ]
    if uv:
        lines.append("# The version and the Python range are in pyproject.toml.")
    lines += [
        "[app]",
        f"id = {_toml_str(app_id)}",
        f"name = {_toml_str(name)}",
        *([] if uv else [f"version = {_toml_str(version)}"]),
        f"entry = {_toml_str(entry)}",
        *([f"icon = {_toml_str(icon)}"] if icon else []),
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
    if package and not uv:
        lines += [
            "",
            "[package]",
            'requirements = "requirements.txt"',
            'python = ">=3.11"',
        ]
    text = "\n".join(lines) + "\n"
    # what we write is what we read
    load_app_toml_text(text, pyproject=PyProject("pyproject.toml", version) if uv else None)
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
    uv: bool = False,
) -> Any:
    """Write ``template`` into ``dest``; returns the ``devtools.WriteReport``.

    ``uv``: the project is also a uv package (spec 23 D1): ``pyproject.toml``
    (uv_build, flat layout, console script), the app in the package
    ``<name>/`` with a ``main()``, and ``app.py`` a shim that calls it."""
    from .devtools import (
        _companion_files,  # pyright: ignore[reportPrivateUsage]
        _write_files,  # pyright: ignore[reportPrivateUsage]
        slugify,
    )

    if template not in TEMPLATES:
        raise ValidationError(f"--template {template!r}: choose one of {', '.join(TEMPLATES)}")
    if uv and template == "vanilla":
        raise ValidationError("--uv needs --template python-ui, hybrid or react")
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
        from .devtools import legacy_icon

        for fname, text in _companion_files().items():
            files[f"frontend/{fname}"] = text
        files["frontend/icon.png"] = legacy_icon(app_id, title)  # named by its config
    else:
        from ._icon import DEFAULT_SIZE, generate_icon

        files["icon.png"] = generate_icon(app_id, title, DEFAULT_SIZE)
    files["app.toml"] = render_app_toml(
        app_id=app_id,
        name=title,
        updates_repo=updates_repo,
        package=template != "vanilla",
        uv=uv,
        icon=None if template == "vanilla" else "icon.png",
    )
    merge: frozenset[str] = frozenset()
    if uv:
        if (dest / "pyproject.toml").exists():
            raise ValidationError(_existing_pyproject_message(dest, slug))
        files = _uv_layout(files, slug=slug, title=title, app_id=app_id)
        gitignore = _merged_gitignore(dest, files[".gitignore"])
        if gitignore is not None:
            files[".gitignore"] = gitignore
            merge = frozenset({".gitignore"})
    dest.mkdir(parents=True, exist_ok=True)
    return _write_files(dest, files, force, merge=merge)


# ------------------------------------------------------------- init --uv
_UV_BUILD = "uv_build>=0.13,<0.14"  # what uv 0.13 writes; the layout was verified with it
_UV_GITIGNORE = ("dist/", "build/", "wheels/", "*.egg-info/", ".venv/", "__pycache__/", "*.py[oc]")


def package_name(slug: str) -> str:
    """The import name of a ``--uv`` project: the slug with ``_``, made a
    valid identifier that shadows no standard-library module."""
    import keyword
    import sys

    name = slug.replace("-", "_")
    if not name.isidentifier() or keyword.iskeyword(name) or name[0].isdigit():
        name = f"app_{name}"
    if name in sys.stdlib_module_names or name in ("neutralino", "websockets"):
        name = f"{name}_app"
    return name


def _uv_pyproject(slug: str, pkg: str, title: str) -> str:
    from . import __version__

    return f"""[project]
name = "{slug}"
version = "0.1.0"
description = {_toml_str(title)}
readme = "README.md"
requires-python = ">=3.11"
dependencies = ["neutralino-python>={__version__}"]

[project.scripts]
{slug} = "{pkg}.app:main"

[build-system]
requires = ["{_UV_BUILD}"]
build-backend = "uv_build"

# Flat layout: the package sits next to app.py, the entry point that
# neutralino run and neutralino build start.
[tool.uv.build-backend]
module-name = "{pkg}"
module-root = ""
"""


def _uv_readme(title: str, slug: str, pkg: str, app_id: str) -> str:
    return f"""# {title}

A desktop app written in Python with `neutralino.ui`, set up as a uv project.

```sh
uv sync                                  # the virtual environment and uv.lock
uv run neutralino runtime install        # once: the pinned Neutralino runtime
uv run {slug}                    # start the app (or: uv run neutralino run --watch)
uv run neutralino build                  # portable directory in dist/
uv run neutralino build --mode managed   # installer; the requirements come from uv.lock
```

`app.toml` holds the application id (`{app_id}`), the name and the icon
(`icon.png`, a generated placeholder: replace it with your own square PNG of
256 to 1024 pixels); `pyproject.toml` holds the version and the Python range.
The code is in `{pkg}/`; `app.py` is the entry point that `neutralino run` and
`neutralino build` start.
"""


def _with_main(code: str) -> str:
    old = 'if __name__ == "__main__":\n    app.run()\n'
    if code.count(old) != 1:
        raise AssertionError("template app.py has no app.run() block")  # a packaging bug
    return code.replace(
        old,
        "def main() -> None:\n"
        '    """Start the app (the console script and app.py call this)."""\n'
        "    app.run()\n\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n",
    )


def _uv_layout(
    files: dict[str, str | bytes], *, slug: str, title: str, app_id: str
) -> dict[str, str | bytes]:
    pkg = package_name(slug)
    out: dict[str, str | bytes] = {}
    for rel, content in files.items():
        if rel in ("app.toml", ".gitignore", "icon.png"):
            out[rel] = content
        elif rel == "requirements.txt" or rel == "README.md":
            continue  # uv.lock pins the dependencies; the README is rewritten
        elif rel.startswith("widget/"):  # Node sources of the React component
            if rel == "widget/vite.config.mjs":
                text = content if isinstance(content, str) else content.decode("utf-8")
                content = text.replace("../components", f"../{pkg}/components")
            out[rel] = content
        elif rel == "app.py":
            out[f"{pkg}/app.py"] = _with_main(cast("str", content))
        else:
            out[f"{pkg}/{rel}"] = content
    out[".gitignore"] = "".join(
        f"{line}\n"
        for line in dict.fromkeys([*cast("str", out[".gitignore"]).splitlines(), *_UV_GITIGNORE])
        if line
    )
    out[f"{pkg}/__init__.py"] = (
        '"""The application package; app.py next to it is the entry point."""\n'
    )
    out["app.py"] = (
        f'"""Entry point of neutralino run and neutralino build; the app is {pkg}/app.py."""\n\n'
        f"from {pkg}.app import main\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )
    out["pyproject.toml"] = _uv_pyproject(slug, pkg, title)
    out["README.md"] = _uv_readme(title, slug, pkg, app_id)
    return out


def _merged_gitignore(dest: Path, ours: str | bytes) -> str | None:
    """An existing ``.gitignore`` plus the template lines it lacks (D5);
    None when there is none."""
    from .devtools import _read_regular  # pyright: ignore[reportPrivateUsage]

    path = dest / ".gitignore"
    if not path.exists():
        return None
    old = _read_regular(path).decode("utf-8", "replace")
    have = set(old.splitlines())
    missing = [line for line in cast("str", ours).splitlines() if line and line not in have]
    if not missing:
        return old
    return (
        old
        + ("" if old.endswith("\n") or not old else "\n")
        + "".join(f"{line}\n" for line in missing)
    )


def _existing_pyproject_message(dest: Path, slug: str) -> str:
    pkg = package_name(slug)
    from . import __version__

    return (
        f"{dest / 'pyproject.toml'} already has a pyproject.toml; init --uv does not rewrite it. "
        "Run init --uv into an empty folder, or make these edits yourself and run init "
        "--template without --uv:\n"
        f'  [project] dependencies: add "neutralino-python>={__version__}"\n'
        f'  [project.scripts]: {slug} = "{pkg}.app:main"\n'
        f'  [tool.uv.build-backend]: module-name = "{pkg}", module-root = ""\n'
        f"  move the template's app.py to {pkg}/app.py with a main() that calls app.run(),\n"
        f"  and make app.py call {pkg}.app.main()"
    )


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
        _check_name(app["name"])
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
    from .devtools import _exclusion  # pyright: ignore[reportPrivateUsage]

    rel = PurePosixPath(value)
    # The build's default --frontend folder, where dist/ and build/ ship.
    fe = PurePosixPath("frontend")
    reason = _exclusion(rel, fe, is_dir=False) or next(
        (
            why
            for i in range(1, len(rel.parts))
            if (why := _exclusion(PurePosixPath(*rel.parts[:i]), fe, is_dir=True))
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

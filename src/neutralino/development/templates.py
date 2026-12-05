"""Project templates: ``neutralino init`` and the frontend companion export."""

from __future__ import annotations

import html
import json
import re
from importlib import resources as importlib_resources
from pathlib import Path
from typing import Any, cast

from .._appconfig import (
    PyProject,
    check_name,
    load_app_toml_text,
    toml_str,
    validate_app_id,
    validate_repository,
)
from ..errors import ValidationError
from .files import WriteReport, read_regular, write_files

_PKG = importlib_resources.files("neutralino")


def _template_root() -> Path:
    return Path(str(_PKG.joinpath("templates/default")))


def _companion_files() -> dict[str, str]:
    return {
        "python-bridge.mjs": _PKG.joinpath("frontend/python-bridge.mjs").read_text(
            encoding="utf-8"
        ),
        "python-bridge.d.ts": _PKG.joinpath("frontend/python-bridge.d.ts").read_text(
            encoding="utf-8"
        ),
    }


def slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "app"


def scaffold(dest: Path, *, name: str | None = None, force: bool = False) -> WriteReport:
    """Create a minimal app (backend, frontend, config) in ``dest``."""
    dest = dest.resolve()
    title = name or dest.name.replace("-", " ").replace("_", " ").title() or "App"
    if len(title) > 200 or any(ord(c) < 32 or ord(c) == 127 for c in title):
        raise ValidationError("--name must be at most 200 characters without control characters")
    slug = slugify(name or dest.name)
    app_id = "org.example." + (re.sub(r"[^a-z0-9]", "", slug) or "app")
    plain = {"__APP_ID__": app_id, "__SLUG__": slug}  # [a-z0-9.-] only
    root = _template_root()
    files: dict[str, str | bytes] = {}
    for path in sorted(root.rglob("*")):
        if path.is_dir() or "__pycache__" in path.parts:
            continue
        rel = path.relative_to(root).as_posix()
        if rel == "gitignore.txt":
            rel = ".gitignore"
        if (
            path.suffix in (".py", ".json", ".html", ".js", ".css", ".txt")
            and rel != "frontend/neutralino.js"
        ):
            text = path.read_text(encoding="utf-8")
            for k, v in plain.items():
                text = text.replace(k, v)
            # The free-form name is escaped for the file it lands in.
            quoted = _escape_for(path.suffix, title)
            text = text.replace("__TITLE__", quoted).replace("__NAME__", quoted)
            files[rel] = text
        else:
            files[rel] = path.read_bytes()
    for fname, text in _companion_files().items():
        files[f"frontend/{fname}"] = text
    files["frontend/icon.png"] = legacy_icon(app_id, title)
    dest.mkdir(parents=True, exist_ok=True)
    return write_files(dest, files, force)


def legacy_icon(app_id: str, title: str) -> bytes:
    """The icon of the original scaffold, named by its config
    (``modes.window.icon``): the generated default at window size, padded
    for the runtime (spec 24 D7, I4, I8)."""
    from .._icon import WINDOW_ICON_SIZE, generate_icon, pad_png

    return pad_png(generate_icon(app_id, title, WINDOW_ICON_SIZE))


def _escape_for(suffix: str, text: str) -> str:
    """``text`` safe inside a string literal / text node of a ``suffix`` file."""
    if suffix in (".py", ".json", ".js"):
        return json.dumps(text, ensure_ascii=False)[1:-1]  # also valid Python/JS escapes
    if suffix == ".toml":
        return toml_str(text)[1:-1]
    if suffix == ".html":
        return html.escape(text, quote=True)
    return text


def export_frontend(
    dest: Path, *, include_client: bool = False, force: bool = False
) -> WriteReport:
    """Copy python-bridge.mjs/.d.ts (and optionally the pinned neutralino.js).

    The declarations are also written as ``python-bridge.d.mts``: TypeScript
    looks for that name beside an ``import "./python-bridge.mjs"``."""
    files: dict[str, str | bytes] = dict(_companion_files())
    files["python-bridge.d.mts"] = files["python-bridge.d.ts"]
    if include_client:
        files["neutralino.js"] = (_template_root() / "frontend" / "neutralino.js").read_bytes()
    dest.mkdir(parents=True, exist_ok=True)
    return write_files(dest, files, force)


# ------------------------------------------------------------- templates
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


def _template_dir(name: str) -> Path:
    return Path(str(importlib_resources.files("neutralino").joinpath(f"templates/{name}")))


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
        f"id = {toml_str(app_id)}",
        f"name = {toml_str(name)}",
        *([] if uv else [f"version = {toml_str(version)}"]),
        f"entry = {toml_str(entry)}",
        *([f"icon = {toml_str(icon)}"] if icon else []),
    ]
    if updates_repo is not None:
        lines += [
            "",
            "[updates]",
            "enabled = true",
            'provider = "github"',
            f"repository = {toml_str(updates_repo)}",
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
    if template not in TEMPLATES:
        raise ValidationError(f"--template {template!r}: choose one of {', '.join(TEMPLATES)}")
    if uv and template == "vanilla":
        raise ValidationError("--uv needs --template python-ui, hybrid or react")
    dest = dest.resolve()
    title = check_name(name or dest.name.replace("-", " ").replace("_", " ").title() or "App")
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
        files["frontend/icon.png"] = legacy_icon(app_id, title)  # named by its config
    else:
        from .._icon import DEFAULT_SIZE, generate_icon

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
    return write_files(dest, files, force, merge=merge)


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
    from .. import __version__

    return f"""[project]
name = "{slug}"
version = "0.1.0"
description = {toml_str(title)}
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
    path = dest / ".gitignore"
    if not path.exists():
        return None
    old = read_regular(path).decode("utf-8", "replace")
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
    from .. import __version__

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

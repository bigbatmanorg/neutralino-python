"""Project templates: ``neutralino init`` and the frontend companion export."""

from __future__ import annotations

import html
import json
import re
from importlib import resources as importlib_resources
from pathlib import Path
from typing import cast

from .._appconfig import (
    PyProject,
    check_name,
    load_app_toml_text,
    toml_str,
)
from ..errors import ValidationError
from .appspec import TEMPLATES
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
# template -> directories layered in order (a later layer replaces a file of an earlier one)
_LAYERS: dict[str, tuple[str, ...]] = {
    "python-ui": ("python-ui",),
    "hybrid": ("python-ui", "hybrid"),
    "react": ("python-ui", "react"),
    "designer": ("python-ui", "designer"),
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


def _layers(template: str) -> tuple[str, ...]:
    from .appspec import APP_TEMPLATES

    if template in APP_TEMPLATES:
        return ("python-ui", f"apps/{template}")
    return _LAYERS.get(template, ("default",))


def render_layers(
    template: str, *, title: str, app_id: str, slug: str, package: str | None = None
) -> dict[str, str | bytes]:
    """The files of ``template``'s layers, placeholders filled in (the free-form
    name escaped for the file it lands in), ``gitignore.txt`` as ``.gitignore``.
    A ``NAME.tmpl`` source (app templates: kept out of the SDK's own lint and
    type checks) is written as ``NAME``; ``__PACKAGE__`` is the import name."""
    plain = {  # [A-Za-z0-9_.-] only
        "__APP_ID__": app_id,
        "__SLUG__": slug,
        "__PACKAGE__": package or slug.replace("-", "_"),
    }
    files: dict[str, str | bytes] = {}
    for layer in _layers(template):
        root = _template_dir(layer)
        for path in sorted(root.rglob("*")):
            if path.is_dir() or "__pycache__" in path.parts:
                continue
            rel = path.relative_to(root).as_posix()
            if rel == "gitignore.txt":
                rel = ".gitignore"
            if rel.endswith(".tmpl"):
                rel = rel.removesuffix(".tmpl")
                path = path.with_name(path.name.removesuffix(".tmpl"))
                text = (root / f"{rel}.tmpl").read_text("utf-8")
                for k, v in plain.items():
                    text = text.replace(k, v)
                quoted = _escape_for(path.suffix, title)
                files[rel] = text.replace("__TITLE__", quoted).replace("__NAME__", quoted)
                continue
            if path.suffix in _TEXT_SUFFIXES and rel not in _VERBATIM:
                text = path.read_text("utf-8")
                for k, v in plain.items():
                    text = text.replace(k, v)
                quoted = _escape_for(path.suffix, title)
                text = text.replace("__TITLE__", quoted).replace("__NAME__", quoted)
                files[rel] = text
            else:
                files[rel] = path.read_bytes()
    return files


def scaffold_template(
    dest: Path,
    template: str,
    *,
    name: str | None = None,
    app_id: str | None = None,
    updates_repo: str | None = None,
    force: bool = False,
    uv: bool = True,
    features: tuple[str, ...] | list[str] | None = None,
) -> WriteReport:
    """Write ``template`` into ``dest``; returns the ``WriteReport``.

    ``python-ui``, ``hybrid`` and ``react`` are uv packages (spec 03): the
    plan comes from :func:`generator.plan_package`. ``vanilla`` is the HTML/JS
    frontend scaffold with an ``app.toml``. ``uv`` is accepted for
    compatibility; package templates are always uv packages."""
    from .appspec import ApplicationSpec
    from .design import new_design
    from .design_project import DesignProject, is_design_project
    from .generator import as_files, plan_package

    if template not in TEMPLATES:
        raise ValidationError(f"--template {template!r}: choose one of {', '.join(TEMPLATES)}")
    del uv
    dest = dest.resolve()
    title = check_name(name or dest.name.replace("-", " ").replace("_", " ").title() or "App")
    spec = ApplicationSpec.create(
        title,
        template=template,
        app_id=app_id,
        # vanilla keeps the original scaffold's names (it is that scaffold + app.toml);
        # package projects take the normalized distribution name of the title
        dist_name=slugify(name or dest.name) if template == "vanilla" else None,
        updates_repo=updates_repo,
        features=features,
    )
    if template == "vanilla":
        files = render_layers(template, title=title, app_id=spec.app_id, slug=spec.dist_name)
        for fname, text in _companion_files().items():
            files[f"frontend/{fname}"] = text
        files["frontend/icon.png"] = legacy_icon(spec.app_id, title)  # named by its config
        files["app.toml"] = render_app_toml(
            app_id=spec.app_id, name=title, updates_repo=updates_repo, package=False
        )
        dest.mkdir(parents=True, exist_ok=True)
        return write_files(dest, files, force)
    if (dest / "pyproject.toml").exists():
        raise ValidationError(_existing_pyproject_message(dest, spec.dist_name, spec.package))
    if template == "designer" and is_design_project(dest):
        raise ValidationError(f"{dest} already has a design/ folder; nothing was written")
    files = as_files(plan_package(spec))
    merge: frozenset[str] = frozenset()
    gitignore = _merged_gitignore(dest, cast("bytes", files[".gitignore"]).decode("utf-8"))
    if gitignore is not None:
        files[".gitignore"] = gitignore
        merge = frozenset({".gitignore"})
    dest.mkdir(parents=True, exist_ok=True)
    report = write_files(dest, files, force, merge=merge)
    if template == "designer":
        # The design, its generated ui/ modules and the function starters: the
        # first transaction of the project (design/manifest.json, revision 1).
        DesignProject(dest).create(new_design(title=title))
    return report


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


def _existing_pyproject_message(dest: Path, slug: str, pkg: str) -> str:
    from .. import __version__

    return (
        f"{dest / 'pyproject.toml'} already has a pyproject.toml; neutralino init does not "
        "rewrite it. Run init into an empty folder, or make these edits yourself:\n"
        f'  [project] dependencies: add "neutralino-python>={__version__}"\n'
        f'  [project.scripts]: {slug} = "{pkg}.app:main"\n'
        f'  [tool.uv.build-backend]: module-name = "{pkg}", module-root = ""\n'
        f"  put the app in {pkg}/app.py with a main() that calls app.run(),\n"
        f"  and make app.py call {pkg}.app.main()"
    )

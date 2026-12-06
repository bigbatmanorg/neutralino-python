"""The generation plan of an application (spec 03): one planner for
``neutralino init``, the Explorer export, the Designer and MCP.

``plan_package(spec)`` turns a validated :class:`ApplicationSpec` into a
sorted list of :class:`PlanEntry` (path, bytes, owner). Planning reads only
packaged templates: no network, no import of the project, no shell. Writing
is the caller's (``files.write_files`` / ``files.create_files``, or a
project transaction).

Owners: ``starter`` files belong to the user from the moment they exist and
are never rewritten; ``generated`` files are derived from a source of truth
(``_app_metadata.json`` from ``app.toml``) and are refreshed by
``neutralino generate``.

Features are functions that contribute files; two contributions to the same
path are a generator error, reported with both owners."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Any, cast

from .._appconfig import PACKAGE_METADATA, toml_str
from ..errors import ValidationError
from .appspec import PACKAGE_TEMPLATES, ApplicationSpec

__all__ = [
    "FEATURES",
    "Diagnostic",
    "PlanEntry",
    "ProjectPlan",
    "apply_project",
    "as_files",
    "metadata_json",
    "plan_package",
    "plan_project",
]

UV_BUILD = "uv_build>=0.13,<0.14"  # what uv 0.13 writes; the layout was verified with it
ICON_IN_PACKAGE = "assets/icon.png"
_GITIGNORE = (
    "dist/",
    "build/",
    "wheels/",
    "*.egg-info/",
    ".venv/",
    "__pycache__/",
    "*.py[oc]",
    ".neutralino/",
)


@dataclass(frozen=True)
class PlanEntry:
    path: str
    """Relative, ``/``-separated."""
    data: bytes
    owner: str
    """``starter`` (the user's once written) or ``generated``."""

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "owner": self.owner, "sha256": self.sha256}


Files = dict[str, "str | bytes"]


def metadata_json(spec_or_values: ApplicationSpec | Mapping[str, str]) -> str:
    """``<package>/_app_metadata.json``: the desktop identity an installed
    wheel reads (``app_metadata()``, the window icon). No version: that is the
    installed distribution's."""
    if isinstance(spec_or_values, ApplicationSpec):
        values = {
            "id": spec_or_values.app_id,
            "name": spec_or_values.display_name,
            "distribution": spec_or_values.dist_name,
            "icon": ICON_IN_PACKAGE,
        }
    else:
        values = dict(spec_or_values)
    return json.dumps(values, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


# ---------------------------------------------------------------- features
def feature_tests(spec: ApplicationSpec) -> Files:
    p = spec.package
    return {
        "tests/__init__.py": "",
        "tests/test_app.py": f'''"""Starter tests (written by neutralino init; yours to change).

Run: uv run pytest
"""

from __future__ import annotations

import tomllib
from pathlib import Path

from neutralino import app_metadata

import {p}

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = Path({p}.__file__).resolve().parent


def test_package_metadata_matches_app_toml() -> None:
    # app_metadata() refuses a {PACKAGE_METADATA} that disagrees with app.toml;
    # `neutralino generate --project .` refreshes it after you edit app.toml.
    meta = app_metadata(PACKAGE)
    app = tomllib.loads((ROOT / "app.toml").read_text("utf-8"))["app"]
    assert (meta.id, meta.name) == (app["id"], app["name"])


def test_main_is_the_entry_point() -> None:
    from {p}.app import main

    assert callable(main)
''',
    }


def feature_agents(spec: ApplicationSpec) -> Files:
    p = spec.package
    return {
        "AGENTS.md": f"""# Agent instructions

{spec.display_name} is a desktop app written in Python with neutralino-python
(`neutralino.ui`), set up as a uv package.

## Commands

```sh
uv sync                              # environment and uv.lock
uv run neutralino runtime install    # once: the pinned Neutralino runtime
uv run {spec.dist_name}              # start the app
uv run pytest                        # tests
uv run neutralino build              # portable build in dist/
```

## Layout

- `{p}/app.py`: the app and `main()` (console script, `python -m {p}`, `app.py`).
- `app.toml`: application id, name, icon, updates. `pyproject.toml`: version, Python
  range, dependencies.
- `{p}/{PACKAGE_METADATA}` is generated from `app.toml`; do not edit it. After changing
  `app.toml`, run `uv run neutralino generate --project .`.

## Rules

- Component reference: `uv run neutralino components list` and
  `uv run neutralino components show NAME`; skills: `uv run neutralino skills list`.
- Keep the UI in Python; no Node is needed at run time.
""",
    }


def _feature_contributions() -> dict[str, Callable[[ApplicationSpec], Files]]:
    from .features import FEATURES as REGISTRY

    return {name: f.contribute for name, f in REGISTRY.items()}


# name -> the files the feature contributes (features.FEATURES describes them).
FEATURES: dict[str, Callable[[ApplicationSpec], Files]] = _feature_contributions()


# ------------------------------------------------------------- package core
def _pyproject(spec: ApplicationSpec) -> str:
    from .. import __version__

    dev = ""
    if "tests" in spec.features:
        dev = '\n[dependency-groups]\ndev = ["pytest>=8"]\n'
    return f"""[project]
name = "{spec.dist_name}"
version = "{spec.version}"
description = {toml_str(spec.display_name)}
readme = "README.md"
requires-python = "{spec.requires_python}"
dependencies = ["neutralino-python>={__version__}"]

[project.scripts]
{spec.dist_name} = "{spec.package}.app:main"
{dev}
[build-system]
requires = ["{UV_BUILD}"]
build-backend = "uv_build"

# Flat layout: the package sits next to app.py, the entry point that
# neutralino run and neutralino build start.
[tool.uv.build-backend]
module-name = "{spec.package}"
module-root = ""
"""


def _readme(spec: ApplicationSpec) -> str:
    p = spec.package
    tests = "uv run pytest                            # the tests in tests/\n"
    build = "uv run neutralino build                  # portable directory in dist/\n"
    from .apptemplates import TEMPLATES

    template = TEMPLATES[spec.template]
    about = ""
    if template.app:
        caps = "".join(f"- {c}\n" for c in template.capabilities) or "- nothing beyond its window\n"
        about = (
            f"\nTemplate `{template.id}` (version {template.version}): {template.description}\n"
            f"Sample data: {template.sample_data}.\n\nWhat it does on this machine:\n\n{caps}"
        )
    return f"""# {spec.display_name}

A desktop app written in Python with `neutralino.ui`, set up as a uv project.
{about}
```sh
uv sync                                  # the virtual environment and uv.lock
uv run neutralino runtime install        # once: the pinned Neutralino runtime
uv run {spec.dist_name}
{tests if "tests" in spec.features else ""}{build}\
uv run neutralino build --mode managed   # installer; the requirements come from uv.lock
```

`uv run {spec.dist_name}` starts the app (or `uv run neutralino run --watch`).
`app.toml` holds the application id (`{spec.app_id}`), the name and the icon
(`{p}/{ICON_IN_PACKAGE}`, a generated placeholder: replace it with your own square
PNG of 256 to 1024 pixels); `pyproject.toml` holds the version and the Python
range, and `.python-version` the Python that uv uses ({spec.python_pin}, tested).
The code is in `{p}/`; `{p}/app.py` has `main()`, which the console script,
`python -m {p}` and the root `app.py` (started by `neutralino run` and
`neutralino build`) all call. `{p}/{PACKAGE_METADATA}` is generated from
`app.toml` so that the installed wheel knows its identity; after editing
`app.toml`, run `uv run neutralino generate --project .`.
"""


def _core(spec: ApplicationSpec, layers: Files) -> Files:
    from .templates import render_app_toml

    p = spec.package
    out: Files = {}
    for rel, content in layers.items():
        if rel == ".gitignore":
            continue
        if rel.startswith("tests/"):  # an app template's own tests
            out[rel] = content
        elif rel.startswith("widget/"):  # Node sources of the React component
            if rel == "widget/vite.config.mjs":
                text = content if isinstance(content, str) else content.decode("utf-8")
                content = text.replace("../components", f"../{p}/components")
            out[rel] = content
        else:
            out[f"{p}/{rel}"] = content
    base = cast("str", layers.get(".gitignore", ""))
    out[".gitignore"] = "".join(
        f"{line}\n" for line in dict.fromkeys([*base.splitlines(), *_GITIGNORE]) if line
    )
    out["app.toml"] = render_app_toml(
        app_id=spec.app_id,
        name=spec.display_name,
        version=spec.version,
        updates_repo=spec.updates_repo,
        uv=True,
        icon=f"{p}/{ICON_IN_PACKAGE}",
    )
    out["pyproject.toml"] = _pyproject(spec)
    out[".python-version"] = f"{spec.python_pin}\n"
    out["README.md"] = _readme(spec)
    out["app.py"] = (
        f'"""Entry point of neutralino run and neutralino build; the app is {p}/app.py."""\n\n'
        f"from {p}.app import main\n\n"
        'if __name__ == "__main__":\n'
        "    main()\n"
    )
    out[f"{p}/__init__.py"] = '"""The application package."""\n'
    out[f"{p}/__main__.py"] = f'"""python -m {p}"""\n\nfrom {p}.app import main\n\nmain()\n'
    return out


def plan_package(spec: ApplicationSpec, *, icon: bytes | None = None) -> list[PlanEntry]:
    """Every file of a new uv package project for ``spec``, sorted by path.
    ``icon``: PNG bytes (default: the generated placeholder for the app id)."""
    if spec.template not in PACKAGE_TEMPLATES:
        raise ValidationError(f"template {spec.template!r} is not a Python package template")
    from .apptemplates import TEMPLATES
    from .features import check_features, features_module
    from .templates import render_layers

    check_features(spec)  # refused here, before anything is written
    layers = render_layers(
        spec.template,
        title=spec.display_name,
        app_id=spec.app_id,
        slug=spec.dist_name,
        package=spec.package,
    )
    contributions: list[tuple[str, Files]] = [("core", _core(spec, layers))]
    if TEMPLATES[spec.template].app:
        contributions.append(("features", {f"{spec.package}/features.py": features_module(spec)}))
    for name in sorted(spec.features):
        contributions.append((f"feature {name}", FEATURES[name](spec)))
    if icon is None:
        from .._icon import DEFAULT_SIZE, generate_icon

        icon = generate_icon(spec.app_id, spec.display_name, DEFAULT_SIZE)
    p = spec.package
    contributions.append(
        (
            "metadata",
            {f"{p}/{ICON_IN_PACKAGE}": icon, f"{p}/{PACKAGE_METADATA}": metadata_json(spec)},
        )
    )
    owners: dict[str, str] = {}
    entries: list[PlanEntry] = []
    for who, files in contributions:
        for rel, content in files.items():
            if rel in owners:
                raise ValidationError(f"{rel}: written by both {owners[rel]} and {who}")
            owners[rel] = who
            data = content.encode("utf-8") if isinstance(content, str) else content
            owner = "generated" if rel == f"{p}/{PACKAGE_METADATA}" else "starter"
            entries.append(PlanEntry(rel, data, owner))
    for e in entries:
        _check_relative(e.path)
    return sorted(entries, key=lambda e: e.path)


@dataclass(frozen=True)
class Diagnostic:
    severity: str
    """``error`` or ``warning``."""
    path: str
    message: str

    def as_dict(self) -> dict[str, str]:
        return {"severity": self.severity, "path": self.path, "message": self.message}


@dataclass(frozen=True)
class ProjectPlan:
    """What ``neutralino generate`` would write into ``root``: the generated
    files with their operation against the disk (``create``, ``update``,
    ``unchanged``), and the problems found while planning."""

    root: Path
    entries: tuple[PlanEntry, ...]
    operations: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...]

    @property
    def ok(self) -> bool:
        return not any(d.severity == "error" for d in self.diagnostics)

    def as_dict(self) -> dict[str, Any]:
        return {
            "project": str(self.root),
            "ok": self.ok,
            "entries": [
                {**e.as_dict(), "operation": op}
                for e, op in zip(self.entries, self.operations, strict=True)
            ],
            "diagnostics": [d.as_dict() for d in self.diagnostics],
        }


def _table(value: object) -> dict[str, Any]:
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _uv_package_dir(root: Path) -> tuple[Path | None, str | None, list[Diagnostic]]:
    """The import package of a uv_build project and its distribution name,
    from ``pyproject.toml``; (None, None, []) when ``root`` is no uv package."""
    import tomllib

    path = root / "pyproject.toml"
    if not path.is_file():
        return None, None, []
    try:
        data = tomllib.loads(path.read_text("utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as e:
        return None, None, [Diagnostic("error", "pyproject.toml", str(e))]
    project = _table(data.get("project"))
    name = project.get("name")
    if not isinstance(name, str):
        return None, None, [Diagnostic("error", "pyproject.toml", "[project].name is missing")]
    backend = _table(_table(_table(data.get("tool")).get("uv")).get("build-backend"))
    module: object = backend.get("module-name", name.replace("-", "_").replace(".", "_"))
    module_root: object = backend.get("module-root", "src")
    if not isinstance(module, str) or not isinstance(module_root, str):
        msg = "[tool.uv.build-backend] module-name and module-root must be strings"
        return None, None, [Diagnostic("error", "pyproject.toml", msg)]
    # Both come from a file anyone may edit (an agent too): the package, and
    # so the generated file, must stay inside the project (review R1).
    root_parts = [p for p in module_root.replace("\\", "/").split("/") if p not in ("", ".")]
    if (
        module_root.startswith(("/", "\\"))
        or PureWindowsPath(module_root).anchor
        or any(p == ".." or ":" in p for p in root_parts)
    ):
        msg = (
            f"[tool.uv.build-backend] module-root {module_root!r} must be a relative folder "
            "inside the project (no '..', no absolute path or drive)"
        )
        return None, None, [Diagnostic("error", "pyproject.toml", msg)]
    if not all(p.isidentifier() for p in module.split(".")):
        msg = (
            f"[tool.uv.build-backend] module-name {module!r} must be a Python module name "
            "(dotted identifiers, for example my_app)"
        )
        return None, None, [Diagnostic("error", "pyproject.toml", msg)]
    pkg = root.joinpath(*root_parts, *module.split("."))
    if not (pkg / "__init__.py").is_file():
        rel = pkg.relative_to(root).as_posix()
        return None, None, [Diagnostic("error", rel, f"no package {module!r} at {rel}/")]
    return pkg, name, []


def plan_project(root: Path) -> ProjectPlan:
    """The generated files of the project in ``root`` (read-only).

    A code-managed uv package has one: ``<pkg>/_app_metadata.json`` from
    ``app.toml`` and ``pyproject.toml``."""
    from .._appconfig import AppConfig, load_app_toml, packaged_icon

    root = root.resolve()
    diags: list[Diagnostic] = []
    entries: list[PlanEntry] = []
    toml = root / "app.toml"
    cfg: AppConfig | None = None
    if not toml.is_file():
        diags.append(Diagnostic("error", "app.toml", "no app.toml; neutralino init writes one"))
    else:
        try:
            cfg = load_app_toml(toml)
        except ValidationError as e:
            diags.append(Diagnostic("error", "app.toml", str(e)))
    pkg, dist, found = _uv_package_dir(root)
    diags += found
    if cfg is not None and pkg is not None and dist is not None:
        icon = packaged_icon(cfg, toml, pkg)
        if cfg.icon and icon is None:
            diags.append(
                Diagnostic(
                    "warning",
                    "app.toml",
                    f"[app].icon {cfg.icon} is outside the package {pkg.name}/: the wheel does "
                    "not ship it, so an installed app shows the generated default icon",
                )
            )
        values = {"id": cfg.id, "name": cfg.name, "distribution": dist}
        if icon is not None:
            values["icon"] = icon
        rel = f"{pkg.relative_to(root).as_posix()}/{PACKAGE_METADATA}"
        entries.append(PlanEntry(rel, metadata_json(values).encode("utf-8"), "generated"))
    operations: list[str] = []
    for e in entries:
        target = root / e.path
        if not target.exists():
            operations.append("create")
        elif target.is_file() and not target.is_symlink() and target.read_bytes() == e.data:
            operations.append("unchanged")
        else:
            operations.append("update")
    return ProjectPlan(root, tuple(entries), tuple(operations), tuple(diags))


def apply_project(plan: ProjectPlan) -> list[str]:
    """Write the ``create``/``update`` entries of ``plan`` (generated files
    only; links and non-regular files are refused before any write).
    Returns the written paths."""
    from .files import write_files

    if not plan.ok:
        raise ValidationError("the plan has errors; nothing was written")
    todo = {
        e.path: e.data
        for e, op in zip(plan.entries, plan.operations, strict=True)
        if op != "unchanged" and e.owner == "generated"
    }
    if todo:
        write_files(plan.root, cast("dict[str, str | bytes]", todo), True, strict=True)
    return sorted(todo)


def _check_relative(rel: str) -> None:
    parts = rel.split("/")
    if not rel or rel.startswith("/") or "\\" in rel or any(x in ("", ".", "..") for x in parts):
        raise AssertionError(f"generator produced an unsafe path {rel!r}")  # a generator bug


def as_files(entries: list[PlanEntry]) -> dict[str, str | bytes]:
    return {e.path: e.data for e in entries}

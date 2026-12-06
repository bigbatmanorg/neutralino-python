"""Application features (spec 10, F06-02): optional parts of a generated
project, composed deterministically by ``generator.plan_package``.

A feature contributes files (each file owned by exactly one feature) and, for
the runtime features, code in the one generated ``<pkg>/features.py``: its
``setup(app)`` runs before the app starts and ``started(app)`` once it runs.
That module calls neutralino-python APIs only; no SDK code is copied.

Rules: unknown features, a missing requirement, a conflict, ``updates``
without a repository and a runtime feature on a template whose ``app.py`` does
not call ``features.setup`` are refused while planning, before anything is
written. ``updates`` never writes a token; ``ci`` tests and builds, it never
publishes.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from ..errors import ValidationError
from .appspec import FEATURES as FEATURE_NAMES
from .appspec import ApplicationSpec

__all__ = [
    "FEATURES",
    "Feature",
    "check_features",
    "features_module",
    "with_requirements",
]

Files = dict[str, "str | bytes"]


@dataclass(frozen=True)
class Feature:
    name: str
    title: str
    description: str
    requires: tuple[str, ...] = ()
    conflicts: tuple[str, ...] = ()
    runtime: bool = False
    """Has code in ``<pkg>/features.py`` (needs an app template)."""
    routes: tuple[str, ...] = ()
    """Native routes the feature calls (added to the app's allow list)."""
    imports: tuple[str, ...] = ()
    setup: str = ""
    started: str = ""
    links: tuple[tuple[str, str], ...] = ()
    """(label, route) of pages the feature adds."""
    files: Callable[[ApplicationSpec], Files] | None = field(default=None, compare=False)

    def contribute(self, spec: ApplicationSpec) -> Files:
        return self.files(spec) if self.files is not None else {}

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "requires": list(self.requires),
            "conflicts": list(self.conflicts),
            "runtime": self.runtime,
            "routes": list(self.routes),
        }


# ------------------------------------------------------------ file features
def _tests(spec: ApplicationSpec) -> Files:
    from .apptemplates import TEMPLATES
    from .generator import feature_tests

    files = feature_tests(spec)
    template = TEMPLATES.get(spec.template)
    if template is not None and template.app:
        # An app template ships its own tests/test_app.py; the package checks
        # go beside it.
        files["tests/test_package.py"] = files.pop("tests/test_app.py")
    return files


def _agents(spec: ApplicationSpec) -> Files:
    from .generator import feature_agents

    return feature_agents(spec)


def _ci(spec: ApplicationSpec) -> Files:
    del spec
    return {
        ".github/workflows/ci.yml": """# Tests and a portable build on every push and pull request.
# Written by neutralino init (feature ci). It never publishes or releases anything.
name: ci

on:
  push:
  pull_request:

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: uv sync
      - run: uv run pytest -q
      - run: uv run neutralino runtime install
      - run: uv run neutralino build
      - uses: actions/upload-artifact@v4
        with:
          name: portable-build
          path: dist/
          retention-days: 7
""",
    }


def _icons(spec: ApplicationSpec) -> Files:
    from .._icon import generate_icon

    return {f"{spec.package}/assets/tray.png": generate_icon(spec.app_id, spec.display_name, 32)}


def _skills(spec: ApplicationSpec) -> Files:
    from .catalogue import data_dir

    del spec
    root = data_dir() / "skills"
    out: Files = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink() and "__pycache__" not in path.parts:
            out[f".agents/skills/{path.relative_to(root).as_posix()}"] = path.read_bytes()
    return out


# ----------------------------------------------------------- runtime snippets
_SETTINGS = """
    @app.page("/settings")
    def settings_page() -> None:  # pyright: ignore[reportUnusedFunction]
        with ui.Stack(gap="md", p="lg"):
            ui.Title("Settings", order=2)
            scheme = ui.Select(
                label="Colour scheme",
                data=["system", "light", "dark"],
                value=str(app.settings.get("color_scheme", "system")),
            )
            saved = ui.Text("")

            def save() -> None:
                value = scheme.value or "system"
                # atomic JSON in the config folder
                app.settings.set("color_scheme", value)
                app.set_theme(value)
                saved.text = f"Saved: {value}"

            with ui.Group():
                ui.Button("Save", on_click=save)
                ui.Button("Back", variant="default", on_click=lambda: go("/"))
"""
_THEME = """
    app.set_theme("system", primary_color="indigo", radius="md")
"""
_LOGGING = """
    log_dir = app.paths.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        log_dir / "app.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    handler.setFormatter(logging.Formatter(fmt))
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.INFO)
    logging.getLogger(__name__).info("started; log in %s", log_dir)
"""
_TRAY = """
    icon = Path(__file__).resolve().parent / "assets" / "tray.png"
    menu: list[dict[str, Any]] = [{"id": "quit", "text": "Quit"}]

    def on_tray(event: Any) -> None:
        if isinstance(event.data, dict) and event.data.get("id") == "quit":
            app.request_stop()

    try:
        app.native.events.on("trayMenuItemClicked", on_tray)
        app.native.os.set_tray(icon=str(icon), menu_items=menu)  # type: ignore[arg-type]
    except NativeError as e:  # no tray host on this desktop
        logging.getLogger(__name__).warning("no tray icon: %s", e)
"""
_MULTI_WINDOW = """
    @app.page("/second")
    def second_page() -> None:  # pyright: ignore[reportUnusedFunction]
        with ui.Stack(gap="md", p="lg"):
            ui.Title("Second window", order=3)
            ui.Text("Every window is its own page; Python state is shared.")
"""
_UPDATES = """
    from neutralino import StartupError
    from neutralino.updates import confirm_healthy, start_background_checks

    # A version an update installed runs as a trial until it confirms that it
    # works; the launcher rolls back one that never does. Confirm once the
    # page has rendered (outside an installed version this does nothing).
    try:
        app.wait_for_window(timeout=60)
    except (TimeoutError, StartupError):
        pass  # never rendered: left unconfirmed, so the next launch rolls back
    else:
        confirm_healthy()
    # Checks the repository in app.toml [updates]; no token is stored in the
    # project (a private repository reads GITHUB_TOKEN or gh at run time).
    start_background_checks(app)
"""

FEATURES: dict[str, Feature] = {
    f.name: f
    for f in (
        Feature("agents", "Agent instructions", "AGENTS.md for coding agents.", files=_agents),
        Feature(
            "ci",
            "GitHub workflow",
            "Runs the tests and a portable build on push; never publishes.",
            requires=("tests",),
            files=_ci,
        ),
        Feature(
            "icons",
            "Icons",
            "A generated tray icon in the package (replace it with yours).",
            files=_icons,
        ),
        Feature(
            "logging",
            "Logging",
            "A rotating log file in the app's log folder.",
            runtime=True,
            imports=("import logging", "import logging.handlers"),
            started=_LOGGING,
        ),
        Feature(
            "multi_window",
            "Multiple windows",
            "A second page and a button that opens it in its own window.",
            runtime=True,
            setup=_MULTI_WINDOW,
            links=(("Open a second window", "window:/second"),),
        ),
        Feature(
            "settings",
            "Settings",
            "A settings page stored with app.settings (atomic JSON).",
            runtime=True,
            setup=_SETTINGS,
            links=(("Settings", "/settings"),),
        ),
        Feature(
            "skills",
            "Agent skills",
            "The SDK's portable agent skills in .agents/skills/.",
            files=_skills,
        ),
        Feature("tests", "Tests", "Starter tests run by uv run pytest.", files=_tests),
        Feature(
            "theme",
            "Theme",
            "An application theme set at start (colour scheme, colour, radius).",
            runtime=True,
            setup=_THEME,
        ),
        Feature(
            "tray",
            "Tray icon",
            "A tray icon with a Quit item (needs a desktop that hosts trays).",
            requires=("icons",),
            runtime=True,
            routes=("os.setTray",),
            imports=(
                "import logging",
                "from pathlib import Path",
                "from neutralino import NativeError",
            ),
            started=_TRAY,
        ),
        Feature(
            "updates",
            "Updates",
            "Background update checks from the GitHub repository in app.toml.",
            runtime=True,
            started=_UPDATES,
        ),
    )
}
assert tuple(sorted(FEATURES)) == tuple(sorted(FEATURE_NAMES)), "appspec.FEATURES is stale"


def with_requirements(names: Iterable[str]) -> tuple[str, ...]:
    """``names`` plus what they require, sorted (unknown names kept for the
    check to report)."""
    out = set(names)
    todo = list(out)
    while todo:
        f = FEATURES.get(todo.pop())
        for req in f.requires if f is not None else ():
            if req not in out:
                out.add(req)
                todo.append(req)
    return tuple(sorted(out))


def check_features(spec: ApplicationSpec) -> None:
    """Refuse an invalid feature set (``ValidationError``)."""
    from .apptemplates import TEMPLATES

    chosen = set(spec.features)
    unknown = sorted(chosen - set(FEATURES))
    if unknown:
        raise ValidationError(f"feature {unknown[0]!r}: choose from {', '.join(sorted(FEATURES))}")
    for name in sorted(chosen):
        f = FEATURES[name]
        missing = [r for r in f.requires if r not in chosen]
        if missing:
            raise ValidationError(f"feature {name!r} requires {', '.join(missing)}")
        clash = sorted(set(f.conflicts) & chosen)
        if clash:
            raise ValidationError(f"feature {name!r} conflicts with {', '.join(clash)}")
    if "updates" in chosen and not spec.updates_repo:
        raise ValidationError("feature 'updates' needs the GitHub repository (OWNER/NAME)")
    template = TEMPLATES.get(spec.template)
    runtime = sorted(n for n in chosen if FEATURES[n].runtime)
    if runtime and (template is None or not template.app):
        raise ValidationError(
            f"feature {runtime[0]!r} needs one of the app templates "
            f"({', '.join(t for t, v in TEMPLATES.items() if v.app)}), not {spec.template}"
        )


def _q(text: str) -> str:
    """A double-quoted Python string literal (ruff format's quote style)."""
    return json.dumps(text, ensure_ascii=False)


def _exploded(open_: str, items: Sequence[str], close: str) -> str:
    """A literal with one item per line and a trailing comma, which ruff
    format keeps as it is (magic trailing comma)."""
    if not items:
        return open_ + close
    return open_ + "\n" + "".join(f"    {i},\n" for i in items) + close


def _import_block(lines: Iterable[str]) -> str:
    """Import lines in ruff's isort order: ``import x`` before ``from x
    import``, by module; one ``from`` line per module, names ordered
    constants, classes, then the rest."""
    plain = sorted({i.split()[1] for i in lines if i.startswith("import ")})
    froms: dict[str, set[str]] = {}
    for i in lines:
        if i.startswith("from "):
            module, _, names = i.removeprefix("from ").partition(" import ")
            froms.setdefault(module, set()).update(n.strip() for n in names.split(","))

    def kind(name: str) -> tuple[int, str]:
        if name.isupper() and len(name) > 1:
            return (0, name)
        return (1 if name[:1].isupper() else 2, name)

    out = [f"import {m}" for m in plain]
    out += [f"from {m} import {', '.join(sorted(froms[m], key=kind))}" for m in sorted(froms)]
    return "\n".join(out)


def features_module(spec: ApplicationSpec) -> str:
    """``<pkg>/features.py`` for ``spec.features`` (validated)."""
    chosen = [FEATURES[n] for n in sorted(spec.features) if FEATURES[n].runtime]
    lines = {
        "from functools import partial",
        "from typing import Any",
        "from neutralino import ui",
        *(i for f in chosen for i in f.imports),
    }
    sdk = {i for i in lines if i.split()[1].partition(".")[0] == "neutralino"}
    routes = sorted({r for f in chosen for r in f.routes})
    links = [f"({_q(label)}, {_q(route)})" for f in chosen for label, route in f.links]
    setup = "".join(f.setup for f in chosen) or "\n    del app\n"
    started = "".join(f.started for f in chosen) or "\n    del app\n"
    return f'''"""The application's features ({", ".join(f.name for f in chosen) or "none"}).

Written by neutralino init; yours to change. ``app.py`` calls ``setup(app)``
before the app starts and ``started(app)`` once it runs. Everything here uses
neutralino-python APIs.
"""

from __future__ import annotations

{_import_block(lines - sdk)}

{_import_block(sdk)}

FEATURES: tuple[str, ...] = {_exploded("(", [_q(f.name) for f in chosen], ")")}
# Native routes the features call, added to the app's allow list.
NATIVE_ROUTES: list[str] = {_exploded("[", [_q(r) for r in routes], "]")}
# (label, route) of the feature pages; "window:/route" opens a new window.
LINKS: list[tuple[str, str]] = {_exploded("[", links, "]")}


def app_options(profile: ui.NativeProfile = "restricted") -> dict[str, Any]:
    """Keyword arguments for ``ui.Application``: ``profile``, plus the routes
    the features need on top of it."""
    if not NATIVE_ROUTES:
        return {{"profile": profile}}
    routes = [*ui.profile_routes(profile), *NATIVE_ROUTES]
    return {{"profile": "custom", "native_allow_list": routes}}


def go(route: str) -> None:
    """Show ``route`` in the current window ("window:/route": a new window)."""
    window = ui.current_window()
    if route.startswith("window:"):
        target = route.removeprefix("window:")
        if _APP:
            _APP[0].window(target, title=target.strip("/").title())
    elif window is not None:
        window.navigate(route)


def nav() -> None:
    """Buttons for the feature pages (nothing when there are none)."""
    if LINKS:
        with ui.Group(gap="xs"):
            for label, route in LINKS:
                ui.Button(
                    label, variant="light", size="xs", on_click=partial(go, route)
                )


_APP: list[ui.Application] = []


def setup(app: ui.Application) -> None:
    """Before the app starts: pages, theme."""
    _APP[:] = [app]
{setup.rstrip()}


def started(app: ui.Application) -> None:
    """Once the app runs (the native runtime answers): tray, logging, updates."""
{started.rstrip()}
'''

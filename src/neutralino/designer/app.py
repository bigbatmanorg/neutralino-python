"""``neutralino designer``: the Designer window and its narrow RPC.

The page is the compiled Designer (``_data/designer``) served as a custom
frontend. Python exposes only the methods of the RPC table in
reports/final-cycle/F03/DESIGN.md and F04/DESIGN.md; the runtime pages of applications never
have them (they are registered on this application only).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..errors import RpcError
from ._run import AppRun
from ._service import DesignerService

__all__ = ["METHODS", "designer_assets", "expose_methods", "main"]

TITLE = "Neutralino Designer"

METHODS = (
    "designer_catalogue",
    "designer_state",
    "designer_new",
    "designer_open",
    "designer_choose_folder",
    "designer_edit",
    "designer_save",
    "designer_run",
    "designer_run_state",
    "designer_screenshot",
    "designer_stop",
    "designer_undo",
    "designer_redo",
    "designer_restore_draft",
    "designer_external",
    "designer_reload",
    "designer_fragments",
    "designer_fragment",
    "designer_save_fragment",
    "designer_adopt",
    "designer_discover",
    "designer_inspect",
    "designer_quickgui",
    "designer_stale",
)


def designer_assets() -> Path:
    """The staged Designer build of the installed package."""
    from ..development.catalogue import data_dir

    path = data_dir() / "designer"
    if not (path / "index.html").is_file():
        raise FileNotFoundError(
            f"{path} has no Designer build (maintainers: uv run python tools/build_assets.py)"
        )
    return path


def expose_methods(
    expose: Callable[[str, Callable[..., Any]], Any],
    svc: DesignerService,
    run: AppRun,
    choose_folder: Callable[[str], Any],
) -> None:
    """Register every Designer method through ``expose(name, fn)``."""

    def root() -> Path:
        path = svc.root
        if path is None:
            raise RpcError("NOT_FOUND", "no project is open")
        return path

    def run_project(approved: Any = None) -> dict[str, Any]:
        if approved is not True:
            raise RpcError("NOT_ALLOWED", "running the project needs the user's approval")
        path = root()
        svc.save()  # the child runs what the user sees
        return run.start(path, approved=approved)

    # A preview belongs to the project it was started for: it stops once the
    # other project is open, never when opening fails (a mistyped folder keeps
    # the running preview).
    def open_project(path: Any) -> dict[str, Any]:
        state = svc.open(path)
        run.stop()
        return state

    def new_project(path: Any, title: Any) -> dict[str, Any]:
        state = svc.new(path, title)
        run.stop()
        return state

    # Inspection imports the module with the interpreter that runs the project.
    def inspect(target: Any, approved: Any = None) -> dict[str, Any]:
        return svc.inspect(target, approved, interpreter=run.interpreter)

    handlers: dict[str, Callable[..., Any]] = {
        "designer_catalogue": svc.catalogue,
        "designer_state": svc.state,
        "designer_new": new_project,
        "designer_open": open_project,
        "designer_choose_folder": choose_folder,
        "designer_edit": svc.edit,
        "designer_save": svc.save,
        "designer_run": run_project,
        "designer_run_state": run.state,
        "designer_screenshot": run.screenshot,
        "designer_stop": run.stop,
        "designer_undo": svc.undo,
        "designer_redo": svc.redo,
        "designer_restore_draft": svc.restore_draft,
        "designer_external": svc.external,
        "designer_reload": svc.reload,
        "designer_fragments": svc.fragments,
        "designer_fragment": svc.fragment,
        "designer_save_fragment": svc.save_fragment,
        "designer_adopt": svc.adopt,
        "designer_discover": svc.discover,
        "designer_inspect": inspect,
        "designer_quickgui": svc.quickgui,
        "designer_stale": svc.stale,
    }
    assert tuple(handlers) == METHODS
    for name, fn in handlers.items():
        expose(name, fn)


async def _main(project: Path | None, interpreter: str) -> int:
    from ..application import AsyncApplication

    svc = DesignerService()
    if project is not None:
        svc.open(str(project))
    run = AppRun(interpreter=interpreter)
    app = AsyncApplication(resources=designer_assets(), title=TITLE, width=1440, height=920)

    async def choose_folder(title: Any = "Choose a project folder") -> dict[str, Any]:
        if not isinstance(title, str):
            raise RpcError("INVALID_PARAMS", "title must be a string")
        path = await app.os.show_folder_dialog(title)
        return {"path": path or None}

    expose_methods(lambda name, fn: app.register(name, fn), svc, run, choose_folder)
    try:
        code = await app.run()
    finally:
        await asyncio.to_thread(run.close)
    return code or 0


def main(project: str | None = None, *, interpreter: str = "uv") -> int:
    """Open the Designer (on ``project`` if given) and wait until it is closed."""
    path = Path(project).expanduser().resolve() if project else None
    return asyncio.run(_main(path, interpreter))

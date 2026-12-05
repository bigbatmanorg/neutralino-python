"""Public entry points of the developer tooling behind the ``neutralino`` CLI.

The implementations live in :mod:`neutralino.development` (one module per
service); this module keeps the import path ``neutralino.devtools`` that
scripts and examples use. Nothing here runs on import or on the runtime call
path."""

from __future__ import annotations

from .development.doctor import doctor
from .development.files import WriteReport
from .development.packaging import BuildResult, build
from .development.processes import Watcher, classify_changes, run_app, snapshot
from .development.templates import export_frontend, scaffold, slugify

__all__ = [
    "BuildResult",
    "Watcher",
    "WriteReport",
    "build",
    "classify_changes",
    "doctor",
    "export_frontend",
    "run_app",
    "scaffold",
    "slugify",
    "snapshot",
]

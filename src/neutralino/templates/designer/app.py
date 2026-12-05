"""__NAME__: a neutralino-python application designed in design/project.json.

The pages in ui/ are generated from the design: change them through the
Designer or `uv run neutralino generate`, not by hand. Your code goes in
functions/ (written once, never overwritten) and in this file.

Run:     uv run __SLUG__              (or: uv run neutralino run --watch)
Check:   uv run neutralino validate   (design, generated files, app.toml)
Build:   uv run neutralino build      (--mode managed for an installer)
"""

from __future__ import annotations

from neutralino import app_metadata, ui

from .ui import SETTINGS, register

META = app_metadata()  # id, name and version from app.toml (and pyproject.toml)

# ui.Application is created here, not in ui/: it reads app.toml and serves
# assets relative to the file that creates it. profile="restricted" allows only
# the native routes the UI engine needs (see docs/security.md).
app = ui.Application(**SETTINGS, app_id=META.id, profile="restricted")
register(app)


def main() -> None:
    """Start the app: the console script, python -m and the root app.py call this."""
    app.run()


if __name__ == "__main__":
    main()

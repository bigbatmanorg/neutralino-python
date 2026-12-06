"""Print the pyproject.toml of a throwaway project that CI locks to warm the uv cache.

Tests run generated projects with ``uv run`` offline. ``uv run`` locks for every
platform and Python version the project allows, so the uv cache needs the index data
of every dependency a generated project can have, including platform-specific ones
(``tzdata`` on Windows). Locking a project with the SDK's dependencies, the generated
projects' dev group (``pytest>=8``) and the SDK's ``requires-python`` caches that data.

Usage (tools/warm_uv_cache.sh runs it; network on)::

    uv run --no-project python tools/warm_lock_project.py > "$DIR/pyproject.toml"
    uv lock --project "$DIR"
"""

from __future__ import annotations

import json
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEV_GROUP = ["pytest>=8"]  # what src/neutralino/development/generator.py writes


def render(pyproject: dict[str, object]) -> str:
    project = pyproject["project"]
    assert isinstance(project, dict)
    deps = [*project["dependencies"], *DEV_GROUP]
    return (
        "[project]\n"
        'name = "lockwarm"\n'
        'version = "0"\n'
        f"requires-python = {json.dumps(project['requires-python'])}\n"
        f"dependencies = {json.dumps(deps)}\n"
    )


def main() -> int:
    with (REPO / "pyproject.toml").open("rb") as f:
        sys.stdout.write(render(tomllib.load(f)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

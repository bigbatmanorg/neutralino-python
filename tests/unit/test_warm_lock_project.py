"""tools/warm_lock_project.py: the project CI locks to warm the uv cache."""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location(
        "warm_lock_project", REPO / "tools" / "warm_lock_project.py"
    )
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_lock_project_has_the_sdk_dependencies_dev_group_and_python_range() -> None:
    sdk = tomllib.loads((REPO / "pyproject.toml").read_text("utf-8"))["project"]
    out = tomllib.loads(_tool().render({"project": sdk}))["project"]
    assert out["requires-python"] == sdk["requires-python"]
    assert out["dependencies"] == [*sdk["dependencies"], "pytest>=8"]


def test_dev_group_matches_what_the_generator_writes() -> None:
    src = (REPO / "src" / "neutralino" / "development" / "generator.py").read_text("utf-8")
    for req in _tool().DEV_GROUP:
        assert f'"{req}"' in src

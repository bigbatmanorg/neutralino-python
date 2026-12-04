"""The compiled React example (examples/react) calls Python for real.

Builds the Vite project with npm (network needed for ``npm ci``), serves the
built ``dist/`` through ``AsyncApplication`` on the private Xvfb display and
waits for the page's self-test report: greet, a 50-item stream and the
memory function that uses the native API from Python.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from neutralino import AsyncApplication
from tests.support import native

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "examples" / "react"
FRONTEND = EXAMPLE / "frontend"


def _npm(*args: str) -> None:
    # Normal environment on purpose: npm needs the network and the user's npm config.
    npm = shutil.which("npm")
    assert npm is not None
    proc = subprocess.run(
        [npm, *args], cwd=FRONTEND, capture_output=True, text=True, timeout=300, check=False
    )
    assert proc.returncode == 0, f"npm {' '.join(args)} failed:\n{proc.stdout}\n{proc.stderr}"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("example_react_app", EXAMPLE / "app.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_register() -> Callable[[Any], None]:
    return _load_module().register


@pytest.fixture(scope="module")
def dist() -> Path:
    if shutil.which("npm") is None:
        pytest.skip("npm not installed (needed to build the React example)")
    _npm("ci", "--no-audit", "--no-fund")
    _npm("run", "build")
    out = FRONTEND / "dist"
    assert (out / "index.html").is_file() and (out / "neutralino.js").is_file()
    return out


async def test_react_example_calls_python(
    dist: Path, sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = AsyncApplication(
        dist,
        title="React example test",
        width=720,
        height=640,
        runtime=runtime_bin,
        env=sandbox.env(),
        config={"globalVariables": {"REACT_SELFTEST": True}},
        native_allow_list=_load_module().NATIVE_ALLOW_LIST,
    )
    _load_register()(app)
    assert {m.name for m in app.methods()} >= {"greet", "count", "memory"}

    async with app:
        ev = await app.events.wait_for("reactResult", timeout=30)
        result = ev.data
        assert isinstance(result, dict), result
        assert "error" not in result, result
        assert result["greeting"] == "Hello, React! (from Python)"
        assert result["count"] == 50
        assert result["sum"] == sum(range(50))
        mem = await app.computer.get_memory_info()
        assert result["memoryTotal"] == mem["physical"]["total"] > 0

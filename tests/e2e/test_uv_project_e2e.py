"""Spec 23 M1 with the real uv: ``neutralino init --uv``, then ``uv sync``,
``uv run <name>``, ``uv run neutralino run`` and a portable build all start
the same app (title, app id as WM_CLASS, its icon) on a private display.

uv resolves into a private cache under the sandbox HOME (network: PyPI for
websockets and uv_build); neutralino-python is this checkout, as an editable
path source. Skipped with the reason when uv or the network is missing.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from neutralino import cli
from tests.support import native
from tests.support.apps import (
    wait_x11_class,
    wait_x11_icon,
    x11_tools_available,
    x11_window_ids,
)

pytestmark = [pytest.mark.e2e, pytest.mark.native, pytest.mark.slow, pytest.mark.network]

REPO = Path(__file__).resolve().parents[2]
WM_CLASS = '"org.example.myapp", "Org.example.myapp"'


def _online() -> bool:
    try:
        with socket.create_connection(("pypi.org", 443), timeout=5):
            return True
    except OSError:
        return False


def _starts_the_app(argv: list[str], cwd: Path, env: dict[str, str], display: str) -> None:
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        wm_class = asyncio.run(wait_x11_class(display, "My App", timeout=90))
        if not wm_class:
            proc.kill()
            out = proc.communicate(timeout=10)[0].decode(errors="replace")
            raise AssertionError(f"{argv}: no window 'My App'; output:\n{out[-3000:]}")
        assert wm_class == WM_CLASS, argv
        assert asyncio.run(wait_x11_icon(display, "My App")) == [(256, 256)], argv
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(10)
        # The next launch must not find this window: wait until it is gone.
        deadline = time.monotonic() + 30
        while x11_window_ids(display, "My App"):
            assert time.monotonic() < deadline, f"{argv}: the window outlived the app"
            time.sleep(0.1)


def test_uv_project_runs_the_same_app_four_ways(
    tmp_path: Path, sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("BLOCKED: uv is not installed")
    if not x11_tools_available():
        pytest.skip("xwininfo/xprop not installed")
    if not _online():
        pytest.skip("BLOCKED: no network (uv sync needs PyPI for websockets and uv_build)")
    proj = tmp_path / "my-app"
    assert cli.main(["init", str(proj), "--template", "python-ui", "--uv", "--name", "My App"]) == 0
    with (proj / "pyproject.toml").open("a", encoding="utf-8") as f:
        f.write(
            f'\n[tool.uv.sources]\nneutralino-python = {{ path = "{REPO}", editable = true }}\n'
        )
    env = sandbox.env(
        {
            "NEUTRALINO_RUNTIME": str(runtime_bin),
            "UV_PYTHON": sys.executable,
            "UV_PYTHON_DOWNLOADS": "never",
            "UV_NO_CONFIG": "1",
            "PYTHON": sys.executable,
        }
    )
    sync = subprocess.run(
        [uv, "sync"], cwd=proj, env=env, capture_output=True, text=True, timeout=600, check=False
    )
    assert sync.returncode == 0, sync.stderr[-3000:]
    assert (proj / "uv.lock").is_file() and (proj / ".venv").is_dir()

    _starts_the_app([uv, "run", "my-app"], proj, env, sandbox.display)
    _starts_the_app([uv, "run", "neutralino", "run"], proj, env, sandbox.display)
    _starts_the_app([uv, "run", "python", "app.py"], proj, env, sandbox.display)

    build = subprocess.run(
        [uv, "run", "neutralino", "build"],
        cwd=proj,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert build.returncode == 0, build.stdout[-2000:] + build.stderr[-2000:]
    out = proj / "dist" / "my-app"
    assert (out / "app" / "my_app" / "app.py").is_file()
    _starts_the_app(["sh", str(out / "run.sh")], tmp_path, env, sandbox.display)

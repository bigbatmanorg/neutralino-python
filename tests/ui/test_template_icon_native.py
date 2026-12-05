"""Spec 24 M4 on the real runtime (private Xvfb): a new project's own icon
file reaches its window, unchanged template code, from the source tree and
from the portable build (python-ui, ``[app].icon``), and through the config's
``modes.window.icon`` in the original scaffold.

Each icon is a flat colour, so the window shows that file, not the generated
default (whose centre is the initial letter on a coloured tile)."""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from neutralino import cli
from neutralino._icon import pad_png
from neutralino.devtools import build, scaffold
from tests.support import native
from tests.support.apps import (
    x11_icon_center_pixel,
    x11_icon_property,
    x11_icon_sizes,
    x11_tools_available,
    x11_window_ids,
)
from tests.support.images import make_png

pytestmark = [
    pytest.mark.native,
    pytest.mark.e2e,
    pytest.mark.skipif(not x11_tools_available(), reason="xwininfo/xprop not installed"),
]
SRC = Path(__file__).resolve().parents[2] / "src"
GREEN = b"\x20\xa0\x40\xff"
ARGB_GREEN = 0xFF20A040


async def _icon_of(
    display: str, title: str, timeout: float
) -> tuple[list[tuple[int, int]], int | None]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for wid in x11_window_ids(display, title):
            prop = x11_icon_property(display, wid)
            if sizes := x11_icon_sizes(prop):
                return sizes, x11_icon_center_pixel(prop)
        await asyncio.sleep(0.1)
    return [], None


def _shows_icon(argv: list[str], cwd: Path, env: dict[str, str], display: str, title: str) -> None:
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    try:
        sizes, pixel = asyncio.run(_icon_of(display, title, 90))
        if not sizes:
            proc.kill()
            out = proc.communicate(timeout=10)[0].decode(errors="replace")
            raise AssertionError(f"{argv}: no icon on window {title!r}; output:\n{out[-3000:]}")
        assert sizes == [(256, 256)], argv
        assert pixel == ARGB_GREEN, f"{argv}: centre pixel {pixel:#x}, not the project's icon"
    finally:
        if proc.poll() is None:
            os.killpg(proc.pid, signal.SIGINT)
            try:
                proc.wait(30)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait(10)
        deadline = time.monotonic() + 30
        while x11_window_ids(display, title):
            assert time.monotonic() < deadline, f"{argv}: the window outlived the app"
            time.sleep(0.1)


def _env(sandbox: native.Sandbox, runtime_bin: Path) -> dict[str, str]:
    return sandbox.env({"NEUTRALINO_RUNTIME": str(runtime_bin), "PYTHONPATH": str(SRC)})


def test_python_ui_template_icon_from_source_and_portable_build(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    proj = tmp_path / "icon-app"
    assert cli.main(["init", str(proj), "--template", "python-ui", "--name", "Icon App"]) == 0
    icon = proj / "icon_app" / "assets" / "icon.png"
    icon.write_bytes(make_png(512, rgba=GREEN))  # the user's own artwork
    env = _env(sandbox, runtime_bin)
    _shows_icon([sys.executable, "app.py"], proj, env, sandbox.display, "Icon App")

    out = build(proj, runtime_path=runtime_bin).out
    assert (out / "app" / "icon_app" / "assets" / "icon.png").read_bytes() == icon.read_bytes()
    _shows_icon(["sh", str(out / "run.sh")], tmp_path, env, sandbox.display, "Icon App")


def test_original_scaffold_icon_through_the_config(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    proj = tmp_path / "legacy"
    scaffold(proj, name="Legacy Icon")  # the original scaffold (devtools.scaffold)
    (proj / "frontend" / "icon.png").write_bytes(pad_png(make_png(256, rgba=GREEN)))
    _shows_icon(
        [sys.executable, "app.py"], proj, _env(sandbox, runtime_bin), sandbox.display, "Legacy Icon"
    )

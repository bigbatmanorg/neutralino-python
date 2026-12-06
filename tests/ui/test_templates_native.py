"""F06 on the real runtime (private Xvfb, WebKitGTK): a generated app template works.

``neutralino init --template script-gui`` writes a project; its own ``home``
page (imported from the generated package, unchanged) runs in a real window
on the pinned runtime. Pressing Run in the page calls the generated
``logic.word_count`` and the result appears in the page; a value typed in the
form reaches the function on the next Run.

Screenshots go to the test's temporary directory, or to
``$NEUTRALINO_F06_SHOTS`` when set (for reading them after a run).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli, ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

TITLE = "Template F06 native"
PACKAGE = "template_native"


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    dest = tmp_path / "project"
    assert (
        cli.main(["init", str(dest), "--name", "Template Native", "--template", "script-gui"]) == 0
    )
    assert (dest / PACKAGE / "logic.py").is_file()
    sys.path.insert(0, str(dest))
    try:
        yield dest
    finally:
        sys.path.remove(str(dest))
        for name in [m for m in sys.modules if m == PACKAGE or m.startswith(f"{PACKAGE}.")]:
            del sys.modules[name]
        importlib.invalidate_caches()


def _capture(sandbox: native.Sandbox, path: Path) -> bytes:
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    found = subprocess.run(
        ["xdotool", "search", "--name", TITLE], env=env, capture_output=True, text=True, timeout=10
    ).stdout.split()
    wid = found[-1] if found else "root"
    subprocess.run(
        ["import", "-display", sandbox.display, "-window", wid, str(path)],
        check=True,
        timeout=30,
        capture_output=True,
    )
    return path.read_bytes()


async def screenshot(sandbox: native.Sandbox, path: Path) -> None:
    """Two equal, non-blank captures in a row: WebKit painted the state."""
    last = b""
    deadline = asyncio.get_running_loop().time() + 10
    while True:
        cur = await asyncio.to_thread(_capture, sandbox, path)
        if cur == last and len(cur) > 2000:
            return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"{path.name}: the window did not settle")
        last = cur
        await asyncio.sleep(0.15)


def find(root: Any, kind: str, **props: Any) -> Any:
    def walk(c: Any) -> Iterator[Any]:
        yield c
        for k in getattr(c, "children", ()) or ():
            yield from walk(k)

    for c in walk(root):
        if type(c).__name__ == kind and all(c.get_prop(k) == v for k, v in props.items()):
            return c
    raise AssertionError(f"no {kind} {props}")


async def test_script_gui_template_runs_its_function_in_a_real_window(
    sandbox: native.Sandbox, runtime_bin: Path, project: Path, tmp_path: Path
) -> None:
    generated = importlib.import_module(f"{PACKAGE}.app")
    app = ui.AsyncApplication(
        title=TITLE,
        width=900,
        height=680,
        profile="restricted",
        runtime=runtime_bin,
        env=sandbox.env(),
    )
    app.add_js_module(DRIVER)
    app.page("/")(generated.home)  # the template's own page function
    shots = Path(os.environ.get("NEUTRALINO_F06_SHOTS") or tmp_path / "shots")
    shots.mkdir(parents=True, exist_ok=True)

    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    try:
        page = s.current_page()
        run = find(page, "Button", label="Run")
        output = find(page, "Code")
        error = find(page, "Text", c="red")
        top = find(page, "NumberInput", label="Top words")
        await until(lambda: drive(s, "exists", id=run.id))
        await screenshot(sandbox, shots / "01-form.png")

        # 1. Run in the page: the generated logic counts the sample text.
        await drive(s, "click", id=run.id)
        shown = await until(lambda: output.get_prop("text"), timeout=10)
        await drive(s, "waitText", id=output.id, text=shown, timeout=10000)  # in the page
        result = json.loads(shown)
        assert result["words"] == 12 and result["top"][0] == {"word": "the", "count": 3}
        await screenshot(sandbox, shots / "02-result.png")

        # 2. A field typed in the page reaches the function: top 2 lists two words.
        await drive(s, "setText", id=top.id, text="2")
        await drive(s, "flush")
        await s.drain()
        assert top.get_prop("value") == 2
        await drive(s, "click", id=run.id)
        shown = await until(lambda: (t := output.get_prop("text")) != shown and t, timeout=10)
        await drive(s, "waitText", id=output.id, text=shown, timeout=10000)
        assert [w["word"] for w in json.loads(shown)["top"]] == ["the", "dog"]
        assert error.get_prop("text") == ""
        await screenshot(sandbox, shots / "03-top-two.png")

        state = await drive(s, "state")
        assert state["errors"] == []
    finally:
        await app.shutdown()

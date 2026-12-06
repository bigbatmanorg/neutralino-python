"""F05 on the real runtime (private Xvfb, WebKitGTK): a Quick GUI app works.

``quickgui.create`` makes a designer project from the file-processor fixture
(the project loads the file where it is). Its generated pages run in a real
window: the form is filled in the page, Run calls the function and the
DataTable shows the files; an empty required field is a notification; the
navigation links move between the pages through the renderer; a slow
generator streams lines into the LogViewer and Cancel stops it between
items, with the Run button's loading state reset.

Screenshots of every state go to the test's temporary directory, or to
``$NEUTRALINO_F05_SHOTS`` when set (for reading them after a run).
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.development.quickgui import create
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "functions" / "file_processor.py"
TITLE = "Quick GUI F05 native"
PACKAGE = "qg_native"


@pytest.fixture
def project(tmp_path: Path) -> Iterator[Path]:
    src = tmp_path / "tools" / "file_processor.py"
    src.parent.mkdir()
    shutil.copy(FIXTURE, src)
    dest = tmp_path / PACKAGE
    create(dest, src)
    sys.path.insert(0, str(dest))
    try:
        yield dest
    finally:
        sys.path.remove(str(dest))
        for name in [m for m in sys.modules if m == PACKAGE or m.startswith(f"{PACKAGE}.")]:
            del sys.modules[name]
        importlib.invalidate_caches()


def shots_dir(tmp_path: Path) -> Path:
    out = Path(os.environ.get("NEUTRALINO_F05_SHOTS") or tmp_path / "shots")
    out.mkdir(parents=True, exist_ok=True)
    return out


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


async def screenshot(sandbox: native.Sandbox, path: Path, *, still: bool = True) -> None:
    """Capture the window once WebKit painted the state: two equal, non-blank
    captures in a row (a DOM change is painted a frame or more later).
    ``still=False``: one capture of a moving state (a spinner, a stream)."""
    if not still:
        cur = await asyncio.to_thread(_capture, sandbox, path)
        assert len(cur) > 2000, f"{path} is a blank image"
        return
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


def components(dest: Path, s: WindowSession, page_id: str) -> dict[str, Any]:
    """The current page's components by design node id (document order)."""
    doc = json.loads((dest / "design" / "project.json").read_text("utf-8"))
    page = next(p for p in doc["pages"] if p["id"] == page_id)

    def design_ids(n: dict[str, Any]) -> list[str]:
        return [n["id"], *(x for c in n.get("children") or [] for x in design_ids(c))]

    def built(c: Any) -> list[Any]:
        return [c, *(x for k in getattr(c, "children", ()) or () for x in built(k))]

    root = s.current_page().children[0]
    nodes = built(root)
    names = design_ids(page["root"])
    assert len(nodes) == len(names)
    return dict(zip(names, nodes, strict=True))


async def settle(s: WindowSession) -> None:
    await drive(s, "flush")
    await s.drain()


async def test_quick_gui_file_processor_in_a_real_window(
    sandbox: native.Sandbox, runtime_bin: Path, project: Path, tmp_path: Path
) -> None:
    pages = importlib.import_module(f"{PACKAGE}.ui")
    settings = {k: v for k, v in pages.SETTINGS.items() if k != "title"}
    app = ui.AsyncApplication(
        **settings,
        title=TITLE,
        width=1000,
        height=900,
        profile="restricted",
        runtime=runtime_bin,
        env=sandbox.env(),
    )
    app.add_js_module(DRIVER)
    pages.register(app)
    shots = shots_dir(tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    (data / "a.txt").write_text("one\ntwo\n", "utf-8")
    (data / "b.txt").write_text("three\n", "utf-8")
    (data / "skip.md").write_text("not matched\n", "utf-8")
    (data / "long.log").write_text("".join(f"line {i}\n" for i in range(40)), "utf-8")

    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    try:
        # 1. The summarize page: the form as generated.
        main = components(project, s, "main")
        await until(lambda: drive(s, "exists", id=main["result"].id))
        assert await drive(s, "text", id=main["title"].id) == "Summarize"
        assert await drive(s, "value", id=main["in-pattern"].id) == "*.txt"
        await screenshot(sandbox, shots / "01-form.png")

        # 2. Run with the required folder empty: an error notification.
        await drive(s, "click", id=main["run"].id)
        notes = await until(lambda: drive(s, "notifications"), timeout=10)
        assert "folder is required" in notes[-1]["text"]
        await screenshot(sandbox, shots / "02-required-error.png")

        # 3. Fill the folder in the page, Run: the table shows the .txt files.
        await drive(s, "setText", id=main["in-folder"].id, text=str(data))
        await settle(s)
        await drive(s, "click", id=main["run"].id)
        rows_sel = f'[data-ui-id="{main["result"].id}"] tbody tr'
        rows = await until(lambda: drive(s, "selector", selector=rows_sel), timeout=10)
        assert [r[:5] for r in rows] == ["a.txt", "b.txt"]
        assert main["result"].get_prop("rows") == [
            {"name": "a.txt", "size": 8, "lines": 2},
            {"name": "b.txt", "size": 6, "lines": 1},
        ]
        await until(lambda: main["run"].get_prop("loading") is False)
        await screenshot(sandbox, shots / "03-table.png")

        # 4. The navigation link (a #/route anchor) opens the follow page.
        await drive(s, "click", id=main["nav-follow"].id)
        await until(lambda: s.route == "/follow", timeout=10)
        await s.drain()
        follow = components(project, s, "follow")
        await until(lambda: drive(s, "exists", id=follow["in-path"].id))

        # 5. A slow generator streams lines; Cancel stops it between items.
        await drive(s, "setText", id=follow["in-path"].id, text=str(data / "long.log"))
        await drive(s, "setText", id=follow["in-delay"].id, text="0.2")
        await settle(s)
        assert follow["in-delay"].get_prop("value") == 0.2
        await drive(s, "click", id=follow["run"].id)
        log = follow["result"]
        await until(lambda: len(log.records()) >= 3, timeout=15)
        assert follow["run"].get_prop("loading") is True

        async def run_shows_loading() -> bool:  # the page shows the busy button
            return await drive(s, "attr", id=follow["run"].id, name="data-loading") == "true"

        await until(run_shows_loading, timeout=5)
        await screenshot(sandbox, shots / "04-streaming.png", still=False)
        await drive(s, "click", id=follow["cancel"].id)
        await until(lambda: follow["run"].get_prop("loading") is False, timeout=5)
        stopped = len(log.records())
        await asyncio.sleep(1.0)  # five more items' time: nothing may arrive
        assert len(log.records()) == stopped < 40
        text = await drive(s, "text", id=log.id)
        assert "line 0" in text and "line 39" not in text
        await screenshot(sandbox, shots / "05-cancelled.png")

        # 6. The count page: a Select and a Text result.
        await drive(s, "click", id=follow["nav-count"].id)
        await until(lambda: s.route == "/count", timeout=10)
        await s.drain()
        count = components(project, s, "count")
        await until(lambda: drive(s, "exists", id=count["in-text"].id))
        await drive(s, "setText", id=count["in-text"].id, text="a few words here")
        await drive(s, "chooseOption", id=count["in-mode"].id, label="chars")
        await settle(s)
        await drive(s, "click", id=count["run"].id)
        await drive(s, "waitText", id=count["result"].id, text="16", timeout=10000)
        await screenshot(sandbox, shots / "06-count.png")

        state = await drive(s, "state")
        assert state["errors"] == []
    finally:
        await app.shutdown()

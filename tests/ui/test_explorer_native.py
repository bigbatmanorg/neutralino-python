"""P06.01 Explorer on the real runtime (private Xvfb).

The packaged Explorer (``src/neutralino/_data/explorer/app.py``) is loaded from
its file, as ``neutralino explorer`` runs it, and driven in a real window:
every route of the catalogue (home, 8 groups, 449 rows + 9 additions) opens with its
title shown and no error boundary, console error or CSP violation; search
finds an entry and the chosen result navigates; a component entry renders the
real component and a block entry the real block; a source view shows the
example's code; "Run example" starts the example as its own process (its own
X11 window appears) and "Stop" ends it.
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
EXPLORER = REPO / "src" / "neutralino" / "_data" / "explorer"
CATALOGUE = json.loads((EXPLORER / "catalogue.json").read_text("utf-8"))


def load_explorer() -> ModuleType:
    spec = importlib.util.spec_from_file_location("neutralino_explorer_app", EXPLORER / "app.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@contextlib.asynccontextmanager
async def explorer(
    sandbox: native.Sandbox, runtime_bin: Path, title: str
) -> AsyncIterator[tuple[Any, ui.Window]]:
    mod = load_explorer()
    app = ui.AsyncApplication(
        title=title,
        width=1200,
        height=820,
        runtime=runtime_bin,
        env=sandbox.env(),
        profile="restricted",
    )
    app.add_js_module(DRIVER)
    ex = mod.build(app)
    await app.start()
    try:
        w = await app.wait_for_window()
        await wait_driver(w.session)
        await w.session.drain()
        yield ex, w
    finally:
        await app.shutdown()
        ex.runner.stop_all()


async def open_route(ex: Any, w: ui.Window, route: str, title: str) -> dict[str, Any]:
    """Show ``route`` and wait until the page shows its title."""
    ex.show(w, route)
    await w.session.drain()
    parts = ex.pages[route]
    await drive(w.session, "waitText", id=parts["title"].id, text=title, timeout=15000)
    return parts


def routes() -> list[tuple[str, str]]:
    out = [("/", "Catalogue overview")]
    out += [(f"/group/{g['id']}", g["title"]) for g in CATALOGUE["groups"]]
    out += [(f"/entry/{e['id']}", e["title"]) for e in CATALOGUE["entries"]]
    return out


async def test_every_route_opens_without_errors(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    all_routes = routes()
    assert len(all_routes) == 1 + 8 + 449 + 12  # home, groups, frozen rows, additions
    async with explorer(sandbox, runtime_bin, "explorer routes") as (ex, w):
        s = w.session
        for route, title in all_routes:
            parts = await open_route(ex, w, route, title)
            r = await drive(s, "smoke", ids=[parts["title"].id])
            assert w.route == route
            assert r["inDom"] == [parts["title"].id], route
            assert not r["uiErrors"], (route, r["uiErrors"])
            assert not r["errors"], (route, r["errors"])
        # lazy adapters (charts, editors) of the last pages may report late: settle once more
        await s.drain()
        state = await drive(s, "state")
        assert state["errors"] == [], state["errors"]
        assert state["nodes"] < 5000, "the window keeps only the recent pages filled"
        assert len(ex.pages) <= ex.MAX_FILLED


async def test_search_finds_and_navigates(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    async with explorer(sandbox, runtime_bin, "explorer search") as (ex, w):
        s = w.session
        parts = await open_route(ex, w, "/", "Catalogue overview")
        await drive(s, "click", id=parts["search"].id)
        await until(lambda: parts["spotlight"].opened is True)
        await drive(s, "ext_spotlightType", text="broadcast events")

        async def listed() -> bool:
            return "native.app.broadcast" in (await drive(s, "ext_spotlight"))["actions"]

        await until(listed, timeout=15)
        await drive(s, "clickSelector", selector='[data-action-id="native.app.broadcast"]')
        await until(lambda: w.route == "/entry/native.app.broadcast", timeout=15)
        page = ex.pages["/entry/native.app.broadcast"]
        await drive(s, "waitText", id=page["title"].id, text="Broadcast events", timeout=15000)
        # search by public API name across all rows
        hits = [e["id"] for e in ex.catalogue.search("ui.ActionIcon")]
        assert "core.buttons.action-icon" in hits
        assert ex.catalogue.search("no-such-thing-xyz") == []


async def test_component_and_block_previews_render_real_components(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    async with explorer(sandbox, runtime_bin, "explorer previews") as (ex, w):
        s = w.session
        parts = await open_route(ex, w, "/entry/core.buttons.action-icon", "ActionIcon")
        sel = f'[data-ui-id="{parts["preview"].id}"]'
        assert await drive(s, "count", selector=f"{sel} .mantine-ActionIcon-root") >= 1
        assert await drive(s, "count", selector=f"{sel} .mantine-ActionIconGroup-group") >= 1
        # props table from the contract
        assert "loading" in await drive(s, "text", id=parts["main"].id)
        # GUI finding 1: a component row without an example file still shows the
        # Python that builds its preview (it said "No standalone example file").
        await drive(s, "waitExists", id=parts["source"].id)  # the highlighter loads lazily
        code = await drive(s, "text", id=parts["source"].id)
        assert "ui.ActionIcon(" in code and "with ui.ActionIconGroup(" in code

        parts = await open_route(
            ex, w, "/entry/ui.application.navbars.navbar-search", "NavbarSearch"
        )
        sel = f'[data-ui-id="{parts["preview"].id}"]'
        assert await drive(s, "count", selector=f'{sel} [aria-label="Sidebar"]') == 1
        assert await drive(s, "count", selector=f"{sel} input") >= 1  # the search variant
        r = await drive(s, "smoke", ids=[parts["preview"].id])
        assert not r["uiErrors"] and not r["errors"], r


async def test_source_view_shows_example_code(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    async with explorer(sandbox, runtime_bin, "explorer source") as (ex, w):
        s = w.session
        parts = await open_route(ex, w, "/entry/native.app.broadcast", "Broadcast events")
        await drive(s, "waitExists", id=parts["source"].id)
        text = await drive(s, "text", id=parts["source"].id)
        assert "def build(" in text and "app.native.app.broadcast" in text
        # Since P06 closed all 449 rows no example is missing; the "missing"
        # rendering is checked in tests/unit/test_explorer_app.py.
        assert not [e["id"] for e in CATALOGUE["entries"] if (e["example"] or {}).get("missing")]


async def test_related_link_opens_the_entry_at_its_top(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """GUI finding 2: a related link clicked at the bottom of a long entry opened
    the next entry scrolled to the same offset, its title out of view."""
    async with explorer(sandbox, runtime_bin, "explorer related") as (ex, w):
        s = w.session
        await open_route(ex, w, "/entry/core.buttons.action-icon", "ActionIcon")
        assert await drive(s, "disp_scroll_bottom", selector="html") > 300
        await drive(s, "clickText", selector="button", text="Button")  # a related entry
        await until(lambda: w.route == "/entry/core.buttons.button", timeout=15)
        title = ex.pages[w.route]["title"]
        await drive(s, "waitText", id=title.id, text="Button")

        async def title_in_view() -> bool:  # below the 56 px header, near the top
            return 56 <= (await drive(s, "rect", id=title.id))["y"] < 300

        await until(title_in_view, timeout=10)


def x11_windows(sandbox: native.Sandbox, title: str) -> list[str]:
    out = subprocess.run(
        ["xdotool", "search", "--name", f"^{title}$"],
        env=sandbox.env(),
        capture_output=True,
        text=True,
        timeout=10,
    )
    return out.stdout.split()


async def test_run_example_starts_its_own_process(
    sandbox: native.Sandbox, runtime_bin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # the example process inherits the Explorer's environment: the private display
    for k, v in sandbox.env({"NEUTRALINO_RUNTIME": str(runtime_bin)}).items():
        monkeypatch.setenv(k, v)
    assert x11_windows(sandbox, "Broadcast") == []
    async with explorer(sandbox, runtime_bin, "explorer run") as (ex, w):
        s = w.session
        parts = await open_route(ex, w, "/entry/native.app.broadcast", "Broadcast events")
        await drive(s, "click", id=parts["run"].id)
        await until(lambda: ex.runner.running("native.app.broadcast"), timeout=15)
        proc = ex.runner.procs["native.app.broadcast"]
        assert proc.args[0] == sys.executable and proc.pid != 0
        work = Path(proc.args[1]).parent
        assert work.name.startswith("neutralino-explorer-") and not work.is_relative_to(REPO)

        async def child_window() -> bool:
            return bool(await asyncio.to_thread(x11_windows, sandbox, "Broadcast"))

        await until(child_window, timeout=60)
        await drive(s, "waitText", id=parts["status"].id, text=f"running (pid {proc.pid})")
        assert parts["run"].disabled is True
        await drive(s, "click", id=parts["stop"].id)
        await until(lambda: proc.poll() is not None, timeout=20)
        await until(lambda: str(parts["status"].text).startswith("stopped"), timeout=10)
        assert parts["run"].disabled is False and parts["stop"].disabled is True

        async def no_child_window() -> bool:
            return not await asyncio.to_thread(x11_windows, sandbox, "Broadcast")

        await until(no_child_window, timeout=20)
        assert not work.exists(), "the temporary copy is removed"


async def test_property_editor_rpc_log_and_export(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Editing a boolean and an enum prop changes the real preview in the page;
    invalid JSON shows its error and leaves the preview; the RPC log lists a call
    from the page with its secret redacted; "Export example" writes an app.py
    that compiles."""
    async with explorer(sandbox, runtime_bin, "explorer editor") as (ex, w):
        s = w.session
        parts = await open_route(ex, w, "/entry/core.inputs.switch", "Switch")
        ed = parts["edit"]
        sw = ed["component"]
        checked = f'input[data-ui-id="{sw.id}"]:checked, [data-ui-id="{sw.id}"] input:checked'
        assert await drive(s, "count", selector=checked) == 1
        ctl = ed["controls"]["checked"]
        await drive(
            s,
            "clickSelector",
            selector=f'input[data-ui-id="{ctl.id}"], [data-ui-id="{ctl.id}"] input',
        )
        await until(lambda: sw.get_prop("checked") is False, timeout=10)
        await s.drain()
        assert await drive(s, "count", selector=checked) == 0
        body = f'[data-ui-id="{parts["preview"].id}"] .mantine-Switch-root'
        assert await drive(s, "disp_attr", selector=body, name="data-label-position") == "right"
        await drive(s, "chooseOption", id=ed["controls"]["label_position"].id, label="left")
        await until(lambda: sw.get_prop("label_position") == "left", timeout=10)
        await s.drain()
        assert await drive(s, "disp_attr", selector=body, name="data-label-position") == "left"
        await drive(s, "waitExists", id=parts["source"].id)
        code = await drive(s, "text", id=parts["source"].id)
        assert "label_position='left'" in code and "checked=False" in code

        # export the edited example into a fresh directory
        target = tmp_path / "exported" / "switch"
        await drive(s, "setText", id=parts["export_dir"].id, text=str(target))
        await drive(s, "blur", id=parts["export_dir"].id)
        await until(lambda: parts["export_dir"].value == str(target), timeout=10)
        await drive(s, "click", id=parts["export"].id)
        # the status line is written once the export has finished (every file)
        await drive(s, "waitText", id=parts["export_status"].id, text=f"Wrote {target / 'app.py'}")
        module = target / "switch" / "app.py"  # a uv package made by the init planner
        assert (target / "app.py").is_file()
        assert (target / "pyproject.toml").is_file() and (target / "app.toml").is_file()
        exported = module.read_text("utf-8")
        compile(exported, str(module), "exec")
        assert "label_position='left'" in exported

        # invalid JSON: the error is shown next to the control, the preview keeps its data
        parts = await open_route(ex, w, "/entry/core.combobox.select", "Select")
        ed = parts["edit"]
        data = ed["controls"]["data"]
        before = ed["component"].get_prop("data")
        await drive(s, "setText", id=data.id, text="[1, 2")
        await drive(s, "blur", id=data.id)
        await until(lambda: str(data.get_prop("error") or "").startswith("invalid JSON"), 10)
        await s.drain()
        page_text = await drive(s, "text", id=parts["main"].id)
        assert "invalid JSON" in page_text
        assert ed["component"].get_prop("data") == before

        # the RPC log: a call from the page, its secret redacted
        await drive(s, "click", id=parts["rpc_button"].id)
        await until(lambda: parts["rpc_drawer"].opened is True)
        r = await drive(
            s, "sendRaw", method="explorer.no_such_method", params={"api_token": "s3cr3t-v4lue"}
        )
        assert r["ok"] is False and r["code"] == "METHOD_NOT_FOUND"
        table = parts["rpc_table"]

        async def logged() -> bool:
            return "explorer.no_such_method" in await drive(s, "text", id=table.id)

        await until(logged, timeout=10)
        text = await drive(s, "text", id=table.id)
        assert "[redacted]" in text and "s3cr3t-v4lue" not in text
        assert "METHOD_NOT_FOUND" in text and "page → Python" in text
        assert len(ex.calls.entries) <= 200
        # no feedback loop: once the page settled no refresh is pending
        await s.drain()
        await until(lambda: ex._log_pending is False, timeout=5)  # pyright: ignore[reportPrivateUsage]
        await drive(s, "click", id=parts["rpc_clear"].id)
        await until(lambda: len(ex.calls.entries) <= 3, timeout=10)
        r = await drive(s, "smoke", ids=[parts["title"].id])
        assert not r["uiErrors"] and not r["errors"], r

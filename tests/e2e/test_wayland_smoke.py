"""Opt-in smoke on the live Wayland session (NEUTRALINO_TEST_WAYLAND=1).

Scope is deliberately small: launch, set title, one RPC round trip, a second
window, clean exit. It never touches the clipboard, input, tray,
notifications, dialogs, or anything outside its temp directories. Windows
live for a few seconds at most. HOME/XDG data dirs point into the test
sandbox; only the Wayland socket of the session is used.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from neutralino import AsyncApplication
from tests.support import native
from tests.support.rpc_page import COMPANION

pytestmark = [pytest.mark.native]

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>smoke</title>
<script src="/neutralino.js"></script></head><body><h2>neutralino-python Wayland smoke</h2>
<script type="module">
import { PythonBackend } from '/python-bridge.mjs';
Neutralino.init();
const b = new PythonBackend(NL_PYTHON_EXTENSION_ID);
b.ready().then(async () => Neutralino.events.broadcast('smoke', await b.invoke('echo', {v: 'ž'})));
</script></body></html>"""


# events.broadcast: the page reports `smoke`; window.*: the title round trip.
SMOKE_ROUTES = ("events.broadcast", "window.setTitle", "window.getTitle")


def wayland_env(sb: native.Sandbox) -> dict[str, str]:
    env = sb.env()
    env.pop("DISPLAY", None)
    env["GDK_BACKEND"] = "wayland"
    env["WAYLAND_DISPLAY"] = os.environ["WAYLAND_DISPLAY"]
    env["XDG_RUNTIME_DIR"] = os.environ["XDG_RUNTIME_DIR"]  # the compositor socket lives here
    return env


@pytest.mark.wayland
async def test_live_wayland_smoke(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    if not os.environ.get("WAYLAND_DISPLAY"):
        pytest.skip("no WAYLAND_DISPLAY in this session")
    await run_smoke(wayland_env(sandbox), runtime_bin, tmp_path)


async def test_smoke_under_private_xvfb(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """The same scenario under the harness's private Xvfb, in the regular native
    gate, so a regression in the scenario itself (not the compositor) is caught
    without the opt-in live session."""
    await run_smoke(sandbox.env(), runtime_bin, tmp_path)


async def run_smoke(env: dict[str, str], runtime_bin: Path, tmp_path: Path) -> None:
    fe = tmp_path / "fe"
    fe.mkdir()
    (fe / "index.html").write_text(PAGE)
    (fe / "second.html").write_text(PAGE)
    (fe / "neutralino.js").write_text(native.client_js_path().read_text())
    (fe / "python-bridge.mjs").write_text(COMPANION.read_text())
    app = AsyncApplication(
        fe,
        title="neutralino-python smoke",
        width=420,
        height=260,
        runtime=runtime_bin,
        env=env,
        config={"applicationId": "org.neutralinopython.smoke"},
        # The SDK default nativeAllowList is least-privilege (app.broadcast,
        # app.exit, extensions.dispatch/getStats since a132a08); every other
        # route this scenario uses must be listed or the runtime refuses it.
        native_allow_list=SMOKE_ROUTES,
    )
    app.register("echo", lambda v: {"echo": v})
    async with app:
        ev = await app.events.wait_for("smoke", timeout=30)
        assert ev.data == {"echo": "ž"}
        await app.window.set_title("smoke ✓")
        assert await app.window.get_title() == "smoke ✓"
        second = await app.windows.create("/second.html", title="smoke 2", width=300, height=200)
        ev2 = await second.events.wait_for("smoke", timeout=30)
        assert ev2.data == {"echo": "ž"}
        assert await second.window.get_title() == "smoke 2"
        await second.close()
        assert await app.window.get_title() == "smoke ✓"
        pid = app.process.pid if app.process else None
    assert app.exit_code == 143
    assert pid is not None and not Path(f"/proc/{pid}").exists()

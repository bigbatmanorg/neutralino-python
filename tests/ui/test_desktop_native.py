"""P02.06 desktop convenience on the real runtime (WebKitGTK, private Xvfb).

Dialogs, notifications and os.open run against the sandbox's recording
stubs (zenity, notify-send, xdg-open first on PATH): no real dialog or
browser is ever opened.
"""

from __future__ import annotations

import json
import secrets
import threading
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import NativeError, ValidationError
from neutralino.ui import _desktop as d
from tests.support import native
from tests.ui.support import until

pytestmark = [pytest.mark.native, pytest.mark.e2e]


def _app_id() -> str:
    return f"org.neutralinopython.tests.desk{secrets.token_hex(4)}"


def make_app(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    app_id: str,
    env_extra: dict[str, str] | None = None,
    **kw: Any,
) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title="Desktop helpers",
        app_id=app_id,
        runtime=runtime_bin,
        env=sandbox.env(env_extra),
        **kw,
    )
    with app.page("/"):
        ui.Text("desktop")
    return app


@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
async def test_paths_settings_and_geometry_across_two_runs(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app_id = _app_id()
    extra = ["window.move", "window.setSize"]  # only the test moves/resizes the window
    app = make_app(
        sandbox,
        runtime_bin,
        app_id,
        remember_geometry=True,
        width=640,
        height=480,
        native_allow_list=extra,
    )
    # Paths follow the runtime's environment: all inside the sandbox HOME.
    for kind, path in app.paths.locations().items():
        assert path.is_relative_to(sandbox.home), (kind, path)
    assert app.paths.location("config") == sandbox.home / ".config" / app_id
    geometry_file = app.paths.location("state") / d.GEOMETRY_FILE
    await app.start()
    try:
        await app.wait_for_window()
        w = app.native.window
        size = await w.get_size()
        assert (size["width"], size["height"]) == (640, 480)
        app.settings.set("count", 1)
        app.settings.update(recent=["/a", "/b"])
        await w.set_size(width=720, height=530)
        await w.move(133, 97)

        def saved() -> Any:
            if not geometry_file.exists():
                return None
            return json.loads(geometry_file.read_text()).get("main")

        await until(lambda: (saved() or {}).get("x") == 133, timeout=15)
        assert saved() == {"width": 720, "height": 530, "x": 133, "y": 97}
    finally:
        await app.shutdown()
    settings_file = sandbox.home / ".config" / app_id / "settings.json"
    assert json.loads(settings_file.read_text()) == {"count": 1, "recent": ["/a", "/b"]}

    # Second run: geometry restored at startup, settings read back.
    app2 = make_app(
        sandbox,
        runtime_bin,
        app_id,
        remember_geometry=True,
        width=640,
        height=480,
        native_allow_list=extra,
    )
    over = app2.native.window_overrides()
    assert (over["width"], over["height"], over["x"], over["y"]) == (720, 530, 133, 97)
    await app2.start()
    try:
        await app2.wait_for_window()
        w2 = app2.native.window
        size2 = await w2.get_size()
        pos2 = await w2.get_position()
        assert (size2["width"], size2["height"]) == (720, 530)
        assert (pos2["x"], pos2["y"]) == (133, 97)
        assert app2.settings.get("count") == 1
        app2.settings.set("count", 2)
        # Move then stop: the final save on shutdown catches it without waiting for a poll.
        await w2.move(201, 150)
    finally:
        await app2.shutdown()
    assert json.loads(geometry_file.read_text())["main"] == {
        "width": 720,
        "height": 530,
        "x": 201,
        "y": 150,
    }
    assert json.loads(settings_file.read_text())["count"] == 2
    # Nothing was written outside the sandbox HOME for this app id.
    assert not (Path.home() / ".config" / app_id).exists()


async def test_clipboard_text_round_trip(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = make_app(
        sandbox,
        runtime_bin,
        _app_id(),
        native_allow_list=ui.desktop_routes("clipboard_text", "set_clipboard_text"),
    )
    await app.start()
    try:
        await app.wait_for_window()
        text = "neutralino ✓ clipboard " + secrets.token_hex(4)
        await app.set_clipboard_text(text)
        assert await app.clipboard_text() == text
    finally:
        await app.shutdown()


async def test_dialogs_notifications_and_open_url_route_to_native_stubs(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    sandbox.clear_stub_log()
    app = make_app(
        sandbox,
        runtime_bin,
        _app_id(),
        env_extra={"NEU_STUB_OUT_zenity": "/picked/photo.png"},
        native_allow_list=ui.desktop_routes(
            "open_file", "save_file", "select_folder", "notify_native", "open_url"
        ),
    )
    await app.start()
    try:
        await app.wait_for_window()
        picked = await app.open_file(
            "Pick an image", filters=[("Images", ["png", "jpg"])], default_path="/tmp"
        )
        assert picked == "/picked/photo.png"
        assert await app.open_file("Many", multiple=True) == ["/picked/photo.png"]
        assert await app.save_file("Save as", filters=[("Text", ["txt"])]) == "/picked/photo.png"
        assert await app.select_folder("Folder") == "/picked/photo.png"
        await app.notify_native("Done", "Body text")
        await app.open_url("https://example.invalid/never-opened?q=1")
        for bad in (
            "file:///etc/passwd",
            "javascript:alert(1)",
            'https://example.invalid/"; touch /tmp/x; "',
            "https://example.invalid/$(id)",
        ):
            with pytest.raises(ValidationError):
                await app.open_url(bad)
        with pytest.raises(ValidationError):
            await app.open_file(filters=[("Images", ["*.png"])])
        # message_box is not in this app's allow list: a clear permission error
        with pytest.raises(NativeError) as ei:
            await app.confirm("Q", "Sure?")
        assert ei.value.code in ("NE_RT_NATPRME", "NE_RT_APIPRME")
        assert "os.showMessageBox" in str(ei.value)
        await until(lambda: any(c[0] == "xdg-open" for c in sandbox.stub_calls()), timeout=5)
    finally:
        await app.shutdown()
    # zenity gets "--separator=\n", so read the raw log (one argument per \x1f).
    raw = sandbox.stub_log.read_text()
    assert "--file-selection\x1f--filename=/tmp/\x1f--title\x1fPick an image" in raw
    assert "--file-filter\x1fImages|*.png *.jpg" in raw
    assert "--title\x1fMany" in raw and "--multiple" in raw
    assert "--file-filter\x1fText|*.txt\x1f--save" in raw
    assert "--title\x1fFolder" in raw and "--directory" in raw
    assert "--notification" in raw and "Done" in raw and "Body text" in raw
    xdg = [c for c in sandbox.stub_calls() if c[0] == "xdg-open"]
    assert xdg == [["xdg-open", "https://example.invalid/never-opened?q=1"]]


def test_sync_facade_helpers_and_geometry(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app_id = _app_id()
    app = ui.Application(
        title="Sync desktop",
        app_id=app_id,
        runtime=runtime_bin,
        env=sandbox.env(),
        remember_geometry=True,
        width=500,
        height=400,
        native_allow_list=ui.desktop_routes("clipboard_text", "set_clipboard_text"),
    )
    results: dict[str, Any] = {}

    def from_worker() -> None:
        app.set_clipboard_text("from worker")
        results["clip"] = app.clipboard_text()

    with app.page("/"):
        ui.Text("sync")
    app.start()
    try:
        app.wait_for_window()
        t = threading.Thread(target=from_worker)
        t.start()
        t.join(30)
        assert results == {"clip": "from worker"}
    finally:
        app.shutdown()
    geometry = json.loads((app.paths.location("state") / d.GEOMETRY_FILE).read_text())["main"]
    assert (geometry["width"], geometry["height"]) == (500, 400)
    assert "x" in geometry  # X11 (Xvfb): position available

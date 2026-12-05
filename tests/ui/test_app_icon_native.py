"""Spec 24 M2 on the real runtime (private Xvfb): every window starts with the
app's icon and reports the app id as WM_CLASS, whatever the native profile."""

from __future__ import annotations

from pathlib import Path

import pytest

from neutralino import ui
from tests.support import native
from tests.support.apps import wait_x11_class, wait_x11_icon, x11_tools_available
from tests.support.images import make_png

pytestmark = [
    pytest.mark.native,
    pytest.mark.e2e,
    pytest.mark.skipif(not x11_tools_available(), reason="xwininfo/xprop not installed"),
]


def _wm_class(app_id: str) -> str:
    return f'"{app_id}", "{app_id[0].upper()}{app_id[1:]}"'


async def test_generated_icon_and_app_id_on_main_and_managed_windows(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(
        title="IconDefault",
        app_id="org.example.icondefault",
        profile="restricted",
        runtime=runtime_bin,
        env=sandbox.env(),
    )

    @app.page("/")
    def home() -> None:
        ui.Text("default icon")

    await app.start()
    try:
        await app.wait_for_window()
        assert await wait_x11_icon(sandbox.display, "IconDefault") == [(256, 256)]
        assert await wait_x11_class(sandbox.display, "IconDefault") == _wm_class(
            "org.example.icondefault"
        )
        second = await app.window("/", title="IconSecond")
        await app.wait_for_window(second)
        assert await wait_x11_icon(sandbox.display, "IconSecond") == [(256, 256)]
        assert await wait_x11_class(sandbox.display, "IconSecond") == _wm_class(
            "org.example.icondefault"
        )
    finally:
        await app.shutdown()


async def test_declared_icon_file_and_no_icon(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    logo = tmp_path / "logo.png"
    logo.write_bytes(make_png(1024, rgba=b"\x20\x80\x40\xff"))  # scaled to 256
    declared = ui.AsyncApplication(
        title="IconDeclared",
        app_id="org.example.icondeclared",
        icon=logo,
        runtime=runtime_bin,
        env=sandbox.env(),
    )
    plain = ui.AsyncApplication(
        title="IconNone",
        app_id="org.example.iconnone",
        icon=False,
        runtime=runtime_bin,
        env=sandbox.env(),
    )
    for a in (declared, plain):
        a.page("/")(lambda: ui.Text("x"))
    await declared.start()
    await plain.start()
    try:
        await declared.wait_for_window()
        await plain.wait_for_window()
        assert await wait_x11_icon(sandbox.display, "IconDeclared") == [(256, 256)]
        assert await wait_x11_icon(sandbox.display, "IconNone", timeout=1.5) == []
        # icon=False keeps the app identity: the dock can still match a menu entry.
        assert await wait_x11_class(sandbox.display, "IconNone") == _wm_class(
            "org.example.iconnone"
        )
    finally:
        await declared.shutdown()
        await plain.shutdown()

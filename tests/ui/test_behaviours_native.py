"""P03.06 window behaviours on the real runtime (Xvfb): environment reports
(viewport resize, online, visibility, colour scheme), responsive
visible_from/hidden_from, hotkeys, idle detection, scrolling, native title /
full screen / icon, imperative modals and confirm, notifications and the
navigation progress bar."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino._icon import pad_png
from tests.support import native
from tests.support.apps import wait_x11_icon, x11_tools_available
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201a5b1"
    "3b1d0000000049454e44ae426082"
)


@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
async def test_environment_responsive_hotkeys_idle_and_scroll(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(
        title="Behaviours",
        width=1100,
        height=700,
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list=["window.setSize", "window.getSize"],
    )
    app.add_js_module(DRIVER)
    hotkeys: list[str] = []
    envs: list[ui.EnvironmentEvent] = []
    idles: list[bool] = []
    with app.page("/"):
        keys = ui.Hotkeys(
            ["mod+s", "ctrl+k", "escape"], on_hotkey=lambda e: hotkeys.append(e.payload["value"])
        )
        loose = ui.Hotkeys(["alt+n"], ignore_inputs=False, prevent_default=False)
        loose.on("hotkey", lambda e: hotkeys.append("loose:" + e.payload["value"]))
        field = ui.TextInput(label="Name", value="")
        wide = ui.Text("wide only", visible_from="md")
        narrow = ui.Text("narrow only", hidden_from="md")
        ui.Stack(styles={"height": "3000px"})
        bottom = ui.Text("bottom")
    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session
        await wait_driver(s)
        w.on_environment_change(envs.append)
        w.on_idle_change(lambda e: idles.append(e.idle))

        # -- environment reported on load
        env = await until(lambda: w.environment)
        assert env.viewport == tuple(await drive(s, "viewport"))
        assert env.viewport.width >= 992 and env.breakpoint in ("md", "lg")
        assert env.online is True and env.visible is True
        assert env.color_scheme in ("light", "dark") and env.languages
        assert env.orientation == "landscape"
        assert await drive(s, "displayed", id=wide.id) is True
        assert await drive(s, "displayed", id=narrow.id) is False

        # -- resize (native) -> one debounced viewport report; responsive props flip
        before = len(envs)
        await app.native.window.set_size(width=700, height=600)
        await until(lambda: w.environment and w.environment.viewport.width < 768, timeout=10)
        await asyncio.sleep(0.5)
        resize_reports = envs[before:]
        assert 1 <= len(resize_reports) <= 2, [e.changed for e in resize_reports]
        assert "viewport" in resize_reports[-1].changed
        assert w.environment.breakpoint in ("xs", "sm")
        assert await drive(s, "displayed", id=wide.id) is False
        assert await drive(s, "displayed", id=narrow.id) is True

        # -- online / visibility / colour scheme
        mark = len(envs)
        await drive(s, "setOnline", online=False)
        await until(lambda: w.environment.online is False)
        # Handlers run on the engine after `w.environment` is updated, and a late
        # debounced viewport report from the resize may land in between under
        # load: wait for the report itself, then check it carries only "online".
        await until(lambda: any("online" in e.changed for e in envs[mark:]))
        online_reports = [e.changed for e in envs[mark:] if "online" in e.changed]
        assert online_reports == [frozenset({"online"})], [e.changed for e in envs[mark:]]
        await drive(s, "setOnline", online=True)
        await until(lambda: w.environment.online is True)
        await drive(s, "setVisibility", state="hidden")
        await until(lambda: w.environment.visible is False)
        await drive(s, "setVisibility", state="visible")
        await until(lambda: w.environment.visible is True)
        w.set_theme(color_scheme="dark")
        await until(lambda: w.environment.color_scheme == "dark")
        w.set_theme(color_scheme="light")
        await until(lambda: w.environment.color_scheme == "light")

        # -- hotkeys: typed payload, preventDefault, inputs ignored by default
        r = await drive(s, "keydown", key="s", ctrl=True)
        assert r["prevented"] is True
        await drive(s, "keydown", key="k", ctrl=True)
        await drive(s, "keydown", key="x", ctrl=True)  # not bound
        await drive(s, "keydown", key="Escape", id=field.id)  # typed in an input: ignored
        r = await drive(s, "keydown", key="n", alt=True, id=field.id)  # ignore_inputs=False
        assert r["prevented"] is False
        await drive(s, "flush")
        await until(lambda: len(hotkeys) == 3)
        await asyncio.sleep(0.2)
        assert hotkeys == ["mod+s", "ctrl+k", "loose:alt+n"]
        await drive(s, "keydown", key="Escape")
        await until(lambda: hotkeys[-1] == "escape")
        keys.visible = False  # hidden Hotkeys stop listening
        await s.drain()
        await drive(s, "keydown", key="s", ctrl=True)
        await drive(s, "flush")
        await asyncio.sleep(0.2)
        assert hotkeys.count("mod+s") == 1

        # -- scrolling
        w.scroll_to(0, 800)

        async def scroll_y() -> float:
            return (await drive(s, "scrollPos"))[1]

        await until(lambda: _eq(scroll_y(), 800))
        w.scroll_to(0, 0)
        await until(lambda: _eq(scroll_y(), 0))
        bottom.scroll_into_view(align="start")
        await until(lambda: _gt(scroll_y(), 1000))

        # -- idle detection (opt-in), reset by input, re-armed after reload
        w.set_idle_timeout(1000)
        await until(lambda: w.idle is True and idles[-1:] == [True], timeout=8)
        await drive(s, "activity")
        await until(lambda: w.idle is False and idles[-2:] == [True, False])
        gen = s.generation
        await drive(s, "reload")
        await until(lambda: s.generation == gen + 1, timeout=20)
        await wait_driver(s)
        await until(lambda: w.idle is True and len(idles) >= 3, timeout=10)
        w.set_idle_timeout(None)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def _eq(v: Any, want: float) -> bool:
    return abs(await v - want) < 2


async def _gt(v: Any, want: float) -> bool:
    return await v > want


async def test_native_title_fullscreen_icon_main_and_secondary(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    allow = [
        *ui.desktop_routes("set_title", "set_fullscreen", "set_icon"),
        "window.getTitle",
        "window.isFullScreen",
    ]
    app = ui.AsyncApplication(
        title="Start", runtime=runtime_bin, env=sandbox.env(), native_allow_list=allow
    )
    app.add_js_module(DRIVER)

    @app.page("/")
    def home() -> None:
        ui.Text("home")

    icon = tmp_path / "icon.png"
    icon.write_bytes(PNG_1X1)
    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session
        await wait_driver(s)
        await w.set_title("Renamed — ✓")
        assert await app.native.window.get_title() == "Renamed — ✓"
        assert await drive(s, "docTitle") == "Renamed — ✓"

        # The runtime executes window.setFullScreen/exitFullScreen. Its
        # isFullScreen flag follows GTK window-state events, which need a
        # window manager; the private Xvfb has none, so the state stays False
        # here (documented limitation; verified only that the calls succeed).
        await w.set_fullscreen(True)
        await w.set_fullscreen(False)
        assert await app.native.window.is_full_screen() is False

        await w.set_icon(icon)
        root = app.native.process.root  # pyright: ignore[reportOptionalMemberAccess]
        assert root is not None
        # icons/app.png is the icon the window started with (spec 24).
        staged = [p for p in (Path(root) / "icons").glob("*.png") if p.name != "app.png"]
        assert len(staged) == 1 and staged[0].read_bytes() == pad_png(PNG_1X1)

        # A secondary window: its own native title, document title kept on reload.
        second = await app.window("/", title="Second")
        await app.wait_for_window(second)
        await wait_driver(second.session)
        await second.set_title("Second renamed")
        assert second.native is not None
        assert await second.native.window.get_title() == "Second renamed"
        assert await app.native.window.get_title() == "Renamed — ✓"  # main untouched
        assert await drive(second.session, "docTitle") == "Second renamed"
        await second.set_icon(icon)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


@pytest.mark.skipif(not x11_tools_available(), reason="xwininfo/xprop not installed")
async def test_set_icon_with_a_small_png_sets_the_window_icon(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    # The pinned runtime ignores icon files under 4096 bytes on Linux (spec 24
    # I4: gdk-pixbuf keeps that much to sniff the format and the runtime never
    # closes the loader). set_icon must still set the icon of a 1x1 PNG.
    app = ui.AsyncApplication(
        title="IconSmall",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list=ui.desktop_routes("set_icon"),
    )

    @app.page("/")
    def home() -> None:
        ui.Text("icon")

    icon = tmp_path / "small.png"
    icon.write_bytes(PNG_1X1)
    assert len(PNG_1X1) < 4096
    await app.start()
    try:
        w = await app.wait_for_window()
        await w.set_icon(icon)
        # The window starts with the app's 256 px icon; wait for the change.
        assert await wait_x11_icon(sandbox.display, "IconSmall", want=[(1, 1)]) == [(1, 1)]
    finally:
        await app.shutdown()


async def test_native_title_without_allow_list_names_the_fix(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(title="Denied", runtime=runtime_bin, env=sandbox.env())
    with app.page("/"):
        ui.Text("x")
    await app.start()
    try:
        w = await app.wait_for_window()
        with pytest.raises(Exception, match=r"desktop_routes\('set_title'"):
            await w.set_title("nope")
        assert w.session.title == "nope"  # the document title still changed
    finally:
        await app.shutdown()


async def test_modals_confirm_notifications_and_progress(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.AsyncApplication(title="Overlays", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    with app.page("/"):
        ui.Text("page one")
    with app.page("/b"):
        page_b = ui.Text("page two")
    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session
        await wait_driver(s)

        # -- open_modal with real components; interaction; user close (Escape)
        clicks: list[int] = []
        closed: list[str] = []
        with ui.Stack() as content:
            name = ui.TextInput(label="Name", value="", debounce=30)
            ok = ui.Button("Apply", on_click=lambda: clicks.append(1))
        h = w.open_modal("Edit", content, on_close=lambda: closed.append("edit"))
        await s.drain()
        await drive(s, "waitExists", id=ok.id)
        await drive(s, "type", id=name.id, text="abc")
        await drive(s, "click", id=ok.id)
        await until(lambda: clicks == [1] and name.value == "abc")
        # it follows navigation
        w.navigate("/b")
        await s.drain()
        await drive(s, "waitExists", id=page_b.id)
        assert await drive(s, "exists", id=ok.id)
        await drive(s, "pressEscape")
        await until(lambda: closed == ["edit"])
        await drive(s, "waitExists", id=ok.id, present=False)
        assert h.closed and content.disposed and w.modals == ()

        # -- update_modal / close_modal from Python
        with ui.detached():
            first = ui.Text("first")
            second = ui.Text("second")
        h2 = w.open_modal("One", first)
        await s.drain()
        await drive(s, "waitText", id=first.id, text="first")
        w.update_modal(h2, title="Two", content=second)
        await s.drain()
        await drive(s, "waitText", id=second.id, text="second")
        assert not await drive(s, "exists", id=first.id)
        w.close_modal(h2)
        await s.drain()
        await drive(s, "waitExists", id=second.id, present=False)

        # -- confirm: True / False
        async def answer(index: int) -> None:
            await until(lambda: w.modals)
            await s.drain()
            buttons = [c for c in w.modals[-1].modal.walk() if isinstance(c, ui.Button)]
            await drive(s, "waitExists", id=buttons[index].id)
            await drive(s, "click", id=buttons[index].id)

        p = w.confirm("Delete", "Delete the file?", confirm_label="Delete", confirm_color="red")
        await answer(1)
        assert await asyncio.wait_for(p, 10) is True
        p = w.confirm("Delete", "Delete the file?")
        await answer(0)
        assert await asyncio.wait_for(p, 10) is False
        p = w.confirm("Delete", "Escape closes it")
        await until(lambda: w.modals)
        await s.drain()
        await asyncio.sleep(0.3)
        await drive(s, "pressEscape")
        assert await asyncio.wait_for(p, 10) is False

        # -- notifications: id, update, loading, hide, clean
        async def notes() -> list[dict[str, Any]]:
            return await drive(s, "notifications")

        n = w.notify("Saving…", title="Job", loading=True, auto_close=False, id="job")
        await until(lambda: _has(notes(), "job", "Saving…"))
        assert (await notes())[0]["loading"] is True
        n.update(message="Saved", loading=False, color="teal")
        await until(lambda: _has(notes(), "job", "Saved"))
        assert not any(x["loading"] for x in await notes())
        n.hide()
        await until(lambda: _none(notes(), "job"), timeout=10)
        w.notify("a", auto_close=False)
        w.notify("b", auto_close=False)
        await until(lambda: _count(notes(), 2))
        w.clean_notifications()
        await until(lambda: _count(notes(), 0), timeout=10)
        w.notify("short", id="short", auto_close=300)
        await until(lambda: _has(notes(), "short", "short"))
        await until(lambda: _none(notes(), "short"), timeout=10)

        # -- navigation progress
        async def prog() -> dict[str, Any]:
            return await drive(s, "nprogress")

        np = w.navigation_progress
        assert isinstance(np, ui.NavigationProgress)
        np.set(40)
        await until(lambda: _prog(prog(), 40))
        np.increment()
        await until(lambda: _prog_gt(prog(), 40))
        np.decrement()
        np.reset()
        await until(lambda: _prog(prog(), 0))
        np.start()
        await until(lambda: _prog_gt(prog(), 0), timeout=5)
        np.stop()
        np.complete()
        await until(lambda: _prog(prog(), 100), timeout=5)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def _has(v: Any, nid: str, text: str) -> bool:
    return any(n["id"] == nid and text in n["text"] for n in await v)


async def _none(v: Any, nid: str) -> bool:
    return not any(n["id"] == nid for n in await v)


async def _count(v: Any, k: int) -> bool:
    return len(await v) == k


async def _prog(v: Any, value: float) -> bool:
    return (await v)["value"] == value


async def _prog_gt(v: Any, value: float) -> bool:
    got = (await v)["value"]
    return got is not None and got > value

"""Native API tests against the pinned runtime: app, window, computer, debug,
storage, events, extensions, custom. Run under the private Xvfb sandbox."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import socket
import subprocess
from pathlib import Path

import pytest

from neutralino.errors import NativeError, UnsupportedError
from neutralino.events import Event
from tests.support import native
from tests.support.apps import connected, x11_property, x11_tools_available, x11_window_ids

pytestmark = pytest.mark.native


async def eventually(getter, expected, timeout: float = 3.0) -> bool:  # type: ignore[no-untyped-def]
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        if await getter() == expected:
            return True
        if asyncio.get_running_loop().time() > deadline:
            return False
        await asyncio.sleep(0.05)


# ===================================================================== app
@pytest.mark.covers("app.getProcessId", "app.getConfig", "app.broadcast")
async def test_app_info_and_broadcast_reaches_page(sandbox: native.Sandbox) -> None:
    async with connected(sandbox) as (rt, c):
        assert await c.app.get_process_id() == rt.proc.pid
        cfg = await c.app.get_config()
        assert cfg["applicationId"] == "org.neutralinopython.tests"
        assert cfg["extensions"] == [{"id": native.EXT_ID}]
        seen = asyncio.ensure_future(c.events.wait_for("pageSawAppBroadcast", timeout=15))
        # The page needs its socket; app.broadcast goes to app connections only.
        for _ in range(100):
            await c.app.broadcast("testAppBroadcast", {"n": 1, "s": "ž"})
            await asyncio.sleep(0.1)
            if seen.done():
                break
        ev = await seen
        assert ev.data == {"n": 1, "s": "ž"}


@pytest.mark.covers("app.writeProcessOutput", "app.writeProcessError", "app.readProcessInput")
async def test_app_process_stdio(sandbox: native.Sandbox) -> None:
    r, w = os.pipe()
    os.write(w, b"first line\nsecond\nthird\n\n")
    os.close(w)
    try:
        async with connected(sandbox, mode="browser", stdin=r) as (rt, c):
            await c.app.write_process_output("to-stdout ✓")
            await c.app.write_process_error("to-stderr")
            assert await c.app.read_process_input() == "first line"
            assert await c.app.read_process_input(read_all=True) == "second\nthird\n"
            await asyncio.sleep(0.1)
            assert "to-stdout ✓" in (rt.root / "runtime.stdout").read_text()
            assert "to-stderr" in (rt.root / "runtime.stderr").read_text()
    finally:
        os.close(r)


@pytest.mark.covers("app.exit")
async def test_app_exit_browser_mode_returns_on_disconnect(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        await c.app.exit(7, timeout=10)
        assert await asyncio.to_thread(rt.proc.wait, 10) == 7
        assert c.closed


@pytest.mark.covers("app.killProcess")
async def test_app_kill_process_window_mode(sandbox: native.Sandbox) -> None:
    async with connected(sandbox) as (rt, c):
        await c.app.kill_process(timeout=10)
        # SIGINT -> upstream handler -> _Exit(128 + 2)
        assert await asyncio.to_thread(rt.proc.wait, 10) == 130


# ================================================================== window
ICON_2X2 = r"\b2 x 2\b|=\s*2, 2,"  # xprop renders _NET_WM_ICON as art or as numbers


async def _wm_icon(display: str, title: str, timeout: float = 3.0) -> str:
    """_NET_WM_ICON of the toplevel titled ``title`` on ``display`` (polled)."""
    deadline = asyncio.get_running_loop().time() + timeout
    seen = ""
    while True:
        for wid in await asyncio.to_thread(x11_window_ids, display, title):
            seen = await asyncio.to_thread(x11_property, display, wid, "_NET_WM_ICON")
            if re.search(ICON_2X2, seen):
                return seen
        if asyncio.get_running_loop().time() > deadline:
            return seen
        await asyncio.sleep(0.05)


@pytest.mark.covers(
    "window.setTitle",
    "window.getTitle",
    "window.getSize",
    "window.setSize",
    "window.getPosition",
    "window.move",
    "window.center",
    "window.focus",
    "window.setIcon",
    "window.setBadge",
    "window.setAlwaysOnTop",
    "window.setBorderless",
    "window.setMainMenu",
    "window.beginDrag",
)
@pytest.mark.route_only(
    "window.setBadge",
    reason="the Linux upstream implementation is a no-op ((void)count; window.cpp:1023)",
)
@pytest.mark.route_only(
    "window.focus",
    reason="only called here; focus is asserted in test_windows_native::"
    "test_window_focus_is_per_window",
)
@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
async def test_window_properties(sandbox: native.Sandbox, request: pytest.FixtureRequest) -> None:
    async with connected(sandbox) as (_, c):
        await c.window.set_title("Tïtle ✓")
        assert await c.window.get_title() == "Tïtle ✓"
        size = await c.window.get_size()
        assert set(size) == {
            "width",
            "height",
            "minWidth",
            "minHeight",
            "maxWidth",
            "maxHeight",
            "resizable",
        }
        await c.window.set_size(width=500, height=400, min_width=200, resizable=True)
        for _ in range(200):  # GTK applies the resize asynchronously (slow CI hosts)
            size = await c.window.get_size()
            if (size["width"], size["height"]) == (500, 400):
                break
            await asyncio.sleep(0.05)
        assert (size["width"], size["height"], size["minWidth"]) == (500, 400, 200)
        await c.window.move(30, 40)
        pos = await c.window.get_position()
        assert set(pos) == {"x", "y"} and all(type(v) is int for v in pos.values()), pos
        await c.window.center()
        await c.window.focus()
        # The icon is observable on the private Xvfb as _NET_WM_ICON of our
        # toplevel (tiny_png is 2x2); without xprop/xwininfo only the route ran.
        probe_title = f"neu-icon-probe-{os.getpid()}"
        await c.window.set_title(probe_title)
        assert await c.window.get_title() == probe_title
        await c.window.set_icon("/resources/icon.png")
        if not x11_tools_available():
            request.node.add_marker(
                pytest.mark.route_only(
                    "window.setIcon", reason="xwininfo/xprop not installed: icon not observed"
                )
            )
        else:
            icon = await _wm_icon(sandbox.display, probe_title)
            if not re.search(ICON_2X2, icon):
                # Observed 2026-12-03: the pinned runtime sets no _NET_WM_ICON on
                # the private Xvfb (no window manager), for 2x2 to 32x32 PNGs.
                # The behaviour is then unverified here (MC-ICON), not "passed".
                request.node.add_marker(
                    pytest.mark.route_only(
                        "window.setIcon",
                        reason="no _NET_WM_ICON observed on the private Xvfb (MC-ICON)",
                    )
                )
        await c.window.set_badge(3)
        await c.window.set_always_on_top(True)
        await c.window.set_always_on_top(False)
        await c.window.set_borderless(True)
        await c.window.set_borderless(False)
        await c.window.set_main_menu(
            [
                {
                    "id": "file",
                    "text": "File",
                    "menuItems": [{"id": "quit", "text": "Quit", "shortcut": "q"}],
                }
            ]
        )
        await c.window.begin_drag()
        with pytest.raises(NativeError) as ei:
            await c.invoke_native("window.setBadge", {"count": "3"})
        assert ei.value.code == "NE_RT_NATRTER"


@pytest.mark.covers(
    "window.hide",
    "window.show",
    "window.isVisible",
    "window.maximize",
    "window.unmaximize",
    "window.isMaximized",
    "window.minimize",
    "window.unminimize",
    "window.isMinimized",
    "window.setFullScreen",
    "window.exitFullScreen",
    "window.isFullScreen",
)
async def test_window_state_routes(sandbox: native.Sandbox) -> None:
    async with connected(sandbox) as (_, c):
        assert await c.window.is_visible() is True
        await c.window.hide()
        assert await eventually(c.window.is_visible, False)
        await c.window.show()
        # show() maps the window asynchronously on the GTK thread
        assert await eventually(c.window.is_visible, True)
        # Without a window manager Xvfb cannot maximize/minimize/fullscreen; the
        # routes must still execute and answer with booleans. State effects are in
        # the manual checklist and the live-Wayland smoke.
        for setter, getter, unsetter in [
            (c.window.maximize, c.window.is_maximized, c.window.unmaximize),
            (c.window.minimize, c.window.is_minimized, c.window.unminimize),
            (c.window.set_full_screen, c.window.is_full_screen, c.window.exit_full_screen),
        ]:
            await setter()
            assert isinstance(await getter(), bool)
            await unsetter()
            assert isinstance(await getter(), bool)


@pytest.mark.covers("window.snapshot")
async def test_window_snapshot_writes_png(sandbox: native.Sandbox) -> None:
    async with connected(sandbox) as (rt, c):
        await asyncio.sleep(0.5)
        target = rt.root / "shot ü.png"
        await c.window.snapshot(target)
        assert target.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        with pytest.raises(NativeError) as ei:
            await c.window.snapshot(rt.root / "missing-dir" / "x.png")
        assert ei.value.code == "NE_WI_UNBSWSR"


async def test_window_routes_outside_window_mode_are_discarded(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        raw = await c.invoke_native_raw("window.setTitle", {"title": "x"})
        assert raw.data["success"] is True and raw.data["message"].startswith("Discarded")
        with pytest.raises(UnsupportedError, match="window mode"):
            await c.window.get_title()  # typed -> str: never a silent None


# ================================================================ computer
@pytest.mark.covers(
    "computer.getMemoryInfo",
    "computer.getArch",
    "computer.getKernelInfo",
    "computer.getOSInfo",
    "computer.getCPUInfo",
    "computer.getGPUs",
    "computer.getDisplays",
    "computer.getDisks",
    "computer.getHostname",
    "computer.getMachineId",
    "computer.getNetworkInterfaces",
)
async def test_computer_info_shapes(
    sandbox: native.Sandbox, request: pytest.FixtureRequest
) -> None:
    async with connected(sandbox) as (_, c):
        mem = await c.computer.get_memory_info()
        assert set(mem) == {"physical", "virtual"} and set(mem["physical"]) == {
            "total",
            "available",
        }
        assert await c.computer.get_arch() == "x64"
        kernel = await c.computer.get_kernel_info()
        assert set(kernel) == {"variant", "version"}
        release = re.match(r"(\d+)\.(\d+)\.(\d+)", os.uname().release)
        assert release is not None
        assert kernel["variant"] == "Linux"
        assert kernel["version"].split("-")[0] == ".".join(release.groups()), kernel
        os_info = await c.computer.get_os_info()
        assert set(os_info) == {"name", "description", "version"}
        assert os_info["name"] and os_info["description"]
        assert set(await c.computer.get_cpu_info()) == {
            "vendor",
            "model",
            "frequency",
            "architecture",
            "logicalThreads",
            "physicalCores",
            "physicalUnits",
        }
        gpus = await c.computer.get_gpus()
        assert isinstance(gpus, list)
        if not gpus:
            # Legitimately empty (no GPU visible to the runtime): nothing checked.
            request.node.add_marker(
                pytest.mark.route_only("computer.getGPUs", reason="no GPU reported on this host")
            )
        for gpu in gpus:
            assert set(gpu) == {
                "id",
                "deviceId",
                "vendorId",
                "vendor",
                "dedicatedMemory",
                "sharedMemory",
            }
        displays = await c.computer.get_displays()
        assert displays and set(displays[0]) == {"id", "resolution", "dpi", "bpp", "refreshRate"}
        assert displays[0]["resolution"] == {"width": 1280, "height": 1024}  # the Xvfb screen
        try:
            disks = await c.computer.get_disks()
        except NativeError as e:
            # Observed on GitHub's ubuntu-24.04 runners (2026-12-03): upstream's
            # getDisks controller throws (NE_RT_NATRTER) on that host's disks.
            # The SDK passes the native error through; the behaviour is then
            # not verified on this host.
            assert e.code == "NE_RT_NATRTER", e
            request.node.add_marker(
                pytest.mark.route_only(
                    "computer.getDisks", reason=f"upstream getDisks failed on this host: {e}"
                )
            )
        else:
            expected_disks, root_partitions = _sysfs_disks()
            assert disks, "getDisks returned nothing"
            assert len(disks) == len(expected_disks), (disks, expected_disks)
            for d in disks:
                assert set(d) == {"id", "vendor", "model", "serial", "mountPoint", "total", "free"}
            assert any(d["total"] > 0 for d in disks), disks
            # Upstream reports the first partition device as "mountPoint"
            # (hwinfo disk.cpp): the disk holding / must be among them.
            if root_partitions:
                assert any(d["mountPoint"] in root_partitions for d in disks), (
                    disks,
                    root_partitions,
                )
        assert await c.computer.get_hostname() == socket.gethostname()
        assert await c.computer.get_machine_id() == _machine_id()
        nics = await c.computer.get_network_interfaces()
        assert "lo" in nics
        assert {"address", "family", "isInternal"} <= set(nics["lo"][0])


def _sysfs_disks() -> tuple[list[str], set[str]]:
    """Whole disks as upstream lists them (/sys/class/block minus partitions,
    loop and ram devices) and the partition devices of the disk holding /."""
    block = Path("/sys/class/block")
    disks = sorted(
        e.name
        for e in block.iterdir()
        if not (e / "partition").exists() and not e.name.startswith(("loop", "ram"))
    )
    st = os.stat("/")
    dev = Path(f"/sys/dev/block/{os.major(st.st_dev)}:{os.minor(st.st_dev)}")
    try:
        real = dev.resolve(strict=True)
    except OSError:
        return disks, set()
    if not (real / "partition").exists():
        return disks, set()  # / is not on a partition (LVM, dm, ...): not checked
    disk = real.parent
    parts = {f"/dev/{p.name}" for p in disk.iterdir() if (p / "partition").exists()}
    return disks, parts


def _machine_id() -> str:
    for p in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            return Path(p).read_text().rstrip()
        except OSError:
            continue
    return ""


@pytest.mark.covers(
    "computer.setMousePosition",
    "computer.getMousePosition",
    "computer.setMouseGrabbing",
    "computer.sendKey",
)
async def test_computer_input_simulation_contained_in_xvfb(sandbox: native.Sandbox) -> None:
    async with connected(sandbox) as (_, c):
        await c.computer.set_mouse_position(123, 77)
        assert await c.computer.get_mouse_position() == {"x": 123, "y": 77}
        await c.computer.set_mouse_grabbing(True)
        await c.computer.set_mouse_grabbing(False)
        await c.window.focus()
        await asyncio.sleep(0.3)
        seen = asyncio.ensure_future(
            c.events.wait_for("pageKey", lambda e: e.data.get("key") in ("a", "A"), timeout=10)
        )
        await asyncio.sleep(0.05)
        for _ in range(20):
            await c.computer.send_key(38, "press")  # X11 keycode of "a"
            await asyncio.sleep(0.2)
            if seen.done():
                break
        ev = await seen
        assert ev.data["key"].lower() == "a"


# =================================================================== debug
@pytest.mark.covers("debug.log")
async def test_debug_log(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        await c.debug.log("hello from python ✓")
        await c.debug.log("warn", type="WARNING")
        await asyncio.sleep(0.1)
        text = (rt.root / "runtime.stdout").read_text()
        assert "hello from python ✓" in text and "WARNING" in text


# ================================================================= storage
@pytest.mark.covers(
    "storage.setData", "storage.getData", "storage.removeData", "storage.getKeys", "storage.clear"
)
async def test_storage_roundtrip(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        await c.storage.set_data("k1", "value ✓")
        await c.storage.set_data("k2", "")
        assert await c.storage.get_data("k1") == "value ✓"
        assert await c.storage.get_data("k2") == ""
        assert sorted(await c.storage.get_keys()) == ["k1", "k2"]
        await c.storage.set_data("k2", None)  # null removes
        with pytest.raises(NativeError) as ei:
            await c.storage.get_data("k2")
        assert ei.value.code == "NE_ST_NOSTKEX"
        await c.storage.remove_data("k1")
        with pytest.raises(NativeError) as ei2:
            await c.storage.remove_data("k1")
        assert ei2.value.code == "NE_ST_STKEYRE"
        with pytest.raises(NativeError) as ei3:
            await c.storage.set_data("bad key/..", "x")
        assert ei3.value.code == "NE_ST_INVSTKY"
        await c.storage.set_data("k3", "x")
        await c.storage.clear()
        assert not (rt.root / ".storage").exists()


# ===================================================== events / extensions
@pytest.mark.covers(
    "events.broadcast", "extensions.broadcast", "extensions.getStats", "extensions.dispatch"
)
async def test_events_and_extensions_routing(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        got: list[Event] = []
        c.events.on("*", got.append)
        await c.events.broadcast("evAll", {"a": 1})
        await c.extensions.broadcast("evExt", [1, "x"])
        await c.extensions.dispatch(native.EXT_ID, "evMine", 0)
        await c.app.broadcast("evAppOnly", None)
        stats = await c.extensions.get_stats()
        assert stats == {"loaded": [native.EXT_ID], "connected": [native.EXT_ID]}
        await asyncio.sleep(0.3)
        names = [e.name for e in got]
        assert names.count("evAll") == 1 and names.count("evExt") == 1
        assert names.count("evMine") == 1 and "evAppOnly" not in names
        assert [e.data for e in got if e.name == "evMine"] == [0]
        with pytest.raises(NativeError) as ei:
            await c.extensions.dispatch("org.not.loaded", "x")
        assert ei.value.code == "NE_EX_EXTNOTL"


# =================================================================== custom
@pytest.mark.covers("custom.getMethods")
async def test_custom_methods(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        assert await c.custom.get_methods() == []
        with pytest.raises(NativeError) as ei:
            await c.custom.call("add", 1, 2)
        assert ei.value.code == "NE_RT_NATNTIM"


async def test_permission_lists_apply_to_python_backend(sandbox: native.Sandbox) -> None:
    cfg = native.default_config("browser", nativeAllowList=["extensions.*", "computer.getArch"])
    cfg["modes"] = {}
    async with connected(sandbox, mode="browser", config=cfg) as (_, c):
        assert await c.computer.get_arch() == "x64"
        with pytest.raises(NativeError) as ei:
            await c.os.get_env("HOME")
        assert ei.value.code == "NE_RT_NATPRME"


def test_no_core_dump_rlimit_in_children() -> None:
    out = subprocess.run(
        ["sh", "-c", "ulimit -c"],
        preexec_fn=native._preexec,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert out == "0"
    assert signal.SIGTERM  # silence unused import on some platforms

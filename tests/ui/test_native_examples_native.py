"""P06.03 native examples (``examples/native/*.py``) on the real runtime.

Every example is loaded from its file and its ``build(app)`` page is driven in a
real window under the private Xvfb: a button is clicked in the page, Python runs
the native call, and the observable result is checked (file on disk, text shown
in the page, window geometry through the API, native event received). Desktop
programs (dialogs, notifications, xdg-open) run against the sandbox's PATH
stubs, so nothing leaves the sandbox. What a headless display cannot show is
listed in ``reports/manual-checklist.json`` (MC-NATIVE-EXAMPLES-*).
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes.util
import importlib.util
import json
import os
import signal
import socket
import stat
import subprocess
import sys
import wave
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import NativeError, ui
from neutralino.errors import ConnectionLostError, NotReadyError, RpcError
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
EXAMPLES = REPO / "examples" / "native"
NE_DRIVER = Path(__file__).with_name("native_examples_driver.mjs")


def load_example(name: str) -> ModuleType:
    """Import ``examples/native/<name>.py`` as written (nothing runs on import)."""
    spec = importlib.util.spec_from_file_location(f"native_example_{name}", EXAMPLES / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def make_app(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    title: str,
    *mods: ModuleType,
    extra_routes: tuple[str, ...] = (),
    env: dict[str, str] | None = None,
    **kw: Any,
) -> ui.AsyncApplication:
    """One application for the examples of ``mods``: the union of their ``ROUTES``."""
    routes = sorted({r for m in mods for r in m.ROUTES} | set(extra_routes))
    app = ui.AsyncApplication(
        title=title,
        width=kw.pop("width", 700),
        height=kw.pop("height", 600),
        runtime=runtime_bin,
        env=env or sandbox.env(),
        profile="custom",
        native_allow_list=routes,
        **kw,
    )
    app.add_js_module(DRIVER)
    app.add_js_module(NE_DRIVER)
    return app


@contextlib.asynccontextmanager
async def running(app: ui.AsyncApplication) -> AsyncIterator[ui.Window]:
    await app.start()
    try:
        w = await app.wait_for_window()
        await wait_driver(w.session)
        await w.session.drain()
        yield w
    finally:
        await app.shutdown()


async def ne(w: ui.Window, op: str, /, **params: Any) -> Any:
    """Call an operation of ``native_examples_driver.mjs`` in the page."""
    s = w.session
    assert s.endpoint is not None and s.peer is not None
    return await s.endpoint.invoke(f"ne.{op}", params, peer=s.peer, timeout=20)


async def goto(w: ui.Window, route: str, first: ui.Component) -> None:
    """Show ``route`` (navigating if needed) and wait until ``first`` is in the page."""
    s = w.session
    if w.route != route:
        w.navigate(route)
    await s.drain()
    await drive(s, "waitExists", id=first.id)


async def click(w: ui.Window, comp: ui.Component) -> None:
    await drive(w.session, "click", id=comp.id)


async def shown(w: ui.Window, comp: ui.Component) -> str:
    return await drive(w.session, "text", id=comp.id)


async def wait_shown(w: ui.Window, comp: ui.Component, want: str, timeout: float = 15) -> None:
    """Wait until the page shows a text containing ``want`` for ``comp``."""
    last = ""

    async def seen() -> bool:
        nonlocal last
        last = await shown(w, comp)
        return want in last

    try:
        await until(seen, timeout=timeout)
    except TimeoutError:
        raise AssertionError(f"{want!r} not shown; page has {last!r}") from None


async def wait_text_is(w: ui.Window, comp: ui.Component, want: str, timeout: float = 15) -> None:
    last = ""

    async def seen() -> bool:
        nonlocal last
        last = await shown(w, comp)
        return last == want

    try:
        await until(seen, timeout=timeout)
    except TimeoutError:
        raise AssertionError(f"page shows {last!r}, wanted {want!r}") from None


async def _loaded(w: ui.Window, comp: ui.Component) -> bool:
    info = await ne(w, "imageSize", id=comp.id)
    return bool(info and info["complete"] and info["w"] > 0)


async def _heard(w: ui.Window, n: int) -> bool:
    return len(await ne(w, "heard")) >= n


async def enter(w: ui.Window, comp: ui.Component, text: str) -> None:
    """Type ``text`` into an input and wait for Python to hold it as its value."""
    await drive(w.session, "setText", id=comp.id, text=text)
    await until(lambda: comp.value == text, timeout=10)


async def answer_confirm(w: ui.Window, yes: bool) -> None:
    """Press the confirm (or cancel) button of the in-window confirmation."""
    await until(lambda: w.modals, timeout=10)
    await w.session.drain()
    buttons = [c for c in w.modals[-1].modal.walk() if isinstance(c, ui.Button)]
    pick = buttons[1] if yes else buttons[0]
    await drive(w.session, "waitExists", id=pick.id)
    await drive(w.session, "click", id=pick.id)
    await until(lambda: not w.modals, timeout=10)


# ================================================================ filesystem
async def test_filesystem_read_write(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    rw = load_example("read_write")
    app = make_app(sandbox, runtime_bin, "filesystem", rw)
    root = tmp_path / "rw"
    root.mkdir()
    c = rw.build(app, root, "/rw")
    async with running(app) as w:
        await goto(w, "/rw", c["open"])
        # Create refuses to overwrite; Save writes; Open reads it back with its byte count
        await enter(w, c["body"], "héllo\n")
        await click(w, c["create"])
        await wait_shown(w, c["status"], "created")
        assert (root / "notes.txt").read_text() == "héllo\n"
        await enter(w, c["body"], "other")
        await click(w, c["create"])
        await wait_shown(w, c["status"], "create refused")
        assert (root / "notes.txt").read_text() == "héllo\n"
        await click(w, c["save"])
        await wait_shown(w, c["status"], "saved")
        assert (root / "notes.txt").read_text() == "other"
        await click(w, c["append"])
        await wait_shown(w, c["status"], "appended")
        assert (root / "notes.txt").read_text() == "otherother"
        await click(w, c["open"])
        await wait_shown(w, c["status"], "opened: 10 chars, 10 bytes")
        assert await shown(w, c["loaded"]) == "otherother"
        # a name outside the sandbox is refused before any native call
        await enter(w, c["name"], "../escape.txt")
        await click(w, c["save"])
        await wait_shown(w, c["status"], "save failed: INVALID")
        assert not (tmp_path / "escape.txt").exists()
        await enter(w, c["name"], "notes.txt")
        # Rename, then Delete behind a confirmation (cancel keeps it, confirm removes it)
        await click(w, c["rename"])
        await wait_shown(w, c["status"], "renamed")
        assert not (root / "notes.txt").exists() and (root / "renamed.txt").exists()
        await enter(w, c["name"], "renamed.txt")
        await click(w, c["delete"])
        await answer_confirm(w, False)
        await wait_shown(w, c["status"], "delete cancelled")
        assert (root / "renamed.txt").exists()
        await click(w, c["delete"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "deleted")
        assert not (root / "renamed.txt").exists()
        # chunked read of a larger file finishes at 100 %, and Cancel stops a running one
        big = "x" * (rw.CHUNK * 40)
        (root / "big.txt").write_text(big)
        await enter(w, c["name"], "big.txt")
        await click(w, c["chunks"])
        await wait_shown(w, c["status"], f"chunked read done: {len(big)} bytes")
        assert await drive(w.session, "attr", id=c["bar"].id, name="aria-valuenow") in ("100", None)
        huge = "y" * (rw.CHUNK * 20000)
        (root / "huge.txt").write_text(huge)
        await enter(w, c["name"], "huge.txt")
        await click(w, c["chunks"])
        await wait_shown(w, c["loaded"], " of ")
        await click(w, c["cancel"])
        await wait_shown(w, c["status"], "chunked read cancelled")


async def test_filesystem_binary(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("binary")
    app = make_app(sandbox, runtime_bin, "binary", ex)
    root = tmp_path / "bin"
    root.mkdir()
    c = ex.build(app, root, "/binary")
    async with running(app) as w:
        await goto(w, "/binary", c["write"])
        await click(w, c["write"])
        await wait_shown(w, c["status"], "wrote 256 bytes")
        assert (root / "bytes.bin").read_bytes() == bytes(range(256))
        await click(w, c["append"])
        await wait_shown(w, c["status"], "appended 4 bytes")
        assert (root / "bytes.bin").read_bytes() == bytes(range(256)) + ex.TAIL
        await click(w, c["read"])
        await wait_shown(w, c["status"], "read 260 bytes, identical: True")
        await click(w, c["png"])
        await wait_shown(w, c["status"], "identical: True")
        png = (root / "gradient.png").read_bytes()
        assert png == ex.make_png() and png[:8] == b"\x89PNG\r\n\x1a\n"
        # the status text and the image are separate patches: wait for the image
        src = await until(
            lambda: drive(w.session, "attr", id=c["preview"].id, name="src"), timeout=10
        )
        assert src.startswith("data:image/png;base64,")


async def test_filesystem_directory(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("directory")
    app = make_app(sandbox, runtime_bin, "directory", ex)
    root = tmp_path / "dir"
    root.mkdir()
    c = ex.build(app, root, "/directory")
    async with running(app) as w:
        await goto(w, "/directory", c["seed"])
        await click(w, c["seed"])
        await wait_shown(w, c["status"], "sample files created")
        assert (root / "docs" / "b.txt").read_text() == "bravo!"
        await click(w, c["list"])
        await wait_shown(w, c["status"], "2 entries")
        listing = await shown(w, c["listing"])
        assert "docs" in listing and "readme.txt" in listing
        await click(w, c["size"])  # recursive size of "docs": 5 + 6 bytes
        await wait_shown(w, c["status"], "size of docs: 11 bytes")
        await enter(w, c["target"], "fresh")
        await click(w, c["mkdir"])
        await wait_shown(w, c["status"], "created fresh")
        assert (root / "fresh").is_dir()
        await enter(w, c["target"], "docs")
        await click(w, c["copy"])
        await wait_shown(w, c["status"], "copied to docs-copy")
        assert (root / "docs-copy" / "a.txt").read_text() == "alpha"
        assert (root / "docs" / "a.txt").exists()
        await enter(w, c["target"], "docs-copy")
        await enter(w, c["dest"], "moved")
        await click(w, c["move"])
        await wait_shown(w, c["status"], "moved to moved")
        assert (root / "moved" / "b.txt").exists() and not (root / "docs-copy").exists()
        await enter(w, c["folder"], "moved")
        await click(w, c["list"])
        await wait_shown(w, c["status"], "2 entries")
        # remove asks first: cancel keeps the tree, confirm removes it
        await enter(w, c["target"], "moved")
        await click(w, c["remove"])
        await answer_confirm(w, False)
        await wait_shown(w, c["status"], "remove cancelled")
        assert (root / "moved").exists()
        await click(w, c["remove"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "removed moved")
        assert not (root / "moved").exists()
        # nothing outside the sandbox can be named
        await enter(w, c["target"], "../outside")
        await click(w, c["mkdir"])
        await wait_shown(w, c["status"], "create failed: INVALID")
        assert not (tmp_path / "outside").exists()


async def test_filesystem_stats_permissions(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("stats_permissions")
    app = make_app(sandbox, runtime_bin, "stats", ex)
    root = tmp_path / "stats"
    root.mkdir()
    c = ex.build(app, root, "/stats")
    async with running(app) as w:
        await goto(w, "/stats", c["create"])
        await click(w, c["create"])
        await wait_shown(w, c["status"], "files created")
        assert stat.S_IMODE((root / "run.sh").stat().st_mode) == 0o644
        await click(w, c["stats"])
        await wait_shown(w, c["status"], "stats of run.sh")
        info = await shown(w, c["info"])
        assert f"size: {len('#!/bin/sh' + chr(10) + 'echo hi' + chr(10))}" in info
        assert "isFile: True" in info and "isDirectory: False" in info
        await click(w, c["perms"])
        await wait_shown(w, c["status"], "permissions of run.sh")
        assert "ownerExec: False" in await shown(w, c["info"])
        await click(w, c["access"])
        await wait_shown(w, c["info"], "execute: no")
        await click(w, c["exec"])
        await wait_shown(w, c["status"], "run.sh owner execute: True")
        assert stat.S_IMODE((root / "run.sh").stat().st_mode) == 0o744
        await click(w, c["access"])
        await wait_shown(w, c["info"], "execute: yes")
        await click(w, c["noexec"])
        await wait_shown(w, c["status"], "run.sh owner execute: False")
        assert stat.S_IMODE((root / "run.sh").stat().st_mode) == 0o644
        # the other file, picked in the page
        await drive(w.session, "chooseOption", id=c["pick"].id, label="data.txt")
        await until(lambda: c["pick"].value == "data.txt", timeout=10)
        await click(w, c["stats"])
        await wait_shown(w, c["status"], "stats of data.txt")
        assert "size: 10" in await shown(w, c["info"])


async def test_filesystem_trash(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    ex = load_example("trash")
    app = make_app(sandbox, runtime_bin, "trash", ex)
    # inside the sandbox HOME: the runtime's home trash is then inside it too
    root = sandbox.home / "trash-example"
    root.mkdir(exist_ok=True)
    c = ex.build(app, root, "/trash")
    trash = sandbox.home / ".local" / "share" / "Trash" / "files"
    async with running(app) as w:
        await goto(w, "/trash", c["create"])
        await click(w, c["create"])
        await wait_shown(w, c["status"], "sample created")
        await click(w, c["trash"])
        await answer_confirm(w, False)
        await wait_shown(w, c["status"], "trash cancelled")
        assert (root / "sample.txt").exists()
        await click(w, c["trash"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "trashed, still in sandbox: False")
        assert not (root / "sample.txt").exists()
        assert any(p.read_text() == "sample\n" for p in trash.glob("sample.txt*"))
        # delete forever: cancel keeps it, confirm removes it without a trash copy
        before = set(trash.glob("sample.txt*"))
        await click(w, c["create"])
        await wait_shown(w, c["status"], "sample created")
        await click(w, c["delete"])
        await answer_confirm(w, False)
        await wait_shown(w, c["status"], "delete cancelled")
        assert (root / "sample.txt").exists()
        await click(w, c["delete"])
        await answer_confirm(w, True)
        await wait_shown(w, c["status"], "deleted, still in sandbox: False")
        assert set(trash.glob("sample.txt*")) == before


async def test_filesystem_watcher(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ex = load_example("watcher")
    app = make_app(sandbox, runtime_bin, "watcher", ex)
    root = tmp_path / "watch"
    root.mkdir()
    c = ex.build(app, root, "/watch")
    async with running(app) as w:
        await goto(w, "/watch", c["start"])
        raw = asyncio.ensure_future(app.native.events.wait_for("watchFile", timeout=20))
        await click(w, c["start"])  # directory "a"
        await wait_shown(w, c["status"], "watching a (watcher ")
        id_a = int((await shown(w, c["status"])).rsplit("watcher ", 1)[1].rstrip(")"))
        await click(w, c["change"])
        await wait_shown(w, c["status"], "changed files in a")
        await wait_shown(w, c["log"], f"watcher {id_a} delete m.txt")
        log = await shown(w, c["log"])
        assert f"watcher {id_a} add n.txt" in log
        first = await raw  # the same event, straight from the runtime
        assert first.data["id"] == id_a and first.data["dir"].endswith("/a")
        # "b" is independent: not watched, no events; then watched next to "a"
        await drive(w.session, "chooseOption", id=c["pick"].id, label="b")
        await until(lambda: c["pick"].value == "b", timeout=10)
        await click(w, c["change"])
        await wait_shown(w, c["status"], "changed files in b")
        await click(w, c["start"])
        await wait_shown(w, c["status"], "watching b (watcher ")
        id_b = int((await shown(w, c["status"])).rsplit("watcher ", 1)[1].rstrip(")"))
        assert id_b != id_a
        await click(w, c["active"])
        await wait_shown(w, c["status"], f"active: {id_a}:a, {id_b}:b")
        await click(w, c["change"])
        await wait_shown(w, c["log"], f"watcher {id_b} delete m.txt")
        # stop "a": its changes no longer reach the page, "b" keeps working
        await drive(w.session, "chooseOption", id=c["pick"].id, label="a")
        await until(lambda: c["pick"].value == "a", timeout=10)
        await click(w, c["stop"])
        await wait_shown(w, c["status"], "stopped watching a")
        seen = (await shown(w, c["log"])).count(f"watcher {id_a} ")
        await click(w, c["change"])
        await wait_shown(w, c["status"], "changed files in a")
        await click(w, c["active"])
        await wait_shown(w, c["status"], f"active: {id_b}:b")
        assert (await shown(w, c["log"])).count(f"watcher {id_a} ") == seen


# ===================================================================== app
async def test_app_broadcast_config_storage_resources_mount(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    bc, st, res, srv = (
        load_example(n) for n in ("broadcast", "storage", "resources", "server_mount")
    )
    app = make_app(sandbox, runtime_bin, "app group", bc, st, res, srv)
    (tmp_path / "extract").mkdir()
    (tmp_path / "mount").mkdir()
    cb = bc.build(app, None, "/broadcast")
    cs = st.build(app, None, "/storage")
    cr = res.build(app, tmp_path / "extract", "/resources")
    cm = srv.build(app, tmp_path / "mount", "/mount")
    async with running(app) as w:
        # --- broadcast: both routes reach this Python connection with their payload
        await goto(w, "/broadcast", cb["app"])
        assert await ne(w, "listen", name=bc.EVENT)  # the page listens with its own client
        await click(w, cb["app"])
        await wait_shown(w, cb["status"], "app.broadcast sent #1, reaches the pages only")
        await click(w, cb["events"])
        await wait_shown(w, cb["status"], "events.broadcast sent #2, reaches this Python")
        # the page heard both, in order; Python only the second (events.broadcast)
        await until(lambda: _heard(w, 2), timeout=10)
        heard = await ne(w, "heard")
        assert [h["data"] for h in heard] == [
            {"via": "app.broadcast", "n": 1},
            {"via": "events.broadcast", "n": 2},
        ]
        await wait_shown(w, cb["log"], "received nativeExampleBroadcast via events.broadcast #2")
        assert "app.broadcast" not in await shown(w, cb["log"])

        # --- storage: set / get / keys / remove, with key validation before any call
        await goto(w, "/storage", cs["set"])
        await enter(w, cs["key"], "ne_example")
        await enter(w, cs["data"], "wörld ✓")
        await click(w, cs["set"])
        await wait_shown(w, cs["status"], "stored ne_example")
        await click(w, cs["get"])
        await wait_shown(w, cs["status"], "ne_example = wörld ✓")
        await click(w, cs["list"])
        await wait_shown(w, cs["keys"], "ne_example")
        await click(w, cs["remove"])
        await wait_shown(w, cs["status"], "removed ne_example")
        await click(w, cs["list"])
        await wait_text_is(w, cs["keys"], "")
        await enter(w, cs["key"], "bad key!")
        await click(w, cs["set"])
        await wait_shown(w, cs["status"], "invalid key")

        # --- resources: started from a directory (not a packaged resources.neu) the
        # runtime lists the staged page files but cannot read them through resources.*;
        # the page shows the native error code with the hint (positive path: the
        # packaged-bundle integration test and MC-NATIVE-RESOURCES-BUNDLE).
        await goto(w, "/resources", cr["list"])
        await click(w, cr["list"])
        await wait_shown(w, cr["status"], " resources")
        assert "neutralino.js" in await shown(w, cr["out"])
        for button in ("head", "stats", "extract"):
            await click(w, cr[button])
            verb = {"head": "read", "stats": "stats", "extract": "extract"}[button]
            await wait_shown(w, cr["status"], f"{verb} failed: NE_")
            assert "resources.neu" in await shown(w, cr["status"])
        assert not any((tmp_path / "extract").iterdir())

        # --- server mount: the sandbox is served at a virtual path, then gone again
        await goto(w, "/mount", cm["mount"])
        await click(w, cm["mount"])
        await wait_shown(w, cm["status"], f"mounted at {srv.MOUNT}")
        got = await ne(w, "fetchStatus", url=f"{srv.MOUNT}/pic.svg")
        assert got["status"] == 200
        await until(lambda: _loaded(w, cm["pic"]), timeout=10)  # the <img> decodes the mounted SVG
        await click(w, cm["list"])
        await wait_shown(w, cm["mounts"], f"{srv.MOUNT} -> ")
        await click(w, cm["unmount"])
        await wait_shown(w, cm["status"], f"unmounted {srv.MOUNT}")
        assert (await ne(w, "fetchStatus", url=f"{srv.MOUNT}/pic.svg"))["status"] != 200
        await enter(w, cm["virtual"], "../escape")
        await click(w, cm["mount"])
        await wait_shown(w, cm["status"], "invalid virtual path")


async def test_app_config_exact_allow_list(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    cfg = load_example("config")
    app = make_app(sandbox, runtime_bin, "config", cfg)
    c = cfg.build(app, None, "/config")
    async with running(app) as w:
        await goto(w, "/config", c["load"])
        await click(w, c["load"])
        # the runtime's own view: ROUTES plus the SDK minimum, nothing more
        await wait_shown(w, c["status"], "native allow list as expected: True")
        assert '"applicationId"' in await shown(w, c["shown"])
        assert cfg.redact({"a": {"authToken": "x", "n": [{"secret": 1}]}, "b": 2}) == {
            "a": {"authToken": "***", "n": [{"secret": "***"}]},
            "b": 2,
        }
        assert '"tokenSecurity": "***"' in await shown(w, c["shown"])


async def test_app_lifecycle_pids_and_guarded_exit(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("lifecycle")
    app = make_app(sandbox, runtime_bin, "lifecycle", ex)
    locked = ex.build(app, None, "/locked")
    c = ex.build(app, None, "/life", allow_exit=True)
    async with running(app) as w:
        # without --allow-exit the destructive buttons are disabled
        await goto(w, "/locked", locked["show"])
        assert await drive(w.session, "attr", id=locked["exit"].id, name="disabled") is not None
        assert await drive(w.session, "attr", id=locked["restart"].id, name="disabled") is not None
        await goto(w, "/life", c["show"])
        assert await drive(w.session, "attr", id=c["exit"].id, name="disabled") is None
        await click(w, c["show"])
        await wait_shown(w, c["status"], "shown")
        info = await shown(w, c["info"])
        assert app.native.process is not None
        assert f"runtime pid: {app.native.process.pid}\n" in info
        assert f"python pid: {os.getpid()}\n" in info
        assert f"runtime version: {app.native.runtime_info.version}\n" in info  # type: ignore[union-attr]
        # each destructive action asks first; cancelling does nothing
        await click(w, c["restart"])
        await answer_confirm(w, False)
        await wait_shown(w, c["status"], "restart cancelled")
        await click(w, c["exit"])
        await answer_confirm(w, False)
        await wait_shown(w, c["status"], "exit cancelled")
        await click(w, c["show"])
        await wait_shown(w, c["status"], "shown")  # the runtime is still there
        # confirmed: app.exit reaches the runtime, which ends (ADR-005: abnormally on Linux)
        await click(w, c["exit"])
        await answer_confirm(w, True)
        await until(lambda: not app.native.process.running, timeout=30)  # type: ignore[union-attr]


def _runtime_children(runtime_bin: Path, exclude: set[int]) -> list[int]:
    """Pids of runtime processes running ``runtime_bin`` other than ``exclude``.
    By executable, not argv[0]: the SDK starts the runtime through a per-app
    symlink (spec 24 D4), and the restarted runtime reuses that argv[0]."""
    found: list[int] = []
    binary = str(runtime_bin.resolve())
    for p in Path("/proc").iterdir():
        if not p.name.isdigit() or int(p.name) in exclude:
            continue
        try:
            exe = os.readlink(p / "exe")
        except OSError:
            continue
        if exe == binary:
            found.append(int(p.name))
    return found


async def test_app_lifecycle_restart_starts_the_runtime_again(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    ex = load_example("lifecycle")
    app = make_app(sandbox, runtime_bin, "restart", ex)
    c = ex.build(app, None, "/", allow_exit=True)
    before = set(_runtime_children(runtime_bin, set()))
    started: list[int] = []
    try:
        async with running(app) as w:
            await goto(w, "/", c["show"])
            own = {app.native.process.pid}  # type: ignore[union-attr]
            await click(w, c["restart"])
            await answer_confirm(w, True)
            # os.execCommand(NL_ARGS, background) started a second runtime, then app.exit
            # ended this one
            await until(
                lambda: (
                    not app.native.process.running  # type: ignore[union-attr]
                    and _runtime_children(runtime_bin, before | own)
                ),
                timeout=30,
            )
            started = _runtime_children(runtime_bin, before | own)
            assert started
    finally:
        # the new process is not owned by the SDK: stop it here so nothing outlives the test
        for pid in _runtime_children(runtime_bin, before):
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
    await until(lambda: not _runtime_children(runtime_bin, before), timeout=10)


# ================================================================ clipboard
async def switch_on(w: ui.Window, comp: ui.Component) -> None:
    await drive(w.session, "click", id=comp.id)
    await until(lambda: comp.checked is True, timeout=10)


async def test_clipboard_text_and_image(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    tx, im = load_example("text"), load_example("image")
    app = make_app(sandbox, runtime_bin, "clipboard", tx, im)
    ct = tx.build(app, None, "/text")
    ci = im.build(app, None, "/image")
    async with running(app) as w:
        # --- text: nothing is written until the switch is on
        await goto(w, "/text", ct["write_text"])
        await click(w, ct["write_text"])
        await wait_shown(w, ct["status"], "writing is off")
        await switch_on(w, ct["allow"])
        await enter(w, ct["data"], "héllo ✓ " + sandbox.home.name)
        want = "héllo ✓ " + sandbox.home.name
        await click(w, ct["write_text"])
        await wait_shown(w, ct["status"], "text written")
        assert await app.native.clipboard.read_text() == want  # what the runtime holds
        await click(w, ct["read_text"])
        await wait_shown(w, ct["out"], want)
        await click(w, ct["format"])
        await wait_shown(w, ct["status"], "format: text")
        await click(w, ct["write_html"])
        await wait_shown(w, ct["status"], "html written")
        await click(w, ct["read_html"])
        await wait_shown(w, ct["out"], f"<b>{want}</b>")
        # clear asks first
        await click(w, ct["clear"])
        await answer_confirm(w, False)
        await wait_shown(w, ct["status"], "clear cancelled")
        assert await app.native.clipboard.read_html() != ""
        await click(w, ct["clear"])
        await answer_confirm(w, True)
        await wait_shown(w, ct["status"], "clipboard cleared")
        assert await app.native.clipboard.read_text() == ""
        await click(w, ct["format"])
        await wait_shown(w, ct["status"], "format: unknown")

        # --- image: write a generated gradient, read it back as a PNG in the page
        await goto(w, "/image", ci["write"])
        await click(w, ci["write"])
        await wait_shown(w, ci["status"], "writing is off")
        await switch_on(w, ci["allow"])
        await click(w, ci["write"])
        await wait_shown(w, ci["status"], "wrote a 16x16 image")
        assert await app.native.clipboard.get_format() == "image"
        await click(w, ci["read"])
        await wait_shown(w, ci["status"], "read a 16x16 image")
        await until(lambda: _loaded(w, ci["preview"]), timeout=10)
        info = await ne(w, "imageSize", id=ci["preview"].id)
        assert (info["w"], info["h"]) == (16, 16)
        got = await app.native.clipboard.read_image("rgba")
        assert got is not None and len(got["data"]) == 16 * 16 * 4
        top_left, bottom_right = got["data"][:4], got["data"][-4:]
        assert tuple(top_left) == (0, 0, 128, 255) and tuple(bottom_right) == (255, 255, 128, 255)


# ================================================================= computer
@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
async def test_computer_displays_mouse_system_info(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    dp, ms, si = (load_example(n) for n in ("displays", "mouse", "system_info"))
    app = make_app(sandbox, runtime_bin, "computer", dp, ms, si, extra_routes=("window.move",))
    cd = dp.build(app, None, "/displays")
    cm = ms.build(app, None, "/mouse")
    cs = si.build(app, None, "/system")
    async with running(app) as w:
        # --- displays: one card per display the runtime reports, and centring
        await goto(w, "/displays", cd["refresh"])
        await click(w, cd["refresh"])
        displays = await app.native.computer.get_displays()
        await wait_shown(w, cd["status"], f"{len(displays)} displays")
        res = displays[0]["resolution"]
        await wait_shown(w, cd["cards"], f"{res['width']}x{res['height']}")
        await app.native.window.move(0, 0)
        await until(lambda: _at(app, 0, 0), timeout=10)
        await click(w, cd["center"])
        await wait_shown(w, cd["status"], "centered at ")
        pos = await app.native.window.get_position()
        size = await app.native.window.get_size()
        assert pos["x"] > 0 and pos["y"] > 0  # moved away from the corner
        assert abs(pos["x"] + size["width"] / 2 - res["width"] / 2) <= 2
        assert abs(pos["y"] + size["height"] / 2 - res["height"] / 2) <= size["height"] / 2

        # --- mouse: the pointer is placed with xdotool (a real X11 pointer move) and the
        # example reports it while tracking is on, and stops when it is switched off
        await goto(w, "/mouse", cm["track"])
        await switch_on(w, cm["track"])
        await wait_shown(w, cm["status"], "tracking")
        for x, y in ((123, 77), (400, 300)):
            subprocess.run(
                ["xdotool", "mousemove", str(x), str(y)], env=sandbox.env(), check=True, timeout=10
            )
            await wait_shown(w, cm["position"], f"x: {x}, y: {y}")
        await drive(w.session, "click", id=cm["track"].id)
        await wait_shown(w, cm["status"], "not tracking")
        subprocess.run(
            ["xdotool", "mousemove", "10", "20"], env=sandbox.env(), check=True, timeout=10
        )
        assert await app.native.computer.get_mouse_position() == {"x": 10, "y": 20}
        assert await shown(w, cm["position"]) == "x: 400, y: 300"  # no longer updated

        # --- system information: the same facts Python reads from the OS
        await goto(w, "/system", cs["refresh"])
        await click(w, cs["refresh"])
        if native.disks_without_device_link():
            # upstream getDisks throws on this host (VERIFY-CI-001): the example
            # names the failed route and still shows the other facts
            await wait_shown(w, cs["status"], "disks unavailable: NE_RT_NATRTER")
            assert "disks: computer.getDisks failed (NE_RT_NATRTER)" in await shown(w, cs["info"])
        else:
            await wait_shown(w, cs["status"], " disks")
            assert "disk " in await shown(w, cs["info"])
        info = await shown(w, cs["info"])
        u = os.uname()
        assert f"kernel: {u.sysname}" in info or "kernel: Linux" in info
        assert f"arch: {await app.native.computer.get_arch()}" in info
        assert "os: " in info and "cpu: " in info and "GiB physical" in info
        total_kib = int(Path("/proc/meminfo").read_text().split()[1])
        assert f"{total_kib * 1024 / 1024**3:.1f} GiB physical" in info
        assert socket.gethostname() not in info  # not requested: those routes are not allowed
        with pytest.raises(NativeError):
            await app.native.computer.get_hostname()
        await switch_on(w, cs["live"])
        await wait_shown(w, cs["used"], "memory used: ")
        sections = await drive(w.session, "propOf", id=cs["ring"].id, prop="sections")
        assert sections and 0 <= sections[0]["value"] <= 100


async def _at(app: ui.AsyncApplication, x: int, y: int) -> bool:
    pos = await app.native.window.get_position()
    return (pos["x"], pos["y"]) == (x, y)


# ================================================================== dialogs
async def stub_answer(app: ui.AsyncApplication, value: str) -> None:
    """What the next zenity stub run prints (the runtime's environment is the stub's)."""
    await app.native.os.set_env("NEU_STUB_OUT_zenity", value)


async def test_dialogs_open_save_folder_message_box(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    of, sf, fo, mb = (load_example(n) for n in ("open_file", "save_file", "folder", "message_box"))
    app = make_app(
        sandbox, runtime_bin, "dialogs", of, sf, fo, mb, extra_routes=("os.setEnv", "os.getEnv")
    )
    root = tmp_path / "dialogs"
    root.mkdir()
    co = of.build(app, root / "open", "/open")
    cs = sf.build(app, root / "save", "/save")
    cf = fo.build(app, root / "folder", "/folder")
    cm = mb.build(app, root / "box", "/box")
    sandbox.clear_stub_log()
    async with running(app) as w:
        # --- open file: the stub plays the user; one path, two paths, cancelled
        await goto(w, "/open", co["one"])
        a, b = root / "open" / "a.txt", root / "open" / "b.md"
        await stub_answer(app, str(a))
        await click(w, co["one"])
        await wait_shown(w, co["status"], "1 chosen")
        await wait_shown(w, co["paths"], str(a))
        await click(w, co["read"])
        await wait_shown(w, co["content"], "alpha")
        await stub_answer(app, f"{a}\n{b}")
        await click(w, co["several"])
        await wait_shown(w, co["status"], "2 chosen")
        assert (await shown(w, co["paths"])).splitlines() == [str(a), str(b)]
        await stub_answer(app, "")
        await click(w, co["one"])
        await wait_shown(w, co["status"], "cancelled")
        raw = sandbox.stub_log.read_text()
        assert f"--filename={root / 'open'}/" in raw and "--multiple" in raw
        assert "Text files|*.txt *.md" in raw and "All files|*" in raw

        # --- save file: the chosen path is the only thing written; cancel writes nothing
        await goto(w, "/save", cs["csv"])
        target = root / "save" / "out.csv"
        await stub_answer(app, str(target))
        await click(w, cs["csv"])
        await wait_shown(w, cs["status"], "wrote ")
        assert target.read_text() == sf.as_csv([dict(r) for r in sf.ROWS])
        assert target.read_text().splitlines()[0] == "id,name,city"
        target_json = root / "save" / "out.json"
        await stub_answer(app, str(target_json))
        await click(w, cs["json"])
        await wait_shown(w, cs["saved"], str(target_json))
        assert json.loads(target_json.read_text()) == sf.ROWS
        await stub_answer(app, "")
        await click(w, cs["csv"])
        await wait_shown(w, cs["status"], "cancelled, nothing written")
        assert sorted(p.name for p in (root / "save").iterdir()) == ["out.csv", "out.json"]
        assert "--save" in sandbox.stub_log.read_text()

        # --- folder: chosen folder listed in the table
        await goto(w, "/folder", cf["choose"])
        await stub_answer(app, str(root / "folder"))
        await click(w, cf["choose"])
        await wait_shown(w, cf["status"], ": 3 entries")
        table = await shown(w, cf["table"])
        assert "a.txt" in table and "sub" in table and "directory" in table
        await stub_answer(app, "")
        await click(w, cf["choose"])
        await wait_shown(w, cf["status"], "cancelled")
        assert "--directory" in sandbox.stub_log.read_text()

        # --- message box: each choice set returns the pressed button; delete confirms first
        await goto(w, "/box", cm["show"])
        presses = {
            "OK": "OK",
            "OK_CANCEL": "Cancel",
            "YES_NO": "No",
            "YES_NO_CANCEL": "Cancel",
            "RETRY_CANCEL": "Retry",
            "ABORT_RETRY_IGNORE": "Ignore",
        }
        for choice, press in presses.items():
            await drive(w.session, "chooseOption", id=cm["choice"].id, label=choice)
            await until(lambda choice=choice: cm["choice"].value == choice, timeout=10)
            await stub_answer(app, press)
            await click(w, cm["show"])
            await wait_shown(w, cm["answer"], f"answer: {press.upper()}")
            # reset for the next round so a stale answer cannot satisfy the wait
            await stub_answer(app, "")
        for icon in mb.ICONS:
            await drive(w.session, "chooseOption", id=cm["icon"].id, label=icon)
            await until(lambda icon=icon: cm["icon"].value == icon, timeout=10)
            await click(w, cm["show"])
            await wait_shown(w, cm["answer"], "answer: OK")
        sample = root / "box" / "sample.txt"
        await stub_answer(app, "No")
        await click(w, cm["delete"])
        await wait_shown(w, cm["status"], "kept (answer NO)")
        assert sample.exists()
        await stub_answer(app, "Yes")
        await click(w, cm["delete"])
        await wait_shown(w, cm["status"], "deleted")
        assert not sample.exists()


# ====================================================================== os
async def stub_log_has(sandbox: native.Sandbox, *needles: str) -> bool:
    raw = sandbox.stub_log.read_text()
    return all(n in raw for n in needles)


async def test_os_env_exec_locale_paths(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ev, ex, lc, pt = (load_example(n) for n in ("env", "exec_command", "locale", "paths"))
    app = make_app(sandbox, runtime_bin, "os one", ev, ex, lc, pt, extra_routes=("os.getEnv",))
    ce = ev.build(app, None, "/env")
    cx = ex.build(app, None, "/exec")
    cl = lc.build(app, None, "/locale")
    cp = pt.build(app, None, "/paths")
    async with running(app) as w:
        # --- env: listing is filtered, secret-looking values are masked, set is restricted
        await goto(w, "/env", ce["list"])
        await enter(w, ce["filter"], "home")
        await click(w, ce["list"])
        await wait_shown(w, ce["out"], f"HOME={sandbox.home}")
        await enter(w, ce["name"], "PATH")
        await click(w, ce["set"])
        await wait_shown(w, ce["status"], "only names starting with NEU_EXAMPLE_")
        assert await app.native.os.get_env("PATH") == sandbox.env()["PATH"]  # untouched
        await enter(w, ce["name"], "NEU_EXAMPLE_TOKEN")
        await enter(w, ce["value"], "s3cret-value")
        await click(w, ce["set"])
        await wait_shown(w, ce["status"], "set NEU_EXAMPLE_TOKEN in the runtime process")
        assert await app.native.os.get_env("NEU_EXAMPLE_TOKEN") == "s3cret-value"
        await enter(w, ce["filter"], "NEU_EXAMPLE")
        await click(w, ce["list"])
        await wait_shown(w, ce["out"], "NEU_EXAMPLE_TOKEN=***")
        assert "s3cret-value" not in await shown(w, ce["out"])
        await click(w, ce["get"])
        await wait_shown(w, ce["status"], "NEU_EXAMPLE_TOKEN = ***")
        await enter(w, ce["name"], "NEU_EXAMPLE_GREETING")
        await enter(w, ce["value"], "hello ✓")
        await click(w, ce["set"])
        await wait_shown(w, ce["status"], "set NEU_EXAMPLE_GREETING")
        await click(w, ce["get"])
        await wait_shown(w, ce["status"], "NEU_EXAMPLE_GREETING = hello ✓")

        # --- exec_command: fixed commands, behind a confirmation, with the result fields
        await goto(w, "/exec", cx["run"])
        await click(w, cx["run"])  # "Echo"
        await answer_confirm(w, False)
        await wait_shown(w, cx["status"], "cancelled")
        await click(w, cx["run"])
        await answer_confirm(w, True)
        await wait_shown(w, cx["status"], "exit code 0 in ")
        assert (await shown(w, cx["out"])).splitlines()[0] == "stdout: hello from exec"
        await drive(w.session, "chooseOption", id=cx["pick"].id, label="Missing file")
        await until(lambda: cx["pick"].value == "Missing file", timeout=10)
        await click(w, cx["run"])
        await answer_confirm(w, True)
        await wait_shown(w, cx["status"], "exit code 2 in ")
        assert "No such file or directory" in await shown(w, cx["out"])
        await drive(w.session, "chooseOption", id=cx["pick"].id, label="Slow")
        await until(lambda: cx["pick"].value == "Slow", timeout=10)
        await click(w, cx["run"])
        await answer_confirm(w, True)
        await wait_shown(w, cx["status"], "timed out after 1.")
        await drive(w.session, "chooseOption", id=cx["pick"].id, label="System name")
        await until(lambda: cx["pick"].value == "System name", timeout=10)
        await click(w, cx["run"])
        await answer_confirm(w, True)
        await wait_shown(w, cx["status"], "exit code 0 in ")
        assert (await shown(w, cx["out"])).splitlines()[0] == f"stdout: {os.uname().sysname}"

        # --- locale: what the runtime answers, next to Python's
        await goto(w, "/locale", cl["compare"])
        await click(w, cl["compare"])
        await wait_shown(w, cl["status"], "compared")
        info = await app.native.os.get_locale_info()
        out = await shown(w, cl["out"])
        assert f"runtime locale: {info['locale']}" in out
        assert f"runtime language: {info['language']}" in out
        assert "python locale:" in out and "time zone:" in out

        # --- paths: every name get_path accepts, and the runtime's answer
        await goto(w, "/paths", cp["load"])
        await click(w, cp["load"])
        await wait_shown(w, cp["status"], f"{len(pt.NAMES)} names")
        table = await shown(w, cp["table"])
        for name in pt.NAMES:
            assert name in table
        assert str(sandbox.home / ".local" / "share") in table
        assert str(sandbox.home / ".config") in table
        assert await app.native.os.get_path("temp") in table


async def test_os_notification_open_external_sound(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    nt, oe, sd = (load_example(n) for n in ("notification", "open_external", "sound"))
    app = make_app(sandbox, runtime_bin, "os two", nt, oe, sd, asset_roots=[tmp_path])
    cn = nt.build(app, None, "/notify")
    root = tmp_path / "open"
    co = oe.build(app, root, "/open")
    cs = sd.build(app, tmp_path / "sound", "/sound")
    assert sd.ROUTES == []  # Neutralino has no audio call: nothing native is allowed
    sandbox.clear_stub_log()
    async with running(app) as w:
        # --- notification: the desktop helper (stub) receives title, body and icon type
        await goto(w, "/notify", cn["now"])
        await click(w, cn["now"])
        await wait_shown(w, cn["status"], "shown: Hello from Python")
        assert await stub_log_has(sandbox, "Hello from Python", "icon type INFO")
        await drive(w.session, "chooseOption", id=cn["icon"].id, label="WARNING")
        await until(lambda: cn["icon"].value == "WARNING", timeout=10)
        await click(w, cn["later"])  # from a background task, no further click
        await wait_shown(w, cn["status"], "notifying in 2 seconds")
        await wait_shown(w, cn["status"], "shown: Hello from a background task")
        assert await stub_log_has(sandbox, "Hello from a background task", "icon type WARNING")

        # --- open external: validated first, launched only when the switch is on
        await goto(w, "/open", co["open"])
        await click(w, co["open"])
        await wait_shown(w, co["status"], "would open: https://example.com/")
        for bad in ("javascript:alert(1)", "ftp://example.com/x", "file:///etc/passwd", "../x"):
            await enter(w, co["target"], bad)
            await click(w, co["open"])
            await wait_shown(w, co["status"], "refused: only http(s) URLs and sandbox files")
        await enter(w, co["target"], "readme.txt")
        await click(w, co["open"])
        await wait_shown(w, co["status"], f"would open: {(root / 'readme.txt').resolve()}")
        assert not [c for c in sandbox.stub_calls() if c[0] == "xdg-open"]  # nothing launched
        await switch_on(w, co["real"])
        await click(w, co["open"])
        await wait_shown(w, co["status"], "handed to the system: ")
        await enter(w, co["target"], "https://example.com/page?q=1")
        await click(w, co["open"])
        await wait_shown(w, co["status"], "handed to the system: https://example.com/page?q=1")
        await until(
            lambda: (
                [c[1] for c in sandbox.stub_calls() if c[0] == "xdg-open"]
                == [str((root / "readme.txt").resolve()), "https://example.com/page?q=1"]
            ),
            timeout=10,
        )

        # --- sound: tones generated by Python, served as assets, in <audio> elements
        await goto(w, "/sound", cs["A4"])
        for name in sd.TONES:
            file = tmp_path / "sound" / f"{name}.wav"
            with wave.open(str(file)) as f:
                assert f.getframerate() == sd.RATE and f.getnchannels() == 1
                assert f.getnframes() == int(sd.RATE * sd.SECONDS)
            src = await drive(
                w.session, "selAttr", selector=f'audio[src$="{name}.wav"]', name="src"
            )
            assert src and src.endswith(f"{name}.wav")
            got = await ne(w, "fetchStatus", url=src)
            assert got["status"] == 200 and "audio" in (got["type"] or "")
        assert await drive(w.session, "count", selector="audio[controls]") == len(sd.TONES)


async def test_os_spawn_process_and_tray(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    sp, tr = load_example("spawn_process"), load_example("tray")
    app = make_app(sandbox, runtime_bin, "os three", sp, tr)
    cs = sp.build(app, None, "/spawn")
    ct = tr.build(app, tmp_path / "tray", "/tray")
    async with running(app) as w:
        # --- spawn: confirm, then the ticker's lines arrive as spawnedProcess events
        await goto(w, "/spawn", cs["start"])
        await click(w, cs["start"])
        await answer_confirm(w, False)
        await wait_shown(w, cs["status"], "cancelled")
        assert await app.native.os.get_spawned_processes() == []
        first = asyncio.ensure_future(app.native.events.wait_for("spawnedProcess", timeout=20))
        await click(w, cs["start"])
        await answer_confirm(w, True)
        await wait_shown(w, cs["status"], "started ticker (id ")
        assert (await first).data["id"] >= 0  # the runtime's own event
        await wait_shown(w, cs["log"], "exit: 0")
        lines = (await shown(w, cs["log"])).splitlines()
        assert [ln for ln in lines if ln.startswith("stdOut")] == [
            f"stdOut: tick {i}" for i in range(5)
        ]
        # cat: stdin reaches the process and comes back; Stop ends it
        await drive(w.session, "chooseOption", id=cs["pick"].id, label="cat")
        await until(lambda: cs["pick"].value == "cat", timeout=10)
        await click(w, cs["start"])
        await answer_confirm(w, True)
        await wait_shown(w, cs["status"], "started cat (id ")
        await enter(w, cs["line"], "ping ✓")
        await click(w, cs["send"])
        await wait_shown(w, cs["log"], "stdOut: ping ✓")
        await click(w, cs["list"])
        procs = await app.native.os.get_spawned_processes()
        assert len(procs) == 1
        await wait_shown(w, cs["status"], f"running: [{procs[0]['id']}]")
        # SIGINT goes to the child's process group, which exists a moment after the spawn
        await until(lambda: _own_group(procs[0]["pid"]), timeout=10)
        await click(w, cs["stop"])
        await wait_shown(w, cs["log"], "exit: ")
        await until(lambda: _gone(app, procs[0]["id"]), timeout=10)

        # --- tray: the icon is set where the desktop has a tray host; a click arrives as
        # trayMenuItemClicked (a real click is manual: MC-TRAY; here the event is delivered
        # to the example's handler through the SDK's own event bus)
        await goto(w, "/tray", ct["show"])
        expect_ok = any(
            ctypes.util.find_library(n) for n in ("appindicator3", "ayatana-appindicator3")
        )
        await click(w, ct["show"])
        if expect_ok:
            await wait_shown(w, ct["status"], "tray icon set with 5 menu entries")
            await click(w, ct["clear"])
            await wait_shown(w, ct["status"], "tray menu emptied")
        else:
            await wait_shown(w, ct["status"], "tray failed: NE_OS_TRAYIER")
        assert (tmp_path / "tray" / "tray.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        app.native.events.dispatch("trayMenuItemClicked", {"id": "hello", "text": "Say hello"})
        await wait_shown(w, ct["log"], "clicked hello (Say hello)")


def _own_group(pid: int) -> bool:
    try:
        return os.getpgid(pid) == pid
    except ProcessLookupError:
        return False


async def _gone(app: ui.AsyncApplication, process_id: int) -> bool:
    return all(p["id"] != process_id for p in await app.native.os.get_spawned_processes())


# =================================================================== window
async def enter_number(w: ui.Window, comp: ui.Component, number: int) -> None:
    await drive(w.session, "setText", id=comp.id, text=str(number))
    await drive(w.session, "keyOn", id=comp.id, key="Enter")
    await until(lambda: comp.value == number, timeout=10)


async def pick(w: ui.Window, comp: ui.Component, label: str) -> None:
    """Choose an option of a Select (a different one than it shows now)."""
    await drive(w.session, "chooseOption", id=comp.id, label=label)
    await until(lambda: comp.value == label, timeout=10)


def x11_window_id(sandbox: native.Sandbox, title: str) -> str:
    out = subprocess.run(
        ["xdotool", "search", "--name", f"^{title}$"],
        env=sandbox.env(),
        capture_output=True,
        text=True,
        timeout=10,
    )
    ids = out.stdout.split()
    assert ids, f"no X11 window titled {title!r}"
    return ids[0]


def x11_property(sandbox: native.Sandbox, win: str, prop: str) -> str:
    return subprocess.run(
        ["xprop", "-id", win, prop], env=sandbox.env(), capture_output=True, text=True, timeout=10
    ).stdout.strip()


def x11_decorations(sandbox: native.Sandbox, win: str) -> int | None:
    """The decorations field of ``_MOTIF_WM_HINTS`` (1: native frame, 0: none)."""
    raw = x11_property(sandbox, win, "_MOTIF_WM_HINTS")
    return int(raw.rsplit("=", 1)[1].split(",")[2], 16) if "=" in raw else None


@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
async def test_window_always_on_top_borderless(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    ot, bl = (load_example(n) for n in ("always_on_top", "borderless"))
    app = make_app(sandbox, runtime_bin, "window one", ot, bl)
    co = ot.build(app, None, "/top")
    cb = bl.build(app, None, "/border", revert_after=1.5)
    async with running(app) as w:
        # --- always on top: the runtime accepts both requests (no window manager here to
        # honour them: MC-WM-STATES), the page reports what was requested
        await goto(w, "/top", co["pin"])
        await switch_on(w, co["pin"])
        await wait_shown(w, co["status"], "requested: on top")
        await drive(w.session, "click", id=co["pin"].id)
        await wait_shown(w, co["status"], "requested: normal")

        # --- borderless: the X11 window loses its decorations, and gets them back
        await goto(w, "/border", cb["frame"])
        win = x11_window_id(sandbox, "window one")
        await switch_on(w, cb["frame"])
        await wait_shown(w, cb["status"], "native frame off")
        await until(lambda: x11_decorations(sandbox, win) == 0, timeout=10)
        # nobody presses anything: the frame returns by itself
        await wait_shown(w, cb["status"], "native frame on (automatic)", timeout=15)
        await until(lambda: cb["frame"].checked is False, timeout=10)
        await until(lambda: x11_decorations(sandbox, win) == 1, timeout=10)
        await switch_on(w, cb["frame"])
        await wait_shown(w, cb["status"], "native frame off")
        await click(w, cb["restore"])
        await wait_shown(w, cb["status"], "native frame on (restored)")
        await click(w, cb["drag"])  # a click is not a pointer press: accepted, nothing moves
        await wait_shown(w, cb["status"], "beginDrag sent")


@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
async def test_window_controls(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    """Title, size and position on a fresh window: with no window manager, GTK
    may re-apply the default size after decoration changes, so the frame
    toggles above get their own window."""
    ct = load_example("controls")
    app = make_app(sandbox, runtime_bin, "window one", ct)
    cc = ct.build(app, None, "/controls")
    async with running(app) as w:
        # --- controls: read, change and restore title, size and position
        await goto(w, "/controls", cc["read"])
        await click(w, cc["read"])
        await wait_shown(w, cc["out"], "title: ")
        first = await shown(w, cc["out"])
        assert first.splitlines()[0] == "title: window one"
        before_size = await app.native.window.get_size()
        before_pos = await app.native.window.get_position()
        assert f"size: {before_size['width']}x{before_size['height']}" in first
        await enter(w, cc["title"], "Changed ✓")
        await click(w, cc["apply_title"])
        await wait_shown(w, cc["status"], "title done")
        assert await app.native.window.get_title() == "Changed ✓"
        await enter_number(w, cc["width"], 820)
        await enter_number(w, cc["height"], 510)
        await click(w, cc["apply_size"])
        await wait_shown(w, cc["status"], "size done")
        await wait_size(app, 820, 510)
        await enter_number(w, cc["width"], 100)  # below the limit: clamped to the minimum
        await click(w, cc["apply_size"])
        await wait_size(app, 300, 510)
        await enter_number(w, cc["x"], 123)
        await enter_number(w, cc["y"], 91)
        await click(w, cc["move"])
        await wait_shown(w, cc["status"], "move done")
        await until(lambda: _at(app, 123, 91), timeout=10)
        await click(w, cc["center"])
        await wait_shown(w, cc["status"], "center done")
        await until(lambda: _not_at(app, 123, 91), timeout=10)
        await click(w, cc["restore"])
        await wait_shown(w, cc["status"], "restored")
        await wait_size(app, before_size["width"], before_size["height"])
        await until(lambda: _at(app, before_pos["x"], before_pos["y"]), timeout=10)
        assert await app.native.window.get_title() == "window one"


_last_size: list[tuple[int, int]] = []


async def _size_is(app: ui.AsyncApplication, width: int, height: int) -> bool:
    s = await app.native.window.get_size()
    _last_size[:] = [(s["width"], s["height"])]
    return (s["width"], s["height"]) == (width, height)


async def wait_size(app: ui.AsyncApplication, width: int, height: int) -> None:
    try:
        await until(lambda: _size_is(app, width, height), timeout=10)
    except TimeoutError:
        raise AssertionError(f"window size {_last_size}, wanted {(width, height)}") from None


async def _not_at(app: ui.AsyncApplication, x: int, y: int) -> bool:
    return not await _at(app, x, y)


@pytest.mark.serial  # window geometry/state: see UPS-THREAD-001
@pytest.mark.xfail(
    # Owner decision 2026-12-04: accept UPS-THREAD-001 instead of forking the runtime.
    # After a full parallel pass the runtime can die in setMainMenu or hide/show (GTK
    # calls off the main thread); only that runtime loss is expected, any other
    # failure (an assertion, a wrong value) still fails the test.
    raises=(ConnectionLostError, NotReadyError, RpcError),
    strict=False,
    reason="UPS-THREAD-001: upstream runs window.* off the GTK main thread on Linux",
)
async def test_window_events_icon_menu_snapshot_states(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    ev, ib, mm, ps, st = (
        load_example(n) for n in ("events", "icon_badge", "main_menu", "print_snapshot", "states")
    )
    app = make_app(sandbox, runtime_bin, "window two", ev, ib, mm, ps, st)
    ce = ev.build(app, None, "/events")
    ci = ib.build(app, tmp_path / "icons", "/icon")
    cm = mm.build(app, None, "/menu")
    cp = ps.build(app, tmp_path / "shots", "/print")
    cs = st.build(app, None, "/states", restore_after=1.0)
    async with running(app) as w:
        # --- events: ten window events, one subscription each; hide and show are what a bare
        # X server produces (blur/focus/maximize/minimize/restore/full screen/close need a
        # window manager: MC-NATIVE-WINDOW-EVENTS)
        names = (
            "windowFocus",
            "windowBlur",
            "windowClose",
            "windowMaximize",
            "windowMinimize",
            "windowRestore",
            "windowHide",
            "windowShow",
            "windowFullScreenEnter",
            "windowFullScreenExit",
        )
        assert names == ev.EVENTS
        await goto(w, "/events", ce["listen"])
        assert not any(app.native.events._subs.get(n) for n in names)  # nothing before the click
        await click(w, ce["listen"])
        await wait_shown(w, ce["status"], "listening to 10 events")
        assert all(len(app.native.events._subs.get(n, ())) == 1 for n in names)
        await click(w, ce["run"])  # "Hide and show"
        await wait_shown(w, ce["status"], "ran: Hide and show")
        await wait_shown(w, ce["log"], "windowShow")
        assert (await shown(w, ce["log"])).splitlines() == ["windowHide", "windowShow"]
        # the example's handler logs whatever event name reaches it (delivered locally here)
        for n in names[:6] + names[8:]:
            app.native.events.dispatch(n)
        await until(lambda: _log_lines(w, ce["log"], 10), timeout=10)
        got = (await shown(w, ce["log"])).splitlines()
        assert got[:2] == ["windowHide", "windowShow"]
        assert sorted(got[2:]) == sorted([*names[:6], *names[8:]])  # one subscription per event
        for label in ("Maximize and restore", "Minimize and restore", "Full screen on and off"):
            await pick(w, ce["cause"], label)
            await click(w, ce["run"])
            await wait_shown(w, ce["status"], f"ran: {label}")
        await pick(w, ce["cause"], "Focus")
        await click(w, ce["run"])
        await wait_shown(w, ce["status"], "ran: Focus")

        # --- icon and badge: the runtime takes the icon (copied into its instance dir) and the count
        await goto(w, "/icon", ci["icon"])
        await click(w, ci["icon"])
        await wait_shown(w, ci["status"], "icon set (blue)")
        assert (tmp_path / "icons" / "icon-blue.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        staged = {p.name for p in Path(app.native.process.root).rglob("*") if "icon" in p.name}  # type: ignore[union-attr]
        assert staged, "the icon was not staged in the instance directory"
        await pick(w, ci["color"], "Green")
        await click(w, ci["icon"])
        await wait_shown(w, ci["status"], "icon set (green)")
        await click(w, ci["badge"])
        await wait_shown(w, ci["status"], "badge set to 3")
        await enter_number(w, ci["count"], 0)
        await click(w, ci["badge"])
        await wait_shown(w, ci["status"], "badge set to 0")

        # --- main menu: the route accepts the menu; a click event reaches the handler
        # (the runtime emits it on macOS only; here it is delivered locally)
        await goto(w, "/menu", cm["set"])
        await click(w, cm["set"])
        await wait_shown(w, cm["status"], "menu set with 3 top-level entries")
        app.native.events.dispatch("mainMenuItemClicked", {"id": "open", "text": "Open"})
        await wait_shown(w, cm["log"], "clicked open (Open)")
        await click(w, cm["remove"])
        await wait_shown(w, cm["status"], "menu set with 0 top-level entries")

        # --- snapshot (written by the runtime, shown by the page) and print (cancel only: the
        # print dialog is modal and blocks the runtime under Xvfb, see MC-PRINT)
        await goto(w, "/print", cp["snapshot"])
        await click(w, cp["snapshot"])
        await wait_shown(w, cp["status"], "snapshot saved: ")
        assert (tmp_path / "shots" / "snapshot.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        await until(lambda: _loaded(w, cp["shot"]), timeout=10)
        await click(w, cp["print"])
        await answer_confirm(w, False)
        await wait_shown(w, cp["status"], "print cancelled")

        # --- states: every route runs and the getters answer; hide/minimize restore by themselves
        await goto(w, "/states", cs["refresh"])
        await click(w, cs["refresh"])
        await wait_shown(w, cs["readout"], "visible: True")
        for key in ("maximize", "unmaximize", "full_screen", "exit_full_screen", "focus", "show"):
            await click(w, cs[key])
            await wait_text_is(w, cs["status"], f"{key.replace('_', ' ')} done")
            assert "visible: True" in await shown(w, cs["readout"])
        await click(w, cs["hide"])
        await wait_shown(w, cs["status"], "hide: restoring in 1 s")
        await wait_shown(w, cs["readout"], "visible: False")
        await wait_shown(w, cs["status"], "hide: restored after 1 s", timeout=15)
        await wait_shown(w, cs["readout"], "visible: True")
        await click(w, cs["minimize"])
        await wait_shown(w, cs["status"], "minimize: restoring in 1 s")
        await wait_shown(w, cs["status"], "minimize: restored after 1 s", timeout=15)
        lines = (await shown(w, cs["readout"])).splitlines()
        assert [ln.split(": ")[0] for ln in lines] == [
            "maximized",
            "minimized",
            "full screen",
            "visible",
        ]
        assert all(ln.split(": ")[1] in ("True", "False") for ln in lines)


async def _log_lines(w: ui.Window, comp: ui.Component, n: int) -> bool:
    return len((await shown(w, comp)).splitlines()) >= n


async def test_window_multi_window(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    ex = load_example("multi_window")
    app = make_app(sandbox, runtime_bin, "multi", ex, extra_routes=("window.getTitle",))
    c = ex.build(app, None, "/mw")
    async with running(app) as w:
        await goto(w, "/mw", c["open"])
        await click(w, c["list"])
        await wait_shown(w, c["status"], "listed: 0 child windows")
        # open: a second runtime window (a managed window of the SDK, ``windows.create``)
        await click(w, c["open"])
        await wait_shown(w, c["status"], "opened: 1 child windows")
        kids = [x for x in app.windows if x.route == "/mw/child"]
        assert len(kids) == 1 and len(app.native.windows) == 1
        child = kids[0]
        cs = (await app.wait_for_window(child)).session
        await wait_driver(cs)
        assert child.native is app.native.windows.get(child.native.id)
        assert await child.native.window.get_title() == "Child 1"
        await wait_shown(w, c["listing"], child.id)
        # focus and rename reach the child's own runtime
        await click(w, c["focus"])
        await wait_shown(w, c["status"], f"focused {child.id}")
        await enter(w, c["new_title"], "Renamed ✓")
        await click(w, c["rename"])
        await wait_shown(w, c["status"], f"renamed {child.id} to Renamed ✓")
        await until(lambda: _title_is(child, "Renamed ✓"), timeout=10)
        # a second child, then messages from each child to the main window
        await click(w, c["open"])
        await wait_shown(w, c["status"], "opened: 2 child windows")
        second = next(x for x in app.windows if x.route == "/mw/child" and x.id != child.id)
        s2 = (await app.wait_for_window(second)).session
        await wait_driver(s2)
        for sess, who in ((cs, child), (s2, second)):
            comps = list(sess.pages["/mw/child"].walk())
            line = next(x for x in comps if x.TYPE == "TextInput")
            send = next(x for x in comps if x.TYPE == "Button")
            await drive(sess, "setText", id=line.id, text=f"hi from {who.id[-4:]}")
            await until(lambda line=line, who=who: line.value == f"hi from {who.id[-4:]}")
            await drive(sess, "click", id=send.id)
            await wait_shown(w, c["log"], f"hi from {who.id[-4:]}")
        # close the last child from the main window: the list shrinks, its runtime is gone
        await click(w, c["close"])
        await wait_shown(w, c["status"], "closed: 1 child windows")
        await until(lambda: second.closed and len(app.native.windows) == 1, timeout=20)
        assert not child.closed
        # and the other one closes itself too
        await click(w, c["close"])
        await wait_shown(w, c["status"], "closed: 0 child windows")
        await until(lambda: len(app.native.windows) == 0, timeout=20)
        await click(w, c["close"])
        await wait_shown(w, c["status"], "no child window")


async def _title_is(win: ui.Window, title: str) -> bool:
    return await win.native.window.get_title() == title

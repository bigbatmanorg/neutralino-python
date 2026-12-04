"""Native API tests: filesystem, os, clipboard, resources, server, net, updater.

Everything touches only the per-test runtime root, the sandbox HOME, the
private Xvfb display, recording stubs and a loopback HTTP server.
"""

from __future__ import annotations

import asyncio
import ctypes.util
import hashlib
import json
import os
import stat
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

from neutralino.config import BUNDLE_EXTENSION_ID
from neutralino.errors import NativeError
from neutralino.events import Event
from tests.support import native, sdk_bundle_bytes
from tests.support.apps import connected, tiny_png
from tests.support.http import Route, basic, echo_route, loopback_server

pytestmark = pytest.mark.native


# ============================================================== filesystem
@pytest.mark.covers(
    "filesystem.createDirectory",
    "filesystem.writeFile",
    "filesystem.appendFile",
    "filesystem.readFile",
    "filesystem.writeBinaryFile",
    "filesystem.appendBinaryFile",
    "filesystem.readBinaryFile",
    "filesystem.readDirectory",
    "filesystem.copy",
    "filesystem.move",
    "filesystem.remove",
    "filesystem.getStats",
)
async def test_filesystem_files_and_directories(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        base = rt.root / "fs tëst"
        await c.filesystem.create_directory(base)
        await c.filesystem.create_directory(base / "sub")
        text = base / "a.txt"
        await c.filesystem.write_file(text, "line ✓\n")
        await c.filesystem.append_file(text, "nul:\u0000:end")
        assert await c.filesystem.read_file(text) == "line ✓\nnul:\u0000:end"
        assert await c.filesystem.read_file(text, pos=5, size=3) == "✓"
        blob = bytes(range(256)) * 3
        binf = base / "sub" / "b.bin"
        await c.filesystem.write_binary_file(binf, blob[:100])
        await c.filesystem.append_binary_file(binf, blob[100:])
        assert await c.filesystem.read_binary_file(binf) == blob
        assert await c.filesystem.read_binary_file(binf, pos=10, size=5) == blob[10:15]
        entries = await c.filesystem.read_directory(base)
        assert sorted((e["entry"], e["type"]) for e in entries) == [
            ("a.txt", "FILE"),
            ("sub", "DIRECTORY"),
        ]
        rec = await c.filesystem.read_directory(base, recursive=True)
        assert any(e["path"].endswith("sub/b.bin") for e in rec)
        st = await c.filesystem.get_stats(binf)
        assert st["size"] == len(blob) and st["isFile"] and not st["isDirectory"]
        assert {"createdAt", "modifiedAt"} <= set(st)
        await c.filesystem.copy(base / "sub", base / "copy")
        assert (base / "copy" / "b.bin").read_bytes() == blob
        with pytest.raises(NativeError) as ei:
            await c.filesystem.copy(base / "a.txt", base / "copy" / "b.bin", overwrite=False)
        assert ei.value.code == "NE_FS_COPYERR"
        (base / "empty").write_bytes(b"")
        assert await c.filesystem.read_binary_file(base / "empty") == b""
        await c.filesystem.move(base / "a.txt", base / "moved.txt")
        assert (base / "moved.txt").exists() and not text.exists()
        await c.filesystem.remove(base / "copy")
        assert not (base / "copy").exists()
        with pytest.raises(NativeError) as ei2:
            await c.filesystem.read_file(base / "missing")
        assert ei2.value.code == "NE_FS_FILRDER"
        with pytest.raises(NativeError) as ei3:
            await c.filesystem.get_stats(base / "missing")
        assert ei3.value.code == "NE_FS_NOPATHE"
        # invalid UTF-8 is replaced by the runtime in text reads; binary is exact
        (base / "bad.txt").write_bytes(b"ok\xffend")
        assert await c.filesystem.read_file(base / "bad.txt") == "ok\ufffdend"
        assert await c.filesystem.read_binary_file(base / "bad.txt") == b"ok\xffend"


@pytest.mark.covers(
    "filesystem.getAbsolutePath",
    "filesystem.getRelativePath",
    "filesystem.getPathParts",
    "filesystem.getJoinedPath",
    "filesystem.getNormalizedPath",
    "filesystem.getUnnormalizedPath",
)
async def test_filesystem_path_helpers(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        assert await c.filesystem.get_absolute_path("x/y") == str(rt.root / "x" / "y")
        assert await c.filesystem.get_relative_path("/a/b/c", "/a") == "b/c"
        assert await c.filesystem.get_relative_path(str(rt.root / "q")) == "q"
        parts = await c.filesystem.get_path_parts("/home/u/file.tar.gz")
        assert parts == {
            "rootName": "",
            "rootDirectory": "/",
            "rootPath": "/",
            "relativePath": "home/u/file.tar.gz",
            "parentPath": "/home/u",
            "filename": "file.tar.gz",
            "stem": "file.tar",
            "extension": ".gz",
        }
        assert await c.filesystem.get_joined_path("/a", "b/../c", "d") == "/a/c/d"
        # Linux: separators are only converted on Windows; a trailing slash is dropped
        assert await c.filesystem.get_normalized_path("C:\\x\\y") == "C:\\x\\y"
        assert await c.filesystem.get_normalized_path("/x/y/") == "/x/y"
        assert await c.filesystem.get_unnormalized_path("/x/y") == "/x/y"


@pytest.mark.covers(
    "filesystem.getPermissions",
    "filesystem.setPermissions",
    "filesystem.access",
    "filesystem.chmod",
    "filesystem.chown",
)
async def test_filesystem_permissions(
    sandbox: native.Sandbox, request: pytest.FixtureRequest
) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        f = rt.root / "perm.txt"
        f.write_text("x")
        f.chmod(0o640)
        perms = await c.filesystem.get_permissions(f)
        assert perms["ownerRead"] and perms["ownerWrite"] and perms["groupRead"]
        assert not perms["othersRead"] and not perms["ownerExec"]
        result = await c.filesystem.set_permissions(f, {"ownerExec": True}, "ADD")
        assert result == 0o100  # requested bits as filesystem::perms integer
        assert stat.S_IMODE(f.stat().st_mode) == 0o740
        await c.filesystem.set_permissions(f, {"groupRead": True}, "REMOVE")
        assert stat.S_IMODE(f.stat().st_mode) == 0o700
        await c.filesystem.chmod(f, 0o600)
        assert stat.S_IMODE(f.stat().st_mode) == 0o600
        # Success paths follow the real mode bits: R/W granted, X refused, and
        # X granted once the bit is set.
        await c.filesystem.access(f, 4)
        await c.filesystem.access(f, 2)
        await c.filesystem.access(f)
        with pytest.raises(NativeError) as ei:
            await c.filesystem.access(f, 1)
        assert ei.value.code == "NE_FS_ACSFAIL"
        await c.filesystem.chmod(f, 0o700)
        await c.filesystem.access(f, 1)
        with pytest.raises(NativeError) as ei_missing:
            await c.filesystem.access(rt.root / "missing.txt", 4)
        assert ei_missing.value.code == "NE_FS_ACSFAIL"
        # chown success: move the file to another group of ours and back.
        other = sorted(g for g in os.getgroups() if g != os.getgid())
        if other:
            await c.filesystem.chown(f, os.getuid(), other[0])
            assert (f.stat().st_uid, f.stat().st_gid) == (os.getuid(), other[0])
        else:
            request.node.add_marker(
                pytest.mark.route_only(
                    "filesystem.chown", reason="user has no second group: no visible change"
                )
            )
        await c.filesystem.chown(f, os.getuid(), os.getgid())
        assert (f.stat().st_uid, f.stat().st_gid) == (os.getuid(), os.getgid())
        with pytest.raises(NativeError) as ei2:
            await c.filesystem.chown(f, 0, 0)  # not root: refused, nothing changes
        assert ei2.value.code == "NE_FS_CHWNERR"


@pytest.mark.covers(
    "filesystem.createWatcher", "filesystem.getWatchers", "filesystem.removeWatcher"
)
async def test_filesystem_watcher_events(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        d = rt.root / "watched"
        d.mkdir()
        events: list[Event] = []
        c.events.on("watchFile", events.append)
        wid = await c.filesystem.create_watcher(d)
        assert await c.filesystem.get_watchers() == [{"id": wid, "path": str(d)}]
        await c.filesystem.write_file(d / "n.txt", "1")
        await asyncio.sleep(0.2)
        (d / "n.txt").rename(d / "m.txt")
        (d / "m.txt").unlink()
        for _ in range(50):
            if {"add", "delete"} <= {e.data["action"] for e in events}:
                break
            await asyncio.sleep(0.05)
        actions = {e.data["action"] for e in events}
        assert {"add", "delete"} <= actions
        sample = events[0].data
        assert {"id", "dir", "filename", "timestamp", "action"} <= set(sample)
        assert sample["id"] == wid
        assert await c.filesystem.remove_watcher(wid) == wid
        assert await c.filesystem.get_watchers() == []
        with pytest.raises(NativeError) as ei:
            await c.filesystem.remove_watcher(wid)
        assert ei.value.code == "NE_FS_NOWATID"


@pytest.mark.covers(
    "filesystem.openFile",
    "filesystem.updateOpenedFile",
    "filesystem.getOpenedFiles",
    "filesystem.getOpenedFileInfo",
)
async def test_filesystem_file_streams(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        data = b"\x00binary\xff" * 100 + "ž".encode()
        (rt.root / "s.bin").write_bytes(data)
        (rt.root / "s.txt").write_text("text stream ✓")
        chunks: list[Event] = []
        c.events.on("openedFile", chunks.append)
        fid = await c.filesystem.open_file(rt.root / "s.bin")
        assert fid in await c.filesystem.get_opened_files()
        await c.filesystem.update_opened_file(fid, "readAllBinary", 64)
        for _ in range(50):
            if any(e.data["action"] == "end" for e in chunks):
                break
            await asyncio.sleep(0.02)
        got = b"".join(e.data["data"] for e in chunks if e.data["action"] == "dataBinary")
        assert got == data
        assert all(
            isinstance(e.data["data"], bytes) for e in chunks if e.data["action"] == "dataBinary"
        )
        info = await c.filesystem.get_opened_file_info(fid)
        assert info["eof"] is True and info["id"] == fid
        await c.filesystem.update_opened_file(fid, "seek", 0)
        chunks.clear()
        await c.filesystem.update_opened_file(fid, "readBinary", 8)
        await asyncio.sleep(0.2)
        assert [e.data["data"] for e in chunks if e.data["action"] == "dataBinary"] == [data[:8]]
        await c.filesystem.update_opened_file(fid, "close")
        assert fid not in await c.filesystem.get_opened_files()
        with pytest.raises(NativeError) as ei:
            await c.filesystem.get_opened_file_info(fid)
        assert ei.value.code == "NE_FS_UNLTFOP"
        tid = await c.filesystem.open_file(rt.root / "s.txt")
        chunks.clear()
        await c.filesystem.update_opened_file(tid, "readAll")
        await asyncio.sleep(0.2)
        assert "".join(e.data["data"] for e in chunks if e.data["action"] == "data") == (
            "text stream ✓"
        )
        await c.filesystem.update_opened_file(tid, "close")


async def test_filesystem_scope_enforced_for_backend(sandbox: native.Sandbox) -> None:
    cfg = native.default_config("browser", filesystemScopes={"${NL_PATH}/allowed": "read-write"})
    cfg["modes"] = {}
    async with connected(
        sandbox, mode="browser", config=cfg, extra_files={"allowed/x.txt": "ok"}
    ) as (rt, c):
        assert await c.filesystem.read_file(rt.root / "allowed" / "x.txt") == "ok"
        with pytest.raises(NativeError) as ei:
            await c.filesystem.read_directory(rt.root)
        assert ei.value.code == "NE_FS_SCOPERR"


# ====================================================================== os
def _running(pid: int) -> bool:
    """``pid`` exists and is not a zombie (exited but not yet reaped)."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (OSError, IndexError):
        return False
    return state != "Z"


def _expected_locale(env: dict[str, str]) -> dict[str, str]:
    """Mirror of upstream os::getLocaleInfo on Linux (api/os/os.cpp:289-326, 91-115)."""
    name = env.get("LC_ALL") or env.get("LC_MESSAGES") or env.get("LANG")
    if name is None:
        name = "C"  # setlocale(LC_ALL, nullptr) in a process that never set a locale
    name = name.split(".", 1)[0].split("@", 1)[0].replace("_", "-")
    parts = name.split("-")
    return {
        "locale": name,
        "language": parts[0] if name else "",
        "region": parts[-1] if len(parts) > 1 else "",
    }


@pytest.mark.covers(
    "os.execCommand", "os.spawnProcess", "os.updateSpawnedProcess", "os.getSpawnedProcesses"
)
async def test_os_processes(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        r = await c.os.exec_command("cat; echo err >&2; exit 4", stdin="piped ✓")
        assert r["stdOut"] == "piped ✓" and r["stdErr"] == "err\n" and r["exitCode"] == 4
        r2 = await c.os.exec_command(
            "pwd; echo $NEU_X", cwd=rt.root / "resources", envs={"NEU_X": "y"}
        )
        assert r2["stdOut"] == f"{rt.root / 'resources'}\ny\n"
        bg = await c.os.exec_command("sleep 2", background=True)
        assert bg["pid"] > 0
        # The pid is a live process the runtime started (sandbox environment),
        # running in the background, which then exits on its own.
        assert _running(bg["pid"]), bg
        environ = Path(f"/proc/{bg['pid']}/environ").read_bytes().split(b"\0")
        assert f"HOME={sandbox.home}".encode() in environ
        for _ in range(200):
            if not _running(bg["pid"]):
                break
            await asyncio.sleep(0.05)
        assert not _running(bg["pid"]), "background command did not finish"
        events: list[Event] = []
        c.events.on("spawnedProcess", events.append)
        proc = await c.os.spawn_process("cat; exit 3", cwd=rt.root)
        assert proc in await c.os.get_spawned_processes()
        await c.os.update_spawned_process(proc["id"], "stdIn", "hello\n")
        await c.os.update_spawned_process(proc["id"], "stdInEnd")
        for _ in range(100):
            if any(e.data["action"] == "exit" for e in events):
                break
            await asyncio.sleep(0.02)
        mine = [e.data for e in events if e.data["id"] == proc["id"]]
        assert "".join(d["data"] for d in mine if d["action"] == "stdOut") == "hello\n"
        assert [d["data"] for d in mine if d["action"] == "exit"] == [3]
        # updateSpawnedProcess(exit) kills the shell; exec makes sleep the shell itself
        long = await c.os.spawn_process("exec sleep 30")
        # Upstream signals the child's process group (SIGINT to -pid); the child
        # creates that group after fork, so an immediate exit can be lost.
        for _ in range(100):
            try:
                if os.getpgid(long["pid"]) == long["pid"]:
                    break
            except ProcessLookupError:
                pass
            await asyncio.sleep(0.01)
        await c.os.update_spawned_process(long["id"], "exit")
        for _ in range(100):
            if not any(p["id"] == long["id"] for p in await c.os.get_spawned_processes()):
                break
            await asyncio.sleep(0.05)
        assert all(p["id"] != long["id"] for p in await c.os.get_spawned_processes())
        with pytest.raises(NativeError) as ei:
            await c.os.update_spawned_process(9999, "exit")
        assert ei.value.code == "NE_OS_UNLTOUP"


@pytest.mark.covers("os.getEnv", "os.setEnv", "os.getEnvs", "os.getLocaleInfo", "os.getPath")
async def test_os_environment_and_paths(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (_, c):
        assert await c.os.get_env("HOME") == str(sandbox.home)
        assert await c.os.get_env("NEU_NOT_SET") == ""
        await c.os.set_env("NEU_SET_BY_TEST", "v ✓")
        assert await c.os.get_env("NEU_SET_BY_TEST") == "v ✓"
        envs = await c.os.get_envs()
        assert envs["NEU_SET_BY_TEST"] == "v ✓"
        assert await c.os.get_locale_info() == _expected_locale(sandbox.env())
        assert await c.os.get_path("data") == str(sandbox.home / ".local" / "share")
        # No TMP* variable in the sandbox: the C++ default, like tempfile's.
        assert await c.os.get_path("temp") == _python_tempdir(sandbox.env()) == "/tmp"
        with pytest.raises(NativeError) as ei:
            await c.os.get_path("nonsense")
        assert ei.value.code == "NE_OS_INVKNPT"
    # TMPDIR and the locale variables are honoured like Python's tempfile/locale.
    tmpdir = sandbox.home / "tmp dir ✓"
    tmpdir.mkdir(exist_ok=True)
    extra = {"TMPDIR": str(tmpdir), "LC_ALL": "", "LANG": "de_AT.UTF-8@euro"}
    async with native.runtime(sandbox, mode="browser", env_extra=extra) as rt:
        from neutralino.client import AsyncClient

        c2 = await AsyncClient.connect(rt.credentials())
        try:
            assert await c2.os.get_path("temp") == _python_tempdir(sandbox.env(extra))
            assert await c2.os.get_path("temp") == str(tmpdir)
            assert await c2.os.get_locale_info() == {
                "locale": "de-AT",
                "language": "de",
                "region": "AT",
            }
        finally:
            await c2.close()


def _python_tempdir(env: dict[str, str]) -> str:
    """tempfile.gettempdir() as a process with ``env`` would compute it."""
    return subprocess.run(
        [sys.executable, "-I", "-c", "import tempfile; print(tempfile.gettempdir())"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    ).stdout.strip()


@pytest.mark.covers(
    "os.showOpenDialog",
    "os.showFolderDialog",
    "os.showSaveDialog",
    "os.showMessageBox",
    "os.showNotification",
    "os.open",
)
async def test_os_desktop_helpers_fire_through_recording_stubs(sandbox: native.Sandbox) -> None:
    sandbox.clear_stub_log()
    async with connected(sandbox, mode="window") as (_, c):
        # Stubs print nothing here: "cancelled" dialogs. The next test checks output.
        assert (
            await c.os.show_open_dialog("Pick", filters=[{"name": "Text", "extensions": ["txt"]}])
            == []
        )
        assert await c.os.show_folder_dialog("Folder", default_path="/tmp") == ""
        assert await c.os.show_save_dialog("Save", force_overwrite=True) == ""
        # zenity printed no button label (stub): pfd reports OK
        assert await c.os.show_message_box("T", "Body", "YES_NO", "QUESTION") == "OK"
        await c.os.show_notification("Title ✓", "Body", "INFO")
        await c.os.open("https://example.invalid/never-opened")
        await asyncio.sleep(0.3)
        with pytest.raises(NativeError) as ei:
            await c.os.show_message_box("T", "B", "NOPE")
        assert ei.value.code == "NE_OS_INVMSGA"
        with pytest.raises(NativeError) as ei2:
            await c.os.show_notification("T", "B", "NOPE")
        assert ei2.value.code == "NE_OS_INVNOTA"
    calls = sandbox.stub_calls()
    programs = [call[0] for call in calls]
    # helper discovery runs `which`; the dialogs then execute our stub zenity
    assert programs.count("zenity") >= 5, calls
    joined = ["\x1f".join(call) for call in calls]
    assert any("--file-selection" in j and "Pick" in j for j in joined)
    assert any("--directory" in j for j in joined)
    assert any("--save" in j for j in joined)
    assert any("--question" in j or "Body" in j for j in joined)
    assert any("--notification" in j and "Title ✓" in j for j in joined)
    assert ["xdg-open", "https://example.invalid/never-opened"] in calls


async def test_os_open_dialog_returns_selected_paths(sandbox: native.Sandbox) -> None:
    sandbox.clear_stub_log()
    async with native.runtime(
        sandbox, mode="browser", env_extra={"NEU_STUB_OUT_zenity": "/picked/one.txt"}
    ) as rt:
        from neutralino.client import AsyncClient

        c = await AsyncClient.connect(rt.credentials())
        try:
            assert await c.os.show_open_dialog("Pick") == ["/picked/one.txt"]
            assert await c.os.show_save_dialog() == "/picked/one.txt"
            assert await c.os.show_folder_dialog() == "/picked/one.txt"
        finally:
            await c.close()
    async with native.runtime(
        sandbox, mode="browser", env_extra={"NEU_STUB_OUT_zenity": "Yes"}
    ) as rt:
        from neutralino.client import AsyncClient

        c = await AsyncClient.connect(rt.credentials())
        try:
            # zenity --switch prints the pressed extra button label
            assert await c.os.show_message_box("T", "B", "YES_NO") == "YES"
        finally:
            await c.close()


@pytest.mark.covers("os.trashItem")
async def test_os_trash_item_stays_in_sandbox(sandbox: native.Sandbox) -> None:
    # Same filesystem as the sandbox XDG_DATA_HOME -> home trash inside the sandbox.
    victim_dir = sandbox.home / "victims"
    victim_dir.mkdir(exist_ok=True)
    victim = victim_dir / "trash me.txt"
    victim.write_text("bye")
    shared_trash = Path(f"/tmp/.Trash-{os.getuid()}")
    existed_before = shared_trash.exists()
    async with connected(sandbox, mode="browser") as (_, c):
        await c.os.trash_item(victim)
    trash = sandbox.home / ".local" / "share" / "Trash"
    assert not victim.exists()
    trashed = [f for f in (trash / "files").iterdir() if f.name.startswith("trash me.txt")]
    assert len(trashed) == 1 and trashed[0].read_text() == "bye"
    infos = list((trash / "info").glob("trash me.txt*.trashinfo"))
    assert len(infos) == 1 and "victims/trash%20me.txt" in infos[0].read_text()
    assert shared_trash.exists() == existed_before


@pytest.mark.covers("os.setTray")
async def test_os_set_tray_contained(sandbox: native.Sandbox) -> None:
    # Upstream tray_init only needs GTK and a dlopen-able appindicator library
    # (lib/tray/tray.h:78-156); without one it must fail explicitly. The
    # visible tray is a manual check (MC-TRAY): the verdict stays route-exercised.
    expect_ok = any(ctypes.util.find_library(n) for n in ("appindicator3", "ayatana-appindicator3"))
    async with connected(sandbox) as (_, c):
        call = c.os.set_tray(
            icon="/resources/icon.png", menu_items=[{"id": "a", "text": "A"}, {"text": "-"}]
        )
        if expect_ok:
            assert await call is None
        else:
            with pytest.raises(NativeError) as ei:
                await call
            assert ei.value.code == "NE_OS_TRAYIER"


# =============================================================== clipboard
@pytest.mark.covers(
    "clipboard.writeText",
    "clipboard.readText",
    "clipboard.getFormat",
    "clipboard.writeHTML",
    "clipboard.readHTML",
    "clipboard.clear",
    "clipboard.writeImage",
    "clipboard.readImage",
)
async def test_clipboard_contained_in_xvfb(sandbox: native.Sandbox) -> None:
    async with connected(sandbox) as (_, c):
        await c.clipboard.write_text("clip ✓ text")
        assert await c.clipboard.read_text() == "clip ✓ text"
        assert await c.clipboard.get_format() == "text"
        await c.clipboard.write_html("<b>bold</b>")
        assert "bold" in await c.clipboard.read_html()
        img = {
            "width": 2,
            "height": 1,
            "bpp": 32,
            "bpr": 8,
            "redMask": 0xFF0000,
            "greenMask": 0xFF00,
            "blueMask": 0xFF,
            "alphaMask": 0xFF000000,
            "redShift": 16,
            "greenShift": 8,
            "blueShift": 0,
            "alphaShift": 24,
            "data": bytes([0x10, 0x20, 0x30, 0xFF, 0x01, 0x02, 0x03, 0xFF]),
        }
        await c.clipboard.write_image(img)
        assert await c.clipboard.get_format() == "image"
        raw = await c.clipboard.read_image()
        assert raw is not None and raw["width"] == 2 and raw["height"] == 1
        rgba = await c.clipboard.read_image("rgba")
        assert rgba is not None and rgba["data"][:4] == bytes([0x30, 0x20, 0x10, 0xFF])
        await c.clipboard.clear()
        assert await c.clipboard.read_image() is None
        assert await c.clipboard.get_format() == "unknown"


# =============================================================== resources
@pytest.mark.covers(
    "resources.getFiles",
    "resources.getStats",
    "resources.readFile",
    "resources.readBinaryFile",
    "resources.extractFile",
    "resources.extractDirectory",
)
async def test_resources_directory_mode(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        files = await c.resources.get_files()
        assert "/resources/data/a.txt" in files
        st = await c.resources.get_stats("/resources/data/a.txt")
        assert st == {"size": len("resource ✓\n".encode()), "isFile": True, "isDirectory": False}
        assert await c.resources.read_file("/resources/data/a.txt") == "resource ✓\n"
        assert await c.resources.read_binary_file("/resources/data/sub/b.bin") == (
            b"\x00\x01\x02\xff"
        )
        out = rt.root / "out"
        out.mkdir()
        await c.resources.extract_file("/resources/data/a.txt", out / "a.txt")
        assert (out / "a.txt").read_text() == "resource ✓\n"
        await c.resources.extract_directory("/resources/data", out / "dir")
        assert (out / "dir" / "sub" / "b.bin").read_bytes() == b"\x00\x01\x02\xff"
        with pytest.raises(NativeError) as ei:
            await c.resources.read_file("/resources/missing.txt")
        assert ei.value.code in {"NE_RS_NOPATHE", "NE_FS_FILRDER"}


# ================================================================== server
@pytest.mark.covers("server.mount", "server.unmount", "server.getMounts")
async def test_server_mounts(sandbox: native.Sandbox) -> None:
    async with connected(sandbox, mode="browser") as (rt, c):
        target = rt.root / "mounted"
        target.mkdir()
        (target / "hello.txt").write_text("from mount")
        await c.server.mount("/files", target)
        assert await c.server.get_mounts() == {"/files": str(target)}
        url = f"http://127.0.0.1:{rt.auth['nlPort']}/files/hello.txt"
        body = await asyncio.to_thread(lambda: urllib.request.urlopen(url, timeout=5).read())
        assert body == b"from mount"
        with pytest.raises(NativeError) as ei:
            await c.server.mount("/files", target)
        assert ei.value.code == "NE_SR_MPINUSE"
        await c.server.unmount("/files")
        assert await c.server.get_mounts() == {}
        with pytest.raises(NativeError) as ei2:
            await c.server.unmount("/files")
        assert ei2.value.code == "NE_SR_NOMTPTH"


# ===================================================================== net
@pytest.mark.covers(
    "net.request",
    "net.get",
    "net.post",
    "net.put",
    "net.patch",
    "net.delete",
    "net.head",
    "net.options",
)
async def test_net_against_loopback(sandbox: native.Sandbox) -> None:
    with loopback_server(dynamic=echo_route) as srv:
        async with connected(sandbox, mode="browser") as (_, c):
            r = await c.net.get(
                srv.url("/echo/a"),
                params={"q": "1"},
                headers={"X-Test": "hdr"},
                auth={"username": "u", "password": "p"},
            )
            assert r["status"] == 201 and r["cookies"] == "a=b"
            echoed = json.loads(r["body"])
            assert echoed["method"] == "GET" and echoed["path"] == "/echo/a?q=1"
            assert echoed["x"] == "hdr" and echoed["auth"] == basic("u", "p")
            assert set(r) == {
                "status",
                "statusText",
                "body",
                "headers",
                "cookies",
                "contentType",
                "location",
                "version",
            }
            for verb in ("post", "put", "patch", "delete"):
                r = await getattr(c.net, verb)(
                    srv.url("/echo"), body='{"a":1}', content_type="application/json"
                )
                e = json.loads(r["body"])
                assert e["method"] == verb.upper() and e["body"] == '{"a":1}'
            assert (await c.net.head(srv.url("/echo/h")))["status"] == 201
            assert (srv.requests[-1]["method"], srv.requests[-1]["path"]) == ("HEAD", "/echo/h")
            assert (await c.net.options(srv.url("/echo/o")))["status"] == 201
            assert (srv.requests[-1]["method"], srv.requests[-1]["path"]) == ("OPTIONS", "/echo/o")
            r = await c.net.request(srv.url("/echo"), "post", body="raw")
            assert json.loads(r["body"])["method"] == "POST"
        port = srv.port
    async with connected(sandbox, mode="browser") as (_, c):
        with pytest.raises(NativeError) as ei:
            await c.net.get(f"http://127.0.0.1:{port}/gone", timeout_ms=1000)
        assert ei.value.code == "NE_NW_HTTPERR"


# ================================================================= updater
@pytest.mark.covers("updater.checkForUpdates", "updater.install")
async def test_updater_with_loopback_manifest(sandbox: native.Sandbox) -> None:
    # The updater verifies the packed config, so the download must be a real
    # bundle (the download size is not what this test is about).
    blob = sdk_bundle_bytes()
    with loopback_server() as srv:
        srv.routes["/resources.neu"] = Route(200, blob)
        srv.routes["/manifest.json"] = Route(
            200,
            json.dumps(
                {
                    "applicationId": "org.neutralinopython.tests",
                    "version": "2.0.0",
                    "resourcesURL": srv.url("/resources.neu"),
                    "resourcesSHA256": hashlib.sha256(blob).hexdigest(),
                }
            ).encode(),
        )
        srv.routes["/wrong.json"] = Route(
            200,
            json.dumps(
                {"applicationId": "other.app", "version": "2", "resourcesURL": "x"}
            ).encode(),
        )
        # The packed config must list the host's own backend id (ADR-015).
        cfg = native.default_config("browser", extensions=[{"id": BUNDLE_EXTENSION_ID}])
        async with connected(
            sandbox, mode="browser", config=cfg, extension_id=BUNDLE_EXTENSION_ID
        ) as (rt, c):
            with pytest.raises(NativeError) as ei:
                await c.updater.check_for_updates(srv.url("/wrong.json"))
            assert ei.value.code == "NE_UP_CUPDMER"
            with pytest.raises(NativeError) as ei2:
                await c.updater.check_for_updates(srv.url("/nothing.json"))
            assert ei2.value.code == "NE_UP_CUPDERR"
            m = await c.updater.check_for_updates(srv.url("/manifest.json"))
            assert m["version"] == "2.0.0"
            await c.updater.install(app_path=rt.root)
            assert (rt.root / "resources.neu").read_bytes() == blob


def test_png_helper() -> None:
    assert tiny_png()[:4] == b"\x89PNG"

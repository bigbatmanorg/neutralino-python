"""Packed resources.neu (bundle mode) against the real runtime (T13, spec 04/07).

The bundle is a genuine archive packed by the pinned official ``neu`` from the
local npm cache, strictly offline (tests.support.apps.build_bundle); the SDK
and these tests never write the archive format. Without npx or the cached
package the tests skip with a BLOCKED reason.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import shutil
from pathlib import Path

import pytest

from neutralino import AsyncApplication
from neutralino.client import AsyncClient
from neutralino.errors import NativeError, UnsupportedError
from tests.support import native
from tests.support.apps import build_bundle
from tests.support.http import Route, loopback_server

pytestmark = pytest.mark.native

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>bundle page</title>
<script src="/neutralino.js"></script></head><body>bundled
<script>
Neutralino.init();
Neutralino.events.on('ready', () =>
  Neutralino.events.broadcast('bundlePageLoaded', {title: document.title, mode: NL_RESMODE}));
</script></body></html>"""


def _project(where: Path, mode: str) -> Path:
    cfg = native.default_config(mode)
    native.write_app(
        where,
        cfg,
        PAGE,
        {
            "resources/data/a.txt": "bundled ✓\n",
            "resources/data/sub/b.bin": b"\x00\x01\x02\xff",
        },
    )
    shutil.rmtree(where / ".tmp")
    return where


@pytest.mark.covers(
    "resources.getFiles",
    "resources.getStats",
    "resources.readFile",
    "resources.readBinaryFile",
    "resources.extractFile",
    "resources.extractDirectory",
)
async def test_resources_bundle_mode(sandbox: native.Sandbox, tmp_path: Path) -> None:
    bundle = build_bundle(_project(tmp_path / "project", "browser"))
    root = native.make_root()
    try:
        # Only the bundle on disk: no neutralino.config.json, no resources/ dir.
        shutil.copy(bundle, root / "resources.neu")
        (root / ".tmp").mkdir(mode=0o700)
        rt = await asyncio.to_thread(native.launch, root, sandbox, args=["--res-mode=bundle"])
        try:
            c = await AsyncClient.connect(rt.credentials(), window_ready=True)
            try:
                assert not (root / "resources").exists()
                files = await c.resources.get_files()
                assert "/resources/data/a.txt" in files
                assert "/neutralino.config.json" in files
                st = await c.resources.get_stats("/resources/data/a.txt")
                assert st == {
                    "size": len("bundled ✓\n".encode()),
                    "isFile": True,
                    "isDirectory": False,
                }
                assert (await c.resources.get_stats("/resources/data"))["isDirectory"] is True
                assert await c.resources.read_file("/resources/data/a.txt") == "bundled ✓\n"
                assert await c.resources.read_binary_file("/resources/data/sub/b.bin") == (
                    b"\x00\x01\x02\xff"
                )
                out = root / "out"
                out.mkdir()
                await c.resources.extract_file("/resources/data/a.txt", out / "a.txt")
                assert (out / "a.txt").read_text() == "bundled ✓\n"
                await c.resources.extract_directory("/resources/data", out / "dir")
                assert (out / "dir" / "sub" / "b.bin").read_bytes() == b"\x00\x01\x02\xff"
                with pytest.raises(NativeError) as ei:
                    await c.resources.read_file("/resources/missing.txt")
                assert ei.value.code == "NE_RS_NOPATHE"
            finally:
                await c.close()
        finally:
            await asyncio.to_thread(rt.stop)
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.mark.covers("updater.checkForUpdates", "updater.install")
async def test_application_with_packed_bundle_loads_page_and_updates_it(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Application(resources="build/app.neu"): the page loads from the bundle and
    updater.install() without app_path replaces build/app.neu itself.

    In bundle mode the pinned runtime reads neutralino.config.json from inside
    the bundle (resources::init before settings::init), not the SDK's staged
    instance config, so the bundle's config must already enable extensions and
    auth export and list the backend's extension id (passed as extension_id=).
    """
    bundle = build_bundle(_project(tmp_path / "project", "window"))
    app_neu = tmp_path / "build" / "app.neu"
    app_neu.parent.mkdir()
    shutil.copy(bundle, app_neu)
    # A genuine bundle (the updater checks the packed config) padded past several
    # write chunks; trailing bytes lie outside every packed file.
    new_bundle = bundle.read_bytes() + b"updated \x00\xff" * 70_000
    with loopback_server() as srv:
        srv.routes["/r.neu"] = Route(200, new_bundle)
        srv.routes["/manifest.json"] = Route(
            200,
            json.dumps(
                {
                    # The id in the bundle's config, not the SDK's staged default.
                    "applicationId": "org.neutralinopython.tests",
                    "version": "2.0.0",
                    "resourcesURL": srv.url("/r.neu"),
                    "resourcesSHA256": hashlib.sha256(new_bundle).hexdigest(),
                }
            ).encode(),
        )
        app = AsyncApplication(
            app_neu, runtime=runtime_bin, env=sandbox.env(), extension_id=native.EXT_ID
        )
        await app.start()
        try:
            ev = await app.events.wait_for("bundlePageLoaded", timeout=20)
            assert ev.data == {"title": "bundle page", "mode": "bundle"}
            assert await app.client.resources.read_file("/resources/data/a.txt") == "bundled ✓\n"
            m = await app.client.updater.check_for_updates(srv.url("/manifest.json"))
            assert m["version"] == "2.0.0"
            await app.client.updater.install()
            assert app_neu.read_bytes() == new_bundle
            assert sorted(p.name for p in app_neu.parent.iterdir()) == ["app.neu"]
            assert not (tmp_path / "build" / "resources.neu").exists()
        finally:
            await app.shutdown()


@pytest.mark.covers("updater.checkForUpdates")
async def test_directory_app_updater_needs_no_get_config_and_refuses_install(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Directory mode: the app id comes from the SDK's own config (app.getConfig is
    blocked here), and install() explains why there is no bundle to replace."""
    fe = tmp_path / "frontend"
    fe.mkdir()
    (fe / "index.html").write_text("<!doctype html><title>dir</title>")
    with loopback_server() as srv:
        srv.routes["/manifest.json"] = Route(
            200,
            json.dumps(
                {
                    "applicationId": "org.np.dirupd",
                    "version": "3",
                    "resourcesURL": srv.url("/r.neu"),
                }
            ).encode(),
        )
        app = AsyncApplication(
            fe,
            mode="browser",
            runtime=runtime_bin,
            env=sandbox.env(),
            config={"applicationId": "org.np.dirupd", "nativeBlockList": ["app.getConfig"]},
        )
        await app.start()
        try:
            with pytest.raises(NativeError) as ei:
                await app.client.app.get_config()
            assert ei.value.code == "NE_RT_NATPRME"
            m = await app.client.updater.check_for_updates(srv.url("/manifest.json"))
            assert m["version"] == "3"
            with pytest.raises(UnsupportedError, match="resources directory"):
                await app.client.updater.install()
        finally:
            await app.shutdown()


def _sdk_bundle_project(where: Path) -> Path:
    """A project whose packed config is what `neutralino build --bundle` writes."""
    from neutralino.config import bundle_config

    base = native.default_config("window")
    base.pop("extensions")
    # The page reports back with events.broadcast; the packed list is least privilege.
    packed = bundle_config(base, native_allow_list=["events.broadcast", "window.getTitle"])
    native.write_app(where, packed, PAGE, {"resources/data/a.txt": "bundled ✓\n"})
    shutil.rmtree(where / ".tmp")
    return where


async def test_bundle_with_sdk_config_needs_no_extension_id_and_opens_windows(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """ADR-015: the default backend id matches the id `build --bundle` packs;
    managed windows of a bundled app reuse it, each in its own runtime."""
    from neutralino.config import BUNDLE_EXTENSION_ID

    bundle = build_bundle(_sdk_bundle_project(tmp_path / "project"))
    app = AsyncApplication(bundle, runtime=runtime_bin, env=sandbox.env())
    await app.start()
    try:
        assert app.bundle_mode and app.extension_id == BUNDLE_EXTENSION_ID
        ev = await app.events.wait_for("bundlePageLoaded", timeout=20)
        assert ev.data["mode"] == "bundle"
        win = await app.windows.create("/", title="second")
        try:
            assert win.client.extension_id == BUNDLE_EXTENSION_ID
            # A03: window options reach a bundled runtime as --window-* flags.
            assert await win.window.get_title() == "second"
            assert win.process.pid != (app.process.pid if app.process else None)
            ev2 = await win.events.wait_for("bundlePageLoaded", timeout=20)
            assert ev2.data["mode"] == "bundle"
        finally:
            await win.close()
    finally:
        await app.shutdown()


async def test_bundle_without_sdk_config_fails_with_an_actionable_error(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    from neutralino import StartupError

    bundle = build_bundle(_project(tmp_path / "project", "browser"))  # lists another id
    app = AsyncApplication(bundle, runtime=runtime_bin, env=sandbox.env())
    with pytest.raises(StartupError, match="bundle mode") as ei:
        await app.start()
    assert "neutralino build --bundle" in str(ei.value)
    # Independent audit A03: refused from the bundled config, before any launch.
    assert app.process is None

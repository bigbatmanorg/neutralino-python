"""UpdateManager: check, download (resume, limits, checksum), stage, prune, background (P07.04/05)."""

from __future__ import annotations

import hashlib
import json
import logging
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from neutralino import AppState
from neutralino.updates import (
    InstallPaths,
    IntegrityError,
    LockedError,
    NetworkError,
    UnsafeArchiveError,
    UpdateManager,
    UpdateStatus,
    WrongApplicationError,
    WrongPlatformError,
    start_background_checks,
)
from neutralino.updates._layout import FileLock, Layout, Pointer, resolve_launch, set_initial
from tests.support.release_server import FakeServer, Route
from tests.unit.updates.conftest import (
    config_for,
    install_version,
    make_tar,
    manifest_doc,
    publish,
    release_archive,
    release_files,
)


def manager(tmp_path: Path, url: str, *, version: str = "1.0.0", **updates: Any) -> UpdateManager:
    root = tmp_path / "data" / "install"
    if not (root / "versions" / version).exists():
        install_version(root, version)
        set_initial(Layout(root), version)
    return UpdateManager(
        config_for(url, version=version, **updates),
        InstallPaths(root, tmp_path / "cache"),
        platform="linux-x86_64",
        env={},
    )


def test_disabled_does_nothing(tmp_path: Path) -> None:
    m = UpdateManager(config_for(None), InstallPaths(tmp_path / "i"), env={})
    assert m.check().status is UpdateStatus.DISABLED
    assert start_background_checks(None, m) is None
    assert not (tmp_path / "i").exists()


def test_check_statuses(tmp_path: Path, server: FakeServer) -> None:
    url = publish(server, "1.0.0")
    assert manager(tmp_path, url).check().status is UpdateStatus.NO_UPDATE
    url = publish(server, "0.9.0")
    r = manager(tmp_path, url).check()
    assert r.status is UpdateStatus.NO_UPDATE and "never downgrading" in r.detail
    url = publish(server, "1.1.0-rc.1")
    r = manager(tmp_path, url).check()
    assert r.status is UpdateStatus.NO_UPDATE and "prerelease" in r.detail
    assert manager(tmp_path, url, channel="prerelease").check().available
    url = publish(server, "1.1.0")
    r = manager(tmp_path, url).check()
    assert r.available and r.latest_version == "1.1.0" and "available" in r.message


def test_check_wrong_platform_and_app(tmp_path: Path, server: FakeServer) -> None:
    url = publish(server, "1.1.0", platform="windows-x86_64", name="x-1.1.0.zip")
    with pytest.raises(WrongPlatformError):
        manager(tmp_path, url).check()
    url = publish(server, "1.2.0", app_id="org.other.app")
    with pytest.raises(WrongApplicationError):
        manager(tmp_path, url).check()
    r = manager(tmp_path, url).check_quietly()
    assert r.status is UpdateStatus.ERROR and isinstance(r.error, WrongApplicationError)
    assert "update check failed" in r.message


def test_offline_manual_check_is_actionable(tmp_path: Path) -> None:
    with FakeServer() as s:
        url = f"{s.url}/rel/manifest.json"
    with pytest.raises(NetworkError, match="check the network"):
        manager(tmp_path, url).check()


def test_stage_then_activate_then_confirm(tmp_path: Path, server: FakeServer) -> None:
    url = publish(server, "1.1.0")
    m = manager(tmp_path, url)
    r = m.download_and_stage()
    assert r.status is UpdateStatus.STAGED and m.pending_restart and m.staged_version == "1.1.0"
    lay = m.layout
    assert (lay.versions / "1.1.0" / "boot.py").is_file()
    assert lay.read_pointer() == Pointer(current="1.0.0", pending="1.1.0")
    assert not list(lay.staging.iterdir()) or all(
        p.name.startswith(".") for p in lay.staging.iterdir()
    )
    assert m.check().status is UpdateStatus.STAGED  # already staged: no second download
    assert resolve_launch(lay) == "1.1.0"
    new = UpdateManager(config_for(url, version="1.1.0"), m.paths, platform="linux-x86_64",
                        env={"NEUTRALINO_UPDATE_VERSION": "1.1.0"})  # fmt: skip
    assert not new.pending_restart
    assert new.confirm_healthy()
    assert lay.read_pointer() == Pointer(current="1.1.0", previous="1.0.0")


def test_prompt_activation_waits_for_consent(tmp_path: Path, server: FakeServer) -> None:
    m = manager(tmp_path, publish(server, "1.1.0"), activation="prompt")
    m.download_and_stage()
    assert not m.pending_restart and m.staged_version == "1.1.0"
    assert resolve_launch(m.layout) == "1.0.0"  # not activated without consent
    assert m.activate_staged() and m.pending_restart
    assert resolve_launch(m.layout) == "1.1.0"
    assert not m.activate_staged()


def test_checksum_mismatch_stages_nothing(tmp_path: Path, server: FakeServer) -> None:
    archive = release_archive("1.1.0")
    url = publish(server, "1.1.0", archive, sha256=hashlib.sha256(b"other").hexdigest())
    m = manager(tmp_path, url)
    with pytest.raises(IntegrityError, match="SHA-256"):
        m.download_and_stage()
    assert not (m.layout.versions / "1.1.0").exists()
    assert not [p for p in m.layout.staging.iterdir() if not p.name.startswith(".")]
    assert m.layout.read_pointer().pending is None


def test_asset_larger_than_manifest(tmp_path: Path, server: FakeServer) -> None:
    archive = release_archive("1.1.0")
    url = publish(server, "1.1.0", archive, size=len(archive) - 10)
    with pytest.raises(IntegrityError, match="larger"):
        manager(tmp_path, url).download_and_stage()


def test_interrupted_download_resumes(tmp_path: Path, server: FakeServer) -> None:
    archive = make_tar({**release_files("1.1.0"), "app/blob.bin": bytes(range(256)) * 2000})
    url = publish(server, "1.1.0", archive)
    name = next(p for p in server.routes if p.endswith(".tar.gz"))
    server.routes[name].truncate_at = len(archive) // 2
    m = manager(tmp_path, url)
    with pytest.raises(NetworkError, match="resumes"):
        m.download_and_stage()
    parts = list(m.layout.staging.glob("*.part"))
    have = parts[0].stat().st_size
    assert len(parts) == 1 and 0 < have < len(archive)
    server.routes[name].truncate_at = None
    assert m.download_and_stage().status is UpdateStatus.STAGED
    ranged = [
        r.headers["range"] for r in server.requests if r.path == name and "range" in r.headers
    ]
    assert ranged == [f"bytes={have}-"]
    assert (m.layout.versions / "1.1.0" / "app" / "blob.bin").stat().st_size == 512000


def test_resume_without_range_support_restarts(tmp_path: Path, server: FakeServer) -> None:
    archive = release_archive("1.1.0")
    url = publish(server, "1.1.0", archive)
    name = next(p for p in server.routes if p.endswith(".tar.gz"))
    server.routes[name].ranges = False
    m = manager(tmp_path, url)
    m.layout.ensure()
    sha = hashlib.sha256(archive).hexdigest()
    (m.layout.staging / f"{sha}.tar.gz.part").write_bytes(b"garbage-prefix")
    assert m.download_and_stage().status is UpdateStatus.STAGED


def _rfc7233_asset(server: FakeServer, archive: bytes) -> str:
    """Make the asset route answer like real hosts: 206, and 416 past the end."""
    name = next(p for p in server.routes if p.endswith(".tar.gz"))

    def handler(h: Any) -> None:
        rng = h.headers.get("Range")
        if not rng:
            h.send(200, archive)
            return
        start = int(rng[len("bytes=") : -1])
        if start >= len(archive):
            h.send(416, b"", {"Content-Range": f"bytes */{len(archive)}"})
            return
        h.send(
            206,
            archive[start:],
            {"Content-Range": f"bytes {start}-{len(archive) - 1}/{len(archive)}"},
        )

    server.handle(name, handler)
    return name


def test_complete_part_is_promoted_without_a_request(tmp_path: Path, server: FakeServer) -> None:
    """P11-A05: the app exited between fsync and rename of the last byte."""
    archive = release_archive("1.1.0")
    url = publish(server, "1.1.0", archive)
    name = _rfc7233_asset(server, archive)
    m = manager(tmp_path, url)
    m.layout.ensure()
    sha = hashlib.sha256(archive).hexdigest()
    (m.layout.staging / f"{sha}.tar.gz.part").write_bytes(archive)
    assert m.download_and_stage().status is UpdateStatus.STAGED
    assert not [r for r in server.requests if r.path == name]


def test_complete_part_with_wrong_hash_restarts(tmp_path: Path, server: FakeServer) -> None:
    archive = release_archive("1.1.0")
    url = publish(server, "1.1.0", archive)
    _rfc7233_asset(server, archive)
    m = manager(tmp_path, url)
    m.layout.ensure()
    sha = hashlib.sha256(archive).hexdigest()
    (m.layout.staging / f"{sha}.tar.gz.part").write_bytes(b"x" * len(archive))
    assert m.download_and_stage().status is UpdateStatus.STAGED


def test_416_on_a_partial_part_restarts_from_zero(tmp_path: Path, server: FakeServer) -> None:
    """A host that rejects the range (416) must not wedge the updater."""
    archive = release_archive("1.1.0")
    url = publish(server, "1.1.0", archive)
    name = next(p for p in server.routes if p.endswith(".tar.gz"))

    def handler(h: Any) -> None:
        if h.headers.get("Range"):
            h.send(416, b"", {"Content-Range": f"bytes */{len(archive)}"})
        else:
            h.send(200, archive)

    server.handle(name, handler)
    m = manager(tmp_path, url)
    m.layout.ensure()
    sha = hashlib.sha256(archive).hexdigest()
    (m.layout.staging / f"{sha}.tar.gz.part").write_bytes(archive[:100])
    assert m.download_and_stage().status is UpdateStatus.STAGED
    sent = [r.headers.get("range") for r in server.requests if r.path == name]
    assert sent == ["bytes=100-", None]


def test_unsafe_archive_not_staged(tmp_path: Path, server: FakeServer) -> None:
    evil = make_tar({**release_files("1.1.0"), "../../escape": b"x"})
    m = manager(tmp_path, publish(server, "1.1.0", evil))
    with pytest.raises(UnsafeArchiveError):
        m.download_and_stage()
    assert not (m.layout.versions / "1.1.0").exists() and not (tmp_path / "escape").exists()
    assert m.layout.read_pointer().pending is None


def test_archive_of_another_app_or_version_refused(tmp_path: Path, server: FakeServer) -> None:
    other = release_archive("1.1.0", app_id="org.other.app")
    with pytest.raises(WrongApplicationError):
        manager(tmp_path, publish(server, "1.1.0", other)).download_and_stage()
    mismatch = release_archive("1.2.0")
    with pytest.raises(Exception, match="version differs"):
        manager(tmp_path, publish(server, "1.1.0", mismatch)).download_and_stage()


def test_quarantined_version_skipped(tmp_path: Path, server: FakeServer) -> None:
    m = manager(tmp_path, publish(server, "1.1.0"))
    m.layout.write_pointer(Pointer(current="1.0.0", quarantined=["1.1.0"]))
    r = m.check()
    assert r.status is UpdateStatus.QUARANTINED and "failed to start" in r.message
    assert m.download_and_stage(r).status is UpdateStatus.QUARANTINED


def test_concurrent_download_locked(tmp_path: Path, server: FakeServer) -> None:
    m = manager(tmp_path, publish(server, "1.1.0"))
    m.layout.ensure()
    other = FileLock(m.layout.staging / ".download.lock")
    assert other.acquire(timeout=0)
    try:
        with pytest.raises(LockedError):
            m.download_and_stage()
    finally:
        other.release()


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="asserts the Linux XDG layout; Windows: %APPDATA%, macOS: ~/Library",
)
def test_prune_keeps_current_previous_pending_and_data(tmp_path: Path) -> None:
    data_home = tmp_path / "xdg-data"
    env = {"HOME": str(tmp_path), "XDG_DATA_HOME": str(data_home),
           "XDG_CACHE_HOME": str(tmp_path / "xdg-cache")}  # fmt: skip
    paths = InstallPaths.for_app("org.example.inventory", env=env)
    assert paths.root == data_home / "org.example.inventory"
    user_file = data_home / "org.example.inventory" / "inventory.db"
    user_file.parent.mkdir(parents=True)
    user_file.write_bytes(b"precious")
    for v in ("0.8.0", "0.9.0", "1.0.0", "1.1.0", "1.2.0"):
        install_version(paths.root, v)
    m = UpdateManager(config_for("https://example.org/m.json"), paths, env=env)
    m.layout.write_pointer(Pointer(current="1.0.0", previous="0.9.0", pending="1.2.0"))
    assert sorted(m.prune()) == ["0.8.0", "1.1.0"]
    assert sorted(p.name for p in m.layout.versions.iterdir()) == ["0.9.0", "1.0.0", "1.2.0"]
    assert user_file.read_bytes() == b"precious"
    m3 = UpdateManager(config_for("https://example.org/m.json", keep_versions=1), paths, env=env)
    m3.layout.write_pointer(Pointer(current="1.0.0", previous="0.9.0"))
    assert m3.prune() == ["0.9.0", "1.2.0"]


def test_launcher_root_from_environment(tmp_path: Path) -> None:
    env = {"HOME": str(tmp_path), "NEUTRALINO_UPDATE_ROOT": str(tmp_path / "elsewhere")}
    assert InstallPaths.for_app("a.b", env=env).root == tmp_path / "elsewhere"


# -------------------------------------------------------------- background


class FakeApp:
    def __init__(self) -> None:
        self.state = AppState.RUNNING


def test_background_check_stages_and_reports(tmp_path: Path, server: FakeServer) -> None:
    m = manager(tmp_path, publish(server, "1.1.0"))
    results: list[Any] = []
    done = threading.Event()

    def on_result(r: Any) -> None:
        results.append(r)
        done.set()

    checker = start_background_checks(
        FakeApp(), m, initial_delay=0, interval=0, on_result=on_result
    )
    assert checker is not None
    assert done.wait(30)
    checker.stop()
    assert results[0].status is UpdateStatus.STAGED and m.pending_restart
    assert not checker.running


def test_background_failure_is_silent(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    with FakeServer() as s:
        url = f"{s.url}/rel/manifest.json"  # nothing listens any more
    caplog.set_level(logging.DEBUG, logger="neutralino.updates")
    m = manager(tmp_path, url)
    checker = start_background_checks(None, m, initial_delay=0, interval=0)
    assert checker is not None
    checker.stop(timeout=30)
    assert checker.checks == 1 and checker.last_result is not None
    assert checker.last_result.status is UpdateStatus.ERROR
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert any("background update check failed" in r.getMessage() for r in caplog.records)
    loud = manager(tmp_path, url, silent_on_failure=False)
    caplog.clear()
    c2 = start_background_checks(None, loud, initial_delay=0, interval=0)
    assert c2 is not None
    c2.stop(timeout=30)
    assert [r.levelno for r in caplog.records if "failed" in r.getMessage()] == [logging.WARNING]


def test_background_stops_with_app_and_on_stop(tmp_path: Path, server: FakeServer) -> None:
    m = manager(tmp_path, publish(server, "1.0.0"))
    app = FakeApp()
    checker = start_background_checks(app, m, initial_delay=0, interval=3600, poll=0.05)
    assert checker is not None
    deadline = time.monotonic() + 30
    while checker.checks == 0 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert checker.checks == 1
    app.state = AppState.STOPPED
    t0 = time.monotonic()
    while checker.running and time.monotonic() - t0 < 5:
        time.sleep(0.02)
    assert not checker.running
    c2 = start_background_checks(FakeApp(), m, initial_delay=3600, poll=0.05)
    assert c2 is not None
    c2.stop()
    assert not c2.running and c2.checks == 0


def test_background_config_gates(tmp_path: Path) -> None:
    url = "https://example.org/m.json"
    assert start_background_checks(None, manager(tmp_path, url, check_interval_hours=0,
                                                 check_on_startup=False)) is None  # fmt: skip


def test_from_environment_reads_app_toml(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "app.toml").write_text(
        '[app]\nid = "a.b"\nname = "A"\nversion = "2.0.0"\n'
        '[updates]\nprovider = "url"\nurl = "https://example.org/m.json"\n'
    )
    monkeypatch.chdir(tmp_path)
    m = UpdateManager.from_environment(tmp_path / "app.toml", env={"HOME": str(tmp_path)})
    assert m.running_version == "2.0.0" and m.enabled
    monkeypatch.setattr("sys.argv", [str(tmp_path / "nowhere" / "app.py")])
    assert UpdateManager.from_environment(env={"HOME": str(tmp_path)}).config.app.id == "a.b"


def test_manifest_url_route_helper(server: FakeServer) -> None:
    # the helper used above serves exactly what the manifest names
    url = publish(server, "1.1.0")
    doc = json.loads(server.routes["/rel/manifest.json"].body)
    assert url.endswith("/rel/manifest.json") and isinstance(
        server.routes["/rel/manifest.json"], Route
    )
    assert doc == manifest_doc("1.1.0", release_archive("1.1.0"))

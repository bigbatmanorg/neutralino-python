"""The portable release installer (``install.sh``) on real POSIX shells (R5).

A fake release (``boot.py`` + the real ``_layout.py`` launcher) is served from
a loopback server; each test runs the rendered ``install.sh`` with ``sh``,
``dash`` and ``bash`` (where installed) against a private HOME and asserts the
files on disk. A running application / a concurrent installer is simulated by
holding the Python side's ``.launch.lock`` / ``install.lock`` from the test.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from neutralino.updates import _layout, load_config
from neutralino.updates._layout import Layout
from neutralino.updates.release import render_installer
from tests.support.release_server import FakeServer
from tests.support.update_apps import APP_ID, make_project
from tests.unit.updates.conftest import make_tar

pytestmark = pytest.mark.skipif(
    sys.platform != "linux" or shutil.which("curl") is None,
    reason="install.sh is the Linux installer and downloads with curl",
)

SHELLS = [s for s in ("sh", "dash", "bash") if shutil.which(s)]
FOREIGN = "#!/bin/sh\necho somebody else's tool\n"


@dataclass
class Rig:
    installer: Path
    env: dict[str, str]
    home: Path
    shell: str

    @property
    def root(self) -> Path:
        return self.home / ".local" / "share" / APP_ID

    @property
    def command(self) -> Path:
        return self.home / ".local" / "bin" / APP_ID

    @property
    def desktop(self) -> Path:
        return self.home / ".local" / "share" / "applications" / f"{APP_ID}.desktop"

    def run(self, *args: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
        return subprocess.run([self.shell, str(self.installer), *args], env=self.env,
                              capture_output=True, text=True, timeout=timeout)  # fmt: skip


def _publish(server: FakeServer, version: str) -> None:
    files: dict[str, bytes | None] = {
        "boot.py": b"print('boot')\n",
        "vendor/neutralino/updates/_layout.py": Path(_layout.__file__).read_bytes(),
    }
    archive = make_tar(files)
    name = f"{APP_ID}-{version}-linux-x86_64.tar.gz"
    sha = hashlib.sha256(archive).hexdigest()
    manifest = json.dumps({
        "schema_version": 1, "applicationId": APP_ID, "version": version,
        "assets": {"linux-x86_64": {"name": name, "url": name, "sha256": sha,
                                    "size": len(archive)}},
    }).encode()  # fmt: skip
    sums = f"{hashlib.sha256(manifest).hexdigest()}  manifest.json\n{sha}  {name}\n"
    server.add("/rel/manifest.json", manifest)
    server.add("/rel/SHA256SUMS", sums.encode())
    server.add(f"/rel/{name}", archive)


@pytest.fixture(params=SHELLS)
def rig(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Rig]:
    with FakeServer("release") as server:
        _publish(server, "1.0.0")
        project = make_project(tmp_path / "proj", "1.0.0", f"{server.url}/rel/manifest.json")
        installer = tmp_path / "install.sh"
        installer.write_text(render_installer(load_config(project / "app.toml")))
        bindir = tmp_path / "pybin"
        bindir.mkdir()
        (bindir / "python3").symlink_to(sys.executable)
        home = tmp_path / "home"
        home.mkdir()
        env = {"HOME": str(home), "PATH": f"{bindir}:/usr/bin:/bin", "LANG": "C.UTF-8",
               "NEUTRALINO_RELEASE_BASE": f"{server.url}/rel"}  # fmt: skip
        yield Rig(installer, env, home, request.param)


def _installed(rig: Rig) -> None:
    r = rig.run()
    assert r.returncode == 0, r.stderr + r.stdout
    assert Layout(rig.root).read_pointer().current == "1.0.0"


def test_install_and_uninstall_touch_only_their_own_files(rig: Rig) -> None:
    _installed(rig)
    assert (rig.root / "versions" / "1.0.0" / "boot.py").is_file()
    assert (rig.root / "launcher.py").read_bytes() == Path(_layout.__file__).read_bytes()
    assert _layout.LAUNCHER_MARKER in rig.command.read_text()
    assert f"{_layout.DESKTOP_MARKER}{APP_ID}" in rig.desktop.read_text()
    assert not list((rig.root / "staging").iterdir())
    # the installed command really starts the version through launcher.py
    started = subprocess.run([str(rig.command)], env=rig.env, capture_output=True, text=True,
                             timeout=60)  # fmt: skip
    assert started.returncode == 0 and started.stdout == "boot\n", started.stderr
    # unrelated files next to ours: user data, another app's command and menu entry
    (rig.root / "notes.db").write_text("user data")
    other_cmd = rig.command.with_name("other-tool")
    other_cmd.write_text(FOREIGN)
    other_desktop = rig.desktop.with_name("other.desktop")
    other_desktop.write_text("[Desktop Entry]\nName=Other\n")
    r = rig.run("--uninstall")
    assert r.returncode == 0, r.stderr
    assert os.listdir(rig.root) == ["notes.db"]
    assert not rig.command.exists() and not rig.desktop.exists()
    assert other_cmd.read_text() == FOREIGN and other_desktop.is_file()


def test_uninstall_keeps_launcher_files_it_did_not_write(rig: Rig, tmp_path: Path) -> None:
    _installed(rig)
    rig.command.unlink()
    rig.command.write_text(FOREIGN)  # the user replaced the command with their own script
    rig.desktop.write_text("[Desktop Entry]\nName=Hand made\n")
    r = rig.run("--uninstall")
    assert r.returncode == 0, r.stderr
    assert rig.command.read_text() == FOREIGN
    assert rig.desktop.read_text() == "[Desktop Entry]\nName=Hand made\n"
    assert not (rig.root / "versions").exists()
    again = rig.run("--uninstall")  # nothing left to remove
    assert again.returncode == 0 and "not installed" in again.stdout, again.stderr
    # a symlink in the bin dir is never removed (even one to a file with our marker)
    rig.command.unlink()
    rig.desktop.unlink()
    _installed(rig)
    rig.command.unlink()
    target = tmp_path / "elsewhere"
    target.write_text(f"#!/bin/sh\n{_layout.LAUNCHER_MARKER}\n")
    rig.command.symlink_to(target)
    r = rig.run("--uninstall")
    assert r.returncode == 0 and rig.command.is_symlink() and target.is_file()
    assert not (rig.root / "versions").exists() and not rig.desktop.exists()


def test_install_never_overwrites_foreign_launcher_files(rig: Rig) -> None:
    rig.command.parent.mkdir(parents=True)
    rig.command.write_text(FOREIGN)
    r = rig.run()
    assert r.returncode != 0 and "not written by this installer" in r.stderr, r.stderr
    assert rig.command.read_text() == FOREIGN
    assert not (rig.root / "versions" / "1.0.0").exists()
    assert not (rig.root / "current.json").exists()
    rig.command.unlink()
    rig.desktop.parent.mkdir(parents=True)
    rig.desktop.write_text("[Desktop Entry]\nName=Hand made\n")
    r = rig.run()
    assert r.returncode != 0 and "not written by this installer" in r.stderr, r.stderr
    assert rig.desktop.read_text() == "[Desktop Entry]\nName=Hand made\n"
    assert not rig.command.exists()


def test_uninstall_refused_while_the_app_runs(rig: Rig) -> None:
    _installed(rig)
    running = Layout(rig.root).launch_lock()
    assert running.acquire(timeout=0)
    try:
        r = rig.run("--uninstall", timeout=30)
        assert r.returncode != 0 and "running" in r.stderr, r.stderr
        assert (rig.root / "versions" / "1.0.0" / "boot.py").is_file()
        assert (rig.root / "current.json").is_file() and rig.command.is_file()
    finally:
        running.release()
    r = rig.run("--uninstall")
    assert r.returncode == 0, r.stderr


def test_install_and_uninstall_refused_during_another_install(rig: Rig) -> None:
    lock = Layout(rig.root).update_lock()
    assert lock.acquire(timeout=0)
    try:
        r = rig.run(timeout=30)
        assert r.returncode != 0 and "in progress" in r.stderr, r.stderr
        assert not (rig.root / "versions" / "1.0.0").exists()
        assert not list((rig.root / "staging").iterdir())
        assert not rig.command.exists()
    finally:
        lock.release()
    _installed(rig)
    assert lock.acquire(timeout=0)
    try:
        r = rig.run("--uninstall", timeout=30)
        assert r.returncode != 0 and "in progress" in r.stderr, r.stderr
        assert (rig.root / "versions" / "1.0.0" / "boot.py").is_file()
    finally:
        lock.release()


def test_reinstall_while_running_keeps_the_running_tree(rig: Rig) -> None:
    _installed(rig)
    vdir = rig.root / "versions" / "1.0.0"
    ino = vdir.stat().st_ino
    pointer = (rig.root / "current.json").read_bytes()
    running = Layout(rig.root).launch_lock()
    assert running.acquire(timeout=0)
    try:
        r = rig.run(timeout=30)
        assert r.returncode != 0 and "running" in r.stderr, r.stderr
    finally:
        running.release()
    assert vdir.stat().st_ino == ino and (vdir / "boot.py").is_file()
    assert (rig.root / "current.json").read_bytes() == pointer
    assert not list((rig.root / "staging").iterdir())
    # not running: reinstalling the same complete version keeps its tree as well
    _installed(rig)
    assert vdir.stat().st_ino == ino


def test_incomplete_version_tree_is_replaced_whole(rig: Rig) -> None:
    half = rig.root / "versions" / "1.0.0"
    (half / "vendor").mkdir(parents=True)  # an interrupted earlier unpack: no boot.py
    (half / "leftover").write_text("x")
    _installed(rig)
    assert (half / "boot.py").is_file() and not (half / "leftover").exists()
    assert not list((rig.root / "staging").iterdir())


def test_install_from_a_configured_github_host(tmp_path: Path) -> None:
    """UPD-005: ``[updates] github_url`` points the installer's release download
    at another GitHub host (GitHub Enterprise, or this loopback fake)."""
    with FakeServer("release") as server:
        _publish(server, "1.0.0")
        for name, route in list(server.routes.items()):
            server.routes[f"/o/n/releases/latest/download/{name.removeprefix('/rel/')}"] = route
        project = make_project(tmp_path / "proj", "1.0.0", "https://unused.example.test/m.json")
        toml = project / "app.toml"
        toml.write_text(
            toml.read_text().replace(
                'provider = "url"\nurl = "https://unused.example.test/m.json"',
                f'provider = "github"\nrepository = "o/n"\ngithub_url = "{server.url}"',
            )
        )
        assert "github_url" in toml.read_text()
        installer = tmp_path / "install.sh"
        installer.write_text(render_installer(load_config(toml)))
        bindir = tmp_path / "pybin"
        bindir.mkdir()
        (bindir / "python3").symlink_to(sys.executable)
        home = tmp_path / "home"
        home.mkdir()
        env = {"HOME": str(home), "PATH": f"{bindir}:/usr/bin:/bin", "LANG": "C.UTF-8"}
        r = subprocess.run(["sh", str(installer)], env=env, capture_output=True, text=True,
                           timeout=60)  # fmt: skip
        assert r.returncode == 0, r.stderr + r.stdout
        assert f"downloading from {server.url}/o/n/releases/latest/download" in r.stdout
        root = home / ".local" / "share" / APP_ID
        assert Layout(root).read_pointer().current == "1.0.0"

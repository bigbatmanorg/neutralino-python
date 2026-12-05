"""Release builder: archive contents, manifest, checksums, installer (P07.06).

Builds a real project with the pinned runtime (skipped if it is not fetched);
nothing is published, everything stays under tmp_path.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import tarfile
from pathlib import Path

import pytest

from neutralino.errors import ValidationError
from neutralino.updates import load_config, parse_manifest
from neutralino.updates.release import build_release, render_installer
from tests.support import native
from tests.support.update_apps import APP_ID, make_project

SRC = Path(__file__).resolve().parents[3] / "src" / "neutralino" / "updates"


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> Path:
    src = native.binary_path()
    if src is None:
        pytest.skip("pinned runtime binary missing (run tools/fetch_upstream.py)")
    dest = tmp_path_factory.mktemp("rt") / src.name
    shutil.copy(src, dest)
    dest.chmod(0o755)
    return dest


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def test_build_release_assets(
    tmp_path: Path, runtime: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "1700000000")  # reproducible build metadata
    project = make_project(tmp_path / "proj", "1.0.0", "http://127.0.0.1:9/manifest.json")
    before = (project / "app.toml").read_text()
    r = build_release(project, tmp_path / "out", "linux-x86_64", "1.2.0", runtime_path=runtime)
    assert (project / "app.toml").read_text() == before  # the project is never modified
    assert r.archive.name == f"{APP_ID}-1.2.0-linux-x86_64.tar.gz"

    m = parse_manifest(r.manifest_path.read_bytes(), application_id=APP_ID)
    asset = m.asset_for("linux-x86_64")
    assert m.version == "1.2.0" and asset.url == r.archive.name  # relative to the manifest
    assert (asset.sha256, asset.size) == (sha(r.archive), r.archive.stat().st_size)

    sums = dict(reversed(line.split("  ")) for line in r.checksums.read_text().splitlines())
    assert sums == {p.name: sha(p) for p in (r.archive, r.manifest_path, r.installer)}

    with tarfile.open(r.archive) as tar:
        names = set(tar.getnames())
        assert all(m.uid == 0 and m.mtime == 0 and (m.isreg() or m.isdir()) for m in tar)
        info = json.load(tar.extractfile("release.json"))  # type: ignore[arg-type]
        toml = tar.extractfile("app/app.toml").read().decode()  # type: ignore[union-attr]
    assert {"boot.py", "manifest.json", "app/app.py", "app/frontend/index.html",
            "app/frontend/python-bridge.mjs", "vendor/neutralino/updates/_layout.py",
            "vendor/neutralino/updates/install.sh.in", "vendor/websockets/__init__.py",
            "runtime/neutralino-linux_x64"} <= names  # fmt: skip
    assert info == {"applicationId": APP_ID, "name": "Updates E2E", "version": "1.2.0",
                    "platform": "linux-x86_64", "entry": "app.py", "mode": "portable"}  # fmt: skip
    assert 'version = "1.2.0"' in toml

    # deterministic: the same inputs give the same archive
    r2 = build_release(project, tmp_path / "out2", "linux-x86_64", "1.2.0", runtime_path=runtime)
    assert sha(r2.archive) == sha(r.archive)


def test_release_archive_honours_package_exclude(tmp_path: Path, runtime: Path) -> None:
    """``[package].exclude`` of app.toml (PKG-002) also leaves files out of a release."""
    project = make_project(tmp_path / "proj", "1.0.0", "https://example.test/manifest.json")
    with (project / "app.toml").open("a") as f:
        f.write('\n[package]\nexclude = ["tests", "frontend/*.psd"]\n')
    (project / "tests").mkdir()
    (project / "tests" / "test_app.py").write_text("def test_x(): pass\n")
    (project / "frontend" / "mockup.psd").write_bytes(b"psd")
    r = build_release(project, tmp_path / "out", runtime_path=runtime)
    with tarfile.open(r.archive) as tar:
        names = set(tar.getnames())
    assert {"app/app.py", "app/app.toml", "app/frontend/index.html"} <= names
    assert not any(n.startswith("app/tests") for n in names)
    assert "app/frontend/mockup.psd" not in names


def test_absolute_base_url(tmp_path: Path, runtime: Path) -> None:
    project = make_project(tmp_path / "proj", "1.0.0", "https://example.org/m/manifest.json")
    r = build_release(
        project, tmp_path / "out", base_url="https://example.org/dl/", runtime_path=runtime
    )
    asset = r.manifest.asset_for("linux-x86_64")
    assert asset.url == f"https://example.org/dl/{r.archive.name}" and r.manifest.version == "1.0.0"
    assert "MANIFEST_URL=https://example.org/dl/manifest.json" in r.installer.read_text()


def test_refusals(tmp_path: Path, runtime: Path) -> None:
    project = make_project(tmp_path / "proj", "1.0.0", "https://example.org/manifest.json")
    with pytest.raises(ValidationError, match="cannot build windows-x86_64"):
        build_release(project, tmp_path / "o", "windows-x86_64", runtime_path=runtime)
    with pytest.raises(ValidationError, match="unknown platform"):
        build_release(project, tmp_path / "o", "linux-mips", runtime_path=runtime)
    with pytest.raises(ValidationError, match="inside the project"):
        build_release(project, project / "release", runtime_path=runtime)
    with pytest.raises(ValidationError, match="SemVer"):
        build_release(project, tmp_path / "o", version="1.0", runtime_path=runtime)
    with pytest.raises(Exception, match="https required"):
        build_release(project, tmp_path / "o", base_url="http://example.org/", runtime_path=runtime)


def test_installer_template_has_no_hardcoded_identity(tmp_path: Path) -> None:
    template = (SRC / "install.sh.in").read_text()
    for word in ("bigbatman", "PMO", "pmo", "github.com/owner"):
        assert word not in template
    project = make_project(tmp_path / "p", "1.0.0", "https://example.org/x/manifest.json")
    text = render_installer(load_config(project / "app.toml"))
    assert f"APP_ID={APP_ID}" in text and "MANIFEST_URL=https://example.org/x/manifest.json" in text
    assert "@" not in "".join(
        line for line in text.splitlines() if line.startswith(("APP_", "REPO"))
    )
    (project / "app.toml").write_text(
        (project / "app.toml").read_text()
        .replace('provider = "url"', 'provider = "github"')
        .replace('url = "https://example.org/x/manifest.json"', 'repository = "someone/thing"')
        .replace('name = "Updates E2E"', "name = \"It's; $(rm -rf ~)\"")
    )  # fmt: skip
    text = render_installer(load_config(project / "app.toml"))
    assert "REPO=someone/thing" in text and "MANIFEST_URL=''" in text
    assert "APP_NAME='It'\"'\"'s; $(rm -rf ~)'" in text  # shell-quoted, never evaluated
    assert f"APP_CMD={APP_ID}" in text


def test_installer_and_managed_uninstaller_share_the_managed_names(tmp_path: Path) -> None:
    """One list (``_layout.MANAGED_NAMES``) and one pair of ownership markers
    drive both uninstallers: ``install.sh --uninstall`` delegates to the
    installed ``launcher.py`` (``_layout.uninstall``), it removes nothing itself."""
    from neutralino.development import managed as _managed
    from neutralino.updates._layout import DESKTOP_MARKER, LAUNCHER_MARKER, MANAGED_NAMES

    project = make_project(tmp_path / "p", "1.0.0", "https://example.org/x/manifest.json")
    text = render_installer(load_config(project / "app.toml"))
    assert '"$ROOT/launcher.py" --app-dir "$ROOT" --uninstall' in text
    assert 'rm -rf "${ROOT' not in text and "@" not in text.split("set -eu", 1)[1].split("PY")[0]
    assert f"MANAGED_NAMES = {MANAGED_NAMES!r}" in _managed.UNINSTALL_PY
    for script in (_managed.INSTALL_PY, _managed.UNINSTALL_PY):
        assert f"MARKER = {LAUNCHER_MARKER!r}" in script
        assert f"DESKTOP_MARKER = {DESKTOP_MARKER!r}" in script
    assert MANAGED_NAMES[-1] == "install.lock"  # removed last, after it was released
    for name in ("staging", "quarantine", "current.json.bak", "launcher.py", "launcher.log",
                 "launcher.log.1", ".launch.lock", "install.json", "uninstall.py"):  # fmt: skip
        assert name in MANAGED_NAMES


def test_public_installer_installs_a_managed_release(tmp_path: Path, runtime: Path) -> None:
    """``install.sh`` of a managed release (downloaded from a loopback server)
    hands the verified archive to its bundled offline installer: a venv per
    version, launcher.py, the command through it; ``--uninstall`` removes the
    managed names only."""
    import os
    import subprocess
    import sys

    from neutralino.updates._layout import Layout
    from tests.support.release_server import FakeServer

    with FakeServer("release") as server:
        project = make_project(tmp_path / "proj", "1.0.0", f"{server.url}/rel/manifest.json")
        r = build_release(project, tmp_path / "out", runtime_path=runtime, mode="managed")
        with tarfile.open(r.archive) as tar:
            info = json.loads(tar.extractfile("release.json").read())  # type: ignore[union-attr]
        assert info["mode"] == "managed"
        for p in r.files:
            server.add(f"/rel/{p.name}", p.read_bytes())
        bindir = tmp_path / "bin"
        bindir.mkdir()
        (bindir / "python3").symlink_to(sys.executable)
        for tool in ("sh", "uname", "mktemp", "sed", "mkdir", "rm", "mv", "chmod", "install",
                     "dirname", "cat", "ls", "curl"):  # fmt: skip
            found = shutil.which(tool)
            if found is None:
                pytest.skip(f"{tool} is not installed")
            (bindir / tool).symlink_to(found)
        home = tmp_path / "home"
        env = {"HOME": str(home), "PATH": str(bindir), "PYTHON": sys.executable,
               "NEUTRALINO_RELEASE_BASE": f"{server.url}/rel"}  # fmt: skip
        done = subprocess.run(["/bin/sh", str(r.installer), "--no-desktop"], env=env,
                              capture_output=True, text=True, timeout=300)  # fmt: skip
        assert done.returncode == 0, done.stderr + done.stdout
        assert "managed release" in done.stdout
    root = home / ".local" / "share" / APP_ID
    lay = Layout(root)
    assert lay.read_pointer().current == "1.0.0" and lay.usable("1.0.0")
    assert (root / "versions" / "1.0.0" / "venv").is_dir() and (root / "launcher.py").is_file()
    assert not list((root / "staging").iterdir())
    command = home / ".local" / "bin" / APP_ID
    assert "launcher.py" in command.read_text()
    printed = subprocess.run([sys.executable, "-I", str(root / "launcher.py"), "--app-dir",
                              str(root), "--print"], capture_output=True, text=True, check=True)  # fmt: skip
    assert json.loads(printed.stdout)["python"] == str(root / "versions/1.0.0/venv/bin/python")
    (root / "notes.txt").write_text("mine")
    done = subprocess.run(["/bin/sh", str(r.installer), "--uninstall"], env=env,
                          capture_output=True, text=True, timeout=60)  # fmt: skip
    assert done.returncode == 0 and os.listdir(root) == ["notes.txt"] and not command.exists()


@pytest.mark.parametrize(
    "old,new",
    [
        ('version = "1.0.0"', "version='1.0.0'"),
        ('version = "1.0.0"', 'version = "1.0.0"  # keep in step with the tag'),
    ],
    ids=["single-quotes-no-spaces", "trailing-comment"],
)
def test_managed_release_installs_with_any_valid_version_line(
    tmp_path: Path, runtime: Path, old: str, new: str
) -> None:
    """The managed release must not alter app/app.toml after checksums.txt was
    written: the bundled install.py verifies it (P11-A01)."""
    import subprocess
    import sys

    project = make_project(tmp_path / "proj", "1.0.0", "https://example.test/rel/manifest.json")
    toml = (project / "app.toml").read_text()
    assert old in toml
    (project / "app.toml").write_text(toml.replace(old, new))
    r = build_release(project, tmp_path / "out", runtime_path=runtime, mode="managed")
    x = tmp_path / "x"
    x.mkdir()
    with tarfile.open(r.archive) as tar:
        tar.extractall(x, filter="data")
    assert (x / "app" / "app.toml").read_text() == (project / "app.toml").read_text()
    env = {"HOME": str(tmp_path / "home"), "PATH": "/usr/bin:/bin"}
    done = subprocess.run([sys.executable, "-I", str(x / "install.py"), "--no-desktop"],
                          env=env, capture_output=True, text=True, timeout=600)  # fmt: skip
    assert done.returncode == 0, done.stderr + done.stdout

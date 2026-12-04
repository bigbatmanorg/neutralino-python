"""Updates of managed installs (P07.07): the new version gets its own venv,
built offline from the release's wheelhouse; a portable release is refused
for a managed install; a missing interpreter is an actionable error.

Real files, a real loopback release server and real ``venv``/``pip`` runs
(pip --no-index: no network)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from neutralino.updates import InstallPaths, InvalidManifestError, UpdateError, UpdateManager
from neutralino.updates._layout import Layout, Pointer, set_initial, venv_python
from neutralino.updates.manager import find_python
from tests.support.release_server import FakeServer
from tests.unit.test_build_packaging import make_wheel, sha
from tests.unit.updates.conftest import (
    APP_ID,
    PLATFORM,
    config_for,
    install_version,
    make_tar,
    publish,
)


def _python_with_ensurepip() -> tuple[str, str] | None:
    # Only interpreters find_python() can locate: pythonX.Y on PATH or this one
    # (Windows has no pythonX.Y executables; a generic "python3" may be another
    # version that the updater then cannot find).
    for name in ("python3.12", "python3.11", "python3.13", sys.executable):
        exe = shutil.which(name)
        if exe is None:
            continue
        r = subprocess.run(
            [exe, "-I", "-c", "import ensurepip, venv, sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0:
            return exe, r.stdout.strip()
    return None


@pytest.fixture(scope="module")
def target() -> str:
    if sys.platform == "win32":
        pytest.skip("managed install and update apply are Linux-only by design (docs/platforms.md)")
    found = _python_with_ensurepip()
    if found is None:
        pytest.skip("BLOCKED: no CPython 3.11+ with venv/ensurepip on PATH (python3-venv)")
    return found[1]


def managed_archive(tmp: Path, version: str, python: str, *, tamper: bool = False) -> bytes:
    """A release archive as ``neutralino release --mode managed`` lays it out."""
    house = tmp / f"house-{version}"
    wheel = make_wheel(house, value=int(version.split(".")[1]))
    digest = sha(wheel)
    data = wheel.read_bytes()
    if tamper:  # the bytes in the archive differ from the hash the lock pins
        data = make_wheel(tmp / f"evil-{version}", value=666).read_bytes()
    build = {
        "mode": "managed",
        "entry": "app.py",
        "app": {"id": APP_ID, "name": "Inventory", "version": version, "entry": "app.py"},
        "target": {"implementation": "cp", "python": python, "machine": "x86_64"},
        "wheels": [
            {
                "file": wheel.name,
                "name": "fakepkg",
                "version": "1.0",
                "sha256": digest,
                "modules": ["fakepkg"],
            }
        ],
    }
    info = {"applicationId": APP_ID, "version": version, "platform": PLATFORM,
            "entry": "app.py", "mode": "managed"}  # fmt: skip
    return make_tar(
        {
            "boot.py": b"print('boot')\n",
            "release.json": json.dumps(info).encode(),
            "manifest.json": json.dumps(build).encode(),
            "requirements.lock.txt": f"fakepkg==1.0 --hash=sha256:{digest}\n".encode(),
            "app/": None,
            "app/app.py": b"import fakepkg\n",
            "wheelhouse/": None,
            f"wheelhouse/{wheel.name}": data,
        }
    )


def managed_install(tmp_path: Path, version: str = "1.0.0") -> Path:
    """An installed managed version (its own venv, as the managed installer makes it)."""
    root = tmp_path / "data" / "install"
    d = install_version(root, version)
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(d / "venv")], check=True)
    set_initial(Layout(root), version)
    return root


def manager(root: Path, url: str) -> UpdateManager:
    return UpdateManager(
        config_for(url), InstallPaths(root, root.parent / "cache"), platform=PLATFORM, env={}
    )


def test_managed_update_builds_its_venv_from_the_bundled_wheels(
    tmp_path: Path, server: FakeServer, target: str
) -> None:
    root = managed_install(tmp_path)
    url = publish(server, "1.1.0", managed_archive(tmp_path, "1.1.0", target))
    m = manager(root, url)
    r = m.download_and_stage()
    assert r.status.value == "staged" and m.pending_restart
    v = root / "versions" / "1.1.0"
    assert Layout(root).usable("1.1.0") and not (v / "wheelhouse").exists()
    out = subprocess.run(
        [str(venv_python(v)), "-I", "-c",
         "import fakepkg, sys; print(fakepkg.VALUE, fakepkg.__file__, sys.version_info[:2])"],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    assert out[0] == "1" and out[1].startswith(str(v / "venv"))
    assert Layout(root).read_pointer().pending == "1.1.0"
    # only the loopback release server was asked for anything (pip ran with --no-index)
    assert {req.path for req in server.requests} <= {
        "/rel/manifest.json",
        f"/rel/{APP_ID}-1.1.0-{PLATFORM}.tar.gz",
    }


def test_tampered_wheel_is_not_staged(tmp_path: Path, server: FakeServer, target: str) -> None:
    root = managed_install(tmp_path)
    url = publish(server, "1.1.0", managed_archive(tmp_path, "1.1.0", target, tamper=True))
    m = manager(root, url)
    with pytest.raises(UpdateError, match=r"installing the bundled wheels .* failed"):
        m.download_and_stage()
    assert not (root / "versions" / "1.1.0").exists()
    assert Layout(root).read_pointer() == Pointer(current="1.0.0")
    assert not [p for p in (root / "staging").iterdir() if p.name.endswith(".extract")]


def test_portable_release_refused_for_a_managed_install(tmp_path: Path, server: FakeServer) -> None:
    root = managed_install(tmp_path)
    url = publish(server, "1.1.0")  # no wheelhouse: its dependencies would be missing
    with pytest.raises(InvalidManifestError, match="--mode managed"):
        manager(root, url).download_and_stage()
    assert not (root / "versions" / "1.1.0").exists()
    # a portable install takes portable releases (unchanged behaviour)
    plain = tmp_path / "plain"
    install_version(plain, "1.0.0")
    set_initial(Layout(plain), "1.0.0")
    assert manager(plain, url).download_and_stage().status.value == "staged"


def test_missing_interpreter_is_actionable(tmp_path: Path, server: FakeServer) -> None:
    root = managed_install(tmp_path)
    url = publish(server, "1.1.0", managed_archive(tmp_path, "1.1.0", "3.99"))
    with pytest.raises(UpdateError, match=r"needs CPython 3\.99") as e:
        manager(root, url).download_and_stage()
    assert "python3.99" in e.value.hint
    assert not (root / "versions" / "1.1.0").exists()
    assert find_python("3.99", need_pip=False) is None


def test_relaunch_is_explicit_and_needs_the_launcher(
    tmp_path: Path, server: FakeServer, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "data" / "install"
    install_version(root, "1.0.0")
    set_initial(Layout(root), "1.0.0")
    m = manager(root, publish(server, "1.1.0"))
    assert m.relaunch() is False  # nothing staged: no restart
    m.download_and_stage()
    monkeypatch.delenv("NEUTRALINO_UPDATE_ROOT", raising=False)
    with pytest.raises(UpdateError, match="not started by the update launcher") as e:
        m.relaunch()
    assert "next time" in e.value.hint

"""P07.07 gate: a managed app with a compiled dependency (NumPy) through
install -> update -> explicit restart -> trial confirm -> broken release ->
rollback, on the real pinned runtime under a private Xvfb.

* The NumPy wheel (CPython 3.12, manylinux) is the only thing taken from the
  internet, at build time, exactly as ``test_packaging_native.py`` does; the
  test is skipped with that reason when offline.
* Every release is built by ``neutralino release --mode managed`` from a
  local wheelhouse. Version 1.0.0 is installed from its release archive with
  the bundled offline installer inside ``unshare -rn`` (no network interface
  but loopback): pip --no-index --require-hashes into the version's venv.
* Updates come from the local fake release server (loopback HTTP) only. The
  running version stages the next one: download, SHA-256, extraction, and a
  new venv built from the release's wheelhouse with pip --no-index. The app
  then restarts into it on an explicit request (``UpdateManager.relaunch``)
  through ``launcher.py``; the new version renders a page showing a value
  computed with NumPy imported from its own venv, and confirms its trial.
* A broken 1.2.0 (exits before its window opens, never confirms) is rolled
  back at the next launch and quarantined; NumPy still works in 1.1.0; the
  user's data is untouched; uninstall removes only managed names.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli
from neutralino.updates._layout import MANAGED_NAMES, Layout
from tests.support import native
from tests.support.release_server import FakeServer
from tests.support.update_apps import MANAGED_APP_ID, make_managed_project

pytestmark = [pytest.mark.e2e, pytest.mark.native, pytest.mark.slow, pytest.mark.network]

TARGET = "3.12"
APP = MANAGED_APP_ID
UNSHARE = shutil.which("unshare") or "unshare"


def _online() -> bool:
    try:
        with socket.create_connection(("pypi.org", 443), timeout=5):
            return True
    except OSError:
        return False


def _python(version: str) -> str | None:
    exe = shutil.which(f"python{version}")
    if exe is None:
        return None
    probe = subprocess.run([exe, "-I", "-c", "import ensurepip, venv"], capture_output=True)
    return exe if probe.returncode == 0 else None


def _unshare_ok() -> None:
    if shutil.which("unshare") is None:
        pytest.skip("BLOCKED: unshare(1) not available")
    probe = subprocess.run(["unshare", "-rn", "true"], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip(f"BLOCKED: unshare -rn not permitted here ({probe.stderr.strip()[:120]})")


def numpy_wheelhouse(tmp: Path, python: str) -> tuple[Path, str]:
    """Download the NumPy wheel for CPython 3.12 (build time; the only network use)."""
    helper = tmp / "pipvenv"
    subprocess.run([python, "-m", "venv", str(helper)], check=True, capture_output=True)
    house = tmp / "wheelhouse"
    subprocess.run(
        [str(helper / "bin" / "python"), "-m", "pip", "download", "--quiet",
         "--disable-pip-version-check", "--only-binary=:all:", "--no-deps",
         "--dest", str(house), "numpy"],
        check=True, capture_output=True, timeout=600,
    )  # fmt: skip
    wheel = next(house.glob("numpy-*.whl"))
    digest = hashlib.sha256(wheel.read_bytes()).hexdigest()
    return house, f"numpy=={wheel.name.split('-')[1]} --hash=sha256:{digest}\n"


class Releases:
    def __init__(self, tmp: Path, server: FakeServer, house: Path, requirements: str) -> None:
        self.tmp, self.server, self.house, self.requirements = tmp, server, house, requirements
        self.url = f"{server.url}/rel/manifest.json"

    def build(self, version: str, behaviour: str = "good") -> Path:
        """``neutralino release --mode managed`` (local files only)."""
        project = make_managed_project(
            self.tmp / f"src-{version}", version, self.url, self.requirements, behaviour
        )
        out = self.tmp / f"out-{version}"
        code = cli.main(["release", "--project", str(project), "--out", str(out), "--mode",
                         "managed", "--wheelhouse", str(self.house), "--python-version", TARGET])  # fmt: skip
        assert code == 0
        return out

    def publish(self, out: Path) -> None:
        for p in out.iterdir():
            self.server.add(f"/rel/{p.name}", p.read_bytes())


def launch(cmd: Path, env: dict[str, str], timeout: float = 600) -> tuple[int, str]:
    proc = subprocess.Popen([str(cmd)], env=env, preexec_fn=native.child_preexec(),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        tail = out.decode(errors="replace")[-3000:]
        raise AssertionError(f"no exit within {timeout}s:\n{tail}") from None
    return proc.returncode, out.decode(errors="replace")


def runs(status: Path) -> list[dict[str, Any]]:
    found = sorted(status.glob("run-*.json"), key=lambda p: p.stat().st_mtime_ns)
    return [json.loads(p.read_text()) for p in found]


def test_managed_numpy_app_update_restart_and_rollback(
    tmp_path: Path, sandbox: native.Sandbox, runtime_bin: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _unshare_ok()
    python = _python(TARGET)
    if python is None:
        pytest.skip(f"BLOCKED: no python{TARGET} with venv/ensurepip on PATH")
    if not _online():
        pytest.skip("offline: this test downloads a NumPy wheel at build time")
    house, requirements = numpy_wheelhouse(tmp_path, python)
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(runtime_bin))

    # PATH: python3 = the system interpreter, python3.12 = the target (no node)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    for tool in ("sh", "dirname", "ip", "python3"):
        found = shutil.which(tool, path="/usr/sbin:/usr/bin:/sbin:/bin")
        assert found, tool
        (bindir / tool).symlink_to(found)
    (bindir / f"python{TARGET}").symlink_to(Path(python).resolve())
    status = tmp_path / "status"
    status.mkdir()
    env = sandbox.env({"PATH": f"{bindir}:{sandbox.stub_dir}", "UPDATES_E2E_STATUS": str(status)})
    env.pop("PYTHONPATH", None)
    home = Path(env["HOME"])
    root = home / ".local" / "share" / APP
    command = home / ".local" / "bin" / APP
    for leftover in (root, command):  # the sandbox is shared by the session
        with contextlib.suppress(FileNotFoundError):
            shutil.rmtree(leftover) if leftover.is_dir() else leftover.unlink()

    with FakeServer("release") as server:
        rel = Releases(tmp_path, server, house, requirements)

        # 1.0.0: offline install from the release archive's bundled installer
        out = rel.build("1.0.0")
        unpack = tmp_path / "unpack-1.0.0"
        archive = next(out.glob("*.tar.gz"))
        with tarfile.open(archive) as tar:
            tar.extractall(unpack, filter="data")
        r = subprocess.run([UNSHARE, "-rn", "sh", str(unpack / "install.sh"), "--no-desktop"],
                           env=env, capture_output=True, text=True, timeout=600)  # fmt: skip
        assert r.returncode == 0, r.stderr + r.stdout
        lay = Layout(root)
        assert lay.read_pointer().current == "1.0.0" and lay.usable("1.0.0")
        assert (root / "launcher.py").is_file() and "launcher.py" in command.read_text()

        # the user's data, which nothing below may touch
        data_file = root / "inventory.db"
        settings = home / ".config" / APP / "settings.json"
        for f, text in ((data_file, "rows"), (settings, '{"theme": "dark"}')):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text)

        # 1.1.0 is published; 1.0.0 renders, stages 1.1.0 (venv from its wheelhouse),
        # stops, and restarts on request into 1.1.0, which renders and confirms
        rel.publish(rel.build("1.1.0"))
        code, log = launch(command, dict(env, UPDATES_E2E_RELAUNCH="1"))
        assert code == 0, log[-3000:]
        first, second = runs(status)[-2:]
        assert (first["version"], first["check"], first["latest"]) == ("1.0.0", "staged", "1.1.0")
        assert first["shown"] == "numpy says 3628" and first["confirmed"] is False
        assert first["page_title"] == "Managed Updates E2E"
        assert first["numpy_file"].startswith(str(root / "versions" / "1.0.0" / "venv"))
        assert (second["version"], second["confirmed"], second["check"]) == (
            "1.1.0", True, "no-update")  # fmt: skip
        assert second["shown"] == "numpy says 3628" and second["root"] == str(root)
        v110 = root / "versions" / "1.1.0"
        assert second["numpy_file"].startswith(str(v110 / "venv")), second
        assert second["prefix"] == str(v110 / "venv") and second["numpy"] == first["numpy"]
        assert not (v110 / "wheelhouse").exists()
        p = lay.read_pointer()
        assert (p.current, p.previous, p.trial, p.pending) == ("1.1.0", "1.0.0", None, None)
        assert "restart requested by 1.0.0" in (root / "launcher.log").read_text()

        # a broken 1.2.0 is published and staged by the running 1.1.0 (no restart asked)
        rel.publish(rel.build("1.2.0", behaviour="broken"))
        code, log = launch(command, env)
        assert code == 0, log[-3000:]
        run = runs(status)[-1]
        assert (run["version"], run["check"], run["latest"]) == ("1.1.0", "staged", "1.2.0")

        # 1.2.0 starts as a trial (NumPy imports from its own venv) and exits without confirming
        code, log = launch(command, env)
        assert code == 3, log[-3000:]
        broken = list(status.glob("broken-1.2.0-*"))
        assert broken and broken[0].read_text().startswith(str(root / "versions" / "1.2.0"))
        assert lay.read_pointer().trial == "1.2.0"

        # the next launch rolls back to 1.1.0, quarantines 1.2.0; NumPy still works
        n = len(runs(status))
        code, log = launch(command, env)
        assert code == 0, log[-3000:]
        assert len(runs(status)) == n + 1
        run = runs(status)[-1]
        assert (run["version"], run["check"], run["latest"]) == ("1.1.0", "quarantined", "1.2.0")
        assert run["shown"] == "numpy says 3628"
        assert run["numpy_file"].startswith(str(v110 / "venv"))
        p = lay.read_pointer()
        assert (p.current, p.trial, p.pending, p.quarantined) == ("1.1.0", None, None, ["1.2.0"])
        assert not (root / "versions" / "1.2.0").exists()
        assert "rolling back to 1.1.0" in (root / "launcher.log").read_text()
        # every request went to the loopback release server
        assert all(req.server == "release" for req in server.requests)

    assert data_file.read_text() == "rows" and settings.read_text() == '{"theme": "dark"}'
    assert set(os.listdir(root)) - set(MANAGED_NAMES) == {"inventory.db"}
    # uninstall: managed names, the command; the data stays
    r = subprocess.run([sys.executable, "-I", str(root / "uninstall.py")], env=env,
                       capture_output=True, text=True, timeout=120)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert sorted(os.listdir(root)) == ["inventory.db"] and not command.exists()
    assert settings.read_text() == '{"theme": "dark"}'

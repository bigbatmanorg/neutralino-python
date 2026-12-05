"""P08.04: the packaged updater example, run as its README documents, from a fresh wheel.

The wheel is installed offline into a venv outside the repository (the fixture
of ``test_examples_installed.py``); ``neutralino examples export updater``
writes the example. Then, with that venv's ``python`` and ``neutralino`` only:

* the NumPy wheel of ``requirements.txt`` is downloaded once (the README's only
  network step; skipped offline);
* ``demo.py serve --port 0`` serves ``releases/site`` on 127.0.0.1;
* ``demo.py release`` builds 1.0.0, 2.0.0 and a broken 3.0.0 as managed
  releases with that wheel; ``demo.py publish`` switches the served release;
* ``install.sh`` installs 1.0.0 from the server into a private HOME; the
  installed command (the update launcher) starts the real runtime on the
  private Xvfb each time: ``--check-and-exit`` stages 2.0.0, the next start
  confirms 2.0.0, 2.0.0 stages 3.0.0, 3.0.0 exits with status 3 before its
  window, the next start is 2.0.0 again with 3.0.0 quarantined; ``notes.txt``,
  the user's data file written by 1.0.0, is unchanged throughout and kept by
  ``uninstall.py``.

The two ``sources/`` files are checked against a local fake GitHub API serving
the built 2.0.0 release: public anonymously, private only with a token.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from neutralino.updates import (
    GitHubSource,
    InstallPaths,
    UpdateError,
    UpdateManager,
    UpdateStatus,
    load_config,
)
from tests.integration.test_examples_installed import (  # the module fixtures
    _env,
    installed,  # noqa: F401  # pyright: ignore[reportUnusedImport]
    wheel,  # noqa: F401  # pyright: ignore[reportUnusedImport]
)
from tests.integration.test_explorer_install import _x11_windows
from tests.support import native
from tests.support.release_server import FakeServer, publish_github

pytestmark = [pytest.mark.native, pytest.mark.e2e, pytest.mark.slow, pytest.mark.network]

APP_ID = "org.example.updaterdemo"
NUMPY = "numpy==2.2.6"
TOKEN = "synthetic-token-for-the-fake-api"


def _online() -> bool:
    try:
        with socket.create_connection(("pypi.org", 443), timeout=5):
            return True
    except OSError:
        return False


def _run(argv: list[str], cwd: Path, env: dict[str, str], timeout: float = 600) -> str:
    r = subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, timeout=timeout)
    assert r.returncode == 0, (argv, r.stdout[-3000:], r.stderr[-3000:])
    return r.stdout


@pytest.fixture(scope="module")
def built(
    installed: tuple[Path, Path, Path],  # noqa: F811
    sandbox: native.Sandbox,
    runtime_bin: Path,
) -> Iterator[tuple[Path, dict[str, str], str]]:
    """The exported example with its three releases built and the server running."""
    if not _online():
        pytest.skip("offline: the example downloads its NumPy wheel once (README step 0)")
    py312 = shutil.which("python3.12")
    if py312 is None or subprocess.run([py312, "-m", "pip", "--version"],
                                       capture_output=True).returncode != 0:  # fmt: skip
        pytest.skip("BLOCKED: python3.12 with pip on PATH is needed (README: Needs)")
    root, venv, bindir = installed
    extra = root / "updater-tools"  # python3.12 and what install.sh runs; still no Node
    extra.mkdir(exist_ok=True)
    tools = {"python3.12": str(Path(py312).resolve())}
    for tool in ("uname", "curl", "tar", "gzip", "mktemp", "mkdir", "chmod", "rm", "sed", "id"):
        src = shutil.which(tool, path="/usr/bin:/bin")
        assert src, f"{tool} is needed by install.sh"
        tools[tool] = src
    for tool, src in tools.items():
        if not (extra / tool).exists():
            (extra / tool).symlink_to(src)
    assert not any((extra / n).exists() for n in ("node", "npm", "npx"))
    home = root / "updater home"
    env = _env(sandbox, venv, bindir, runtime_bin)
    env.update({
        "PATH": f"{env['PATH']}:{extra}", "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"), "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"), "XDG_STATE_HOME": str(home / ".local/state"),
    })  # fmt: skip
    dest = root / "exports" / "updater-e2e"
    shutil.rmtree(dest, ignore_errors=True)
    _run(["neutralino", "examples", "export", "updater", str(dest)], root, env)
    # 0. the NumPy wheel (the documented command)
    _run(["python3.12", "-m", "pip", "download", "--only-binary=:all:", "--no-deps",
          "--dest", "wheelhouse", NUMPY], dest, env)  # fmt: skip
    assert [p.name for p in (dest / "wheelhouse").glob("numpy-2.2.6-cp312-*.whl")]
    # the server, on a free port (documented: serve --port 0, then release --url)
    server = subprocess.Popen(
        ["python", "demo.py", "serve", "--port", "0"],
        cwd=dest, env=env, start_new_session=True, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        line = server.stdout.readline()  # type: ignore[union-attr]
        assert line.startswith("serving ") and "http://127.0.0.1:" in line, line
        base = line.rsplit(" at ", 1)[1].strip().rstrip("/")
        url = f"{base}/manifest.json"
        for version, broken in (("1.0.0", False), ("2.0.0", False), ("3.0.0", True)):
            out = _run(["python", "demo.py", "release", version, "--url", url,
                        *(["--broken"] if broken else [])], dest, env)  # fmt: skip
            assert f"built {version}" in out, out
            assert (dest / "releases" / version / "manifest.json").is_file()
        yield dest, env, base
    finally:
        os.killpg(server.pid, signal.SIGINT)
        try:
            server.wait(30)
        except subprocess.TimeoutExpired:
            os.killpg(server.pid, signal.SIGKILL)
            server.wait(10)
        assert server.returncode is not None


def _launch(launcher: Path, env: dict[str, str], *args: str) -> tuple[int, str]:
    r = subprocess.run([str(launcher), *args], env=env, capture_output=True, text=True,
                       timeout=300)  # fmt: skip
    return r.returncode, r.stdout + r.stderr


def _check_line(out: str) -> str:
    lines = [ln for ln in out.splitlines() if ln.startswith("updater-demo ")]
    assert len(lines) == 1, out[-3000:]
    return lines[0]


def _window_run(launcher: Path, env: dict[str, str], title: str, sandbox: native.Sandbox) -> None:
    """README step 3: start the installed app; its window appears; Ctrl-C ends it."""
    proc = subprocess.Popen([str(launcher)], env=env, start_new_session=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip
    try:
        deadline = time.monotonic() + 120
        while not _x11_windows(sandbox, title):
            assert proc.poll() is None, (proc.stdout.read() or b"").decode()[-3000:]  # type: ignore[union-attr]
            assert time.monotonic() < deadline, f"no window {title!r}"
            time.sleep(0.1)  # external X11 state: no event to wait on
        screens = os.environ.get("EXAMPLES_SCREENS_DIR")
        if screens:  # evidence only: give the page a moment to paint after the window maps
            time.sleep(2.0)
            subprocess.run(["import", "-window", "root", str(Path(screens) / "updater.png")],
                           env=sandbox.env(), check=True, timeout=30)  # fmt: skip
        os.killpg(proc.pid, signal.SIGINT)
        proc.wait(60)
        deadline = time.monotonic() + 30
        while _x11_windows(sandbox, title):
            assert time.monotonic() < deadline, f"window {title!r} stayed open"
            time.sleep(0.1)
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(10)


def test_wheel_release_licenses(installed: tuple[Path, Path, Path]) -> None:  # noqa: F811
    """What ``neutralino release`` writes to ``licenses/`` for neutralino-python, from the
    installed wheel: the project's own licence, no two names differing only in case."""
    _root, venv, _bindir = installed
    probe = (
        "import json; from neutralino.development.packaging import _license_files; "
        "print(json.dumps(_license_files('neutralino-python')))"
    )
    r = subprocess.run([str(venv / "bin" / "python"), "-c", probe], capture_output=True,
                       text=True, check=True, timeout=60)  # fmt: skip
    found: dict[str, str] = json.loads(r.stdout)
    folded = [n.casefold() for n in found]
    assert len(folded) == len(set(folded)), sorted(found)
    project = (Path(__file__).resolve().parents[2] / "LICENSE").read_text()
    assert found.get("LICENSE") == project, (found.get("LICENSE") or "")[:80]


def test_updater_example_install_update_rollback(
    built: tuple[Path, dict[str, str], str], sandbox: native.Sandbox
) -> None:
    dest, env, base = built
    home = Path(env["HOME"])
    data = home / ".local" / "share" / APP_ID
    launcher = home / ".local" / "bin" / APP_ID

    def publish(version: str) -> None:
        out = _run(["python", "demo.py", "publish", version], dest, env)
        assert f"published {version}" in out, out

    def pointer() -> dict[str, object]:
        return json.loads((data / "current.json").read_text())

    # 2. publish 1.0.0 and install it from the server
    publish("1.0.0")
    out = _run(["sh", "releases/site/install.sh", "--no-desktop"], dest,
               {**env, "NEUTRALINO_RELEASE_BASE": base})  # fmt: skip
    assert "installed Updater demo 1.0.0" in out, out
    assert launcher.is_file() and pointer()["current"] == "1.0.0"
    notes = data / "notes.txt"
    written = b"Synthetic notes, written once by version 1.0.0.\n"
    try:
        code, out = _launch(launcher, env, "--check-and-exit")
        assert code == 0, out[-3000:]
        assert _check_line(out).startswith("updater-demo 1.0.0: confirmed=False check=no-update")
        assert notes.read_bytes() == written

        # 3. publish 2.0.0: 1.0.0 stages it, the next start is a confirmed 2.0.0
        publish("2.0.0")
        code, out = _launch(launcher, env, "--check-and-exit")
        assert code == 0, out[-3000:]
        assert _check_line(out) == (
            "updater-demo 1.0.0: confirmed=False check=staged latest=2.0.0 "
            "Version 2.0.0 is ready: it starts at the next launch."
        )
        assert pointer()["pending"] == "2.0.0" and pointer()["current"] == "1.0.0"
        code, out = _launch(launcher, env, "--check-and-exit")
        assert code == 0, out[-3000:]
        assert _check_line(out).startswith(
            "updater-demo 2.0.0: confirmed=True check=no-update latest=2.0.0"
        )
        p = pointer()
        assert (p["current"], p["previous"], p["trial"]) == ("2.0.0", "1.0.0", None), p
        _window_run(launcher, env, "Updater demo 2.0.0", sandbox)
        assert pointer()["current"] == "2.0.0"

        # 4. publish the broken 3.0.0: staged by 2.0.0, exits 3, rolled back to 2.0.0
        publish("3.0.0")
        code, out = _launch(launcher, env, "--check-and-exit")
        assert code == 0, out[-3000:]
        assert _check_line(out) == (
            "updater-demo 2.0.0: confirmed=False check=staged latest=3.0.0 "
            "Version 3.0.0 is ready: it starts at the next launch."
        )
        code, out = _launch(launcher, env)
        assert code == 3, out[-3000:]
        assert "this release is broken on purpose" in out
        code, out = _launch(launcher, env, "--check-and-exit")
        assert code == 0, out[-3000:]
        assert _check_line(out) == (
            "updater-demo 2.0.0: confirmed=False check=quarantined latest=3.0.0 "
            "Version 3.0.0 failed before and is not offered again."
        )
        p = pointer()
        assert p["current"] == "2.0.0" and p["quarantined"] == ["3.0.0"], p
        log = (data / "launcher.log").read_text()
        assert "version 3.0.0 never confirmed a healthy start; rolling back to 2.0.0" in log
        assert notes.read_bytes() == written
    finally:  # README clean-up: uninstall keeps the user's data unless --purge
        if (data / "uninstall.py").is_file():
            _run(["python3", str(data / "uninstall.py")], dest, env)
    assert not launcher.exists() and not (data / "versions").exists()
    assert notes.read_bytes() == written
    shutil.rmtree(data)  # what --purge would remove; the test HOME is private


@pytest.mark.parametrize("auth", ["public", "private"])
def test_updater_example_github_sources(
    auth: str, built: tuple[Path, dict[str, str], str], tmp_path: Path
) -> None:
    """``sources/github-<auth>.toml`` finds the built 2.0.0 on a fake GitHub API."""
    dest, _env_unused, _base = built
    config = load_config(dest / "sources" / f"github-{auth}.toml")
    u = config.updates
    assert (u.provider, u.auth, u.repository) == ("github", auth, "example-owner/updater-demo")
    release = dest / "releases" / "2.0.0"
    files = {p.name: p.read_bytes() for p in release.iterdir() if p.is_file()}
    no_gh = tmp_path / "empty-bin"
    no_gh.mkdir()
    with FakeServer("api") as api, FakeServer("storage") as storage:
        publish_github(api, storage, u.repository or "", "v2.0.0", files,
                       token=TOKEN if auth == "private" else None)  # fmt: skip

        def check(env: dict[str, str]) -> UpdateStatus:
            src = GitHubSource(u.repository or "", application_id=config.app.id, auth=u.auth,
                               api=api.url, env=env, gh_candidates=())  # fmt: skip
            updates = UpdateManager(config, InstallPaths(tmp_path / "root", tmp_path / "cache"),
                                    source=src, running_version="1.0.0")  # fmt: skip
            result = updates.check()
            assert result.latest_version == "2.0.0"
            return result.status

        if auth == "public":
            assert check({"PATH": str(no_gh), "GH_TOKEN": TOKEN}) is UpdateStatus.AVAILABLE
            assert all("authorization" not in h for h in api.headers_seen())
        else:
            with pytest.raises(UpdateError):
                check({"PATH": str(no_gh)})  # no token, no gh: refused before any request
            assert check({"PATH": str(no_gh), "GH_TOKEN": TOKEN}) is UpdateStatus.AVAILABLE
            assert any(h.get("authorization") == f"Bearer {TOKEN}" for h in api.headers_seen())

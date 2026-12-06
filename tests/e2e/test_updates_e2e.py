"""Updates end to end (P07.04-P07.06): release builder -> local release server ->
generated installer -> launcher -> real Neutralino app -> update -> trial ->
confirm / rollback.

Everything is loopback and under temporary directories: the release server is
a local HTTP server, ``gh`` and (for the private flow) ``curl`` are fake
scripts on a PATH that contains only the tools the installer needs, so no
test can reach GitHub or any other network service.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.updates._layout import Layout
from neutralino.updates.release import ReleaseResult, build_release
from tests.support import native
from tests.support.release_server import FakeServer
from tests.support.update_apps import (
    APP_ID,
    APP_PY,
    BRIDGE,
    INDEX,
    MAIN_JS,
    make_project,
    make_uv_project,
)

pytestmark = [pytest.mark.e2e]

INSTALLER_TOOLS = ("uname", "mktemp", "sed", "mkdir", "rm", "mv", "chmod", "install", "dirname",
                   "cat", "ls")  # fmt: skip


@pytest.fixture(scope="module")
def runtime(tmp_path_factory: pytest.TempPathFactory) -> Path:
    src = native.binary_path()
    if src is None:
        pytest.skip("pinned runtime binary missing (run tools/fetch_upstream.py)")
    dest = tmp_path_factory.mktemp("rt") / src.name
    shutil.copy(src, dest)
    dest.chmod(0o755)
    return dest


def shim_path(directory: Path, *, curl: bool = True) -> Path:
    """A PATH directory with only what the installer needs (python3 = this interpreter)."""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "python3").symlink_to(sys.executable)
    tools = INSTALLER_TOOLS + (("curl",) if curl else ())
    for tool in tools:
        found = shutil.which(tool)
        if found is None:
            pytest.skip(f"{tool} is not installed")
        (directory / tool).symlink_to(found)
    return directory


def write_script(path: Path, body: str) -> None:
    """A fake command running Python ``body``. A shebang line cannot hold an
    interpreter path with spaces (an installed venv may have one), so a /bin/sh
    stub execs the body, kept under the same name for ``argv[0]``."""
    impl = path.parent / ".impl" / path.name
    impl.parent.mkdir(exist_ok=True)
    impl.write_text(body)
    path.write_text(
        f'#!/bin/sh\nexec {shlex.quote(sys.executable)} {shlex.quote(str(impl))} "$@"\n'
    )
    path.chmod(0o755)


def publish(server: FakeServer, release: ReleaseResult, prefix: str = "/rel") -> None:
    for p in release.files:
        server.add(f"{prefix}/{p.name}", p.read_bytes())


def run_installer(
    release: ReleaseResult, env: dict[str, str], *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["/bin/sh", str(release.installer), *args], env=env, capture_output=True,
                          text=True, timeout=300)  # fmt: skip


def install_root(home: Path, app_id: str = APP_ID) -> Path:
    return home / ".local" / "share" / app_id


# ---------------------------------------------------------------- installer


def test_first_install_public_and_uninstall(tmp_path: Path, runtime: Path) -> None:
    with FakeServer("release") as server:
        project = make_project(tmp_path / "proj", "1.0.0", f"{server.url}/rel/manifest.json")
        release = build_release(project, tmp_path / "out", runtime_path=runtime)
        publish(server, release)
        home = tmp_path / "home"
        env = {"HOME": str(home), "PATH": str(shim_path(tmp_path / "bin")),
               "NEUTRALINO_RELEASE_BASE": f"{server.url}/rel"}  # fmt: skip
        r = run_installer(release, env)
        assert r.returncode == 0, r.stderr + r.stdout
        assert "installed Updates E2E 1.0.0" in r.stdout
    root = install_root(home)
    lay = Layout(root)
    assert lay.read_pointer().current == "1.0.0" and lay.usable("1.0.0")
    assert (root / "launcher.py").is_file() and oct(root.stat().st_mode & 0o777) == "0o700"
    wrapper = home / ".local" / "bin" / APP_ID
    assert f"--app-dir '{root}'" in wrapper.read_text()
    desktop = home / ".local" / "share" / "applications" / f"{APP_ID}.desktop"
    assert "Name=Updates E2E" in desktop.read_text()
    printed = subprocess.run([sys.executable, "-I", str(root / "launcher.py"), "--app-dir", str(root),
                              "--print"], capture_output=True, text=True, check=True)  # fmt: skip
    assert json.loads(printed.stdout)["version"] == "1.0.0"
    # user data next to the install survives uninstall
    data = home / ".local" / "share" / APP_ID / "notes.txt"
    data.write_text("mine")
    r = run_installer(release, env, "--uninstall")
    assert (
        r.returncode == 0
        and not (root / "versions").exists()
        and not (root / "current.json").exists()
        and not wrapper.exists()
        and data.read_text() == "mine"
    )


def test_installer_rejects_tampered_archive(tmp_path: Path, runtime: Path) -> None:
    with FakeServer("release") as server:
        project = make_project(tmp_path / "proj", "1.0.0", f"{server.url}/rel/manifest.json")
        release = build_release(project, tmp_path / "out", runtime_path=runtime)
        publish(server, release)
        data = bytearray(release.archive.read_bytes())
        data[len(data) // 2] ^= 0xFF
        server.add(f"/rel/{release.archive.name}", bytes(data))
        env = {"HOME": str(tmp_path / "home"), "PATH": str(shim_path(tmp_path / "bin")),
               "NEUTRALINO_RELEASE_BASE": f"{server.url}/rel"}  # fmt: skip
        r = run_installer(release, env)
    assert r.returncode == 1 and "checksum verification" in r.stderr
    assert not (install_root(tmp_path / "home") / "versions" / "1.0.0").exists()


def github_project(tmp_path: Path, runtime: Path, github_url: str | None = None) -> ReleaseResult:
    project = make_project(tmp_path / "proj", "1.0.0", "https://example.invalid/m.json")
    toml = (project / "app.toml").read_text()
    extra = f'\ngithub_url = "{github_url}"' if github_url else ""
    toml = toml.replace('provider = "url"', 'provider = "github"').replace(
        'url = "https://example.invalid/m.json"',
        'repository = "owner/private-app"\nauth = "auto"' + extra,
    )
    (project / "app.toml").write_text(toml)
    return build_release(project, tmp_path / "out", runtime_path=runtime)


# github.com keeps the plain OWNER/REPO form of `gh -R`; an Enterprise host
# (UPD-005) is named in -R and in `gh auth status --hostname` (audit of R1.11).
@pytest.mark.parametrize(
    ("github_url", "host", "gh_repo"),
    [
        (None, "github.com", "owner/private-app"),
        ("https://ghe.example.test", "ghe.example.test", "ghe.example.test/owner/private-app"),
    ],
)
def test_private_install_through_gh(
    tmp_path: Path, runtime: Path, github_url: str | None, host: str, gh_repo: str
) -> None:
    release = github_project(tmp_path, runtime, github_url)
    bindir = shim_path(tmp_path / "bin", curl=False)
    calls = tmp_path / "calls.jsonl"
    log = f"import json, os, sys\nopen({str(calls)!r}, 'a').write(json.dumps([os.path.basename(sys.argv[0]), *sys.argv[1:]]) + '\\n')\n"
    # public download refused (as for a private repository): curl fails, never touches a network
    write_script(bindir / "curl", log + "sys.exit(22)\n")
    write_script(
        bindir / "gh",
        log
        + f"""
import shutil
args = sys.argv[1:]
if args[:2] == ["auth", "status"]:
    sys.exit(0 if args[2:] == ["--hostname", {host!r}] else 1)
if args[:2] == ["release", "download"]:
    name = args[args.index("-p") + 1]
    dest = args[args.index("-D") + 1]
    assert args[args.index("-R") + 1] == {gh_repo!r}
    shutil.copy(os.path.join({str(release.out_dir)!r}, name), os.path.join(dest, name))
    sys.exit(0)
sys.exit(1)
""",
    )
    env = {"HOME": str(tmp_path / "home"), "PATH": str(bindir)}
    r = run_installer(release, env)
    assert r.returncode == 0, r.stderr + r.stdout
    assert "downloading the latest release of owner/private-app with gh" in r.stdout
    made = [json.loads(line) for line in calls.read_text().splitlines()]
    assert made[0] == ["curl", "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                       "--max-redirs", "5", "--retry", "2", "--connect-timeout", "15", "--max-time",
                       "600", "-o", made[0][-2],
                       f"https://{host}/owner/private-app/releases/latest/download/manifest.json"]  # fmt: skip
    assert [c[1:3] for c in made[1:]] == [["auth", "status"], ["release", "download"],
                                          ["release", "download"], ["release", "download"]]  # fmt: skip
    assert Layout(install_root(tmp_path / "home")).read_pointer().current == "1.0.0"


def test_private_install_without_gh_fails_clearly(tmp_path: Path, runtime: Path) -> None:
    release = github_project(tmp_path, runtime)
    bindir = shim_path(tmp_path / "bin", curl=False)
    write_script(bindir / "curl", "import sys\nsys.exit(22)\n")
    r = run_installer(release, {"HOME": str(tmp_path / "home"), "PATH": str(bindir)})
    assert r.returncode == 1 and "install the GitHub CLI and run 'gh auth login'" in r.stderr
    write_script(bindir / "gh", "import sys\nsys.exit(1)\n")  # installed, not logged in
    r = run_installer(release, {"HOME": str(tmp_path / "home"), "PATH": str(bindir)})
    assert r.returncode == 1 and "not logged in" in r.stderr


# ---------------------------------------------------- real Neutralino launches


def make_generated_project(
    dest: Path, version: str, manifest_url: str, behaviour: str = "good"
) -> Path:
    """F07-03: the E2E app in the layout ``neutralino init`` generates: the
    version only in pyproject.toml, the package's _app_metadata.json, the root
    app.py shim, the frontend inside the package, the updater found the way the
    generated ``updates`` feature finds it (``UpdateManager.from_environment``),
    ``[updates]`` in the generated app.toml."""
    from neutralino import cli

    if dest.exists():
        shutil.rmtree(dest)
    argv = ["init", str(dest), "--name", "Updates E2E", "--app-id", APP_ID, "--feature", "none"]
    assert cli.main(argv) == 0
    pyproject = (dest / "pyproject.toml").read_text(encoding="utf-8")
    assert 'version = "0.1.0"' in pyproject
    (dest / "pyproject.toml").write_text(
        pyproject.replace('version = "0.1.0"', f'version = "{version}"', 1), encoding="utf-8"
    )
    with (dest / "app.toml").open("a", encoding="utf-8") as f:
        f.write(
            f'\n[updates]\nenabled = true\nprovider = "url"\nurl = "{manifest_url}"\n'
            'check_on_startup = true\ncheck_interval_hours = 0\nactivation = "next-start"\n'
            "keep_versions = 2\n"
        )
    pkg = dest / "updates_e2e"
    code = APP_PY.replace("@BEHAVIOUR@", behaviour)
    for old, new in (
        ("from neutralino import Application", "from neutralino import Application, app_metadata"),
        (
            'config = load_config(HERE / "app.toml")',
            "updates = UpdateManager.from_environment()\nconfig = updates.config\n"
            "META = app_metadata()",
        ),
        ("updates = UpdateManager(config)\n", ""),
        ('record = {"version": config.app.version,', 'record = {"version": META.version,'),
        ('resources="frontend"', 'resources=HERE / "frontend"'),
        ('if __name__ == "__main__":\n    app.run()', "def main():\n    app.run()"),
    ):
        assert old in code, old
        code = code.replace(old, new)
    (pkg / "app.py").write_text(code, encoding="utf-8")
    fe = pkg / "frontend"
    fe.mkdir()
    (fe / "index.html").write_text(INDEX, encoding="utf-8")
    (fe / "main.js").write_text(MAIN_JS, encoding="utf-8")
    for name in ("neutralino.js", "python-bridge.mjs"):
        shutil.copy2(BRIDGE / name, fe / name)
    shim = (dest / "app.py").read_text(encoding="utf-8")
    assert "from updates_e2e.app import main" in shim
    return dest


LAYOUTS = {"plain": make_project, "uv": make_uv_project, "generated": make_generated_project}


class Releases:
    """Builds versions of the E2E app and serves the latest from a local server."""

    def __init__(self, tmp: Path, runtime: Path, server: FakeServer, layout: str) -> None:
        self.tmp, self.runtime, self.server = tmp, runtime, server
        self.manifest_url = f"{server.url}/rel/manifest.json"
        self.make = LAYOUTS[layout]

    def build(self, version: str, behaviour: str = "good") -> ReleaseResult:
        project = self.make(self.tmp / f"src-{version}", version, self.manifest_url, behaviour)
        return build_release(project, self.tmp / f"out-{version}", runtime_path=self.runtime)

    def serve(self, release: ReleaseResult) -> None:
        publish(self.server, release)


# "uv": the init --uv layout, versions only in pyproject.toml (spec 23 M4);
# "generated": what neutralino init writes today (F07-03).
@pytest.fixture(params=["plain", "uv", "generated"])
def releases(tmp_path: Path, runtime: Path, request: pytest.FixtureRequest) -> Iterator[Releases]:
    with FakeServer("release") as server:
        yield Releases(tmp_path, runtime, server, request.param)


def launch(wrapper: Path, env: dict[str, str], timeout: float = 120) -> int:
    proc = subprocess.Popen([str(wrapper)], env=env, preexec_fn=native.child_preexec(),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
        raise AssertionError(
            f"app did not exit within {timeout}s:\n{out.decode(errors='replace')[-3000:]}"
        ) from None
    if proc.returncode not in (0, 3):
        print(out.decode(errors="replace")[-3000:])
    return proc.returncode


def runs(status: Path) -> list[dict[str, Any]]:
    found = sorted(status.glob("run-*.json"), key=lambda p: p.stat().st_mtime_ns)
    return [json.loads(p.read_text()) for p in found]


@pytest.mark.native
@pytest.mark.slow
def test_update_trial_confirm_and_rollback_with_real_runtime(
    tmp_path: Path, releases: Releases, sandbox: native.Sandbox
) -> None:
    status = tmp_path / "status"
    status.mkdir()
    bindir = shim_path(tmp_path / "bin")
    env = sandbox.env({"PATH": f"{bindir}:{sandbox.env()['PATH']}", "UPDATES_E2E_STATUS": str(status),
                       "NEUTRALINO_RELEASE_BASE": f"{releases.server.url}/rel"})  # fmt: skip
    home = Path(env["HOME"])
    root = install_root(home)
    shutil.rmtree(root, ignore_errors=True)  # the sandbox is shared by the session
    lay = Layout(root)

    # first install of 1.0.0 with the generated installer, from the local release server
    v100 = releases.build("1.0.0")
    releases.serve(v100)
    r = run_installer(v100, env)
    assert r.returncode == 0, r.stderr + r.stdout
    wrapper = home / ".local" / "bin" / APP_ID

    # user data and settings the updates must never touch
    data_file = home / ".local" / "share" / APP_ID / "inventory.db"
    settings = home / ".config" / APP_ID / "settings.json"
    for f, text in ((data_file, "rows"), (settings, '{"theme": "dark"}')):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)

    # 1.1.0 is published; 1.0.0 runs, its page calls the backend, it finds and stages 1.1.0
    releases.serve(releases.build("1.1.0"))
    assert launch(wrapper, env) == 0
    run = runs(status)[-1]
    assert run["version"] == "1.0.0" and run["page_title"] == "Updates E2E"
    assert run["confirmed"] is False  # a fresh install is trusted, there is no trial
    assert (run["check"], run["latest"], run["pending_restart"]) == ("staged", "1.1.0", True)
    assert run["root"] == str(root)
    assert lay.read_pointer().pending == "1.1.0"

    # next start activates 1.1.0 as a trial; its page is ready -> confirm_healthy()
    assert launch(wrapper, env) == 0
    run = runs(status)[-1]
    assert (run["version"], run["confirmed"], run["check"]) == ("1.1.0", True, "no-update")
    p = lay.read_pointer()
    assert (p.current, p.previous, p.trial, p.pending) == ("1.1.0", "1.0.0", None, None)

    # a broken 1.2.0 is published and staged by the running 1.1.0
    releases.serve(releases.build("1.2.0", behaviour="broken"))
    assert launch(wrapper, env) == 0
    run = runs(status)[-1]
    assert (run["version"], run["confirmed"], run["check"]) == ("1.1.0", False, "staged")

    # 1.2.0 starts as a trial and exits non-zero without confirming
    assert launch(wrapper, env) == 3
    assert list(status.glob("broken-1.2.0-*"))
    assert lay.read_pointer().trial == "1.2.0"

    # the next launch rolls back to 1.1.0 and quarantines 1.2.0, which is never staged again
    n = len(runs(status))
    assert launch(wrapper, env) == 0
    assert len(runs(status)) == n + 1
    run = runs(status)[-1]
    assert (run["version"], run["check"], run["latest"]) == ("1.1.0", "quarantined", "1.2.0")
    p = lay.read_pointer()
    assert (p.current, p.trial, p.pending, p.quarantined) == ("1.1.0", None, None, ["1.2.0"])
    assert not (root / "versions" / "1.2.0").exists()
    assert "rolling back to 1.1.0" in (root / "launcher.log").read_text()

    # user data and settings untouched by install, update, trial and rollback
    assert data_file.read_text() == "rows" and settings.read_text() == '{"theme": "dark"}'
    managed = {"versions", "staging", "quarantine", "current.json", "current.json.bak",
               "launcher.py", "launcher.log", "install.lock", ".launch.lock"}  # fmt: skip
    assert set(os.listdir(root)) - managed == {"inventory.db"}

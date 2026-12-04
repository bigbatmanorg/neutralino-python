"""Managed install with a compiled dependency (NumPy), updates from a loopback release server,
restart into a staged version, rollback of a broken release, persistent user data, and the
GitHub private-repository auth path against a fake API. Real runtime on a private Xvfb."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import screenshot, wait_for
from fakeserver import ReleaseServer

APP_DIR = Path(__file__).resolve().parents[1]
APP_ID = "org.cleanroom.numpyupd"
NEUTRALINO = str(Path(sys.executable).parent / "neutralino")
WHEELHOUSE = Path(os.environ.get("NUMPYUPD_WHEELHOUSE", APP_DIR.parent / "wheelhouse"))
PY312 = shutil.which("python3.12") or str(Path.home() / ".local/bin/python3.12")


@pytest.fixture(scope="module")
def wheelhouse():
    if not list(WHEELHOUSE.glob("numpy-2.2.6-cp312-*.whl")):
        # the only network step (served from pip's cache when warm)
        subprocess.run([PY312, "-m", "pip", "download", "--only-binary=:all:", "--no-deps",
                        "--dest", str(WHEELHOUSE), "numpy==2.2.6"], check=True, timeout=600)
    return WHEELHOUSE


@pytest.fixture
def env312(app_env, tmp_path):
    """app_env plus a PATH holding python3.12 (CPython with ensurepip) for the installers."""
    pybin = tmp_path / "pybin"
    pybin.mkdir()
    (pybin / "python3.12").symlink_to(PY312)
    return {**app_env, "PATH": f"{pybin}:{app_env['PATH']}", "PYTHON": "python3.12"}


def make_release(version: str, url: str, wheelhouse: Path, work: Path, broken: bool = False) -> Path:
    src = work / f"src-{version}"
    shutil.copytree(APP_DIR, src, ignore=shutil.ignore_patterns(
        "tests", "evidence", ".pytest*", "__pycache__", "dist", "logs"))
    toml = (src / "app.toml").read_text()
    toml = toml.replace('version = "1.0.0"', f'version = "{version}"')
    toml = toml.replace("http://127.0.0.1:8000/manifest.json", url)
    (src / "app.toml").write_text(toml)
    if broken:  # a real regression: the matrix is no longer square, numpy raises at start
        code = (src / "app.py").read_text()
        assert "reshape(3, 3) + np.eye(3)" in code
        (src / "app.py").write_text(code.replace("reshape(3, 3) + np.eye(3)", "reshape(3, 3)[:, :2]", 1))
    out = work / "releases" / version
    proc = subprocess.run([NEUTRALINO, "release", "--mode", "managed", "--python-version", "3.12",
                           "--wheelhouse", str(wheelhouse), "--project", str(src), "--out", str(out)],
                          capture_output=True, text=True, timeout=600)
    print(proc.stdout, proc.stderr)
    assert proc.returncode == 0
    return out


def publish(release: Path, site: Path) -> None:
    site.mkdir(exist_ok=True)
    for f in release.iterdir():
        shutil.copy2(f, site / f.name)


def pointer(root: Path) -> dict:
    return json.loads((root / "current.json").read_text())


def journal(root: Path) -> list[dict]:
    p = root / "journal.jsonl"
    return [json.loads(x) for x in p.read_text().splitlines()] if p.exists() else []


def launch(env, *args, timeout=180) -> subprocess.CompletedProcess:
    cmd = Path(env["HOME"]) / ".local/bin" / APP_ID
    proc = subprocess.run([str(cmd), *args], env=env, capture_output=True, text=True, timeout=timeout)
    print(f"$ {cmd.name} {' '.join(args)} -> {proc.returncode}\n{proc.stdout}{proc.stderr}")
    return proc


def test_install_update_restart_rollback(wheelhouse, env312, display, tmp_path):
    env = env312
    site = tmp_path / "site"
    site.mkdir()
    with ReleaseServer(site) as srv:
        url = f"{srv.base}/site/manifest.json"
        rel = {v: make_release(v, url, wheelhouse, tmp_path) for v in ("1.0.0", "2.0.0")}
        rel["3.0.0"] = make_release("3.0.0", url, wheelhouse, tmp_path, broken=True)
        for v, d in rel.items():
            m = json.loads((d / "manifest.json").read_text())
            assert m["version"] == v and m["applicationId"] == APP_ID

        # -- 1. first install of 1.0.0 with the release's install.sh from the loopback server --
        publish(rel["1.0.0"], site)
        inst = subprocess.run(["sh", str(rel["1.0.0"] / "install.sh")],
                              env={**env, "NEUTRALINO_RELEASE_BASE": f"{srv.base}/site"},
                              capture_output=True, text=True, timeout=600)
        print(inst.stdout, inst.stderr)
        assert inst.returncode == 0
        root = Path(env["XDG_DATA_HOME"]) / APP_ID
        assert pointer(root)["current"] == "1.0.0"
        v1 = root / "versions/1.0.0"
        assert (v1 / "boot.py").is_file() and (v1 / "venv/bin/python").exists()
        got = {r["path"] for r in srv.requests}
        assert {"/site/manifest.json", "/site/SHA256SUMS",
                f"/site/{APP_ID}-1.0.0-linux-x86_64.tar.gz"} <= got
        # the compiled dependency lives in this version's own venv (CPython 3.12)
        probe = subprocess.run([str(v1 / "venv/bin/python"), "-c",
                                "import sys, numpy; print(sys.version_info[:2], numpy.__version__, numpy.__file__)"],
                               capture_output=True, text=True, check=True)
        assert "(3, 12) 2.2.6" in probe.stdout and str(v1 / "venv") in probe.stdout
        # user data written by the user, beside versions/
        user_file = root / "my-notes.txt"
        user_file.write_text("written by the user before any update\n")

        # -- 2. 1.0.0 runs: NumPy works, nothing newer yet --
        r = launch(env, "--auto")
        assert r.returncode == 0
        j = journal(root)
        assert [(e["version"], e["event"]) for e in j] == [("1.0.0", "ready"), ("1.0.0", "check")]
        assert j[0]["det"] == -2.0 and j[0]["numpy"] == "2.2.6" and j[0]["python"].startswith("3.12")
        assert j[1]["status"] == "no-update"

        # -- 3. publish 2.0.0; 1.0.0 checks, stages it, and restarts into it (relaunch) --
        publish(rel["2.0.0"], site)
        cli = subprocess.run([NEUTRALINO, "updates", "check", "--app-id", APP_ID, "--json"], env=env,
                             capture_output=True, text=True, timeout=120)
        assert cli.returncode == 0, cli.stderr
        assert json.loads(cli.stdout)["status"] == "available" and json.loads(cli.stdout)["latest"] == "2.0.0"
        n = len(journal(root))
        r = launch(env, "--auto", "--restart")
        assert r.returncode == 0
        new = journal(root)[n:]
        assert [(e["version"], e["event"]) for e in new] == [
            ("1.0.0", "ready"), ("1.0.0", "check"), ("2.0.0", "ready"), ("2.0.0", "check")]
        assert new[1]["status"] == "staged" and new[1]["latest"] == "2.0.0"
        assert new[2]["confirmed"] is True and new[2]["det"] == -2.0 and new[2]["numpy"] == "2.2.6"
        assert new[3]["status"] == "no-update"
        assert new[0]["pid"] == new[2]["pid"]  # relaunch exec'd the launcher in the same process
        p = pointer(root)
        assert p["current"] == "2.0.0" and p["previous"] == "1.0.0"
        assert p.get("trial") is None and p.get("pending") is None
        assert (root / "versions/2.0.0/venv/bin/python").exists()
        assert not (root / "versions/2.0.0/wheelhouse").exists()  # removed after the offline venv build

        # -- 4. publish the broken 3.0.0: 2.0.0 stages it; 3.0.0 fails its trial; rollback --
        publish(rel["3.0.0"], site)
        r = launch(env, "--auto")
        assert r.returncode == 0
        assert journal(root)[-1]["status"] == "staged" and journal(root)[-1]["latest"] == "3.0.0"
        assert pointer(root)["pending"] == "3.0.0"
        n = len(journal(root))
        r = launch(env, "--auto")
        assert r.returncode != 0 and "LinAlgError" in r.stderr
        assert journal(root)[n:] == []  # 3.0.0 never reached a window
        assert pointer(root)["current"] == "3.0.0" and pointer(root)["trial"] == "3.0.0"
        r = launch(env, "--auto")
        assert r.returncode == 0
        after = journal(root)[n:]
        assert [(e["version"], e["event"]) for e in after] == [("2.0.0", "ready"), ("2.0.0", "check")]
        assert after[1]["status"] == "quarantined"
        p = pointer(root)
        assert p["current"] == "2.0.0" and "3.0.0" in p["quarantined"]
        assert (root / "quarantine/3.0.0").is_dir() and not (root / "versions/3.0.0").exists()
        assert "rolling back to 2.0.0" in (root / "launcher.log").read_text()

        # -- 5. user data survived every install, update and rollback --
        assert user_file.read_text() == "written by the user before any update\n"
        assert len(journal(root)) == 10 and not list(root.glob("versions/*/journal.jsonl"))

        # -- 6. the window of the running 2.0.0 (screenshot), closed with Ctrl-C --
        cmd = Path(env["HOME"]) / ".local/bin" / APP_ID
        n = len(journal(root))
        proc = subprocess.Popen([str(cmd)], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        try:
            wait_for(lambda: len(journal(root)) > n, 90, "2.0.0 window ready", proc)
            assert journal(root)[-1]["pid"] == proc.pid and journal(root)[-1]["version"] == "2.0.0"
            shots = APP_DIR / "evidence"
            shots.mkdir(exist_ok=True)
            screenshot(display, shots / "numpyupd-2.0.0.png")
        finally:
            if proc.poll() is None:
                os.kill(proc.pid, signal.SIGINT)
            code = proc.wait(60)
        assert code == 0

        # -- 7. uninstall keeps the user's data --
        un = subprocess.run(["sh", str(rel["1.0.0"] / "install.sh"), "--uninstall"], env=env,
                            capture_output=True, text=True, timeout=60)
        assert un.returncode == 0
        assert not (root / "versions").exists() and not cmd.exists()
        assert user_file.read_text() == "written by the user before any update\n"
        assert (root / "journal.jsonl").exists()


FAKE_GH = """#!/bin/sh
[ "$1 $2" = "auth token" ] || exit 2
echo "{token}"
"""


def run_github_probe(env, srv_base, storage_base, root, auth, gh_env, stage=False):
    """Run UpdateManager + GitHubSource(api=<fake>) in a fresh process; return its JSON report."""
    script = f"""
import json, sys
from pathlib import Path
import neutralino.updates as u
cfg = u.load_config({str(APP_DIR / 'app.toml')!r})
src = u.GitHubSource("owner/app", application_id=cfg.app.id, auth={auth!r}, api={srv_base!r},
                     env={gh_env!r}, gh_candidates=("/nonexistent/gh",))
m = u.UpdateManager(cfg, u.InstallPaths(Path({str(root)!r})), source=src, running_version="1.0.0")
out = {{}}
try:
    r = m.check()
    out.update(status=r.status.value, latest=r.latest_version)
    if {stage!r}:
        out["staged"] = m.download_and_stage(r).status.value
except u.UpdateError as e:
    out.update(error=type(e).__name__, message=str(e), hint=getattr(e, "hint", None))
print(json.dumps(out))
"""
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_github_private_auth(wheelhouse, env312, tmp_path):
    env = env312
    fakebin = tmp_path / "fakebin"
    fakebin.mkdir()
    (fakebin / "gh").write_text(FAKE_GH.format(token="gh-cli-token"))
    (fakebin / "gh").chmod(0o755)
    site = tmp_path / "site"
    site.mkdir()
    with ReleaseServer(site) as storage, \
            ReleaseServer(site, token="s3cret", private=True, storage=storage) as api:
        root = Path(env["XDG_DATA_HOME"]) / APP_ID
        for v in ("1.0.0", "2.0.0"):
            d = make_release(v, "http://127.0.0.1:9/manifest.json", wheelhouse, tmp_path)
            shutil.copytree(d, site / v)
            api.releases.append({"tag": f"v{v}", "dir": site / v})
        # install 1.0.0 (managed installer from the extracted archive's install.sh)
        inst = subprocess.run(["sh", str(site / "1.0.0" / "install.sh")],
                              env={**env, "NEUTRALINO_RELEASE_BASE": f"{storage.base}/storage/1.0.0"},
                              capture_output=True, text=True, timeout=600)
        assert inst.returncode == 0, inst.stderr
        nopath = "/nonexistent"

        # missing token (no GH_TOKEN, no gh anywhere): refused before any request
        n = len(api.requests)
        out = run_github_probe(env, api.base, storage.base, root, "private", {"PATH": nopath})
        assert out["error"] == "GhMissingError"
        assert api.requests[n:] == []

        # wrong token: the fake API refuses it (401) -> UnauthorizedError
        n = len(api.requests)
        out = run_github_probe(env, api.base, storage.base, root, "private", {"PATH": nopath, "GH_TOKEN": "wrong"})
        assert out["error"] == "UnauthorizedError"
        assert [r["headers"].get("authorization") for r in api.requests[n:]] == ["Bearer wrong"]

        # private repo, auth=public: anonymous only -> 404 -> NotFoundError, no header sent
        n = len(api.requests)
        out = run_github_probe(env, api.base, storage.base, root, "public", {"PATH": nopath, "GH_TOKEN": "s3cret"})
        assert out["error"] in ("NotFoundError", "NoReleaseError"), out
        assert all("authorization" not in r["headers"] for r in api.requests[n:])

        # auth=auto with the gh CLI token (fake gh on PATH): anonymous first, then gh's token
        api.token = "gh-cli-token"
        n = len(api.requests)
        out = run_github_probe(env, api.base, storage.base, root, "auto", {"PATH": str(fakebin)})
        assert out == {"status": "available", "latest": "2.0.0"}, out
        auths = [r["headers"].get("authorization") for r in api.requests[n:]]
        print("auto:", [(r["path"], r["headers"].get("authorization")) for r in api.requests[n:]])
        first = auths.index("Bearer gh-cli-token")
        assert first >= 1 and auths[:first] == [None] * first  # anonymous attempts first
        assert auths[first:] == ["Bearer gh-cli-token"] * (len(auths) - first)

        # correct token, private: check + download + stage 2.0.0
        api.token = "s3cret"
        n, ns = len(api.requests), len(storage.requests)
        out = run_github_probe(env, api.base, storage.base, root, "private",
                               {"PATH": nopath, "GH_TOKEN": "s3cret"}, stage=True)
        assert out == {"status": "available", "latest": "2.0.0", "staged": "staged"}, out
        reqs = api.requests[n:]
        assert reqs and all(r["headers"].get("authorization") == "Bearer s3cret" for r in reqs)
        assert any(r["path"].endswith("/releases/latest") for r in reqs)
        assert any("/releases/assets/" in r["path"] and r["path"].endswith(".tar.gz") for r in reqs)
        # the redirected storage host received the downloads but never the token
        sreqs = storage.requests[ns:]
        assert any(r["path"].endswith("2.0.0-linux-x86_64.tar.gz") for r in sreqs)
        assert all("authorization" not in r["headers"] for r in sreqs)
        p = pointer(root)
        assert p["current"] == "1.0.0" and p["pending"] == "2.0.0"
        assert (root / "versions/2.0.0/venv/bin/python").exists()

"""The new CLI commands from a freshly built wheel, installed offline outside
the repository (package data present: templates, contracts, placeholders,
renderer). Spaces and non-ASCII characters in every path."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


@pytest.mark.slow
def test_fresh_wheel_offline_cli(tmp_path: Path) -> None:
    uv = shutil.which("uv")
    unshare = shutil.which("unshare")
    if uv is None or unshare is None:
        pytest.skip("BLOCKED: uv and unshare(1) are needed for the offline wheel check")
    if subprocess.run([unshare, "-rn", "true"], capture_output=True).returncode != 0:
        pytest.skip("BLOCKED: unshare -rn not permitted here")
    root = tmp_path / "wheel test ✓"
    dist = root / "dist"
    subprocess.run(
        [uv, "build", "--wheel", "--out-dir", str(dist)],
        cwd=REPO,
        check=True,
        capture_output=True,
        timeout=300,
    )
    wheel = next(dist.glob("*.whl"))
    venv = root / "venv"
    # The interpreter whose dependencies are in the uv cache (offline install).
    subprocess.run(
        [uv, "venv", "--quiet", "--python", sys.executable, str(venv)],
        check=True,
        capture_output=True,
    )
    r = subprocess.run(
        [
            unshare,
            "-rn",
            uv,
            "pip",
            "install",
            "--quiet",
            "--offline",
            "--python",
            str(venv / "bin" / "python"),
            str(wheel),
        ],
        capture_output=True,
        text=True,
        timeout=300,
    )
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: dependencies not in the uv cache ({r.stderr.strip()[-200:]})")
    assert r.returncode == 0, r.stderr
    home = root / "home"
    home.mkdir(mode=0o700)  # the runtime cache refuses group-writable parents
    env = {
        "HOME": str(home),
        "PATH": f"{venv / 'bin'}:/usr/bin:/bin",
        "LANG": "C.UTF-8",
        "XDG_CACHE_HOME": str(home / "cache"),
    }

    def cli(*argv: str, cwd: Path = root) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [unshare, "-rn", str(venv / "bin" / "neutralino"), *argv],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    for template in ("python-ui", "hybrid", "vanilla", "react"):
        dest = root / f"app {template} é"
        r = cli("init", str(dest), "--template", template, "--name", "Wheel App é")
        assert r.returncode == 0, r.stderr
        meta = tomllib.loads((dest / "app.toml").read_text())
        assert meta["app"]["name"] == "Wheel App é"
    assert (root / "app react é" / "wheel_app_e" / "components" / "widget.mjs").is_file()
    assert (root / "app react é" / "wheel_app_e" / "_app_metadata.json").is_file()
    r = cli("components", "list", "--json")
    assert r.returncode == 0 and "Button" in {c["name"] for c in json.loads(r.stdout)}
    r = cli("components", "describe", "TextInput", "--json")
    assert r.returncode == 0 and json.loads(r.stdout)["name"] == "TextInput"
    r = cli("examples", "list", "--json")
    assert r.returncode == 0 and isinstance(json.loads(r.stdout), list)
    r = cli("skills", "list", "--json")
    assert r.returncode == 0
    assert {s["name"] for s in json.loads(r.stdout)} == {
        f"neutralino-{n}"
        for n in ("python", "ui", "native", "frontend", "rpc", "app-patterns", "packaging",
                  "updates", "maintenance")
    }  # fmt: skip
    r = cli("skills", "export", str(root / "skills out"))
    assert r.returncode == 0, r.stderr
    assert len(list((root / "skills out").glob("*/SKILL.md"))) == 9
    r = cli("docs", "export", str(root / "docs out"))
    assert r.returncode == 0, r.stderr
    assert (root / "docs out" / "llms.txt").is_file()
    assert (root / "docs out" / "reference" / "native.md").is_file()
    # The Explorer ships in the wheel (P06); with no cached runtime and no
    # network it fails because the runtime is missing, not because the
    # Explorer is. (Until b7d84c3 this passed only because a loose umask made
    # it fail earlier, on a group-writable cache root.) Its real launch is
    # tests/integration/test_explorer_install.py.
    r = cli("explorer")
    assert r.returncode == 1, r.stderr
    assert "the Explorer is not installed" not in r.stderr, r.stderr
    assert "Neutralino runtime 6.11.0 is not installed" in r.stderr, r.stderr
    r = cli("doctor", "--json")
    checks = {c["check"]: c for c in json.loads(r.stdout)["checks"]}
    assert checks["ui-renderer"]["status"] == "ok", checks["ui-renderer"]
    assert str(venv) in checks["ui-renderer"]["detail"]
    assert str(REPO / "src") not in r.stdout

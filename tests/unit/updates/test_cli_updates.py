"""``neutralino release`` and ``neutralino updates check`` (P07.07 CLI wiring).

Real loopback release servers, real files; the release builds use the pinned
runtime (skipped only when it is not fetched)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli
from neutralino.updates._layout import Layout, set_initial
from neutralino.updates.manifest import current_platform
from tests.support import native
from tests.support.release_server import FakeServer
from tests.support.update_apps import APP_ID as E2E_APP_ID
from tests.support.update_apps import make_project
from tests.unit.updates.conftest import APP_ID, install_version, publish, toml_text


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def app_toml(path: Path, url: str, version: str = "1.0.0") -> Path:
    doc: dict[str, Any] = {
        "app": {"id": APP_ID, "name": "Inventory", "version": version, "entry": "app.py"},
        "updates": {"enabled": True, "provider": "url", "url": url},
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(toml_text(doc))
    return path


@pytest.mark.parametrize(
    "argv",
    [
        ["updates", "check"],
        ["updates", "check", "--config", "a.toml", "--app-id", "x.y"],
        ["release", "--out", "o", "--wheelhouse", "w"],
        ["release", "--out", "o", "--python-version", "3.12"],
        ["release"],
    ],
)
def test_usage_errors(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == cli.EXIT_USAGE


def test_check_a_project_config(
    tmp_path: Path, server: FakeServer, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    host = current_platform()  # the CLI checks for this machine's build (Windows too)
    toml = app_toml(tmp_path / "proj" / "app.toml", publish(server, "1.1.0", platform=host))
    code, out, _ = run(capsys, "updates", "check", "--config", str(toml))
    assert code == 0 and "version 1.1.0 is available (running 1.0.0)" in out
    code, out, _ = run(capsys, "updates", "check", "--config", str(toml), "--json")
    doc = json.loads(out)
    assert code == 0 and (doc["status"], doc["current"], doc["latest"]) == (
        "available", "1.0.0", "1.1.0")  # fmt: skip
    app_toml(toml, publish(server, "1.0.0", platform=host))
    code, out, _ = run(capsys, "updates", "check", "--config", str(toml))
    assert code == 0 and "1.0.0 is up to date" in out
    # updates disabled: says so, exit 0
    toml.write_text(toml.read_text().replace("enabled = true", "enabled = false"))
    code, out, _ = run(capsys, "updates", "check", "--config", str(toml))
    assert code == 0 and "disabled" in out


def test_manual_check_failures_are_actionable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    with FakeServer() as s:  # closed right away: nothing listens on that port any more
        url = f"{s.url}/rel/manifest.json"
    toml = app_toml(tmp_path / "app.toml", url)
    code, out, err = run(capsys, "updates", "check", "--config", str(toml))
    assert code == cli.EXIT_FAILED and out == ""
    assert err.startswith("error: update check failed:") and "check the network" in err
    code, out, _ = run(capsys, "updates", "check", "--config", str(toml), "--json")
    doc = json.loads(out)
    assert code == cli.EXIT_FAILED and doc["error"] == "NetworkError" and doc["hint"]
    # invalid app.toml: validation error (3); a missing one too
    (tmp_path / "bad.toml").write_text("[app]\nid = 'x'\nbogus = 1\n")
    assert run(capsys, "updates", "check", "--config", str(tmp_path / "bad.toml"))[0] == 3
    assert run(capsys, "updates", "check", "--config", str(tmp_path / "none.toml"))[0] == 3


@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="asserts the Linux XDG layout; Windows: %APPDATA%, macOS: ~/Library",
)
def test_check_and_stage_an_installed_app(
    tmp_path: Path, server: FakeServer, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("NEUTRALINO_UPDATE_ROOT", raising=False)
    code, _, err = run(capsys, "updates", "check", "--app-id", APP_ID)
    assert code == cli.EXIT_VALIDATION and "is not installed" in err
    root = tmp_path / "data" / APP_ID
    v = install_version(root, "1.0.0")
    app_toml(v / "app" / "app.toml", publish(server, "1.1.0"))
    set_initial(Layout(root), "1.0.0")
    code, out, _ = run(capsys, "updates", "check", "--app-id", APP_ID, "--stage")
    assert code == 0 and "1.1.0 is ready and starts at the next launch" in out
    assert Layout(root).read_pointer().pending == "1.1.0"
    code, out, _ = run(capsys, "updates", "check", "--app-id", APP_ID, "--json")
    assert json.loads(out)["status"] == "staged"


@pytest.fixture
def pinned(monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing (run tools/fetch_upstream.py)")
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(binary))
    return binary


def test_release_command_writes_local_files_only(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path / "proj", "1.2.0", "https://example.org/x/manifest.json")
    out_dir = tmp_path / "out"
    code, out, err = run(capsys, "release", "--project", str(project), "--out", str(out_dir))
    assert code == 0, err
    names = sorted(p.name for p in out_dir.iterdir())
    assert names == sorted(["SHA256SUMS", "install.sh", "manifest.json",
                            f"{E2E_APP_ID}-1.2.0-linux-x86_64.tar.gz"])  # fmt: skip
    assert "nothing was published" in out
    manifest = json.loads((out_dir / "manifest.json").read_text())
    assert manifest["version"] == "1.2.0"
    # refusals are validation errors (3), never a traceback
    bad = ["release", "--project", str(project), "--out", str(tmp_path / "o2")]
    assert run(capsys, *bad, "--base-url", "http://example.org/")[0] == 3
    assert run(capsys, *bad, "--mode", "managed", "--version", "9.9.9")[0] == 3
    assert run(capsys, *bad, "--platform", "linux-mips")[0] == 3

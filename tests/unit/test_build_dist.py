"""tools/build_dist.py: the canonical release build refuses incomplete artifacts
(remediation R1), and generate_docs packs examples correctly from a source
archive without .git (R10)."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "tools" / f"{name}.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


bd = _load("build_dist")
gd = _load("generate_docs")

JS = b"console.log(1)"
SOURCE: dict[str, bytes] = {
    "__init__.py": b"",
    "_data/renderer/index.html": b"<html>",
    "_data/renderer/assets/a.js": JS,
    "_data/renderer/manifest.json": json.dumps(
        {
            "files": {
                "index.html": hashlib.sha256(b"<html>").hexdigest(),
                "assets/a.js": hashlib.sha256(JS).hexdigest(),
            }
        }
    ).encode(),
    "_data/renderer/LICENSES/packages.json": b"{}",
    "_data/designer/index.html": b"<html>",
    "_data/designer/manifest.json": json.dumps(
        {"files": {"index.html": hashlib.sha256(b"<html>").hexdigest()}}
    ).encode(),
    "_data/designer/LICENSES/packages.json": b"{}",
    "_data/skills/s/SKILL.md": b"x",
    "_data/examples/e/app.py": b"x",
    "templates/t/app.py": b"x",
    "_data/docs/guide.md": b"x",
    "_data/explorer/app.py": b"x",
    "frontend/python-bridge.mjs": b"x",
}


def make_dist(out: Path, files: dict[str, bytes], sdist_extra: dict[str, bytes] | None = None):
    out.mkdir()
    with zipfile.ZipFile(out / "neutralino_python-1-py3-none-any.whl", "w") as z:
        for rel, data in files.items():
            z.writestr(f"neutralino/{rel}", data)
        for target in ("renderer", "designer"):
            z.writestr(
                f"neutralino_python-1.dist-info/licenses/src/neutralino/_data/{target}/LICENSES/packages.json",
                b"{}",
            )
    root = {"pyproject.toml": b"", "README.md": b"", "LICENSE": b"", "THIRD_PARTY_NOTICES.md": b""}
    root["PKG-INFO"] = b""
    with tarfile.open(out / "neutralino_python-1.tar.gz", "w:gz") as t:
        members = {f"src/neutralino/{r}": d for r, d in files.items()}
        members |= root | (sdist_extra or {})
        for name, data in members.items():
            info = tarfile.TarInfo(f"neutralino_python-1/{name}")
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> dict[str, bytes]:
    monkeypatch.setattr(bd, "expected_files", lambda: dict(SOURCE))
    return SOURCE


def test_complete_artifacts_pass(source: dict[str, bytes], tmp_path: Path) -> None:
    make_dist(tmp_path / "d", source)
    assert bd.verify(tmp_path / "d") == []


def test_wheel_without_the_renderer_is_rejected(source: dict[str, bytes], tmp_path: Path) -> None:
    files = {r: d for r, d in source.items() if not r.startswith("_data/renderer/")}
    make_dist(tmp_path / "d", files)
    errors = bd.verify(tmp_path / "d")
    assert "wheel: missing neutralino/_data/renderer/manifest.json" in errors
    assert "wheel: renderer manifest missing (run tools/build_assets.py)" in errors
    assert "sdist: renderer manifest missing (run tools/build_assets.py)" in errors


def test_wheel_without_the_designer_is_rejected(source: dict[str, bytes], tmp_path: Path) -> None:
    files = {r: d for r, d in source.items() if not r.startswith("_data/designer/")}
    make_dist(tmp_path / "d", files)
    errors = bd.verify(tmp_path / "d")
    assert "wheel: designer manifest missing (run tools/build_assets.py)" in errors
    files = dict(source)
    files["_data/designer/index.html"] = b"changed"
    shutil.rmtree(tmp_path / "d")
    make_dist(tmp_path / "d", files)
    assert "wheel: designer file missing or modified: index.html" in bd.verify(tmp_path / "d")


def test_modified_renderer_file_and_stray_sdist_file_are_rejected(
    source: dict[str, bytes], tmp_path: Path
) -> None:
    files = dict(source)
    files["_data/renderer/assets/a.js"] = b"evil()"
    make_dist(tmp_path / "d", files, sdist_extra={"tests/test_x.py": b""})
    errors = bd.verify(tmp_path / "d")
    assert "wheel: renderer file missing or modified: assets/a.js" in errors
    assert "wheel: differs from the source tree: neutralino/_data/renderer/assets/a.js" in errors
    assert "sdist: unexpected file outside src/neutralino: tests/test_x.py" in errors


@pytest.mark.parametrize(
    ("version", "ok"),
    [
        ("v20.18.3", False),
        ("v20.19.0", True),
        ("v21.7.0", False),
        ("v22.11.0", False),
        ("v22.12.0", True),
        ("v24.1.0", True),
    ],
)
def test_node_engines_range(version: str, ok: bool) -> None:
    assert bd.node_satisfies(version, "^20.19.0 || >=22.12.0") is ok


def test_pinned_node_satisfies_engines_and_ci_uses_the_pin() -> None:
    spec = json.loads((REPO / "package.json").read_text())["engines"]["node"]
    assert bd.node_satisfies((REPO / ".nvmrc").read_text().strip(), spec)
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    assert "node-version-file: .nvmrc" in ci
    assert 'node-version: "20"' not in ci
    assert "tools/build_dist.py" in ci


def test_run_launches_the_resolved_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    """On Windows npm is `npm.cmd`, which CreateProcess cannot find from the bare
    name `npm` (CI run 47419751343: FileNotFoundError). run() resolves it first."""
    seen: list[list[str]] = []
    monkeypatch.setattr(bd.shutil, "which", lambda name: rf"C:\node\{name}.cmd")
    monkeypatch.setattr(
        bd.subprocess,
        "run",
        lambda cmd, **kw: seen.append(cmd) or subprocess.CompletedProcess(cmd, 0),
    )
    bd.run(["npm", "ci"])
    assert seen == [[r"C:\node\npm.cmd", "ci"]]


def test_no_prepare_checks_the_generated_files_and_writes_nothing_in_the_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """--no-prepare (for tests that build while other tests read the staged
    renderer): the generators only run with --check, no npm, then the build.
    Found in F07: a rebuild in place made 27 native tests of the gate fail."""
    seen: list[list[str]] = []
    monkeypatch.setattr(bd, "run", lambda cmd, **kw: seen.append([str(c) for c in cmd]))
    monkeypatch.setattr(bd, "verify", lambda out: [])
    monkeypatch.setattr(bd, "write_sums", lambda out: None)
    assert bd.main(["--no-prepare", "--out", str(tmp_path / "dist")]) == 0
    generators = [c for c in seen if c[0] != "uv"]
    assert generators and all(c[-1] == "--check" for c in generators), seen
    assert not [c for c in seen if "npm" in c[0]]
    assert [c[:2] for c in seen if c[0] == "uv"] == [["uv", "build"]]
    with pytest.raises(SystemExit):
        bd.main(["--no-prepare", "--prepare-only"])


def test_run_reports_a_missing_executable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bd.shutil, "which", lambda name: None)
    with pytest.raises(bd.BuildError, match="npm not found on PATH"):
        bd.run(["npm", "ci"])


def test_bare_backend_build_without_renderer_fails(tmp_path: Path) -> None:
    """pyproject's license-files glob makes `uv build` refuse a tree without the renderer."""
    proj = tmp_path / "p"
    (proj / "src" / "neutralino").mkdir(parents=True)
    (proj / "src" / "neutralino" / "__init__.py").write_text("")
    for f in ("pyproject.toml", "README.md", "LICENSE", "THIRD_PARTY_NOTICES.md"):
        (proj / f).write_bytes((REPO / f).read_bytes())
    r = subprocess.run(
        ["uv", "build", "--offline", "--sdist", "--out-dir", str(tmp_path / "o"), str(proj)],
        capture_output=True,
        text=True,
    )
    assert r.returncode != 0
    assert "src/neutralino/_data/renderer/LICENSES/packages.json" in r.stderr, r.stderr
    assert not [*tmp_path.rglob("*.tar.gz"), *tmp_path.rglob("*.whl")]


def test_example_tree_honours_gitignore_without_git(tmp_path: Path) -> None:
    ex = tmp_path / "react"
    (ex / "frontend" / "src" / "bridge").mkdir(parents=True)
    (ex / "frontend" / "public").mkdir()
    (ex / "frontend" / ".gitignore").write_text(
        "node_modules/\n# c\nsrc/bridge/\npublic/neutralino.js\n"
    )
    (ex / "frontend" / "src" / "main.tsx").write_text("x")
    (ex / "frontend" / "src" / "bridge" / "python-bridge.mjs").write_text("x")
    (ex / "frontend" / "public" / "neutralino.js").write_text("x")
    (ex / "frontend" / "public" / "icon.png").write_text("x")
    (ex / "app.py").write_text("x")
    assert gd._git_visible(ex) is None  # tmp_path is not a git checkout
    assert sorted(gd._tree(ex)) == [
        "app.py",
        "frontend/.gitignore",
        "frontend/public/icon.png",
        "frontend/src/main.tsx",
    ]


def test_out_folder_with_other_files_is_refused_not_deleted(tmp_path: Path) -> None:
    """Audit R1.12 #5: --out . or --out ~/Downloads must not be wiped."""
    out = tmp_path / "mine"
    out.mkdir()
    (out / "notes.txt").write_text("keep")
    (out / "old.whl").write_text("x")
    with pytest.raises(bd.BuildError, match=r"notes\.txt"):
        bd.clear_out(out)
    assert (out / "notes.txt").read_text() == "keep" and (out / "old.whl").exists()
    dist = tmp_path / "dist"
    dist.mkdir()
    for name in ("a-1-py3-none-any.whl", "a-1.tar.gz", "SHA256SUMS", ".gitignore"):
        (dist / name).write_text("x")
    bd.clear_out(dist)
    assert not any(dist.iterdir())


def test_release_workflow_uses_the_canonical_build_and_trusted_publishing() -> None:
    """The PyPI trusted publisher is registered for this workflow file and these
    environment names; renaming either breaks publishing."""
    wf = (REPO / ".github" / "workflows" / "release.yml").read_text()
    assert "uv run --no-project python tools/build_dist.py" in wf
    assert "node-version-file: .nvmrc" in wf
    assert "id-token: write" in wf and "pypa/gh-action-pypi-publish@release/v1" in wf
    assert "environment: {name: pypi," in wf
    # production only (owner decision 2026-12-04): a tag publishes; no TestPyPI, no manual run
    assert "testpypi" not in wf and "test.pypi.org" not in wf and "workflow_dispatch" not in wf
    assert 'test "${GITHUB_REF_NAME}" = "v$v"' in wf  # tag must equal the version
    assert "mv dist/*.whl dist/*.tar.gz upload/" in wf  # SHA256SUMS is not uploaded
    import tomllib

    project = tomllib.loads((REPO / "pyproject.toml").read_text())["project"]
    assert project["name"] == "neutralino-python"
    assert project["urls"]["Homepage"].startswith("https://github.com/")
    assert "pypi.org/p/neutralino-python" in wf


@pytest.mark.slow
def test_release_build_is_reproducible_and_complete(tmp_path: Path) -> None:
    """A-F07-04: two canonical builds (both frontend groups, sdist first, the
    wheel from the sdist) give byte-identical artifacts; the wheel carries
    both compiled frontends and no Node is needed to build it from the sdist."""
    if shutil.which("node") is None or not (REPO / "node_modules").is_dir():
        pytest.skip("BLOCKED: tools/build_dist.py needs Node and node_modules")
    sums = []
    for n in (1, 2):
        out = tmp_path / f"dist{n}"
        r = subprocess.run(
            # --no-prepare: other tests read the staged renderer meanwhile
            [sys.executable, "-I", str(REPO / "tools" / "build_dist.py"), "--no-prepare",
             "--out", str(out)],
            cwd=REPO, env={**os.environ, "UV_OFFLINE": "1"},  # build backend from the uv cache
            capture_output=True, text=True, encoding="utf-8", timeout=900, check=False,
        )  # fmt: skip
        if r.returncode != 0 and "offline" in r.stderr.lower():
            pytest.skip(f"BLOCKED: uv_build not in the uv cache ({r.stderr.strip()[-300:]})")
        assert r.returncode == 0, r.stdout[-3000:] + r.stderr[-3000:]
        assert "Building wheel from source distribution" in r.stdout + r.stderr
        sums.append((out / "SHA256SUMS").read_text(encoding="utf-8"))
        (wheel,) = out.glob("*.whl")
        with zipfile.ZipFile(wheel) as z:
            names = set(z.namelist())
        for entry in (
            "neutralino/_data/renderer/index.html",
            "neutralino/_data/designer/index.html",
        ):
            assert entry in names, entry
    assert sums[0] == sums[1] and len(sums[0].splitlines()) == 2

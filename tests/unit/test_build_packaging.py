"""P07.02/P07.03: portable builds of UI templates and managed (wheelhouse + venv) packages.

Real files, real `neutralino build`, real installer scripts run as child
processes in a private HOME; the native launch tests live in
tests/integration/test_packaging_native.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import subprocess
import sys
import zipfile
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

import pytest

from neutralino import cli
from neutralino.development import managed as _managed
from neutralino.development import packaging
from neutralino.development import templates as packaging_templates
from neutralino.errors import RuntimeIntegrityError, UnsupportedError, ValidationError
from tests.support import native


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


@pytest.fixture
def pinned(monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = native.binary_path()
    if binary is None:
        pytest.skip("pinned runtime binary missing")
    monkeypatch.setenv("NEUTRALINO_RUNTIME", str(binary))
    return binary


def make_wheel(
    dest: Path,
    name: str = "fakepkg",
    version: str = "1.0",
    tag: str = "py3-none-any",
    value: int = 7,
    requires: Sequence[str] = (),
) -> Path:
    """A minimal valid wheel installing one module ``name``; ``requires`` are its
    ``Requires-Dist`` lines."""
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"{name}-{version}-{tag}.whl"
    info = f"{name}-{version}.dist-info"
    metadata = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n" + "".join(
        f"Requires-Dist: {r}\n" for r in requires
    )
    files = {
        f"{name}/__init__.py": f"VALUE = {value}\n".encode(),
        f"{info}/METADATA": metadata.encode(),
        f"{info}/WHEEL": (
            "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\n"
            + "".join(f"Tag: {t}\n" for t in [tag])
        ).encode(),
    }
    record = []
    for n, data in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        record.append(f"{n},sha256={digest},{len(data)}")
    record.append(f"{info}/RECORD,,")
    files[f"{info}/RECORD"] = ("\n".join(record) + "\n").encode()
    with zipfile.ZipFile(path, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def project(tmp_path: Path, template: str = "python-ui", name: str = "proj") -> Path:
    """A flat project: ``app.py`` at the root, ``app.toml`` with the version
    and ``[package]`` (requirements.txt). ``neutralino init`` wrote this
    layout before F02 and existing projects still build from it; new projects
    are uv packages (:func:`uv_project`)."""
    from neutralino._icon import DEFAULT_SIZE, generate_icon
    from neutralino.development import templates
    from neutralino.development.files import write_files

    dest = tmp_path / name
    if template == "vanilla":
        assert cli.main(["init", str(dest), "--template", template, "--name", "Pack Test"]) == 0
        return dest
    app_id = "org.example.packtest"
    files = templates.render_layers(template, title="Pack Test", app_id=app_id, slug="pack-test")
    files["app.toml"] = templates.render_app_toml(app_id=app_id, name="Pack Test", icon="icon.png")
    files["icon.png"] = generate_icon(app_id, "Pack Test", DEFAULT_SIZE)
    files["requirements.txt"] = "# no third-party dependencies\n"
    dest.mkdir()
    assert not write_files(dest, files, False).conflicts
    return dest


def uv_project(tmp_path: Path, template: str = "python-ui", name: str = "proj") -> Path:
    dest = tmp_path / name
    assert cli.main(["init", str(dest), "--template", template, "--name", "Pack Test"]) == 0
    return dest


def verify_checksums(out: Path) -> None:
    listed = {}
    for line in (out / "checksums.txt").read_text().splitlines():
        digest, _, rel = line.partition("  ")
        listed[rel] = digest
    on_disk = {
        p.relative_to(out).as_posix()
        for p in out.rglob("*")
        if p.is_file() and p.name != "checksums.txt"
    }
    assert set(listed) == on_disk
    for rel, digest in listed.items():
        assert sha(out / rel) == digest, rel


# ------------------------------------------------------------------ portable
@pytest.mark.parametrize("template", ["python-ui", "hybrid", "react", "vanilla"])
def test_portable_build_of_each_template(
    template: str, tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path, template)
    (proj / ".git").mkdir()
    (proj / ".git" / "config").write_text("[core]")
    (proj / ".env").write_text("TOKEN=secret")
    (proj / "deploy.pem").write_text("KEY")
    (proj / ".venv").mkdir()
    (proj / ".venv" / "pyvenv.cfg").write_text("home = /usr")
    (proj / "env2").mkdir()
    (proj / "env2" / "pyvenv.cfg").write_text("home = /usr")
    (proj / ".pytest_cache").mkdir()
    (proj / "__pycache__").mkdir()
    (proj / "__pycache__" / "app.cpython-313.pyc").write_bytes(b"x")
    if template == "react":
        (proj / "widget" / "node_modules" / "react").mkdir(parents=True)
        (proj / "widget" / "node_modules" / "react" / "index.js").write_text("x")
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == 0, out
    dist = proj / "dist" / "proj"
    manifest = json.loads((dist / "manifest.json").read_text())
    assert manifest["mode"] == "portable"
    assert manifest["app"] == {
        "id": "org.example.packtest",
        "name": "Pack Test",
        "version": "0.1.0",
        "entry": "app.py",
    }
    ui = manifest["ui"]
    assert ui["files"] >= 10 and ui["renderer"] == "vendor/neutralino/_data/renderer"
    renderer = dist / "vendor" / "neutralino" / "_data" / "renderer"
    assert (renderer / "index.html").is_file() and (renderer / "manifest.json").is_file()
    shipped = {p.relative_to(dist / "app").as_posix() for p in (dist / "app").rglob("*")}
    assert "app.py" in shipped and "app.toml" in shipped
    for never in (".git", ".env", "deploy.pem", ".venv", "env2", ".pytest_cache", "__pycache__"):
        assert never not in shipped, never
    excluded = {e["path"]: e["reason"] for e in manifest["excluded"]}
    assert excluded[".env"] == "hidden" and excluded["env2"] == "virtualenv"
    if template == "hybrid":
        assert {"components/counter.mjs", "styles.css"} <= shipped
    if template == "react":
        assert "components/widget.mjs" in shipped
        assert not any("node_modules" in s for s in shipped)
    verify_checksums(dist)


@pytest.mark.parametrize("template", ["python-ui", "hybrid", "react"])
@pytest.mark.parametrize("mode", ["portable", "managed"])
def test_build_of_a_uv_package_project(
    template: str, mode: str, tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """``neutralino init`` projects (uv packages) build in both modes, with the
    version from pyproject.toml, the package's metadata and its icon."""
    proj = uv_project(tmp_path, template)
    if template == "react":
        (proj / "widget" / "node_modules" / "react").mkdir(parents=True)
        (proj / "widget" / "node_modules" / "react" / "index.js").write_text("x")
    code, out = run(capsys, "build", "--project", str(proj), "--mode", mode)
    assert code == 0, out
    dist = proj / "dist" / ("proj" if mode == "portable" else "proj-managed")
    manifest = json.loads((dist / "manifest.json").read_text())
    assert manifest["app"] == {
        "id": "org.example.packtest",
        "name": "Pack Test",
        "version": "0.1.0",
        "entry": "app.py",
        **({"icon": "icon.png"} if mode == "managed" else {}),
    }
    shipped = {p.relative_to(dist / "app").as_posix() for p in (dist / "app").rglob("*")}
    assert {
        "app.py",
        "app.toml",
        "pyproject.toml",
        "pack_test/app.py",
        "pack_test/_app_metadata.json",
        "pack_test/assets/icon.png",
    } <= shipped
    if template == "hybrid":
        assert {"pack_test/components/counter.mjs", "pack_test/styles.css"} <= shipped
    if template == "react":
        assert "pack_test/components/widget.mjs" in shipped
        assert not any("node_modules" in s for s in shipped)
    if mode == "managed":
        assert (dist / "icon.png").read_bytes() == (
            proj / "pack_test" / "assets" / "icon.png"
        ).read_bytes()
    verify_checksums(dist)


REPO_SRC = Path(__file__).resolve().parents[2] / "src" / "neutralino"
# F07-02: the desktop payload is runtime-only. Paths below vendor/neutralino.
DEV_PAYLOAD = (
    "_data/designer",
    "_data/docs",
    "_data/examples",
    "_data/explorer",
    "_data/skills",
    "templates",
    "development",
    "designer",
    "mcp",
    "cli.py",
    "__main__.py",
    "devtools.py",
    # imports neutralino.development (release builds are a development tool)
    "updates/release.py",
)


@pytest.mark.parametrize("mode", ["portable", "managed"])
def test_desktop_payload_is_runtime_only_and_lists_its_exclusions(
    mode: str, tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A-F07-02: no Designer, Explorer, docs, examples, skills, templates or
    development code in vendor/neutralino; the manifest names what was left
    out; the runtime parts, licences and checksums are complete."""
    proj = uv_project(tmp_path, "designer")
    code, out = run(capsys, "build", "--project", str(proj), "--mode", mode)
    assert code == 0, out
    dist = proj / "dist" / ("proj" if mode == "portable" else "proj-managed")
    sdk = dist / "vendor" / "neutralino"
    for rel in DEV_PAYLOAD:
        assert not (sdk / rel).exists(), rel
    assert (REPO_SRC / "mcp" / "server.py").is_file()  # the SDK has MCP; the build drops it
    for rel in ("_data/renderer/index.html", "_data/ui/emoji.json", "ui", "updates", "frontend"):
        assert (sdk / rel).exists(), rel
    manifest = json.loads((dist / "manifest.json").read_text(encoding="utf-8"))
    left_out = {e["path"]: e["reason"] for e in manifest["sdk_excluded"]}
    assert set(DEV_PAYLOAD) <= set(left_out) and set(left_out.values()) == {"development"}
    # the design project's design/ folder is not runtime either
    shipped = {p.relative_to(dist / "app").as_posix() for p in (dist / "app").rglob("*")}
    assert not any(s == "design" or s.startswith("design/") for s in shipped)
    excluded = {e["path"]: e["reason"] for e in manifest["excluded"]}
    assert excluded["design"] == "design source"
    assert {"pack_test/app.py", "pack_test/ui/main.py"} <= shipped
    names = {d["name"] for d in manifest["distributions"]}
    assert {"neutralino-python", "websockets"} <= names
    for d in manifest["distributions"]:
        assert d["license_files"], d["name"]
        for f in d["license_files"]:
            assert (dist / f).stat().st_size > 0, f
    verify_checksums(dist)


def test_a_code_managed_design_folder_is_shipped(tmp_path: Path) -> None:
    """Review F07-F09: a top-level design/ with a project.json was dropped as
    "design source" even in a code-managed app, where it is the app's data.
    Only a Designer project (design/project.json and design/manifest.json)
    loses it."""
    (tmp_path / "app.py").write_text("print('hi')\n", encoding="utf-8")
    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "project.json").write_text('{"floors": 3}\n', encoding="utf-8")
    sources, excluded = packaging._collect_sources(tmp_path, PurePosixPath("ui"), [])
    assert "design/project.json" in {s.rel.as_posix() for s in sources}
    assert "design" not in {e["path"] for e in excluded}
    (tmp_path / "design" / "manifest.json").write_text("{}\n", encoding="utf-8")
    sources, excluded = packaging._collect_sources(tmp_path, PurePosixPath("ui"), [])
    assert not any(s.rel.as_posix().startswith("design/") for s in sources)
    assert {"path": "design", "reason": "design source"} in excluded


@pytest.mark.parametrize(
    "line",
    [
        "from neutralino.development import generator",
        "import neutralino.designer.app",
        "from neutralino import devtools",
        "from neutralino.cli import main",
        "from neutralino.updates.release import build_release",
        "from neutralino.updates import release",
    ],
)
def test_an_app_importing_development_code_is_refused(
    line: str, tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = uv_project(tmp_path, "python-ui")
    (proj / "pack_test" / "tools.py").write_text(f"{line}\n", encoding="utf-8")
    with (proj / "pack_test" / "app.py").open("a", encoding="utf-8") as f:
        f.write("\nfrom pack_test import tools  # noqa: E402\n")
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == cli.EXIT_VALIDATION, out
    assert "development code the desktop build does not ship" in out, out
    assert "pack_test/tools.py:1" in out, out
    # guarded (optional) imports stay allowed
    (proj / "pack_test" / "tools.py").write_text(
        f"try:\n    {line}\nexcept ImportError:\n    pass\n", encoding="utf-8"
    )
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == 0, out


def test_build_refuses_unsafe_sources(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path)
    secret = tmp_path / "outside-secret.txt"
    secret.write_text("TOKEN")
    (proj / "data.txt").symlink_to(secret)
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == cli.EXIT_VALIDATION and "outside the project" in out
    (proj / "data.txt").unlink()
    (proj / "linked").symlink_to(tmp_path, target_is_directory=True)
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == cli.EXIT_VALIDATION and "outside the project" in out
    (proj / "linked").unlink()
    (proj / "inner").mkdir()
    (proj / "linked").symlink_to(proj / "inner", target_is_directory=True)
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == cli.EXIT_VALIDATION and "symlinked directory" in out
    (proj / "linked").unlink()
    for bad in ("../outside.py", "/etc/passwd", "a/../../x.py"):
        code, out = run(capsys, "build", "--project", str(proj), "--app", bad)
        assert code == cli.EXIT_VALIDATION, (bad, out)
    assert not (proj / "dist").exists()


def test_build_refuses_the_home_directory(
    tmp_path: Path,
    pinned: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proj = project(tmp_path)
    monkeypatch.setenv("HOME", str(proj))
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == cli.EXIT_VALIDATION and "home directory" in out


def test_build_rejects_an_invalid_app_toml(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path)
    (proj / "app.toml").write_text('[app]\nid = "x"\nname = "X"\nversion = "1"\n')
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == cli.EXIT_VALIDATION and "SemVer" in out


# ------------------------------------------- [package].exclude (PKG-002, R6)
EXCLUDE = '\nexclude = ["tests", "notes/*.txt"]\n'


def _with_excludes(proj: Path) -> None:
    """``tests/`` and ``notes/*.txt`` excluded; ``notes/keep.md`` still ships."""
    toml = (proj / "app.toml").read_text()
    (proj / "app.toml").write_text(
        toml.replace('python = ">=3.11"\n', 'python = ">=3.11"' + EXCLUDE)
    )
    (proj / "tests").mkdir()
    (proj / "tests" / "test_app.py").write_text("def test_x(): pass\n")
    (proj / "notes").mkdir()
    (proj / "notes" / "draft.txt").write_text("draft")
    (proj / "notes" / "keep.md").write_text("keep")


def _assert_excluded(app_dir: Path, manifest: dict[str, object]) -> None:
    shipped = {p.relative_to(app_dir).as_posix() for p in app_dir.rglob("*")}
    assert {"app.py", "app.toml", "notes/keep.md"} <= shipped, sorted(shipped)
    assert not any(s == "tests" or s.startswith("tests/") for s in shipped)
    assert "notes/draft.txt" not in shipped
    excluded = {e["path"]: e["reason"] for e in manifest["excluded"]}  # type: ignore[attr-defined]
    assert excluded["tests"] == excluded["notes/draft.txt"] == "app.toml exclude"


def test_portable_build_honours_package_exclude(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path)
    _with_excludes(proj)
    code, out = run(capsys, "build", "--project", str(proj))
    assert code == 0, out
    dist = proj / "dist" / "proj"
    _assert_excluded(dist / "app", json.loads((dist / "manifest.json").read_text()))
    verify_checksums(dist)


def test_managed_build_honours_package_exclude(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path)
    _with_excludes(proj)
    code, out = run(capsys, "build", "--project", str(proj), "--mode", "managed")
    assert code == 0, out
    dist = proj / "dist" / "proj-managed"
    _assert_excluded(dist / "app", json.loads((dist / "manifest.json").read_text()))
    verify_checksums(dist)


@pytest.mark.parametrize(
    "value,needle",
    [
        ('"tests"', "list of strings"),
        ("[1]", "list of strings"),
        ('[""]', "empty"),
        ('["/abs"]', "relative"),
        ('["a/../b"]', "relative"),
        ('["a\\\\b"]', "relative"),
        ('["*.toml"]', "would exclude app.toml"),
        ('["app.*"]', "would exclude app.toml"),
        ('["*"]', "would exclude app.toml"),
    ],
)
def test_package_exclude_is_validated(value: str, needle: str) -> None:
    from neutralino._appconfig import load_app_toml_text

    text = f'[app]\nid = "a.b"\nname = "A"\nversion = "1.0.0"\n[package]\nexclude = {value}\n'
    with pytest.raises(ValidationError, match=needle):
        load_app_toml_text(text)


def test_package_exclude_never_drops_the_entry_point(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from neutralino._appconfig import load_app_toml_text

    text = '[app]\nid = "a.b"\nname = "A"\nversion = "1.0.0"\nentry = "src/main.py"\n'
    for pattern in ("src", "src/*", "*.py"):
        with pytest.raises(ValidationError, match=r"entry point src/main\.py"):
            load_app_toml_text(text + f'[package]\nexclude = ["{pattern}"]\n')
    # an --app given on the command line is checked at build time
    proj = project(tmp_path)
    (proj / "tools").mkdir()
    (proj / "tools" / "other.py").write_text("print('x')\n")
    toml = (proj / "app.toml").read_text()
    (proj / "app.toml").write_text(
        toml.replace('python = ">=3.11"\n', 'python = ">=3.11"\nexclude = ["tools"]\n')
    )
    code, out = run(capsys, "build", "--project", str(proj), "--app", "tools/other.py")
    assert code == cli.EXIT_VALIDATION and "[package].exclude" in out and "tools" in out, out
    # ... and so is the frontend folder (the app's page)
    code, out = run(capsys, "build", "--project", str(proj), "--frontend", "tools")
    assert code == cli.EXIT_VALIDATION and "--frontend tools is excluded" in out, out
    assert not (proj / "dist").exists()


def test_modified_vendored_renderer_fails_the_build(tmp_path: Path) -> None:
    from neutralino.ui._assets import renderer_dir

    pkg = tmp_path / "neutralino"
    shutil.copytree(renderer_dir(), pkg / "_data" / "renderer")
    assert packaging._verify_vendored_renderer(pkg) is not None
    victim = pkg / "_data" / "renderer" / "neutralino.js"
    victim.write_text("tampered")
    with pytest.raises(RuntimeIntegrityError):
        packaging._verify_vendored_renderer(pkg)
    victim.unlink()
    with pytest.raises(RuntimeIntegrityError):
        packaging._verify_vendored_renderer(pkg)


# --------------------------------------------------------------- managed: CLI
@pytest.mark.parametrize(
    "argv",
    [
        ["--wheelhouse", "x"],
        ["--requirements", "r.txt"],
        ["--python-version", "3.12"],
        ["--platform", "manylinux2014_x86_64"],
        ["--mode", "managed", "--bundle"],
        ["--mode", "other"],
    ],
)
def test_managed_options_usage_errors(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as ei:
        cli.main(["build", *argv])
    assert ei.value.code == cli.EXIT_USAGE


def test_managed_needs_app_toml(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = tmp_path / "legacy"
    packaging_templates.scaffold(proj)  # the original scaffold: no app.toml
    code, out = run(capsys, "build", "--project", str(proj), "--mode", "managed")
    assert code == cli.EXIT_VALIDATION and "app.toml" in out


@pytest.mark.parametrize(
    ("text", "needle"),
    [
        ("numpy\n", "pin every requirement"),
        ("numpy>=1.0 --hash=sha256:" + "a" * 64 + "\n", "pin every requirement"),
        ("numpy==2.0\n", "no --hash"),
        ("-r other.txt\n", "options are not supported"),
        ("--index-url https://example.invalid/simple\n", "options are not supported"),
        ("-e .\n", "options are not supported"),
        ("pkg @ https://example.invalid/x.whl\n", "pin every requirement"),
        ("./local.whl\n", "pin every requirement"),
        ('numpy==2.0 ; python_version > "3" --hash=sha256:' + "a" * 64, "markers"),
        ("numpy==2.0 --hash=md5:abcd\n", "unexpected text '--hash=md5"),
        ("a==1 --hash=sha256:" + "a" * 64 + "\nA==1 --hash=sha256:" + "b" * 64, "twice"),
    ],
)
def test_requirements_must_be_pinned_with_hashes(text: str, needle: str) -> None:
    with pytest.raises(ValidationError) as ei:
        _managed.parse_requirements(text)
    assert needle in str(ei.value)


def test_requirements_parse_continuations_comments_and_extras() -> None:
    h1, h2 = "a" * 64, "B" * 64
    reqs = _managed.parse_requirements(
        f"# comment\nNumPy[extra]==2.3.1 \\\n    --hash=sha256:{h1} \\\n    --hash=sha256:{h2}"
        "  # trailing\n\nsix==1.17.0 --hash=sha256:" + "c" * 64 + "\n"
    )
    assert [(r.name, r.version) for r in reqs] == [("numpy", "2.3.1"), ("six", "1.17.0")]
    assert reqs[0].hashes == {h1, h2.lower()} and reqs[0].line == "NumPy[extra]==2.3.1"


def test_target_tags() -> None:
    t = _managed.make_target("3.12", ["manylinux_2_17_x86_64", "manylinux2014_x86_64"])
    assert t.machine == "x86_64"
    assert t.compatible("cp312", "cp312", "manylinux_2_17_x86_64")
    assert t.compatible("cp39", "abi3", "manylinux2014_x86_64")
    assert t.compatible("py3", "none", "any")
    assert not t.compatible("cp313", "cp313", "manylinux_2_17_x86_64")
    assert not t.compatible("cp312", "cp312", "manylinux_2_17_aarch64")
    assert not t.compatible("cp312", "cp312", "win_amd64")
    assert not t.compatible("cp313", "abi3", "manylinux_2_17_x86_64")
    if sys.platform.startswith("linux"):
        tags = _managed.default_platforms("x86_64", 28)
        assert tags[0] == "manylinux_2_28_x86_64" and "manylinux2014_x86_64" in tags
        assert "manylinux_2_29_x86_64" not in tags
    else:  # managed packaging targets Linux: elsewhere --platform must be explicit
        with pytest.raises(UnsupportedError, match="pass --platform explicitly"):
            _managed.default_platforms("x86_64", 28)
    for bad in ("3.10", "2.7", "3", "3.12.1", "x"):
        with pytest.raises(ValidationError):
            _managed.make_target(bad, ["manylinux2014_x86_64"])
    with pytest.raises(ValidationError):
        _managed.make_target("3.12", ["win_amd64"])
    with pytest.raises(ValidationError):
        _managed.make_target("3.12", ["manylinux2014_x86_64", "manylinux2014_aarch64"])


def _with_requirement(proj: Path, wheel: Path, name: str = "fakepkg", version: str = "1.0") -> None:
    (proj / "requirements.txt").write_text(f"{name}=={version} --hash=sha256:{sha(wheel)}\n")


def test_managed_wheelhouse_is_checked(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path)
    (proj / "app.py").write_text("import fakepkg\nprint(fakepkg.VALUE)\n")
    house = tmp_path / "house"
    plat = ["--platform", "manylinux_2_17_x86_64", "--platform", "manylinux2014_x86_64"]
    base = ["build", "--project", str(proj), "--mode", "managed", "--python-version", "3.12"]

    # wrong ABI: a CPython 3.9 wheel for a 3.12 target
    wrong = make_wheel(house, tag="cp39-cp39-manylinux_2_17_x86_64")
    _with_requirement(proj, wrong)
    code, out = run(capsys, *base, *plat, "--wheelhouse", str(house))
    assert code == cli.EXIT_VALIDATION and "wrong ABI or platform" in out and "cp312" in out
    wrong.unlink()
    # wrong platform: aarch64 wheel
    arm = make_wheel(house, tag="cp312-cp312-manylinux_2_17_aarch64")
    _with_requirement(proj, arm)
    code, out = run(capsys, *base, *plat, "--wheelhouse", str(house))
    assert code == cli.EXIT_VALIDATION and "wrong ABI or platform" in out
    arm.unlink()
    # missing wheel
    code, out = run(capsys, *base, *plat, "--wheelhouse", str(house))
    assert code == cli.EXIT_VALIDATION and "no wheel for fakepkg==1.0" in out
    # hash mismatch
    good = make_wheel(house, tag="cp312-cp312-manylinux_2_17_x86_64")
    (proj / "requirements.txt").write_text(f"fakepkg==1.0 --hash=sha256:{'0' * 64}\n")
    code, out = run(capsys, *base, *plat, "--wheelhouse", str(house))
    assert code == cli.EXIT_VALIDATION and "hash mismatch" in out
    # a symlinked wheel is refused
    (house / "link-1.0-py3-none-any.whl").symlink_to(good)
    _with_requirement(proj, good)
    code, out = run(capsys, *base, *plat, "--wheelhouse", str(house))
    assert code == cli.EXIT_VALIDATION and "regular files" in out
    (house / "link-1.0-py3-none-any.whl").unlink()
    # unrelated extra wheels are ignored, the right one is shipped and its module importable
    make_wheel(house, name="unrelated", tag="py3-none-any")
    assert not (proj / "dist").exists()
    code, out = run(capsys, *base, *plat, "--wheelhouse", str(house))
    assert code == 0, out
    dist = proj / "dist" / "proj-managed"
    assert sorted(p.name for p in (dist / "wheelhouse").iterdir()) == [good.name]
    manifest = json.loads((dist / "manifest.json").read_text())
    assert manifest["mode"] == "managed" and manifest["wheel_source"] == "--wheelhouse"
    assert manifest["target"]["python"] == "3.12"
    assert manifest["target"]["abi"] == ["cp312", "abi3", "none"]
    assert manifest["wheels"] == [
        {
            "file": good.name,
            "name": "fakepkg",
            "version": "1.0",
            "sha256": sha(good),
            "modules": ["fakepkg"],
        }
    ]
    assert (dist / "requirements.lock.txt").read_text() == (
        f"fakepkg==1.0 --hash=sha256:{sha(good)}\n"
    )
    for f in ("install.sh", "install.py", "uninstall.sh", "uninstall.py"):
        assert (dist / f).is_file()
    assert os.access(dist / "install.sh", os.X_OK)
    verify_checksums(dist)


def test_managed_keeps_a_vendored_distribution_a_packaged_wheel_requires(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The SDK and websockets are vendored for the app process, but the venv's
    offline ``pip install --require-hashes`` resolves dependencies: a packaged
    wheel that requires one of them (a library needing websockets, the app's
    own wheel needing neutralino-python) gets it in the lock and wheelhouse,
    transitively; one nothing requires stays out as before."""
    proj = project(tmp_path)
    house = tmp_path / "house"
    sdk = make_wheel(house, name="neutralino_python", version="0.4.1",
                     requires=["websockets>=13"])  # fmt: skip
    ws = make_wheel(house, name="websockets", version="17.4")
    lib = make_wheel(house, name="needsws", requires=['websockets>=14 ; python_version >= "3.9"'])
    own = make_wheel(house, name="myapp", requires=["neutralino-python==0.4.1", "needsws"])
    plain = make_wheel(house, name="fakepkg")
    lines = {
        "fakepkg": f"fakepkg==1.0 --hash=sha256:{sha(plain)}\n",
        "needsws": f"needsws==1.0 --hash=sha256:{sha(lib)}\n",
        "myapp": f"myapp==1.0 --hash=sha256:{sha(own)}\n",
        "sdk": f"neutralino-python==0.4.1 --hash=sha256:{sha(sdk)}\n",
        "ws": f"websockets==17.4 --hash=sha256:{sha(ws)}\n",
    }
    base = ["build", "--project", str(proj), "--mode", "managed", "--wheelhouse", str(house)]
    dist = proj / "dist" / "proj-managed"

    def build(*names: str) -> tuple[int, str]:
        (proj / "requirements.txt").write_text("".join(lines[n] for n in names))
        shutil.rmtree(proj / "dist", ignore_errors=True)
        return run(capsys, *base)

    # nothing requires them: both stay out, as before
    code, out = build("fakepkg", "sdk", "ws")
    assert code == 0, out
    assert "note: left out neutralino-python==0.4.1, websockets==17.4" in out
    assert (dist / "requirements.lock.txt").read_text() == lines["fakepkg"]
    # a library requires websockets (under a marker): it is kept, the SDK is not
    code, out = build("fakepkg", "needsws", "sdk", "ws")
    assert code == 0, out
    assert "note: kept websockets==17.4 in the venv: needsws requires it" in out
    assert "note: left out neutralino-python==0.4.1" in out
    assert (dist / "requirements.lock.txt").read_text() == (
        lines["fakepkg"] + lines["needsws"] + lines["ws"]
    )
    assert sorted(p.name for p in (dist / "wheelhouse").iterdir()) == sorted(
        p.name for p in (plain, lib, ws)
    )
    # the app's own wheel requires the SDK, which requires websockets: both kept
    code, out = build("myapp", "needsws", "sdk", "ws")
    assert code == 0, out
    assert "note: kept neutralino-python==0.4.1 in the venv: myapp requires it" in out
    assert "left out" not in out
    manifest = json.loads((dist / "manifest.json").read_text())
    assert [w["name"] for w in manifest["wheels"]] == [
        "myapp", "needsws", "neutralino-python", "websockets"
    ]  # fmt: skip
    verify_checksums(dist)
    # required but not pinned: refused with the reason, nothing built
    code, out = build("fakepkg", "needsws", "sdk")
    assert code == cli.EXIT_VALIDATION, out
    assert "needsws requires websockets" in out and "pin websockets" in out
    assert not dist.exists()


def test_managed_import_check_still_catches_missing_modules(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    proj = project(tmp_path)
    (proj / "app.py").write_text("import numpy\n")
    code, out = run(capsys, "build", "--project", str(proj), "--mode", "managed")
    assert code == cli.EXIT_VALIDATION and "numpy" in out


# ----------------------------------------------------------- install scripts
def _env(home: Path, path: str = "/usr/bin:/bin") -> dict[str, str]:
    return {
        "HOME": str(home),
        "PATH": path,
        "LANG": "C.UTF-8",
        "XDG_DATA_HOME": str(home / "data"),
        "XDG_CONFIG_HOME": str(home / "config"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_STATE_HOME": str(home / "state"),
    }


def _sh(script: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(script), *args], env=env, capture_output=True, text=True, timeout=300
    )


def _build_version(proj: Path, version: str, *extra: str) -> Path:
    toml = (proj / "app.toml").read_text()
    import re

    (proj / "app.toml").write_text(re.sub(r'version = "[^"]+"', f'version = "{version}"', toml))
    out = proj.parent / f"bundle-{version}"
    assert (
        cli.main(["build", "--project", str(proj), "--mode", "managed", "--out", str(out), *extra])
        == 0
    )
    return out


def test_install_upgrade_uninstall_keep_and_purge(tmp_path: Path, pinned: Path) -> None:
    """No third-party wheels: the venv needs no pip (works with any CPython 3.11+)."""
    proj = project(tmp_path)
    b1 = _build_version(proj, "0.1.0")
    b2 = _build_version(proj, "0.2.0")
    home = tmp_path / "home"
    env = _env(home)
    env["PYTHON"] = sys.executable
    r = _sh(b1 / "install.sh", env)
    assert r.returncode == 0, r.stderr
    data = home / "data" / "org.example.packtest"
    assert json.loads((data / "current.json").read_text()) == {
        "schema": 1,
        "current": "0.1.0",
        "previous": None,
        "pending": None,
        "staged": None,
        "trial": None,
        "quarantined": [],
    }
    # the update launcher is installed next to the versions (same code as the bundle's)
    assert (data / "launcher.py").read_bytes() == (
        b1 / "vendor" / "neutralino" / "updates" / "_layout.py"
    ).read_bytes()
    v1 = data / "versions" / "0.1.0"
    assert (v1 / "boot.py").is_file() and (v1 / "venv" / "bin" / "python").exists()
    assert (v1 / "runtime").is_dir() and (v1 / "vendor" / "neutralino").is_dir()
    assert not (v1 / "wheelhouse").exists()
    launcher = home / ".local" / "bin" / "org.example.packtest"
    assert os.access(launcher, os.X_OK) and "managed launcher" in launcher.read_text()
    desktop = home / "data" / "applications" / "org.example.packtest.desktop"
    text = desktop.read_text()
    assert "Name=Pack Test\n" in text and f'Exec="{launcher}"' in text
    # user data lives beside versions/ and survives upgrades and a plain uninstall
    (data / "notes.db").write_text("user data")
    (home / "config" / "org.example.packtest").mkdir(parents=True)
    (home / "config" / "org.example.packtest" / "settings.json").write_text("{}")
    # second install of the same version: no-op unless --reinstall
    r = _sh(b1 / "install.sh", env)
    assert r.returncode == 0 and "already installed" in r.stdout
    r = _sh(b1 / "install.sh", env, "--reinstall")
    assert r.returncode == 0, r.stderr
    # upgrade: both versions kept, pointer records the previous one
    r = _sh(b2 / "install.sh", env, "--no-desktop")
    assert r.returncode == 0, r.stderr
    assert json.loads((data / "current.json").read_text()) == {
        "schema": 1,
        "current": "0.2.0",
        "previous": "0.1.0",
        "pending": None,
        "staged": None,
        "trial": None,
        "quarantined": [],
    }
    assert sorted(p.name for p in (data / "versions").iterdir()) == ["0.1.0", "0.2.0"]
    # the launcher starts the current version's boot.py with its venv python
    fake_boot = data / "versions" / "0.2.0" / "boot.py"
    fake_boot.write_text("import sys; print('BOOT', sys.prefix, sys.argv[1:])\n")
    r = subprocess.run([str(launcher), "x"], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and r.stdout.startswith("BOOT"), r.stderr
    assert str(data / "versions" / "0.2.0" / "venv") in r.stdout and "['x']" in r.stdout
    # uninstall keeps the data
    r = subprocess.run(
        [sys.executable, str(data / "uninstall.py")],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    assert not launcher.exists() and not desktop.exists()
    assert not (data / "versions").exists() and not (data / "current.json").exists()
    assert (data / "notes.db").read_text() == "user data"
    assert (home / "config" / "org.example.packtest" / "settings.json").is_file()
    assert "kept" in r.stdout
    # --purge never removes the home directory (an app id equal to its name)
    odd_home = tmp_path / "odd" / "org.example.packtest"
    (odd_home / "keep").mkdir(parents=True)
    r = subprocess.run(
        [sys.executable, str(b2 / "uninstall.py"), "--purge"],
        env=dict(env, HOME=str(odd_home), XDG_DATA_HOME=str(odd_home.parent)),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert r.returncode == 3 and "refusing to purge" in r.stderr, r.stderr
    assert (odd_home / "keep").is_dir()
    # --purge (from the bundle's uninstall.sh) removes data and settings
    r = _sh(b2 / "uninstall.sh", env, "--purge")
    assert r.returncode == 0, r.stderr
    assert not data.exists() and not (home / "config" / "org.example.packtest").exists()


def _set_icon(proj: Path, icon: str | None) -> None:
    """Point [app].icon of the project at ``icon`` (None: no icon key)."""
    import re

    toml = re.sub(r"(?m)^icon = .*\n", "", (proj / "app.toml").read_text())
    if icon is not None:
        toml = toml.replace("[app]\n", f'[app]\nicon = "{icon}"\n', 1)
    (proj / "app.toml").write_text(toml)


def test_managed_install_gives_the_menu_entry_the_app_icon(tmp_path: Path, pinned: Path) -> None:
    """Spec 24 D5: the package carries the icon; the installer copies it into
    the install root, names it in Icon= with StartupWMClass=<app id>, and the
    uninstaller removes it."""
    from neutralino._icon import generate_icon, png_size
    from tests.support.images import make_png

    proj = project(tmp_path)
    _set_icon(proj, "art/logo.png")
    (proj / "art").mkdir()
    logo = make_png(512, rgba=b"\x20\x80\x40\xff")
    (proj / "art" / "logo.png").write_bytes(logo)
    b = _build_version(proj, "1.0.0")
    manifest = json.loads((b / "manifest.json").read_text())
    assert manifest["app"]["icon"] == "icon.png"
    assert (b / "icon.png").read_bytes() == logo  # full size for the menu
    verify_checksums(b)
    home = tmp_path / "home"
    env = _env(home)
    env["PYTHON"] = sys.executable
    r = _sh(b / "install.sh", env)
    assert r.returncode == 0, r.stderr
    data = home / "data" / "org.example.packtest"
    icon = data / "menu-icon.png"
    assert icon.read_bytes() == logo and f"icon:      {icon}" in r.stdout
    text = (home / "data" / "applications" / "org.example.packtest.desktop").read_text()
    assert f"\nIcon={icon}\n" in text and "\nStartupWMClass=org.example.packtest\n" in text
    # --no-desktop: no menu entry, so no menu icon is (re)written
    icon.unlink()
    r = _sh(b / "install.sh", env, "--reinstall", "--no-desktop")
    assert r.returncode == 0, r.stderr
    assert not icon.exists()
    r = _sh(b / "install.sh", env, "--reinstall")
    assert r.returncode == 0 and icon.is_file(), r.stderr
    r = _sh(b / "uninstall.sh", env)
    assert r.returncode == 0, r.stderr
    assert not icon.exists() and f"removed  {icon}" in r.stdout

    # Nothing declared: the generated default at 512 px.
    _set_icon(proj, None)
    b2 = _build_version(proj, "1.0.1")
    assert (b2 / "icon.png").read_bytes() == generate_icon("org.example.packtest", "Pack Test")
    assert png_size((b2 / "icon.png").read_bytes()) == (512, 512)
    # A declared icon the rules refuse fails the build and names the file.
    (proj / "art" / "logo.png").write_bytes(make_png(32))
    _set_icon(proj, "art/logo.png")
    with pytest.raises(ValidationError, match=r"logo\.png must be 256 to 1024 pixels"):
        _managed.build_managed(proj, out=tmp_path / "bad")
    assert not (tmp_path / "bad").exists()


def test_managed_launcher_applies_trial_rollback_and_uninstall_is_complete(
    tmp_path: Path, pinned: Path
) -> None:
    """The installed command goes through launcher.py: a pending version
    starts as a trial with its own venv, an unconfirmed trial rolls back at
    the next launch, and uninstall removes every updater file but no data."""
    from neutralino.updates._layout import FileLock, Layout, Pointer

    proj = project(tmp_path)
    b1 = _build_version(proj, "0.1.0")
    b2 = _build_version(proj, "0.2.0")
    home = tmp_path / "home"
    env = _env(home)
    env["PYTHON"] = sys.executable
    for b in (b1, b2):
        r = _sh(b / "install.sh", env, "--no-desktop")
        assert r.returncode == 0, r.stderr
    data = home / "data" / "org.example.packtest"
    launcher = home / ".local" / "bin" / "org.example.packtest"
    assert "launcher.py" in launcher.read_text()
    for v in ("0.1.0", "0.2.0"):
        (data / "versions" / v / "boot.py").write_text(
            "import os, sys\n"
            f"print('BOOT {v}', sys.prefix, os.environ.get('NEUTRALINO_UPDATE_VERSION'))\n"
            f"sys.exit(3 if '{v}' == '0.2.0' else 0)\n"
        )
    lay = Layout(data)
    # as the updater leaves it after staging 0.2.0 while 0.1.0 runs
    lay.write_pointer(Pointer(current="0.1.0", pending="0.2.0"))
    r = subprocess.run([str(launcher)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 3 and f"BOOT 0.2.0 {data / 'versions' / '0.2.0' / 'venv'} 0.2.0" in (
        r.stdout
    ), r.stderr
    assert lay.read_pointer() == Pointer(current="0.2.0", previous="0.1.0", trial="0.2.0")
    # 0.2.0 never confirmed: the next launch rolls back and quarantines it
    r = subprocess.run([str(launcher)], env=env, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and f"BOOT 0.1.0 {data / 'versions' / '0.1.0' / 'venv'}" in r.stdout
    p = lay.read_pointer()
    assert (p.current, p.trial, p.quarantined) == ("0.1.0", None, ["0.2.0"])
    assert (data / "quarantine" / "0.2.0").is_dir() and "rolling back" in (
        data / "launcher.log"
    ).read_text()
    # updater files and the user's data side by side
    (data / "staging").mkdir(exist_ok=True)
    (data / "staging" / "abc.tar.gz.part").write_bytes(b"x")
    (data / "launcher.log.1").write_text("old log")
    (data / "notes.db").write_text("user data")
    # never uninstalled while it runs (the running app holds the launch lock)
    running = FileLock(data / ".launch.lock")
    assert running.acquire(timeout=0)
    try:
        r = subprocess.run([sys.executable, str(data / "uninstall.py")], env=env,
                           capture_output=True, text=True, timeout=60)  # fmt: skip
        assert r.returncode == 1 and "is running" in r.stderr, r.stderr
        assert (data / "versions").is_dir() and launcher.exists()
    finally:
        running.release()
    r = subprocess.run([sys.executable, str(data / "uninstall.py")], env=env,
                       capture_output=True, text=True, timeout=60)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert sorted(os.listdir(data)) == ["notes.db"] and not launcher.exists()


def test_install_refuses_corrupt_bundle_foreign_launcher_and_wrong_python(
    tmp_path: Path, pinned: Path
) -> None:
    proj = project(tmp_path)
    b = _build_version(proj, "1.0.0")
    home = tmp_path / "home"
    env = _env(home)
    env["PYTHON"] = sys.executable
    # a launcher name already taken by something else is never overwritten
    launcher = home / ".local" / "bin" / "org.example.packtest"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/bin/sh\necho mine\n")
    r = _sh(b / "install.sh", env)
    assert r.returncode == 3 and "not written by this installer" in r.stderr
    assert launcher.read_text() == "#!/bin/sh\necho mine\n"
    launcher.unlink()
    # files slipped into the bundle (unlisted, or links) are refused
    (b / "app" / "extra.py").write_text("x = 1\n")
    r = _sh(b / "install.sh", env)
    assert r.returncode == 3 and "app/extra.py is not listed" in r.stderr, r.stderr
    (b / "app" / "extra.py").unlink()
    (b / "vendor" / "evil").symlink_to(tmp_path)
    r = _sh(b / "install.sh", env)
    assert r.returncode == 3 and "vendor/evil is a symlink" in r.stderr, r.stderr
    (b / "vendor" / "evil").unlink()
    # a corrupted file fails the checksum verification before anything is installed
    (b / "app" / "app.py").write_text("print('tampered')\n")
    r = _sh(b / "install.sh", env)
    assert r.returncode == 3 and "checksums.txt" in r.stderr
    assert not (home / "data" / "org.example.packtest" / "versions" / "1.0.0").exists()
    # an interpreter that is not the target CPython version is refused (exit 3)
    other = "3.11" if sys.version_info[:2] != (3, 11) else "3.12"
    b2 = _build_version(proj, "1.0.1", "--python-version", other)
    r = _sh(b2 / "install.sh", env)  # PATH has no python3.X of that version
    assert r.returncode == 3 and f"built for CPython {other}" in r.stderr, r.stderr
    r = _sh(b2 / "install.sh", env, "--bogus")
    assert r.returncode in (2, 3)


def test_install_never_replaces_a_running_version_or_races_another_install(
    tmp_path: Path, pinned: Path
) -> None:
    """R5: ``--reinstall`` while the app runs (``.launch.lock`` held) keeps the
    running tree; a held ``install.lock`` (another installer or the updater)
    fails install and uninstall at once with a clear message; a menu entry the
    installer did not write is never overwritten."""
    from neutralino.updates._layout import FileLock

    proj = project(tmp_path)
    b = _build_version(proj, "0.1.0")
    home = tmp_path / "home"
    env = _env(home)
    env["PYTHON"] = sys.executable
    desktop = home / "data" / "applications" / "org.example.packtest.desktop"
    desktop.parent.mkdir(parents=True)
    desktop.write_text("[Desktop Entry]\nName=Hand made\n")
    r = _sh(b / "install.sh", env)
    assert r.returncode == 3 and "not written by this installer" in r.stderr, r.stderr
    assert desktop.read_text() == "[Desktop Entry]\nName=Hand made\n"
    data = home / "data" / "org.example.packtest"
    assert not (data / "versions" / "0.1.0").exists()
    desktop.unlink()
    r = _sh(b / "install.sh", env)
    assert r.returncode == 0, r.stderr
    v1 = data / "versions" / "0.1.0"
    ino = v1.stat().st_ino
    running = FileLock(data / ".launch.lock")
    assert running.acquire(timeout=0)
    try:
        r = _sh(b / "install.sh", env, "--reinstall")
        assert r.returncode == 1 and "is running" in r.stderr, r.stderr
    finally:
        running.release()
    assert v1.stat().st_ino == ino and (v1 / "venv").is_dir()
    assert not [p for p in (data / "versions").iterdir() if p.name != "0.1.0"]
    busy = FileLock(data / "install.lock")
    assert busy.acquire(timeout=0)
    try:
        r = subprocess.run(["sh", str(b / "install.sh"), "--reinstall"], env=env,
                           capture_output=True, text=True, timeout=30)  # fmt: skip
        assert r.returncode == 1 and "in progress" in r.stderr, r.stderr
        r = subprocess.run([sys.executable, str(data / "uninstall.py")], env=env,
                           capture_output=True, text=True, timeout=30)  # fmt: skip
        assert r.returncode == 1 and "in progress" in r.stderr, r.stderr
    finally:
        busy.release()
    assert v1.stat().st_ino == ino and (data / "current.json").is_file()
    r = _sh(b / "install.sh", env, "--reinstall")  # not running, not busy: replaced whole
    assert r.returncode == 0, r.stderr
    assert v1.stat().st_ino != ino and (v1 / "boot.py").is_file()


def _python_with_ensurepip() -> str | None:
    for name in ("python3.12", "python3.11", "python3.13", "python3"):
        exe = shutil.which(name)
        if exe is None:
            continue
        probe = subprocess.run(
            [exe, "-c", "import ensurepip, sys; print('%d.%d' % sys.version_info[:2])"],
            capture_output=True,
            text=True,
        )
        if probe.returncode == 0:
            return exe
    return None


@pytest.mark.skipif(shutil.which("unshare") is None, reason="unshare(1) not available")
def test_offline_install_of_a_hashed_wheel(tmp_path: Path, pinned: Path) -> None:
    """pip installs the bundled wheel with --no-index --require-hashes inside a
    network namespace without any interface but loopback."""
    py = _python_with_ensurepip()
    if py is None:
        pytest.skip("BLOCKED: no CPython 3.11+ with ensurepip on PATH (python3-venv)")
    probe = subprocess.run(["unshare", "-rn", "true"], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip(f"BLOCKED: unshare -rn not permitted here ({probe.stderr.strip()[:120]})")
    version = subprocess.run(
        [py, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    proj = project(tmp_path)
    (proj / "app.py").write_text("import fakepkg\nprint('VALUE', fakepkg.VALUE)\n")
    house = tmp_path / "house"
    wheel = make_wheel(house, value=42)
    _with_requirement(proj, wheel)
    b = _build_version(proj, "1.0.0", "--python-version", version, "--wheelhouse", str(house))
    home = tmp_path / "home"
    env = _env(home)
    env["PYTHON"] = py
    r = subprocess.run(
        ["unshare", "-rn", "sh", str(b / "install.sh")],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert r.returncode == 0, r.stderr + r.stdout
    launcher = home / ".local" / "bin" / "org.example.packtest"
    r = subprocess.run(
        ["unshare", "-rn", str(launcher)], env=env, capture_output=True, text=True, timeout=60
    )
    assert r.returncode == 0 and "VALUE 42" in r.stdout, r.stderr
    # a tampered wheelhouse fails pip's hash check (the bundle checksum catches it first)
    (b / "wheelhouse" / wheel.name).write_bytes(make_wheel(tmp_path / "evil", value=1).read_bytes())
    r = subprocess.run(
        ["unshare", "-rn", "sh", str(b / "install.sh"), "--reinstall"],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert r.returncode == 3 and "checksums.txt" in r.stderr


@pytest.mark.skipif(shutil.which("unshare") is None, reason="unshare(1) not available")
def test_download_without_network_is_an_environment_error(tmp_path: Path, pinned: Path) -> None:
    probe = subprocess.run(["unshare", "-rn", "true"], capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip(f"BLOCKED: unshare -rn not permitted here ({probe.stderr.strip()[:120]})")
    py = _python_with_ensurepip()
    if py is None:
        pytest.skip("BLOCKED: no CPython 3.11+ with ensurepip on PATH to bootstrap pip")
    version = subprocess.run(
        [py, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    proj = project(tmp_path)
    (proj / "requirements.txt").write_text(f"six==1.17.0 --hash=sha256:{'a' * 64}\n")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PIP_")}
    env["PIP_RETRIES"] = "0"  # cleared by the build: proves PIP_* do not leak into pip
    r = subprocess.run(
        [
            "unshare",
            "-rn",
            sys.executable,
            "-m",
            "neutralino.cli",
            "build",
            "--project",
            str(proj),
            "--mode",
            "managed",
            "--python-version",
            version,
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=600,
    )
    assert r.returncode == cli.EXIT_ENVIRONMENT, r.stderr
    assert "no network?" in r.stderr and "--wheelhouse" in r.stderr
    assert not (proj / "dist").exists()


def test_bundle_build_packs_the_icon_unless_the_config_names_one(tmp_path: Path) -> None:
    """Spec 24 D2/I7 (the packing step of --bundle; the real neu run and the
    window are covered by tests/integration/test_tooling_native.py)."""
    from neutralino._appconfig import load_app_toml_text
    from neutralino._icon import generate_icon, pad_png, png_size, scale_icon
    from tests.support.images import make_png

    pack = packaging._pack_icon  # pyright: ignore[reportPrivateUsage]
    staging = tmp_path / "staging"
    cfg = {"applicationId": "org.example.core", "cli": {"resourcesPath": "/www/"}}
    packed: dict[str, object] = {**cfg, "modes": {"window": {"title": "Core App"}}}
    pack(tmp_path, staging, packed, [], None)
    assert packed["modes"] == {"window": {"title": "Core App", "icon": "/www/app-icon.png"}}
    want = pad_png(generate_icon("org.example.core", "Core App", 256))
    assert (staging / "www" / "app-icon.png").read_bytes() == want
    # A declared [app].icon is packed at window size.
    (tmp_path / "logo.png").write_bytes(make_png(1024))
    toml = load_app_toml_text(
        '[app]\nid = "org.example.core"\nname = "Core"\nversion = "1.0.0"\nicon = "logo.png"\n'
    )
    packed = {**cfg}
    pack(tmp_path, staging, packed, [], toml)
    got = (staging / "www" / "app-icon.png").read_bytes()
    assert got == pad_png(scale_icon(make_png(1024), 256)) and png_size(got) == (256, 256)
    # The config's own icon wins; nothing is written.
    shutil.rmtree(staging)
    packed = {**cfg, "modes": {"window": {"icon": "/www/mine.png"}}}
    pack(tmp_path, staging, packed, [], toml)
    assert packed["modes"] == {"window": {"icon": "/www/mine.png"}} and not staging.exists()
    # A frontend file with the packed name is never overwritten.
    taken = packaging._Source(  # pyright: ignore[reportPrivateUsage]
        PurePosixPath("www/app-icon.png"), tmp_path / "logo.png", os.lstat(tmp_path)
    )
    with pytest.raises(ValidationError, match=r"www/app-icon\.png exists in the frontend"):
        pack(tmp_path, staging, {**cfg}, [taken], toml)


# ------------------------------------------------- uv projects (spec 23 M3)
FAKE_UV = """#!{python}
import json, os, shutil, sys
args = sys.argv[1:]
with open(os.environ["FAKE_UV_LOG"], "a") as f:
    f.write(json.dumps({{"args": args, "cwd": os.getcwd()}}) + "\\n")
if os.environ.get("FAKE_UV_FAIL"):
    sys.stderr.write("error: the lockfile at uv.lock needs to be updated\\n")
    sys.exit(2)
shutil.copyfile(os.environ["FAKE_UV_EXPORT"], args[args.index("--output-file") + 1])
"""


def test_managed_build_of_a_uv_project_reads_uv_lock(
    tmp_path: Path,
    pinned: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """init --uv, then build --mode managed: the requirements are uv's export of
    uv.lock, markers evaluated for the target (the forked fakepkg lines keep
    only the Linux one), the vendored SDK left out with a note."""
    from tests.unit.test_markers import FIXTURES

    proj = tmp_path / "my-app"
    assert cli.main(["init", str(proj), "--template", "python-ui", "--uv", "--name", "My App"]) == 0
    (proj / "uv.lock").write_text("version = 1\n")  # read by the stand-in uv only
    (proj / "my_app" / "extra.py").write_text("import fakepkg\n")
    house = tmp_path / "house"
    wheel = make_wheel(house, tag="py3-none-any")
    export = tmp_path / "export.txt"
    export.write_text(
        (FIXTURES / "python-ui-export.txt").read_text()
        + f"fakepkg==1.0 ; sys_platform == 'linux' \\\n    --hash=sha256:{sha(wheel)}\n"
        + f"fakepkg==2.0 ; sys_platform == 'win32' \\\n    --hash=sha256:{'1' * 64}\n"
    )
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "uv").write_text(FAKE_UV.format(python=sys.executable))
    (bindir / "uv").chmod(0o755)
    log = tmp_path / "uv.log"
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_UV_LOG", str(log))
    monkeypatch.setenv("FAKE_UV_EXPORT", str(export))
    base = ["build", "--project", str(proj), "--mode", "managed", "--wheelhouse", str(house)]
    code, out = run(capsys, *base)
    assert code == 0, out
    (call,) = [json.loads(line) for line in log.read_text().splitlines()]
    assert call["cwd"] == str(proj) and call["args"][:2] == ["export", "--frozen"]
    assert {"--no-dev", "--no-emit-project", "requirements-txt"} <= set(call["args"])
    # only the SDK is not exported (it may be a local path); websockets is decided later
    skipped = [a for i, a in enumerate(call["args"]) if call["args"][i - 1] == "--no-emit-package"]
    assert skipped == ["neutralino-python"]
    assert "note: requirements: uv.lock" in out
    assert "note: left out neutralino-python==0.1.0, websockets==17.4" in out
    dist = proj / "dist" / "my-app-managed"
    manifest = json.loads((dist / "manifest.json").read_text())
    assert [w["name"] for w in manifest["wheels"]] == ["fakepkg"]
    assert manifest["app"]["version"] == "0.1.0"  # from pyproject.toml
    assert (dist / "requirements.lock.txt").read_text() == (
        f"fakepkg==1.0 --hash=sha256:{sha(wheel)}\n"
    )
    assert (dist / "app" / "my_app" / "app.py").is_file() and (dist / "app" / "app.py").is_file()
    verify_checksums(dist)
    # a stale lock (uv export fails) and no uv at all are reported clearly
    monkeypatch.setenv("FAKE_UV_FAIL", "1")
    code, out = run(capsys, *base)
    assert code == cli.EXIT_VALIDATION and "uv export failed (exit 2)" in out
    assert "needs to be updated" in out
    monkeypatch.setenv("PATH", "/nonexistent")
    code, out = run(capsys, *base)
    assert code != 0 and "uv is not on PATH" in out


@pytest.mark.slow
def test_managed_build_of_a_generated_project_locked_to_a_local_sdk(
    tmp_path: Path, pinned: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """F00 finding / F07-03: a generated project whose uv.lock takes the SDK from
    a local path (an SDK checkout or wheel: no hash) builds in managed mode; the
    SDK is vendored, so the real ``uv export`` must not emit it."""
    from tests.unit.test_apptemplates import _uv_env  # pyright: ignore[reportPrivateUsage]

    uv = shutil.which("uv")
    if uv is None:
        pytest.skip("BLOCKED: uv is not installed")
    proj = uv_project(tmp_path)
    repo = Path(__file__).resolve().parents[2]
    with (proj / "pyproject.toml").open("a", encoding="utf-8") as f:
        f.write(
            f'\n[tool.uv.sources]\nneutralino-python = {{ path = "{repo.as_posix()}", editable = true }}\n'
        )
    env = _uv_env(tmp_path)
    r = subprocess.run([uv, "lock"], cwd=proj, env=env, capture_output=True, text=True,
                       encoding="utf-8", timeout=300, check=False)  # fmt: skip
    if r.returncode != 0 and "offline" in r.stderr.lower():
        pytest.skip(f"BLOCKED: the lock's packages are not in the uv cache ({r.stderr[-200:]})")
    assert r.returncode == 0, r.stderr
    house = tmp_path / "house"
    house.mkdir()
    code, out = run(capsys, "build", "--project", str(proj), "--mode", "managed",
                    "--wheelhouse", str(house))  # fmt: skip
    assert code == 0, out
    assert "note: requirements: uv.lock" in out
    assert "left out neutralino-python: the build vendors" in out  # not exported
    # websockets is exported (a locked library may need it) and left out: nothing packaged does
    assert "note: left out websockets==" in out
    dist = proj / "dist" / "proj-managed"
    manifest = json.loads((dist / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["wheels"] == [] and manifest["app"]["version"] == "0.1.0"
    assert (dist / "requirements.lock.txt").read_text(encoding="utf-8") == ""
    verify_checksums(dist)


def test_requirements_markers_are_evaluated_for_the_target() -> None:
    from tests.unit.test_markers import FIXTURES

    x86 = _managed.make_target("3.11", ["manylinux_2_17_x86_64"])
    arm = _managed.make_target("3.13", ["manylinux_2_17_aarch64"])
    for name in ("python-ui-export.txt", "hybrid-export.txt", "react-export.txt"):
        text = (FIXTURES / name).read_text()
        with pytest.raises(ValidationError, match="environment markers are not supported"):
            _managed.parse_requirements(text, name)
        got = _managed.parse_requirements(text, name, x86)
        assert sorted(r.name for r in got) == ["neutralino-python", "websockets"]
    h = "a" * 64
    forked = (
        f"numpy==2.4.6 ; python_full_version < '3.12' --hash=sha256:{h}\n"
        f"numpy==2.5.5 ; python_full_version >= '3.12' --hash=sha256:{h}\n"
    )
    assert [r.version for r in _managed.parse_requirements(forked, "f", x86)] == ["2.4.6"]
    assert [r.version for r in _managed.parse_requirements(forked, "f", arm)] == ["2.5.5"]
    with pytest.raises(ValidationError, match="'platform_release' is not supported"):
        _managed.parse_requirements(f"x==1 ; platform_release == '6' --hash=sha256:{h}\n", "f", x86)

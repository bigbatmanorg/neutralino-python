"""P07.01: `neutralino init --template`, app.toml, components/examples/skills/explorer, doctor."""

from __future__ import annotations

import ast
import json
import os
import shutil
import tomllib
from pathlib import Path

import pytest

from neutralino import _appconfig, cli
from neutralino.development import catalogue as _catalog
from neutralino.development import templates as _templates

PKG_ICON = "demo_app/assets/icon.png"
NODE_FILES = (
    "package.json",
    "package-lock.json",
    "node_modules",
    "vite.config.mjs",
    "tsconfig.json",
)


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out + out.err


def usage(*argv: str) -> int:
    with pytest.raises(SystemExit) as ei:
        cli.main(list(argv))
    return int(ei.value.code or 0)


def files_of(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


@pytest.mark.parametrize("template", ["python-ui", "hybrid", "vanilla", "react"])
def test_each_template_writes_a_valid_app_toml_and_compiles(
    template: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / f"my {template} app ✓"
    code, out = run(capsys, "init", str(dest), "--template", template, "--name", "Démo App")
    assert code == 0, out
    meta = tomllib.loads((dest / "app.toml").read_text(encoding="utf-8"))
    # vanilla keeps the original scaffold's slug; packages fold accents (demo-app)
    app_id = "org.example.dmoapp" if template == "vanilla" else "org.example.demoapp"
    assert meta["app"] == (
        {"id": app_id, "name": "Démo App", "version": "0.1.0", "entry": "app.py"}
        if template == "vanilla"
        else {"id": app_id, "name": "Démo App", "entry": "app.py", "icon": PKG_ICON}
    )
    assert "updates" not in meta
    assert _appconfig.load_app_toml(dest / "app.toml").id == app_id
    # F10 S3: the next-step hint names the offline way to get a runtime
    assert "runtime install --archive ZIP --offline" in out and "NEUTRALINO_RUNTIME" in out
    for py in dest.rglob("*.py"):
        ast.parse(py.read_text(), str(py))
    names = files_of(dest)
    assert ".gitignore" in names and "gitignore.txt" not in names
    assert not any("__" in (dest / n).read_text("utf-8", "replace") for n in ["app.toml"])
    for n in names:
        text = (dest / n).read_bytes()
        if n != "demo_app/components/widget.mjs" and not n.endswith("neutralino.js"):
            assert b"__NAME__" not in text and b"__TITLE__" not in text, n
            assert b"__APP_ID__" not in text and b"__SLUG__" not in text, n
    if template in ("python-ui", "vanilla", "hybrid"):
        assert not any(Path(n).name in NODE_FILES for n in names), names
    if template == "python-ui":
        assert names == {
            ".gitignore",
            ".python-version",
            "README.md",
            "app.py",
            "app.toml",
            "pyproject.toml",
            "demo_app/__init__.py",
            "demo_app/__main__.py",
            "demo_app/_app_metadata.json",
            "demo_app/app.py",
            "demo_app/assets/icon.png",
            "tests/__init__.py",
            "tests/test_app.py",
        }
    if template == "hybrid":
        assert {"demo_app/components/counter.mjs", "demo_app/styles.css"} <= names
        assert "add_js_module" in (dest / "demo_app" / "app.py").read_text()
    if template == "react":
        pkg = json.loads((dest / "widget" / "package.json").read_text())
        root = json.loads((Path(__file__).parents[2] / "package.json").read_text())
        for section in ("dependencies", "devDependencies"):
            for dep, version in pkg[section].items():
                pinned = root["dependencies"].get(dep) or root["devDependencies"].get(dep)
                assert version == pinned, (dep, version, pinned)
        assert (dest / "demo_app" / "components" / "widget.mjs").read_bytes() == (
            Path(_appconfig.__file__).parent / "templates/react/components/widget.mjs"
        ).read_bytes()
        assert (
            "registerReactComponent('react-counter'"
            in (dest / "widget" / "src" / "Widget.jsx").read_text()
        )
    if template == "vanilla":
        # the original scaffold (devtools.scaffold, the pre-F02 default) plus app.toml
        legacy = tmp_path / "legacy"
        _templates.scaffold(legacy, name="Démo App")
        assert files_of(legacy) | {"app.toml"} == names
        for n in files_of(legacy):
            assert (legacy / n).read_bytes() == (dest / n).read_bytes(), n


def test_default_init_is_a_python_ui_uv_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _ = run(capsys, "init", str(tmp_path / "a"), "--name", "A")
    explicit = tmp_path / "b"
    assert code == 0
    assert run(capsys, "init", str(explicit), "--name", "A", "--template", "python-ui")[0] == 0
    assert files_of(tmp_path / "a") == files_of(explicit)
    for n in files_of(explicit):
        assert (tmp_path / "a" / n).read_bytes() == (explicit / n).read_bytes(), n
    assert (tmp_path / "a" / "pyproject.toml").is_file()
    assert not (tmp_path / "a" / "frontend").exists()


def test_features_are_optional_parts(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code, _ = run(capsys, "init", str(tmp_path / "n"), "--name", "A", "--feature", "none")
    assert code == 0
    names = files_of(tmp_path / "n")
    assert not any(n.startswith("tests/") for n in names) and "AGENTS.md" not in names
    assert "dependency-groups" not in (tmp_path / "n" / "pyproject.toml").read_text()
    code, _ = run(capsys, "init", str(tmp_path / "g"), "--name", "A", "--feature", "agents")
    assert code == 0
    names = files_of(tmp_path / "g")
    assert "AGENTS.md" in names and "tests/test_app.py" not in names
    assert usage("init", str(tmp_path / "v"), "--template", "vanilla", "--feature", "tests") == (
        cli.EXIT_USAGE
    )


def test_updates_section_only_with_updates(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "u"
    code, out = run(
        capsys,
        "init",
        str(dest),
        "--template",
        "python-ui",
        "--app-id",
        "com.acme.tool_1",
        "--updates",
        "github",
        "--repo",
        "acme/tool",
    )
    assert code == 0, out
    meta = tomllib.loads((dest / "app.toml").read_text(encoding="utf-8"))
    assert meta["app"]["id"] == "com.acme.tool_1"
    assert meta["updates"]["enabled"] is True
    assert meta["updates"]["provider"] == "github"
    assert meta["updates"]["repository"] == "acme/tool"
    assert "package" not in meta  # uv.lock and pyproject.toml hold them
    cfg = _appconfig.load_app_toml(dest / "app.toml")
    assert cfg.package == {"python": ">=3.11"} and cfg.version == "0.1.0"


@pytest.mark.parametrize(
    "argv",
    [
        ["--updates", "github"],  # no --repo
        ["--repo", "a/b"],  # no --updates
        ["--updates", "gitlab", "--repo", "a/b"],
        ["--template", "nope"],
    ],
)
def test_init_usage_errors(tmp_path: Path, argv: list[str]) -> None:
    extra = [] if "--template" in argv else ["--template", "python-ui"]
    assert usage("init", str(tmp_path / "x"), *extra, *argv) == cli.EXIT_USAGE
    assert not (tmp_path / "x").exists()


def test_template_options_apply_to_the_default_template(tmp_path: Path) -> None:
    assert cli.main(["init", str(tmp_path / "x"), "--app-id", "a.b"]) == 0
    assert _appconfig.load_app_toml(tmp_path / "x" / "app.toml").id == "a.b"


@pytest.mark.parametrize(
    "argv",
    [
        ["--app-id", "../evil"],
        ["--app-id", "has space"],
        ["--app-id=-x"],
        ["--app-id", "con"],
        ["--updates", "github", "--repo", "../x"],
        ["--updates", "github", "--repo", "owner/name/extra"],
        ["--name", "bad\x07name"],
    ],
)
def test_init_validation_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], argv: list[str]
) -> None:
    code, out = run(capsys, "init", str(tmp_path / "x"), "--template", "python-ui", *argv)
    assert code == cli.EXIT_VALIDATION, out
    assert not (tmp_path / "x" / "app.toml").exists()


def test_names_are_escaped_for_every_file_type(tmp_path: Path) -> None:
    hostile = 'A "quoted" \\ </title><script>x</script> \' name'
    for template in ("python-ui", "vanilla", "react", "hybrid"):
        dest = tmp_path / template
        assert cli.main(["init", str(dest), "--template", template, "--name", hostile]) == 0
        assert (
            tomllib.loads((dest / "app.toml").read_text(encoding="utf-8"))["app"]["name"] == hostile
        )
        for py in dest.rglob("*.py"):
            ast.parse(py.read_text())
        if template == "vanilla":
            html = (dest / "frontend" / "index.html").read_text()
            assert "<script>x</script>" not in html
            cfg = json.loads((dest / "neutralino.config.json").read_text())
            assert cfg["modes"]["window"]["title"] == hostile
        if template == "react":
            json.loads((dest / "widget" / "package.json").read_text())


def test_template_never_clobbers_or_follows_links(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "proj"
    assert cli.main(["init", str(dest), "--template", "hybrid"]) == 0
    capsys.readouterr()
    (dest / "proj" / "styles.css").write_text("/* mine */\n")
    # a second init needs --force past the existing pyproject.toml
    code, out = run(capsys, "init", str(dest), "--template", "hybrid")
    assert code == cli.EXIT_VALIDATION and "already has a pyproject.toml" in out
    assert (dest / "proj" / "styles.css").read_text() == "/* mine */\n"
    (dest / "pyproject.toml").unlink()
    code, out = run(capsys, "init", str(dest), "--template", "hybrid")
    assert code == cli.EXIT_VALIDATION and "conflict" in out
    assert (dest / "proj" / "styles.css").read_text() == "/* mine */\n"
    # the files without a conflict were written, pyproject.toml among them
    (dest / "pyproject.toml").unlink()
    code, out = run(capsys, "init", str(dest), "--template", "hybrid", "--force")
    assert code == 0 and "replaced" in out
    # a planted link (to a file outside) is refused even with --force
    outside = tmp_path / "outside.txt"
    outside.write_text("keep")
    (dest / "pyproject.toml").unlink()
    (dest / "app.py").unlink()
    (dest / "app.py").symlink_to(outside)
    code, out = run(capsys, "init", str(dest), "--template", "hybrid", "--force")
    assert code == cli.EXIT_VALIDATION and "symlink" in out
    assert outside.read_text() == "keep"
    # a symlinked sub-folder is never written through
    other = tmp_path / "elsewhere"
    other.mkdir()
    dest2 = tmp_path / "proj2"
    dest2.mkdir()
    (dest2 / "proj2").symlink_to(other, target_is_directory=True)
    code, out = run(capsys, "init", str(dest2), "--template", "hybrid")
    assert code == cli.EXIT_VALIDATION and "symlink" in out
    assert list(other.iterdir()) == []


def test_app_toml_loader_rejects_unknown_and_bad_values(tmp_path: Path) -> None:
    good = _templates.render_app_toml(app_id="a.b", name="A", updates_repo="o/r")
    assert _appconfig.load_app_toml_text(good).updates["repository"] == "o/r"
    for bad in (
        good + "\n[extra]\nx = 1\n",
        good.replace('entry = "app.py"', 'entry = "app.py"\nicon = "x"'),
        good.replace('version = "0.1.0"', 'version = "1.0"'),
        good.replace('id = "a.b"', 'id = "../a"'),
        good.replace("keep_versions = 2", 'keep_versions = "2"'),
        good.replace("enabled = true", "enabled = 1"),
        "not toml [",
        "[package]\nrequirements = 'r.txt'\n",
    ):
        with pytest.raises(Exception) as ei:
            _appconfig.load_app_toml_text(bad)
        assert type(ei.value).__name__ == "ValidationError", bad


# -------------------------------------------------------------- components
def test_components_list_and_describe(capsys: pytest.CaptureFixture[str]) -> None:
    code, out = run(capsys, "components", "list", "--json")
    rows = json.loads(out)
    assert code == 0 and {"Button", "TextInput", "CustomComponent"} <= {r["name"] for r in rows}
    assert rows == sorted(rows, key=lambda r: r["name"].lower())
    code, out = run(capsys, "components", "list")
    assert code == 0 and "Button" in out
    code, out = run(capsys, "components", "describe", "Button", "--json")
    assert code == 0 and json.loads(out)["name"] == "Button"
    code, out = run(capsys, "components", "describe", "Button")
    assert code == 0 and "props:" in out and "events: click" in out
    # P10 clean-room finding: the Python keywords that are not contract props
    # (handlers, sync, validator, ...) were missing from describe
    code, out = run(capsys, "components", "describe", "TextInput")
    kw = next(line for line in out.splitlines() if line.startswith("  keywords:"))
    assert {"on_change", "on_enter", "sync", "validator", "styles"} <= set(
        kw.split(":", 1)[1].replace(",", " ").split()
    )
    code, out = run(capsys, "components", "describe", "TextInput", "--json")
    assert "validator" in json.loads(out)["keywords"]
    code, out = run(capsys, "components", "describe", "button")
    assert code == cli.EXIT_VALIDATION and "did you mean Button" in out
    code, out = run(capsys, "components", "describe", "Nope")
    assert code == cli.EXIT_VALIDATION


def test_components_missing_registry_is_environment_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("NEUTRALINO_DATA_DIR", str(tmp_path))
    code, out = run(capsys, "components", "list")
    assert code == cli.EXIT_ENVIRONMENT and "registry" in out


# -------------------------------------------------------- examples / skills
@pytest.fixture
def data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "_data"
    ex = root / "examples" / "todo"
    (ex / "sub").mkdir(parents=True)
    (ex / "README.md").write_text("# Todo list example\nmore\n")
    (ex / "app.py").write_text("print('todo')\n")
    (ex / "sub" / "data.json").write_text("{}")
    (ex / "__pycache__").mkdir()
    (ex / "__pycache__" / "x.pyc").write_bytes(b"x")
    (root / "examples" / "README.md").write_text("placeholder")
    sk = root / "skills" / "ui-basics"
    (sk / "references").mkdir(parents=True)
    (sk / "SKILL.md").write_text("---\nname: ui-basics\ndescription: Build a UI.\n---\nBody\n")
    (sk / "references" / "api.md").write_text("ref")
    (root / "skills" / "not-a-skill").mkdir()
    monkeypatch.setenv("NEUTRALINO_DATA_DIR", str(root))
    return root


def test_examples_list_and_export(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(capsys, "examples", "list", "--json")
    assert code == 0 and json.loads(out) == [{"name": "todo", "description": "Todo list example"}]
    dest = tmp_path / "out dir ✓"
    code, out = run(capsys, "examples", "export", "todo", str(dest))
    assert code == 0, out
    assert files_of(dest) == {"README.md", "app.py", "sub/data.json"}
    (dest / "app.py").write_text("mine")
    code, out = run(capsys, "examples", "export", "todo", str(dest))
    assert code == cli.EXIT_VALIDATION and (dest / "app.py").read_text() == "mine"
    code, _ = run(capsys, "examples", "export", "todo", str(dest), "--force")
    assert code == 0 and (dest / "app.py").read_text() == "print('todo')\n"
    for bad in ("../skills", "nope", "README.md", "/etc"):
        code, out = run(capsys, "examples", "export", bad, str(tmp_path / "y"))
        assert code == cli.EXIT_VALIDATION and "unknown example" in out
    assert not (tmp_path / "y").exists()


def test_export_refuses_links_in_installed_data(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    secret = tmp_path / "secret.txt"
    secret.write_text("TOKEN")
    (data / "examples" / "todo" / "leak.txt").symlink_to(secret)
    code, out = run(capsys, "examples", "export", "todo", str(tmp_path / "z"))
    assert code == cli.EXIT_VALIDATION and "symlink" in out
    assert not (tmp_path / "z" / "leak.txt").exists()


def test_skills_list_and_export(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(capsys, "skills", "list", "--json")
    assert json.loads(out) == [{"name": "ui-basics", "description": "Build a UI."}]
    code, out = run(capsys, "skills", "export", str(tmp_path / "sk"))
    assert code == 0, out
    assert files_of(tmp_path / "sk") == {"ui-basics/SKILL.md", "ui-basics/references/api.md"}
    code, out = run(capsys, "skills", "export", str(tmp_path / "sk2"), "--skill", "../x")
    assert code == cli.EXIT_VALIDATION


def test_docs_export_copies_the_offline_docs(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (data / "docs" / "reference").mkdir(parents=True)
    (data / "docs" / "llms.txt").write_text("# index\n")
    (data / "docs" / "reference" / "native.md").write_text("ref")
    code, out = run(capsys, "docs", "export", str(tmp_path / "d"))
    assert code == 0, out
    assert files_of(tmp_path / "d") == {"llms.txt", "reference/native.md"}
    (tmp_path / "d" / "llms.txt").write_text("edited")
    code, out = run(capsys, "docs", "export", str(tmp_path / "d"))  # never overwrites
    assert code == cli.EXIT_VALIDATION and "--force" in out
    assert (tmp_path / "d" / "llms.txt").read_text() == "edited"
    assert run(capsys, "docs", "export", str(tmp_path / "d"), "--force")[0] == 0
    shutil.rmtree(data / "docs")
    code, out = run(capsys, "docs", "export", str(tmp_path / "e"))
    assert code != 0 and "docs" in out


def test_installed_placeholders_list_nothing(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("NEUTRALINO_DATA_DIR", raising=False)
    assert (_catalog.data_dir() / "examples" / "README.md").is_file()
    assert (_catalog.data_dir() / "skills" / "README.md").is_file()
    code, out = run(capsys, "examples", "list")
    assert code == 0
    code, out = run(capsys, "skills", "list", "--json")
    assert code == 0 and isinstance(json.loads(out), list)


def test_explorer_missing_is_environment_error(
    data: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, out = run(capsys, "explorer")
    assert code == cli.EXIT_ENVIRONMENT and "Explorer is not installed" in out


def test_explorer_hook_runs_the_installed_entry(
    data: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    marker = tmp_path / "ran"
    (data / "explorer").mkdir()
    (data / "explorer" / "app.py").write_text(
        f"from pathlib import Path\nPath({str(marker)!r}).write_text('yes')\n"
    )
    code, _ = run(capsys, "explorer")
    assert code == 0 and marker.read_text() == "yes"
    (data / "explorer" / "app.py").write_text("raise SystemExit(3)\n")
    code, out = run(capsys, "explorer")
    assert code == cli.EXIT_FAILED and "status 3" in out


# ------------------------------------------------------------------ doctor
def test_doctor_reports_ui_renderer_integrity(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    code, out = run(capsys, "doctor", "--json")
    checks = {c["check"]: c for c in json.loads(out)["checks"]}
    assert checks["ui-renderer"]["status"] == "ok", checks["ui-renderer"]
    assert {"python", "webview", "venv"} <= set(checks) or os.name != "posix"
    # a modified renderer file is reported (copy of the renderer, one byte changed)
    import shutil

    from neutralino.ui._assets import renderer_dir

    copy = tmp_path / "renderer"
    shutil.copytree(renderer_dir(), copy)
    victim = copy / "index.html"
    victim.write_bytes(victim.read_bytes() + b" ")
    monkeypatch.setenv("NEUTRALINO_UI_RENDERER_DIR", str(copy))
    code, out = run(capsys, "doctor", "--json")
    data = json.loads(out)
    check = next(c for c in data["checks"] if c["check"] == "ui-renderer")
    assert check["status"] == "fail" and "index.html" in check["detail"]
    assert code == cli.EXIT_ENVIRONMENT
    code, out = run(capsys, "doctor")
    assert "[FAIL] ui-renderer" in out
    (copy / "manifest.json").unlink()
    code, out = run(capsys, "doctor", "--json")
    check = next(c for c in json.loads(out)["checks"] if c["check"] == "ui-renderer")
    assert check["status"] == "fail" and "missing" in check["detail"]


@pytest.mark.parametrize("template", ["python-ui", "hybrid", "react", "vanilla"])
def test_every_template_ships_its_generated_icon(
    template: str | None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Spec 24 D7: a new project has a real icon, named where its runtime reads it."""
    from neutralino._icon import (
        DEFAULT_SIZE,
        PNG_SIGNATURE,
        RUNTIME_MIN_BYTES,
        WINDOW_ICON_SIZE,
        png_size,
    )

    dest = tmp_path / "app"
    argv = ["init", str(dest), "--name", "Icon App"]
    if template:
        argv += ["--template", template]
    code, out = run(capsys, *argv)
    assert code == 0, out
    if template in ("python-ui", "hybrid", "react"):
        data = (dest / "icon_app" / "assets" / "icon.png").read_bytes()
        assert data.startswith(PNG_SIGNATURE) and png_size(data) == (DEFAULT_SIZE, DEFAULT_SIZE)
        assert _appconfig.load_app_toml(dest / "app.toml").icon == "icon_app/assets/icon.png"
        meta = json.loads((dest / "icon_app" / "_app_metadata.json").read_text("utf-8"))
        assert meta == {
            "distribution": "icon-app",
            "icon": "assets/icon.png",
            "id": "org.example.iconapp",
            "name": "Icon App",
        }
        return
    data = (dest / "frontend" / "icon.png").read_bytes()
    assert png_size(data) == (WINDOW_ICON_SIZE, WINDOW_ICON_SIZE)
    assert len(data) >= RUNTIME_MIN_BYTES
    config = json.loads((dest / "neutralino.config.json").read_text("utf-8"))
    assert config["modes"]["window"]["icon"] == "/frontend/icon.png"

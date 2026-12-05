"""Spec 23 M1/M2: ``neutralino init --uv`` (one project that is a uv package and
a neutralino app) and app metadata read from ``pyproject.toml``.

The uv tool itself runs in tests/e2e/test_uv_project_e2e.py."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from neutralino import __version__, app_metadata, cli
from neutralino._appconfig import find_app_toml, load_app_toml
from neutralino.development.templates import scaffold_template
from neutralino.errors import ValidationError


def _init(tmp_path: Path, template: str = "python-ui", *extra: str) -> tuple[int, Path]:
    dest = tmp_path / "my-app"
    code = cli.main(["init", str(dest), "--template", template, "--name", "My App", "--uv", *extra])
    return code, dest


@pytest.mark.parametrize("template", ["python-ui", "hybrid", "react"])
def test_uv_layout(tmp_path: Path, template: str) -> None:
    code, dest = _init(tmp_path, template)
    assert code == 0
    py = tomllib.loads((dest / "pyproject.toml").read_text("utf-8"))
    project = py["project"]
    assert project["name"] == "my-app" and project["version"] == "0.1.0"
    assert project["requires-python"] == ">=3.11"
    assert project["dependencies"] == [f"neutralino-python>={__version__}"]
    assert project["scripts"] == {"my-app": "my_app.app:main"}
    assert py["build-system"]["build-backend"] == "uv_build"
    assert py["tool"]["uv"]["build-backend"] == {"module-name": "my_app", "module-root": ""}
    # app.toml: no version and no python (pyproject.toml is the one source, D2)
    raw = tomllib.loads((dest / "app.toml").read_text("utf-8"))
    assert "version" not in raw["app"] and "package" not in raw
    cfg = load_app_toml(dest / "app.toml")
    assert (cfg.id, cfg.name, cfg.version, cfg.entry) == (
        "org.example.myapp",
        "My App",
        "0.1.0",
        "app.py",
    )
    assert cfg.package == {"python": ">=3.11"}
    # the entry is a shim; the app is in the package and has main()
    shim = (dest / "app.py").read_text("utf-8")
    assert "from my_app.app import main" in shim and "main()" in shim
    code_text = (dest / "my_app" / "app.py").read_text("utf-8")
    assert "def main() -> None:" in code_text and "app_metadata()" in code_text
    assert (dest / "my_app" / "__init__.py").is_file()
    assert not (dest / "requirements.txt").exists()
    if template == "hybrid":
        assert (dest / "my_app" / "components" / "counter.mjs").is_file()
        assert (dest / "my_app" / "styles.css").is_file()
    if template == "react":
        assert (dest / "my_app" / "components" / "widget.mjs").is_file()
        vite = (dest / "widget" / "vite.config.mjs").read_text("utf-8")
        assert "here('../my_app/components')" in vite
    gitignore = (dest / ".gitignore").read_text("utf-8").splitlines()
    assert {"dist/", "build/", ".venv/", "__pycache__/"} <= set(gitignore)


def test_uv_needs_a_python_template(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # --uv is accepted (and changes nothing) with the default python-ui template
    assert cli.main(["init", str(tmp_path / "a"), "--uv"]) == 0
    assert (tmp_path / "a" / "a" / "app.py").is_file()
    with pytest.raises(SystemExit):
        cli.main(["init", str(tmp_path / "b"), "--template", "vanilla", "--uv"])
    assert "--uv needs --template python-ui, hybrid or react" in capsys.readouterr().err


def test_uv_merges_an_existing_gitignore_only(tmp_path: Path) -> None:
    dest = tmp_path / "my-app"
    dest.mkdir()
    (dest / ".gitignore").write_text("secrets.env\ndist/\n")
    (dest / "README.md").write_text("mine\n")
    report = scaffold_template(dest, "python-ui", name="My App", uv=True)
    lines = (dest / ".gitignore").read_text().splitlines()
    assert lines[:2] == ["secrets.env", "dist/"] and lines.count("dist/") == 1
    assert ".venv/" in lines and ".gitignore" in report.overwritten
    assert (dest / "README.md").read_text() == "mine\n" and "README.md" in report.conflicts


def test_uv_refuses_an_existing_pyproject(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = tmp_path / "my-app"
    dest.mkdir()
    (dest / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.0.0"\n')
    code = cli.main(["init", str(dest), "--template", "python-ui", "--uv"])
    err = capsys.readouterr().err
    assert code == 3
    assert "already has a pyproject.toml" in err
    for edit in ('my-app = "my_app.app:main"', 'module-root = ""', "neutralino-python>="):
        assert edit in err
    assert sorted(p.name for p in dest.iterdir()) == ["pyproject.toml"]


# ------------------------------------------------------------ D2 metadata
APP = '[app]\nid = "org.example.meta"\nname = "Meta"\n{extra}'


def _project(tmp_path: Path, app_extra: str = "", py: str | None = None) -> Path:
    (tmp_path / "app.toml").write_text(APP.format(extra=app_extra))
    if py is not None:
        (tmp_path / "pyproject.toml").write_text(py)
    return tmp_path / "app.toml"


def test_version_and_python_come_from_pyproject(tmp_path: Path) -> None:
    path = _project(
        tmp_path, py='[project]\nname = "m"\nversion = "2.3.4"\nrequires-python = ">=3.12"\n'
    )
    cfg = load_app_toml(path)
    assert cfg.version == "2.3.4" and cfg.package == {"python": ">=3.12"}


def test_equal_values_in_both_files_are_fine(tmp_path: Path) -> None:
    path = _project(
        tmp_path,
        'version = "2.3.4"\n\n[package]\npython = ">= 3.12"\n',
        '[project]\nname = "m"\nversion = "2.3.4"\nrequires-python = ">=3.12"\n',
    )
    assert load_app_toml(path).version == "2.3.4"


@pytest.mark.parametrize(
    ("app_extra", "py", "message"),
    [
        (
            'version = "1.0.0"\n',
            '[project]\nname = "m"\nversion = "1.0.1"\n',
            r"\[app\]\.version 1\.0\.0 differs from \[project\]\.version 1\.0\.1",
        ),
        (
            '\n[package]\npython = ">=3.11"\n',
            '[project]\nname = "m"\nversion = "1.0.0"\nrequires-python = ">=3.12"\n',
            r"\[package\]\.python >=3\.11 differs from \[project\]\.requires-python >=3\.12",
        ),
        ("", '[project]\nname = "m"\ndynamic = ["version"]\n', r"\[app\]\.version is required"),
        ("", '[project]\nname = "m"\nversion = 3\n', r"\[project\]\.version must be a string"),
        ("", '[project]\nname = "m"\nversion = "1.0"\n', "not SemVer"),
        ("", "[project\n", "pyproject.toml"),
    ],
)
def test_metadata_mismatch_and_bad_pyproject_name_both_files(
    tmp_path: Path, app_extra: str, py: str, message: str
) -> None:
    path = _project(tmp_path, app_extra, py)
    with pytest.raises(ValidationError, match=message) as e:
        load_app_toml(path)
    assert "pyproject.toml" in str(e.value)


def test_without_pyproject_or_project_table_nothing_changes(tmp_path: Path) -> None:
    path = _project(tmp_path)
    with pytest.raises(ValidationError, match=r"\[app\]\.version \(a string\) is required"):
        load_app_toml(path)
    (tmp_path / "pyproject.toml").write_text("[tool.ruff]\nline-length = 99\n")
    with pytest.raises(ValidationError, match=r"\[app\]\.version \(a string\) is required"):
        load_app_toml(path)
    path.write_text(APP.format(extra='version = "0.5.0"\n'))
    assert load_app_toml(path).version == "0.5.0"


# --------------------------------------------------------------- D3 lookup
def test_app_metadata_finds_app_toml_next_to_the_code_or_above_its_package(
    tmp_path: Path,
) -> None:
    code, dest = _init(tmp_path)
    assert code == 0
    pkg = dest / "my_app"
    assert find_app_toml(pkg) == dest / "app.toml"
    assert find_app_toml(dest) == dest / "app.toml"
    meta = app_metadata(pkg)
    assert (meta.id, meta.name, meta.version, meta.path) == (
        "org.example.myapp",
        "My App",
        "0.1.0",
        dest / "app.toml",
    )
    plain = tmp_path / "plain"
    plain.mkdir()
    assert find_app_toml(plain) is None
    (plain / "sub").mkdir()  # not a package: its parent is not searched
    (plain / "app.toml").write_text(APP.format(extra='version = "1.0.0"\n'))
    assert find_app_toml(plain / "sub") is None
    with pytest.raises(ValidationError, match=r"no app\.toml in") as e:
        app_metadata(plain / "sub")
    assert str(plain / "sub") in str(e.value)

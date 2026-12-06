"""F02-01/F02-05/F02-06: ApplicationSpec, the package plan and its features,
and ``neutralino generate`` / ``neutralino validate`` on a code-managed project."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import pytest

from neutralino import app_metadata, cli
from neutralino.development import generator
from neutralino.development.appspec import ApplicationSpec, distribution_name, package_name
from neutralino.errors import ValidationError


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


# ------------------------------------------------------------ ApplicationSpec
@pytest.mark.parametrize(
    ("name", "dist", "pkg"),
    [
        ("My App", "my-app", "my_app"),
        ("Démo App", "demo-app", "demo_app"),
        ("123 go", "123-go", "app_123_go"),
        ("class", "class", "app_class"),
        ("json", "json", "json_app"),
        ("Neutralino", "neutralino", "neutralino_app"),
        ("日本", "app", "app"),
    ],
)
def test_names_are_normalized_once(name: str, dist: str, pkg: str) -> None:
    assert distribution_name(name) == dist
    assert package_name(dist) == pkg


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"name": "x\x07"}, "control"),
        ({"name": "Neutralino"}, "reserved"),
        ({"name": "A", "dist_name": "con"}, "Windows device"),
        ({"name": "A", "dist_name": "Bad_Name"}, "distribution name"),
        ({"name": "A", "app_id": "../x"}, "app-id"),
        ({"name": "A", "version": "1.0"}, "SemVer"),
        ({"name": "A", "template": "nope"}, "template"),
        ({"name": "A", "features": ["nope"]}, "feature"),
        ({"name": "A", "template": "vanilla", "features": ["tests"]}, "package template"),
        ({"name": "A", "updates_repo": "../x"}, "repository"),
        ({"name": "A", "width": 10}, "window size"),
    ],
)
def test_spec_rejects_invalid_values(kwargs: dict[str, object], message: str) -> None:
    name = kwargs.pop("name")
    with pytest.raises(ValidationError, match=message):
        ApplicationSpec.create(str(name), **kwargs)  # type: ignore[arg-type]


def test_default_features_only_for_package_templates() -> None:
    assert ApplicationSpec.create("A").features == ("tests",)
    assert ApplicationSpec.create("A", template="vanilla").features == ()
    assert ApplicationSpec.create("A", features=["tests", "agents", "tests"]).features == (
        "agents",
        "tests",
    )


# ---------------------------------------------------------------- plan
def test_plan_is_deterministic_sorted_and_owned() -> None:
    spec = ApplicationSpec.create("My App", features=["agents", "tests"])
    a = generator.plan_package(spec)
    b = generator.plan_package(spec)
    assert [(e.path, e.data, e.owner) for e in a] == [(e.path, e.data, e.owner) for e in b]
    assert [e.path for e in a] == sorted(e.path for e in a)
    owners = {e.path: e.owner for e in a}
    assert owners["my_app/_app_metadata.json"] == "generated"
    assert {p for p, o in owners.items() if o == "generated"} == {"my_app/_app_metadata.json"}
    for e in a:
        if e.path.endswith(".py"):
            compile(e.data, e.path, "exec", dont_inherit=True)
    meta = json.loads(next(e.data for e in a if e.path == "my_app/_app_metadata.json"))
    assert meta == {
        "distribution": "my-app",
        "icon": "assets/icon.png",
        "id": "org.example.myapp",
        "name": "My App",
    }


def test_templates_define_main_without_rewriting() -> None:
    for template in ("python-ui", "hybrid", "react", "designer"):
        spec = ApplicationSpec.create("My App", template=template)
        files = generator.as_files(generator.plan_package(spec))
        code = files["my_app/app.py"]
        assert isinstance(code, bytes)
        text = code.decode()
        assert text.count("def main() -> None:") == 1 and 'if __name__ == "__main__":' in text
        assert files["app.py"] == (
            b'"""Entry point of neutralino run and neutralino build; the app is my_app/app.py."""'
            b"\n\nfrom my_app.app import main\n\n"
            b'if __name__ == "__main__":\n    main()\n'
        )


def test_pyproject_and_python_pin() -> None:
    spec = ApplicationSpec.create("My App")
    files = generator.as_files(generator.plan_package(spec))
    py = tomllib.loads(bytes(files["pyproject.toml"]).decode())  # type: ignore[arg-type]
    assert py["project"]["scripts"] == {"my-app": "my_app.app:main"}
    assert py["dependency-groups"] == {"dev": ["pytest>=8"]}
    assert files[".python-version"] == b"3.13\n"
    no_tests = generator.as_files(generator.plan_package(spec.with_changes(features=())))
    assert "dependency-groups" not in bytes(no_tests["pyproject.toml"]).decode()  # type: ignore[arg-type]


def test_two_contributions_to_one_path_are_a_generator_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(generator.FEATURES, "tests", lambda spec: {"app.py": "x"})
    with pytest.raises(ValidationError, match=r"app\.py: written by both core and feature tests"):
        generator.plan_package(ApplicationSpec.create("A"))


def test_vanilla_is_not_planned_as_a_package() -> None:
    with pytest.raises(ValidationError, match="not a Python package template"):
        generator.plan_package(ApplicationSpec.create("A", template="vanilla"))


# ------------------------------------------------- generate / validate CLI
def _init(tmp_path: Path) -> Path:
    dest = tmp_path / "my-app"
    assert cli.main(["init", str(dest), "--name", "My App"]) == 0
    return dest


def test_generate_refreshes_the_package_copy_after_app_toml_changes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = _init(tmp_path)
    capsys.readouterr()
    assert run(capsys, "validate", "--project", str(dest))[0] == 0
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--json")
    data = json.loads(out)
    assert code == 0 and data["written"] == []
    assert [e["operation"] for e in data["entries"]] == ["unchanged"]

    toml = dest / "app.toml"
    toml.write_text(toml.read_text("utf-8").replace('name = "My App"', 'name = "Renamed"'))
    with pytest.raises(ValidationError, match=r"says name 'My App' but .*app\.toml says"):
        app_metadata(dest / "my_app")
    code, out, err = run(capsys, "validate", "--project", str(dest))
    assert code == cli.EXIT_VALIDATION and "out of date" in err and "invalid" in out
    before = (dest / "my_app" / "_app_metadata.json").read_bytes()
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--dry-run", "--json")
    assert code == 0 and json.loads(out)["entries"][0]["operation"] == "update"
    assert (dest / "my_app" / "_app_metadata.json").read_bytes() == before  # dry run
    code, out, _ = run(capsys, "generate", "--project", str(dest))
    assert code == 0 and out.startswith("update")
    assert app_metadata(dest / "my_app").name == "Renamed"
    assert run(capsys, "validate", "--project", str(dest), "--json")[0] == 0


def test_generate_warns_about_an_icon_outside_the_package(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = _init(tmp_path)
    (dest / "my_app" / "assets" / "icon.png").rename(dest / "icon.png")
    toml = dest / "app.toml"
    toml.write_text(toml.read_text("utf-8").replace("my_app/assets/icon.png", "icon.png"))
    capsys.readouterr()
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--json")
    data = json.loads(out)
    assert code == 0 and data["written"] == ["my_app/_app_metadata.json"]
    assert "outside the package" in data["diagnostics"][0]["message"]
    meta = json.loads((dest / "my_app" / "_app_metadata.json").read_text("utf-8"))
    assert "icon" not in meta
    assert app_metadata(dest / "my_app").name == "My App"


def test_generate_and_validate_report_broken_projects(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, _, err = run(capsys, "validate", "--project", str(tmp_path))
    assert code == cli.EXIT_VALIDATION and "no app.toml" in err
    dest = _init(tmp_path)
    (dest / "my_app" / "__init__.py").unlink()
    capsys.readouterr()
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--json")
    data = json.loads(out)
    assert code == cli.EXIT_VALIDATION and not data["ok"] and "written" not in data
    assert "no package 'my_app'" in data["diagnostics"][0]["message"]


@pytest.mark.parametrize(
    ("root", "module", "message"),
    [
        ("../../outside", "pkg", "module-root"),
        ("/tmp/elsewhere", "pkg", "module-root"),
        ("C:/elsewhere", "pkg", "module-root"),
        ("src/../..", "pkg", "module-root"),
        ("src\\..\\..", "pkg", "module-root"),
        ("", "../outside", "module-name"),
        ("", "a/b", "module-name"),
        ("", "a..b", "module-name"),
        ("", "my-app", "module-name"),
    ],
)
def test_generate_refuses_a_package_outside_the_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], root: str, module: str, message: str
) -> None:
    # Review R1: module-root/module-name from pyproject.toml were joined to the
    # project without a check, so generate wrote _app_metadata.json outside it.
    dest = _init(tmp_path)
    victim = tmp_path / "outside" / "pkg"
    victim.mkdir(parents=True)
    (victim / "__init__.py").write_text("")
    py = dest / "pyproject.toml"
    text = py.read_text("utf-8")
    text = text.replace('module-name = "my_app"', f"module-name = {json.dumps(module)}")
    py.write_text(text.replace('module-root = ""', f"module-root = {json.dumps(root)}"))
    capsys.readouterr()
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--json")
    data = json.loads(out)
    assert code == cli.EXIT_VALIDATION and not data["ok"] and "written" not in data
    assert any(message in d["message"] for d in data["diagnostics"]), data
    assert sorted(p.name for p in victim.iterdir()) == ["__init__.py"]


def test_generate_never_writes_through_a_link(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = _init(tmp_path)
    outside = tmp_path / "outside.json"
    outside.write_text("keep")
    meta = dest / "my_app" / "_app_metadata.json"
    meta.unlink()
    meta.symlink_to(outside)
    capsys.readouterr()
    code, _, err = run(capsys, "generate", "--project", str(dest))
    assert code == cli.EXIT_VALIDATION and "symlink" in err
    assert outside.read_text() == "keep"

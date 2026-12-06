"""F06-01: every app template generated fresh by the one planner, linted, and
its own tests run with ``uv run pytest`` offline against the SDK of this
checkout (a ``[tool.uv.sources]`` path entry, added by the test only)."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from neutralino import cli
from neutralino.development import generator
from neutralino.development.appspec import APP_TEMPLATES, LEGACY_TEMPLATES, ApplicationSpec
from neutralino.development.apptemplates import TEMPLATES, list_templates

REPO = Path(__file__).resolve().parents[2]


def _uv_env(tmp_path: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "VIRTUAL_ENV"))}
    env.update(
        UV_OFFLINE="1",
        UV_PYTHON=sys.executable,
        UV_PYTHON_DOWNLOADS="never",
        UV_NO_CONFIG="1",
        UV_LINK_MODE="copy",
        UV_PROJECT_ENVIRONMENT=str(tmp_path / "venv"),
        # the app's settings, logs and data stay in the test's folder
        XDG_CONFIG_HOME=str(tmp_path / "xdg-config"),
        XDG_DATA_HOME=str(tmp_path / "xdg-data"),
        XDG_STATE_HOME=str(tmp_path / "xdg-state"),
        XDG_CACHE_HOME=str(tmp_path / "xdg-cache"),
        HOME=str(tmp_path / "home"),
    )
    if "UV_CACHE_DIR" in os.environ:
        env["UV_CACHE_DIR"] = os.environ["UV_CACHE_DIR"]
    else:  # keep the user's uv cache (offline: the packages come from it)
        env["UV_CACHE_DIR"] = str(Path.home() / ".cache" / "uv")
    return env


def generate(tmp_path: Path, template: str, *features: str) -> Path:
    dest = tmp_path / "app"
    argv = ["init", str(dest), "--name", "Sample App", "--template", template]
    for f in features:
        argv += ["--feature", f]
    assert cli.main(argv) == 0
    with (dest / "pyproject.toml").open("a", encoding="utf-8") as f:
        f.write(
            f'\n[tool.uv.sources]\nneutralino-python = {{ path = "{REPO.as_posix()}", editable = true }}\n'
        )
    return dest


def run_tests(dest: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    uv = shutil.which("uv")
    assert uv is not None
    return subprocess.run(
        [uv, "run", "--project", str(dest), "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=dest,
        env=_uv_env(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=600,
        check=False,
    )


def test_registry_lists_thirteen_app_templates_and_the_original_ids() -> None:
    assert len(APP_TEMPLATES) == 13
    assert set(TEMPLATES) == {*APP_TEMPLATES, *LEGACY_TEMPLATES}
    for t in list_templates():
        assert t["description"] and t["version"] >= 1
        if t["kind"] == "app":
            assert t["features"] == ["tests"] and t["sample_data"]
            src = REPO / "src" / "neutralino" / "templates" / "apps" / t["id"]
            assert (src / "app.py.tmpl").is_file() and (
                src / "tests" / "test_app.py.tmpl"
            ).is_file()


def test_templates_list_cli(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["templates", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [t["id"] for t in data["templates"]] == [t.id for t in TEMPLATES.values()]
    assert {f["name"] for f in data["features"]} >= {"tray", "updates", "ci"}
    assert cli.main(["templates", "list"]) == 0
    out = capsys.readouterr().out
    assert "crud-sqlite" in out and "python-ui" in out


@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_plan_is_deterministic_and_has_its_own_tests(template: str) -> None:
    spec = ApplicationSpec.create("Sample App", template=template)
    a, b = generator.plan_package(spec), generator.plan_package(spec)
    assert [(e.path, e.sha256) for e in a] == [(e.path, e.sha256) for e in b]
    paths = {e.path for e in a}
    assert {"tests/test_app.py", "tests/test_package.py", "sample_app/features.py"} <= paths
    assert "sample_app/app.py" in paths and not any(p.endswith(".tmpl") for p in paths)
    text = b"".join(e.data for e in a if e.path.endswith(".py")).decode("utf-8")
    assert "__PACKAGE__" not in text and "__NAME__" not in text and "__SLUG__" not in text


TEXT_INPUTS = {"TextInput", "Textarea", "PasswordInput", "JsonInput"}


@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_text_inputs_start_with_a_string_value(template: str) -> None:
    """F10-04: a text input created without ``value=`` reads as UNSET until the
    user types; the handlers pass ``.value`` on as a string (crud-sqlite "Add"
    with an untouched Search field failed with AttributeError)."""
    spec = ApplicationSpec.create("Sample App", template=template)
    for entry in generator.plan_package(spec):
        if not entry.path.endswith(".py"):
            continue
        tree = ast.parse(entry.data.decode("utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in TEXT_INPUTS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "ui"
            ):
                keywords = {k.arg for k in node.keywords}
                assert "value" in keywords, f"{entry.path}:{node.lineno} ui.{node.func.attr}"


CODE_FEATURES = ("icons", "logging", "multi_window", "settings", "theme", "tray", "updates")


@pytest.mark.slow
@pytest.mark.parametrize("with_features", [False, True], ids=["plain", "features"])
@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_generated_template_passes_ruff_format_and_pyright(
    template: str, with_features: bool, tmp_path: Path
) -> None:
    """F10 F3/F4: a generated project is clean under ``ruff check`` (default
    rules plus import order), ``ruff format --check`` and ``pyright``, with
    the configuration the generated project has (none: the tools' defaults),
    with and without every feature that adds code."""
    dest = tmp_path / "app"
    argv = ["init", str(dest), "--name", "Sample App", "--template", template]
    if with_features:
        for f in CODE_FEATURES:
            argv += ["--feature", f]
        argv += ["--repo", "example/sample-app"]
    assert cli.main(argv) == 0
    for cmd in (
        ["ruff", "check", "--no-cache", "--output-format", "concise", "."],
        ["ruff", "check", "--no-cache", "--output-format", "concise", "--select", "I", "."],
        ["ruff", "format", "--no-cache", "--diff", "."],
        ["pyright", "--pythonpath", sys.executable, "."],
    ):
        r = subprocess.run(
            [sys.executable, "-m", *cmd],
            cwd=dest,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=300,
            check=False,
        )
        assert r.returncode == 0, f"{' '.join(cmd[:2])}:\n{r.stdout[-4000:]}{r.stderr[-2000:]}"


@pytest.mark.slow
@pytest.mark.parametrize("template", APP_TEMPLATES)
def test_generated_template_passes_lint_and_its_own_tests(template: str, tmp_path: Path) -> None:
    if shutil.which("uv") is None:
        pytest.skip("BLOCKED: uv is not installed")
    dest = generate(tmp_path, template)
    py = tomllib.loads((dest / "pyproject.toml").read_text("utf-8"))
    assert py["project"]["dependencies"][0].startswith("neutralino-python>=")
    lint = subprocess.run(
        [sys.executable, "-m", "ruff", "check", "--no-cache", "--select", "E,F,W,I,B", "."],
        cwd=dest,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )
    assert lint.returncode == 0, lint.stdout[-3000:] + lint.stderr[-2000:]
    result = run_tests(dest, tmp_path)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-3000:]
    assert " passed" in result.stdout and "error" not in result.stdout.lower().split("passed")[-1]

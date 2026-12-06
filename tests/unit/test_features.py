"""F06-02: feature composition. Requirements and conflicts are refused before
anything is written, each file has one owner, the generated features module
calls SDK APIs only (no SDK code copied), ci never publishes, updates never
writes a token."""

from __future__ import annotations

import ast
import itertools
from pathlib import Path

import pytest

from neutralino import cli
from neutralino.development import features as feat
from neutralino.development import generator
from neutralino.development.appspec import ApplicationSpec
from neutralino.errors import ValidationError

REPO = "octo/sample"
ALL = tuple(sorted(feat.FEATURES))


ICON = b"\x89PNG\r\n\x1a\nstand-in"  # skips generating the 512 px app icon per plan


def plan(*features: str, template: str = "blank", repo: str | None = None) -> dict[str, bytes]:
    spec = ApplicationSpec.create(
        "Sample App", template=template, features=features, updates_repo=repo
    )
    return {e.path: e.data for e in generator.plan_package(spec, icon=ICON)}


def test_registry_matches_appspec_and_requirements() -> None:
    assert feat.FEATURES["tray"].requires == ("icons",)
    assert feat.FEATURES["ci"].requires == ("tests",)
    assert feat.with_requirements(["tray"]) == ("icons", "tray")
    assert feat.with_requirements(["ci", "tray"]) == ("ci", "icons", "tests", "tray")


@pytest.mark.parametrize(
    ("features", "repo", "message"),
    [
        (("tray",), None, "requires icons"),
        (("ci",), None, "requires tests"),
        (("updates",), None, "needs the GitHub repository"),
    ],
)
def test_invalid_combinations_are_refused(
    features: tuple[str, ...], repo: str | None, message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        plan(*features, repo=repo)


def test_runtime_features_need_an_app_template() -> None:
    with pytest.raises(ValidationError, match="needs one of the app templates"):
        plan("settings", template="python-ui")
    assert "AGENTS.md" in plan("agents", template="python-ui")  # file features are fine


def test_a_declared_conflict_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # No two shipped features conflict today; the rule is still enforced.
    import dataclasses

    monkeypatch.setitem(
        feat.FEATURES, "theme", dataclasses.replace(feat.FEATURES["theme"], conflicts=("settings",))
    )
    with pytest.raises(ValidationError, match="'theme' conflicts with settings"):
        plan("settings", "theme")


def test_unknown_feature_is_refused_by_the_spec() -> None:
    with pytest.raises(ValidationError, match="feature 'nope'"):
        ApplicationSpec.create("A", template="blank", features=("nope",))


def test_refusal_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    dest = tmp_path / "app"
    assert cli.main(["init", str(dest), "--template", "blank", "--feature", "tray"]) == 3
    assert "feature 'tray' requires icons" in capsys.readouterr().err
    assert not dest.exists()
    with pytest.raises(SystemExit):
        cli.main(["init", str(dest), "--template", "blank", "--feature", "updates"])
    assert "--feature updates needs --repo" in capsys.readouterr().err
    assert not dest.exists()


def _valid_sets() -> list[tuple[str, ...]]:
    out: list[tuple[str, ...]] = []
    for n in range(0, 4):
        for combo in itertools.combinations(ALL, n):
            full = feat.with_requirements(combo)
            if full not in out:
                out.append(full)
    out.append(ALL)
    return out


def test_feature_matrix_plans_deterministically_with_one_owner_per_file() -> None:
    seen = 0
    for combo in _valid_sets():
        repo = REPO if "updates" in combo else None
        a, b = plan(*combo, repo=repo), plan(*combo, repo=repo)
        assert a == b, combo
        module = a["sample_app/features.py"].decode("utf-8")
        tree = ast.parse(module)  # valid Python
        compile(tree, "features.py", "exec")
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert node.module.split(".")[0] in {
                    "__future__",
                    "functools",
                    "typing",
                    "neutralino",
                    "logging",
                    "pathlib",
                }, (combo, node.module)
        runtime = [n for n in combo if feat.FEATURES[n].runtime]
        declared = next(
            n.value
            for n in tree.body
            if isinstance(n, ast.AnnAssign)
            and isinstance(n.target, ast.Name)
            and n.target.id == "FEATURES"
        )
        assert declared is not None and ast.literal_eval(declared) == tuple(runtime), combo
        seen += 1
    assert seen > 100


def test_no_sdk_code_is_copied() -> None:
    files = plan(*ALL, repo=REPO)
    sdk = Path(generator.__file__).resolve().parents[1]
    sdk_sources = {p.read_bytes() for p in sdk.rglob("*.py") if p.stat().st_size > 200}
    for path, data in files.items():
        if path.endswith(".py"):
            assert data not in sdk_sources, path
    assert not any(p.startswith("sample_app/neutralino") for p in files)


def test_ci_never_publishes_and_updates_never_write_a_token() -> None:
    files = plan(*ALL, repo=REPO)
    ci = files[".github/workflows/ci.yml"].decode("utf-8").lower()
    assert "uv run pytest" in ci and "neutralino build" in ci
    # the build needs the pinned runtime: it is installed (and verified) first
    steps = [s.strip() for s in ci.splitlines() if s.strip().startswith("- run:")]
    install = "- run: uv run neutralino runtime install"
    assert install in steps
    assert steps.index(install) < steps.index("- run: uv run neutralino build")
    for word in ("publish", "release", "pypi", "secrets.", "twine", "gh release"):
        assert word not in ci.replace("never publishes or releases", ""), word
    assert "permissions:\n  contents: read" in ci
    app_toml = files["app.toml"].decode("utf-8")
    assert f'repository = "{REPO}"' in app_toml and 'auth = "auto"' in app_toml
    for path, data in files.items():
        text = data.decode("utf-8", "replace") if not path.endswith(".png") else ""
        assert "ghp_" not in text and "github_pat_" not in text, path
        assert "token =" not in text.lower(), path


def test_tray_and_icons_contribute_routes_and_files() -> None:
    files = plan("tray", "icons")
    module = files["sample_app/features.py"].decode("utf-8")
    assert 'NATIVE_ROUTES: list[str] = [\n    "os.setTray",\n]' in module
    assert ast.literal_eval(module.split("NATIVE_ROUTES: list[str] = ")[1].split("\n#")[0]) == [
        "os.setTray"
    ]
    assert files["sample_app/assets/tray.png"][:8] == b"\x89PNG\r\n\x1a\n"
    skills = plan("skills")
    assert any(p.startswith(".agents/skills/") and p.endswith("SKILL.md") for p in skills)


def test_features_module_runs_setup_on_a_real_application(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The generated module, imported for real: setup() registers the feature
    # pages and the theme; nothing starts.
    import importlib.util
    import sys

    from neutralino import ui

    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    path = tmp_path / "features_mod.py"
    path.write_bytes(
        plan("settings", "theme", "multi_window", "tray", "icons")["sample_app/features.py"]
    )
    spec = importlib.util.spec_from_file_location("features_mod_unit", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    app = ui.Application(title="F", app_id="org.example.f", **mod.app_options("restricted"))
    mod.setup(app)
    assert app.theme["primaryColor"] == "indigo"
    assert mod.LINKS == [("Open a second window", "window:/second"), ("Settings", "/settings")]
    opts = mod.app_options("restricted")
    assert opts["profile"] == "custom" and "os.setTray" in opts["native_allow_list"]
    with ui.detached(), ui.Stack() as holder:
        mod.nav()
    labels = [
        c["props"]["label"] for c in holder.to_node()["slots"]["children"][0]["slots"]["children"]
    ]
    assert labels == ["Open a second window", "Settings"]


def _import_features(tmp_path: Path, *features: str, repo: str | None = None) -> object:
    import importlib.util
    import sys

    path = tmp_path / "features_upd.py"
    path.write_bytes(plan(*features, repo=repo)["sample_app/features.py"])
    spec = importlib.util.spec_from_file_location("features_upd_unit", path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("renders", [True, False])
def test_updates_feature_confirms_a_healthy_start_once_the_page_renders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, renders: bool
) -> None:
    # F10-04: without confirm_healthy() every update ran as a trial and was
    # rolled back and quarantined at the next launch.
    import neutralino.updates as updates

    calls: list[str] = []

    class FakeApp:
        def wait_for_window(self, timeout: float = 30.0) -> None:
            calls.append("wait")
            if not renders:
                raise TimeoutError("window did not mount")

    monkeypatch.setattr(updates, "start_background_checks", lambda app: calls.append("checks"))
    monkeypatch.setattr(updates, "confirm_healthy", lambda: calls.append("confirm") or True)
    mod = _import_features(tmp_path, "updates", repo=REPO)
    mod.started(FakeApp())  # type: ignore[attr-defined]
    if renders:
        assert calls.index("wait") < calls.index("confirm") and "checks" in calls
    else:  # no confirmation: the launcher rolls this version back
        assert "confirm" not in calls and "checks" in calls

"""F02-04: ownership, plan/apply and regeneration of a designer-managed
project: generated hashes, every conflict before any write, user files
protected, detach, recovery, idempotent regeneration, command envelopes."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from neutralino.development import design
from neutralino.development import project as txn
from neutralino.development.design import DesignError
from neutralino.development.design_project import DESIGN_FILE, DesignProject
from neutralino.development.project import MANIFEST, ProjectError

UI = "demo_app/ui"


@dataclass(frozen=True)
class Fake:
    generated: dict[str, bytes]
    starters: dict[str, bytes]


def fake_emit(doc: dict[str, Any], *, package: str) -> Fake:
    gen = {f"{package}/ui/__init__.py": b"# pages\n"}
    for page in doc["pages"]:
        gen[f"{package}/ui/{page['id']}.py"] = f"# {page['title']}\n".encode()
    return Fake(gen, {f"{package}/functions/__init__.py": b"# your functions\n"})


def make(tmp_path: Path) -> DesignProject:
    root = tmp_path / "demo"
    (root / "demo_app").mkdir(parents=True)
    (root / "demo_app" / "__init__.py").write_text("")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo-app"\nversion = "0.1.0"\n'
        '[tool.uv.build-backend]\nmodule-name = "demo_app"\nmodule-root = ""\n'
    )
    dp = DesignProject(root, emit=fake_emit)
    dp.create(design.new_design(title="Main"))
    return dp


def command(dp: DesignProject, rev: int, title: str, token: str = "t") -> dict[str, Any]:
    return {
        "project_id": dp.load()["project_id"],
        "expected_revision": rev,
        "transaction_id": token,
        "commands": [{"op": "update_page", "page": "main", "title": title}],
    }


def test_create_records_generated_files_but_not_starters(tmp_path: Path) -> None:
    dp = make(tmp_path)
    m = dp.project.manifest()
    assert m["revision"] == 1 and dp.load()["revision"] == 1
    assert sorted(m["files"]) == sorted([DESIGN_FILE, f"{UI}/__init__.py", f"{UI}/main.py"])
    assert (dp.root / "demo_app/functions/__init__.py").read_text() == "# your functions\n"
    assert m["generator"] and m["contract_digest"] == design.contract_digest()
    assert dp.validate() == []
    with pytest.raises(ProjectError, match="already a design project"):
        dp.create(design.new_design())


def test_regeneration_is_idempotent(tmp_path: Path) -> None:
    dp = make(tmp_path)
    before = {p: p.read_bytes() for p in dp.root.rglob("*") if p.is_file()}
    r = dp.generate()
    assert r["written"] == [] and r["revision"] == 1
    assert {f["operation"] for f in r["files"]} == {"unchanged", "keep"}
    after = {
        p: p.read_bytes()
        for p in dp.root.rglob("*")
        if p.is_file() and ".neutralino" not in p.parts
    }
    assert after == {p: b for p, b in before.items() if ".neutralino" not in p.parts}


def test_apply_commands_regenerates_and_replays_its_token(tmp_path: Path) -> None:
    dp = make(tmp_path)
    r = dp.apply(command(dp, 1, "Renamed"))
    assert r["revision"] == 2 and (dp.root / UI / "main.py").read_text() == "# Renamed\n"
    assert dp.apply(command(dp, 1, "Renamed")) == r  # same transaction id, same request
    with pytest.raises(ProjectError) as e:
        dp.apply(command(dp, 1, "Other"))
    assert e.value.code == "CONFLICT"  # token reused for another request
    with pytest.raises(ProjectError) as e:
        dp.apply(command(dp, 1, "Other", token="t2"))
    assert e.value.code == "STALE_REVISION"
    bad = {**command(dp, 2, "x", "t3"), "project_id": "00000000-0000-4000-8000-000000000000"}
    with pytest.raises(ProjectError, match="the request is for project"):
        dp.apply(bad)
    invalid = command(dp, 2, "x", "t4")
    invalid["commands"] = [{"op": "update_page", "page": "nope", "title": "x"}]
    with pytest.raises(DesignError):
        dp.apply(invalid)
    assert dp.project.manifest()["revision"] == 2 and dp.validate() == []


def test_pages_add_and_remove_generated_modules(tmp_path: Path) -> None:
    dp = make(tmp_path)
    page = {
        "id": "about",
        "route": "/about",
        "title": "About",
        "root": {"id": "root", "type": "Stack", "props": {}},
    }
    req = command(dp, 1, "x")
    req["commands"] = [{"op": "add_page", "page": page}]
    dp.apply(req)
    assert (dp.root / UI / "about.py").is_file()
    req = command(dp, 2, "x", "t2")
    req["commands"] = [{"op": "remove_page", "page": "about"}]
    dp.apply(req)
    assert not (dp.root / UI / "about.py").exists()
    assert f"{UI}/about.py" not in dp.project.manifest()["files"]


def test_all_conflicts_are_reported_before_any_write(tmp_path: Path) -> None:
    dp = make(tmp_path)
    (dp.root / UI / "main.py").write_text("# my edit\n")
    (dp.root / UI / "__init__.py").unlink()
    design_bytes = (dp.root / DESIGN_FILE).read_bytes()
    problems = dp.validate()
    assert sorted(p["path"] for p in problems if p["code"] == "MODIFIED") == [
        f"{UI}/__init__.py",
        f"{UI}/main.py",
    ]
    plan = dp.plan()
    assert sorted(f.path for f in plan.conflicts) == [f"{UI}/__init__.py", f"{UI}/main.py"]
    with pytest.raises(ProjectError) as e:
        dp.generate()
    assert e.value.code == "CONFLICT" and len(e.value.details["conflicts"]) == 2
    assert (dp.root / UI / "main.py").read_text() == "# my edit\n"
    assert not (dp.root / UI / "__init__.py").exists()
    assert (dp.root / DESIGN_FILE).read_bytes() == design_bytes
    r = dp.generate(force=[f"{UI}/main.py", f"{UI}/__init__.py"])
    assert r["revision"] == 2 and (dp.root / UI / "main.py").read_text() == "# Main\n"
    assert dp.validate() == []


def test_detach_keeps_the_users_edit_for_good(tmp_path: Path) -> None:
    dp = make(tmp_path)
    (dp.root / UI / "main.py").write_text("# mine now\n")
    assert dp.detach([f"{UI}/main.py"])["revision"] == 2
    assert dp.validate() == []
    dp.apply(command(dp, 2, "Renamed"))
    assert (dp.root / UI / "main.py").read_text() == "# mine now\n"
    assert dp.generate()["written"] == []
    assert dp.project.manifest()["detached"] == [f"{UI}/main.py"]
    with pytest.raises(ProjectError):
        dp.detach([DESIGN_FILE])


def test_a_user_file_in_the_way_is_never_overwritten(tmp_path: Path) -> None:
    dp = make(tmp_path)
    page = {
        "id": "extra",
        "route": "/extra",
        "title": "Extra",
        "root": {"id": "root", "type": "Stack", "props": {}},
    }
    (dp.root / UI / "extra.py").write_text("# user module\n")
    req = command(dp, 1, "x")
    req["commands"] = [{"op": "add_page", "page": page}]
    with pytest.raises(ProjectError, match="not a generated file"):
        dp.apply(req)
    assert (dp.root / UI / "extra.py").read_text() == "# user module\n"
    assert dp.project.manifest()["revision"] == 1


def test_starters_are_kept(tmp_path: Path) -> None:
    dp = make(tmp_path)
    starter = dp.root / "demo_app/functions/__init__.py"
    starter.write_text("def mine(): ...\n")
    dp.apply(command(dp, 1, "Renamed"))
    assert starter.read_text() == "def mine(): ...\n"
    assert any(f.operation == "keep" for f in dp.plan().files)


def test_generate_recovers_an_interrupted_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dp = make(tmp_path)

    class Crash(BaseException):
        pass

    def step(p: str) -> None:
        if p == "applied_1":
            raise Crash

    monkeypatch.setattr(txn, "_STEP", step)
    with pytest.raises(Crash):
        dp.apply(command(dp, 1, "Renamed"))
    monkeypatch.setattr(txn, "_STEP", None)
    assert dp.validate()[0]["code"] == "INTERRUPTED"
    assert dp.generate()["written"] == []  # rolled back to revision 1, then nothing to do
    assert dp.project.pending() == [] and dp.validate() == []
    assert (dp.root / UI / "main.py").read_text() == "# Main\n"


def test_hand_edited_design_is_reported(tmp_path: Path) -> None:
    dp = make(tmp_path)
    doc = json.loads((dp.root / DESIGN_FILE).read_text())
    doc["pages"][0]["root"]["type"] = "Nope"
    (dp.root / DESIGN_FILE).write_text(json.dumps(doc))
    codes = {p["code"] for p in dp.validate()}
    assert {"UNSUPPORTED", "MODIFIED"} <= codes
    with pytest.raises(DesignError):
        dp.generate()


def test_emitter_paths_must_stay_in_the_package(tmp_path: Path) -> None:
    dp = make(tmp_path)
    dp._emit = lambda doc, package: Fake({"other/x.py": b""}, {})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ProjectError, match="outside the package"):
        dp.plan()
    assert (dp.root / MANIFEST).is_file()


def test_not_a_uv_package(tmp_path: Path) -> None:
    with pytest.raises(ProjectError, match="pyproject"):
        DesignProject(tmp_path, emit=fake_emit)


# ------------------------------------------------------------------- CLI
def cli_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    from neutralino import cli
    from neutralino.development import design_project

    monkeypatch.setattr(design_project, "_default_emit", fake_emit)
    dest = tmp_path / "my-app"
    assert cli.main(["init", str(dest), "--name", "My App"]) == 0
    DesignProject(dest).create(design.new_design(title="Main"))
    return dest


def run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, str, str]:
    from neutralino import cli

    capsys.readouterr()
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_cli_generate_and_validate_a_designer_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    dest = cli_project(tmp_path, monkeypatch)
    ui = dest / "my_app" / "ui"
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--json")
    data = json.loads(out)
    assert code == 0 and data["design"]["written"] == [] and data["design"]["revision"] == 1
    assert run(capsys, "validate", "--project", str(dest))[0] == 0

    (ui / "main.py").write_text("# edited\n")
    code, out, err = run(capsys, "validate", "--project", str(dest))
    assert code == 3 and "my_app/ui/main.py" in err and "--detach" in err
    code, out, err = run(capsys, "generate", "--project", str(dest))
    assert code == 3 and "conflict: my_app/ui/main.py" in err
    assert (ui / "main.py").read_text() == "# edited\n"
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--detach", "my_app/ui/main.py")
    assert code == 0 and "detached  my_app/ui/main.py" in out
    assert run(capsys, "validate", "--project", str(dest), "--json")[0] == 0

    doc = json.loads((dest / DESIGN_FILE).read_text())
    doc["pages"][0]["root"]["props"]["bogus"] = 1
    (dest / DESIGN_FILE).write_text(json.dumps(doc))
    code, out, _ = run(capsys, "validate", "--project", str(dest), "--json")
    diags = json.loads(out)["diagnostics"]
    assert code == 3 and any("$.pages[0].root.props.bogus" in d["message"] for d in diags)


def test_cli_designer_flags_need_a_designer_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from neutralino import cli

    dest = tmp_path / "plain"
    assert cli.main(["init", str(dest), "--name", "Plain"]) == 0
    code, _, err = run(capsys, "generate", "--project", str(dest), "--force", "x.py")
    assert code == 2 and "has no design/" in err


def test_init_designer_makes_a_valid_runnable_design_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import subprocess
    import sys

    dest = tmp_path / "studio"
    code, _, err = run(capsys, "init", str(dest), "--name", "Studio", "--template", "designer")
    assert code == 0, err
    dp = DesignProject(dest)
    assert dp.project.manifest()["revision"] == 1 and dp.validate() == []
    assert (dest / "studio/ui/main.py").is_file()
    assert (dest / "studio/functions/__init__.py").is_file()
    assert ".neutralino/" in (dest / ".gitignore").read_text()
    assert run(capsys, "validate", "--project", str(dest))[0] == 0
    code, out, _ = run(capsys, "generate", "--project", str(dest), "--json")
    assert code == 0 and json.loads(out)["design"]["written"] == []
    # the project's own generated tests import the app module (it builds the app)
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=dest,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert tests.returncode == 0 and " passed" in tests.stdout, tests.stdout + tests.stderr
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            "import studio.app as m; w = m.app.main_window; w.navigate('/'); "
            "print([type(c).__name__ for c in w.session.current_page().walk()])",
        ],
        cwd=dest,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert probe.returncode == 0 and "'Stack'" in probe.stdout, probe.stderr
    # The generated project type-checks in strict mode (the repository's own
    # pyright skips the designer starter: its ui/ exists only in projects).
    (dest / "pyrightconfig.json").write_text(
        json.dumps({"include": ["studio"], "typeCheckingMode": "strict", "pythonVersion": "3.11"})
    )
    typed = subprocess.run(
        [sys.executable, "-m", "pyright", "--outputjson"],
        cwd=dest,
        capture_output=True,
        text=True,
        timeout=300,
    )
    summary = json.loads(typed.stdout)["summary"]
    assert summary["errorCount"] == 0 and summary["filesAnalyzed"] >= 5, typed.stdout[-3000:]
    (dest / "pyrightconfig.json").unlink()
    code, _, err = run(capsys, "init", str(dest), "--template", "designer", "--force")
    assert code != 0 and "pyproject.toml" in err

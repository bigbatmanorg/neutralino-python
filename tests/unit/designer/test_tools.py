"""F06 Designer RPCs: jobs, editor, recent projects (in a test settings file,
never the user's), project settings, plan diff, templates and creation, build,
data inspector and the user fragment library."""

from __future__ import annotations

import json
import stat
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from neutralino.designer import DesignerService
from neutralino.designer import app as designer
from neutralino.designer._run import AppRun
from neutralino.designer._tools import DesignerTools
from neutralino.errors import RpcError

F06 = (
    "designer_jobs",
    "designer_job_start",
    "designer_job_log",
    "designer_job_cancel",
    "designer_open_editor",
    "designer_recent",
    "designer_forget",
    "designer_project_settings",
    "designer_plan_diff",
    "designer_templates",
    "designer_create",
    "designer_build",
    "designer_inspect_data",
    "designer_library",
    "designer_library_save",
    "designer_library_fragment",
)


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[dict[str, Any], Path]]:
    got: dict[str, Any] = {}
    svc = DesignerService()
    run = AppRun(interpreter="current")
    tools = DesignerTools(svc, run.jobs, settings_path=tmp_path / "profile" / "designer.json")
    designer.expose_methods(got.__setitem__, svc, run, lambda title="": {"path": None}, tools)
    yield got, tmp_path
    run.jobs.close()


def _code(fn: Any, *args: Any, **kw: Any) -> str:
    with pytest.raises(RpcError) as e:
        fn(*args, **kw)
    return e.value.code


def test_the_f06_methods_follow_the_design_table() -> None:
    assert set(F06) <= set(designer.METHODS)
    assert designer.METHODS[-5:] == (
        "designer_adopt",
        "designer_discover",
        "designer_inspect",
        "designer_quickgui",
        "designer_stale",
    )


def test_templates_and_create_dry_run_then_real(env: Any) -> None:
    got, tmp = env
    listed = got["designer_templates"]()
    assert "crud-sqlite" in {t["id"] for t in listed["templates"]}
    assert {"tray", "ci"} <= {f["name"] for f in listed["features"]}
    dest = tmp / "new-app"
    plan = got["designer_create"](str(dest), "New App", "blank", ["tests", "theme"], None, True)
    assert plan["created"] is False and not dest.exists()
    assert "new_app/features.py" in {f["path"] for f in plan["plan"]["files"]}
    assert _code(got["designer_create"], str(dest), "X", "blank", ["tray"], None, True) == (
        "INVALID_PARAMS"
    )
    assert _code(got["designer_create"], str(dest), "X", "vanilla", None, None, True) == (
        "INVALID_PARAMS"
    )
    out = got["designer_create"](str(dest), "New App", "blank", ["tests"], None, False)
    assert out["created"] is True and out["state"] is None
    assert (dest / "new_app" / "app.py").is_file()
    assert _code(got["designer_create"], str(dest), "New App", "blank", None, None, False) == (
        "CONFLICT"
    )
    # a designer template is opened
    d2 = tmp / "designed"
    state = got["designer_create"](str(d2), "Designed", "designer", None, None, False)["state"]
    assert state["project"]["root"] == str(d2)
    recent = got["designer_recent"]()["projects"]
    assert [p["path"] for p in recent] == [str(d2), str(dest)]
    assert recent[1]["name"] == "New App" and recent[1]["exists"] is True
    assert recent[1]["sdk_version"].startswith(">=")


def test_recent_projects_are_stored_in_the_designer_settings_only(env: Any) -> None:
    got, tmp = env
    for name in ("a", "b"):
        got["designer_new"](str(tmp / name), name.upper())
    got["designer_open"](str(tmp / "a"))
    stored = json.loads((tmp / "profile" / "designer.json").read_text("utf-8"))
    assert stored == {"schema_version": 1, "recent": [str(tmp / "a"), str(tmp / "b")]}
    import shutil

    shutil.rmtree(tmp / "b")
    projects = got["designer_recent"]()["projects"]
    assert [p["exists"] for p in projects] == [True, False]
    assert [p["path"] for p in got["designer_forget"](str(tmp / "b"))["projects"]] == [
        str(tmp / "a")
    ]
    assert _code(got["designer_forget"], str(tmp / "zzz")) == "NOT_FOUND"
    # a corrupt settings file is ignored, not fatal
    (tmp / "profile" / "designer.json").write_text("{nope", encoding="utf-8")
    assert got["designer_recent"]() == {"projects": []}


def test_recent_marks_projects_without_a_design(env: Any) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "d"), "D")
    got["designer_create"](str(tmp / "plain"), "Plain", "blank", None, None, False)
    by_path = {p["path"]: p for p in got["designer_recent"]()["projects"]}
    assert by_path[str(tmp / "d")]["designer"] is True
    assert by_path[str(tmp / "plain")]["designer"] is False  # the page offers Adopt
    import shutil

    shutil.rmtree(tmp / "plain")
    gone = {p["path"]: p for p in got["designer_recent"]()["projects"]}[str(tmp / "plain")]
    assert gone["exists"] is False and gone["designer"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_an_unwritable_settings_dir_does_not_fail_open_new_or_create(
    env: Any, caplog: pytest.LogCaptureFixture
) -> None:
    import os

    if os.geteuid() == 0:
        pytest.skip("root ignores permissions")
    got, tmp = env
    profile = tmp / "profile"
    profile.mkdir()
    profile.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        with caplog.at_level("WARNING", logger="neutralino.designer"):
            assert got["designer_new"](str(tmp / "n"), "N")["doc"] is not None
            assert got["designer_open"](str(tmp / "n"))["doc"] is not None
            out = got["designer_create"](str(tmp / "c"), "C", "designer", None, None, False)
        assert out["created"] is True and out["state"]["doc"] is not None
        assert "could not save the Designer settings" in caplog.text
        assert not (profile / "designer.json").exists()
    finally:
        profile.chmod(stat.S_IRWXU)


def test_recent_without_a_settings_path_stays_in_memory(tmp_path: Path) -> None:
    got: dict[str, Any] = {}
    svc, run = DesignerService(), AppRun(interpreter="current")
    designer.expose_methods(got.__setitem__, svc, run, lambda title="": {"path": None})
    got["designer_new"](str(tmp_path / "p"), "P")
    assert [p["path"] for p in got["designer_recent"]()["projects"]] == [str(tmp_path / "p")]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX jobs")
def test_jobs_need_approval_and_a_project_and_report_logs(env: Any, tmp_path: Path) -> None:
    got, tmp = env
    assert _code(got["designer_job_start"], "test", True) == "NOT_FOUND"  # no project
    got["designer_new"](str(tmp / "p"), "P")
    for bad in (None, False, "yes"):
        assert _code(got["designer_job_start"], "test", bad) == "NOT_ALLOWED"
    assert _code(got["designer_job_start"], "release", True) == "INVALID_PARAMS"
    assert got["designer_jobs"]() == {"jobs": []}
    (tmp / "p" / "tests" / "test_quick.py").write_text(
        "def test_ok():\n    print('token=hunter2abc')\n    assert True\n", encoding="utf-8"
    )
    job = got["designer_job_start"]("test", True)  # this interpreter: python -m pytest
    assert job["kind"] == "test" and job["status"] == "running"
    deadline = time.monotonic() + 120
    log: dict[str, Any] = {"exit_code": None}
    while log["exit_code"] is None:
        assert time.monotonic() < deadline, "the test job did not end"
        time.sleep(0.1)
        log = got["designer_job_log"](job["id"], 0)
    text = "\n".join(x["text"] for x in log["lines"])
    assert log["status"] == "succeeded" and "passed" in text, text
    assert [j["id"] for j in got["designer_jobs"]()["jobs"]] == [job["id"]]
    assert got["designer_job_cancel"](job["id"])["status"] == "succeeded"  # ended: untouched
    assert _code(got["designer_job_log"], "j999", 0) == "NOT_FOUND"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX jobs")
def test_a_running_job_is_cancelled(env: Any) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    (tmp / "p" / "tests" / "test_slow.py").write_text(
        "import pathlib, time\n\ndef test_slow():\n"
        "    pathlib.Path('started').write_text('1')\n    time.sleep(120)\n",
        encoding="utf-8",
    )
    job = got["designer_job_start"]("test", True)
    deadline = time.monotonic() + 60
    while not (tmp / "p" / "started").exists():  # pytest captures the test's output
        assert time.monotonic() < deadline
        time.sleep(0.05)
    done = got["designer_job_cancel"](job["id"])
    assert done["status"] == "cancelled" and done["exit_code"] is not None


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell script as editor")
def test_open_editor_inside_the_project_only(env: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    out = tmp / "opened.txt"
    script = tmp / "ed"
    script.write_text(f'#!/bin/sh\necho "$@" > "{out}"\n', encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("VISUAL", str(script))
    assert got["designer_open_editor"]("app.py", 3) == {"opened": True}
    deadline = time.monotonic() + 10
    while not out.exists() or not out.read_text("utf-8").strip():
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert out.read_text("utf-8").strip() == str(tmp / "p" / "app.py")
    assert _code(got["designer_open_editor"], "../outside.py") == "PERMISSION_DENIED"
    assert _code(got["designer_open_editor"], "missing.py") == "NOT_FOUND"
    assert _code(got["designer_open_editor"], "app.py", "3") == "INVALID_PARAMS"


def test_project_settings_and_plan_diff(env: Any) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    s = got["designer_project_settings"]()
    assert s["identity"]["name"] == "P" and s["identity"]["id"] == "org.example.p"
    assert s["icon"]["exists"] is True and s["updates"] is None
    assert s["dependencies"]["packages"][0].startswith("neutralino-python>=")
    s = got["designer_project_settings"]({"name": "Renamed", "updates_repo": "octo/p"})
    assert s["identity"]["name"] == "Renamed" and s["updates"]["repository"] == "octo/p"
    meta = json.loads((tmp / "p" / "p" / "_app_metadata.json").read_text("utf-8"))
    assert meta["name"] == "Renamed"  # refreshed through the planner
    assert _code(got["designer_project_settings"], {"version": "2"}) == "INVALID_PARAMS"
    with (tmp / "p" / "app.toml").open("a", encoding="utf-8") as f:
        f.write("# my note\n")
    assert _code(got["designer_project_settings"], {"name": "X"}) == "CONFLICT"
    diff = got["designer_plan_diff"]()["files"]
    by_path = {f["path"]: f for f in diff}
    assert by_path["p/_app_metadata.json"]["action"] == "unchanged"
    gen = [f for f in diff if f["owner"] == "generated" and f["action"] == "unchanged"]
    assert gen and all(f["expected_sha256"] == f["actual_sha256"] for f in gen)
    ui = next(f for f in diff if f["path"].startswith("p/ui/"))
    (tmp / "p" / ui["path"]).write_text("# changed by hand\n", encoding="utf-8")
    changed = {f["path"]: f for f in got["designer_plan_diff"]()["files"]}[ui["path"]]
    assert (
        changed["action"] == "conflict" and changed["actual_sha256"] != changed["expected_sha256"]
    )


@pytest.mark.parametrize("template", ["designer", "blank", "python-ui"])
def test_the_create_plan_lists_every_file_that_is_written(env: Any, template: str) -> None:
    got, tmp = env
    dest = tmp / f"app-{template}"
    plan = got["designer_create"](str(dest), "Plan App", template, None, None, True)["plan"]
    got["designer_create"](str(dest), "Plan App", template, None, None, False)
    written = {
        p.relative_to(dest).as_posix()
        for p in dest.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
    }
    assert written == {f["path"] for f in plan["files"]}


def _message(fn: Any, *args: Any, **kw: Any) -> RpcError:
    with pytest.raises(RpcError) as e:
        fn(*args, **kw)
    return e.value


def test_project_settings_empty_repo_removes_updates_and_errors_use_rpc_names(env: Any) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    s = got["designer_project_settings"]({"updates_repo": "octo/p"})
    assert s["updates"]["repository"] == "octo/p"
    s = got["designer_project_settings"]({"updates_repo": ""})
    assert s["updates"] is None
    assert "[updates]" not in (tmp / "p" / "app.toml").read_text("utf-8")
    got["designer_project_settings"]({"updates_repo": "octo/p"})
    assert got["designer_project_settings"]({"updates_repo": None})["updates"] is None
    before = (tmp / "p" / "app.toml").read_text("utf-8")
    for change, field in (
        ({"id": "-bad id"}, "id"),
        ({"updates_repo": "not a repo"}, "updates_repo"),
        ({"name": "a\x00b"}, "name"),
        ({"id": 5}, "id"),
    ):
        err = _message(got["designer_project_settings"], change)
        assert err.code == "INVALID_PARAMS", change
        assert "--" not in err.message and field in err.message, err.message
    assert (tmp / "p" / "app.toml").read_text("utf-8") == before  # nothing written
    err = _message(got["designer_create"], str(tmp / "q"), "Q", "blank", None, "bad repo", True)
    assert err.code == "INVALID_PARAMS" and "--" not in err.message, err.message


def test_inspect_data_previews_are_bounded(env: Any) -> None:
    got, tmp = env
    rows = [{"id": i, "name": f"n{i}", "nested": {"a": i}} for i in range(500)]
    out = got["designer_inspect_data"](rows)
    assert out["kind"] == "records" and out["columns"] == ["id", "name", "nested"]
    assert len(out["rows"]) == 200 and out["total"] == 500 and out["truncated"] is True
    assert out["rows"][0]["nested"] == '{"a": 0}'
    assert got["designer_inspect_data"]([[1, 2], [3]])["kind"] == "table"
    assert got["designer_inspect_data"]({"a": 1}) == {
        "kind": "json",
        "json": {"a": 1},
        "truncated": False,
    }
    big = got["designer_inspect_data"]("x" * 100_000)
    assert big["truncated"] is True and len(big["text"]) == 64 * 1024
    got["designer_new"](str(tmp / "p"), "P")
    (tmp / "p" / "data.csv").write_text("a,b\n1,2\n3,4\n", encoding="utf-8")
    csv_out = got["designer_inspect_data"](path="data.csv")
    assert csv_out["rows"] == [{"a": "1", "b": "2"}, {"a": "3", "b": "4"}]
    assert _code(got["designer_inspect_data"], path="../x.csv") == "PERMISSION_DENIED"
    assert _code(got["designer_inspect_data"], path="app.py") == "INVALID_PARAMS"
    assert _code(got["designer_inspect_data"], path="data.csv", job="j77") == "NOT_FOUND"


def test_inspect_file_reads_are_bounded_and_deep_nesting_is_refused(
    env: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from neutralino.designer import _tools

    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    deep = "[" * 100_000 + "]" * 100_000
    (tmp / "p" / "deep.jsonl").write_text(deep + "\n", encoding="utf-8")
    (tmp / "p" / "deep.json").write_text(deep, encoding="utf-8")
    for name in ("deep.jsonl", "deep.json"):
        err = _message(got["designer_inspect_data"], path=name)
        assert err.code == "INVALID_PARAMS" and "nested" in err.message, err.message
    # the file grows between the size check and the read: still bounded
    (tmp / "p" / "big.json").write_text("[" + "1," * 500 + "1]", encoding="utf-8")
    monkeypatch.setattr(_tools, "MAX_DATA_BYTES", 100)
    real_stat = Path.stat

    def small_stat(self: Path, **kw: Any) -> Any:
        st = real_stat(self, **kw)
        if self.name == "big.json":
            import os

            return os.stat_result((st.st_mode, *([0] * 5), 10, *([0] * 3)))
        return st

    monkeypatch.setattr(Path, "stat", small_stat)
    assert _code(got["designer_inspect_data"], path="big.json") == "LIMIT"


def test_user_library_saves_and_returns_copies(env: Any) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    got["designer_edit"](
        1,
        [
            {
                "op": "insert_node",
                "page": "main",
                "parent": "root",
                "slot": "children",
                "index": 0,
                "node": {"id": "b1", "type": "Button", "props": {"label": "Hi"}},
            }
        ],
    )
    lib = tmp / "user-lib" / "fragments.json"
    assert got["designer_library"](str(lib)) == {"path": str(lib), "fragments": []}
    saved = got["designer_library_save"](str(lib), "hello", "main", ["b1"])
    assert saved["fragments"] == [{"name": "hello", "nodes": 1, "description": ""}]
    data = json.loads(lib.read_text("utf-8"))
    assert data["schema_version"] == 1
    frag = got["designer_library_fragment"](str(lib), "hello")
    assert frag["nodes"][0]["props"] == {"label": "Hi"}
    frag["nodes"][0]["props"]["label"] = "mutated"
    assert got["designer_library_fragment"](str(lib), "hello")["nodes"][0]["props"]["label"] == "Hi"
    assert _code(got["designer_library_fragment"], str(lib), "nope") == "NOT_FOUND"
    assert _code(got["designer_library_save"], str(lib), "Bad Name", "main", ["b1"]) == (
        "INVALID_PARAMS"
    )
    assert _code(got["designer_library_save"], str(lib), "x", "main", ["zz"]) == "NOT_FOUND"
    lib.write_text('{"schema_version": 2}', encoding="utf-8")
    assert _code(got["designer_library"], str(lib)) == "INVALID_PARAMS"


def test_build_needs_approval(env: Any) -> None:
    got, tmp = env
    got["designer_new"](str(tmp / "p"), "P")
    assert _code(got["designer_build"]) == "NOT_ALLOWED"
    assert got["designer_jobs"]() == {"jobs": []}

"""Designer host: exposed methods, approval, CLI refusals (no window)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli
from neutralino.designer import DesignerService
from neutralino.designer import app as designer
from neutralino.designer._run import AppRun
from neutralino.errors import RpcError


class FakeRun(AppRun):
    def __init__(self) -> None:
        super().__init__(interpreter="current")
        self.started: list[Path] = []
        self.stops = 0

    def start(self, root: Path, *, approved: Any) -> dict[str, Any]:
        assert approved is True
        self.started.append(root)
        return {"pid": 1}

    def stop(self) -> dict[str, Any]:
        self.stops += 1
        return {"exit_code": None}


@pytest.fixture
def methods() -> tuple[dict[str, Any], DesignerService, FakeRun]:
    got: dict[str, Any] = {}
    svc, run = DesignerService(), FakeRun()
    designer.expose_methods(got.__setitem__, svc, run, lambda title="": {"path": None})
    return got, svc, run


def test_exactly_the_designer_methods_are_exposed(methods: Any) -> None:
    got, _svc, _run = methods
    assert tuple(got) == designer.METHODS
    assert all(name.startswith("designer_") for name in got)


def test_run_needs_approval_and_saves_first(methods: Any, tmp_path: Path) -> None:
    got, svc, run = methods
    got["designer_new"](str(tmp_path / "p"), "P")
    with pytest.raises(RpcError) as e:
        got["designer_run"]()
    assert e.value.code == "NOT_ALLOWED" and run.started == []
    got["designer_edit"](
        1,
        [
            {
                "op": "insert_node",
                "page": "main",
                "parent": "root",
                "slot": "children",
                "index": 0,
                "node": {"id": "b", "type": "Button", "props": {"label": "B"}},
            }
        ],
    )
    got["designer_run"](approved=True)
    assert run.started == [svc.root]
    doc = json.loads((tmp_path / "p" / "design" / "project.json").read_text("utf-8"))
    assert doc["pages"][0]["root"]["children"][0]["id"] == "b"  # saved before the run


def test_run_without_a_project(methods: Any) -> None:
    got, _svc, run = methods
    with pytest.raises(RpcError) as e:
        got["designer_run"](approved=True)
    assert e.value.code == "NOT_FOUND" and run.started == []


def test_opening_another_project_stops_the_preview(methods: Any, tmp_path: Path) -> None:
    got, _svc, run = methods
    got["designer_new"](str(tmp_path / "a"), "A")
    got["designer_new"](str(tmp_path / "b"), "B")
    got["designer_open"](str(tmp_path / "a"))
    assert run.stops == 3


def test_a_failed_open_or_new_keeps_the_preview(methods: Any, tmp_path: Path) -> None:
    got, _svc, run = methods
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "keep.txt").write_text("mine")
    with pytest.raises(RpcError):
        got["designer_open"](str(tmp_path / "typo"))
    with pytest.raises(RpcError):
        got["designer_new"](str(tmp_path / "full"), "X")
    with pytest.raises(RpcError):
        got["designer_new"](str(tmp_path / "new"), "")
    assert run.stops == 0


def test_missing_build_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("NEUTRALINO_DATA_DIR", str(tmp_path))
    with pytest.raises(FileNotFoundError, match="no Designer build"):
        designer.designer_assets()
    assert cli.main(["designer"]) == cli.EXIT_ENVIRONMENT


def test_cli_refuses_a_folder_that_is_not_a_designer_project(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["designer", str(tmp_path)]) == cli.EXIT_VALIDATION
    assert "not a designer project" in capsys.readouterr().err

"""F04 source adoption (development/adopt.py, `neutralino adopt`,
`designer_adopt`): emitted round trip, a hand-written app, an unsupported
mix, and proof that adoption never imports or runs project code."""

from __future__ import annotations

import ast
import builtins
import importlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

from neutralino import cli
from neutralino.designer import DesignerService
from neutralino.development import design
from neutralino.development.adopt import adopt
from neutralino.development.design_project import DesignProject
from neutralino.development.project import ProjectError
from neutralino.errors import RpcError, ValidationError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "design"


def _copy(name: str, tmp_path: Path) -> Path:
    dest = tmp_path / name
    shutil.copytree(FIXTURES / name, dest)
    return dest


def _uv_package(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    (root / "demo_app").mkdir(parents=True)
    (root / "demo_app" / "__init__.py").write_text("")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "demo-app"\nversion = "0.1.0"\n'
        '[tool.uv.build-backend]\nmodule-name = "demo_app"\nmodule-root = ""\n'
    )
    return root


def _node(nid: str, ctype: str, *children: dict[str, Any], **props: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"id": nid, "type": ctype, "props": props}
    if children:
        out["children"] = list(children)
    return out


def _rich_design() -> dict[str, Any]:
    doc = design.new_design(title="Round Trip")
    doc["windows"][0].update(width=1000, height=700, pages=["home", "settings"])
    doc["theme"] = {"color_scheme": "auto", "primary_color": "teal", "spacing": {"md": "1rem"}}
    shell = _node("shell", "AppShell", header_height=56)
    shell["slots"] = {
        "header": [_node("top", "Group", _node("brand", "Title", order=3, text="Hi"))],
        "main": [
            _node(
                "body",
                "Stack",
                _node("name_input", "TextInput", label="Name", value=""),
                _node(
                    "table", "DataTable", columns=[{"key": "a", "title": "A"}], rows=[], total=None
                ),
                _node(
                    "grid",
                    "Grid",
                    _node("left", "GridColumn", _node("ltext", "Text", text="L"), span=6),
                    _node("right", "GridColumn", span=6),
                ),
                gap="sm",
            )
        ],
    }
    shell["slots"]["main"][0]["children"][0]["slots"] = {
        "right_section": [_node("hint", "Badge", text="?")]
    }
    tabs = _node(
        "tabs",
        "Tabs",
        _node("tlist", "TabsList", _node("tab_a", "TabsTab", label="A", value="a")),
        _node(
            "panel_a", "TabsPanel", _node("dark", "Switch", label="Dark", checked=False), value="a"
        ),
        value="a",
    )
    doc["pages"] = [
        {"id": "home", "route": "/", "title": "Home", "root": shell},
        {"id": "settings", "route": "/settings", "title": "Settings", "root": tabs},
    ]
    assert design.errors(design.validate_design(doc)) == []
    return doc


# ----------------------------------------------------------- round trip
def test_emitted_project_adopts_back_to_the_same_design(tmp_path: Path) -> None:
    doc = _rich_design()
    root = _uv_package(tmp_path)
    DesignProject(root).create(doc)
    result = adopt(root)
    assert [p["adopted"] for p in result["pages"]] == [True, True], result["pages"]
    got = result["design"]
    assert got["pages"] == doc["pages"]
    win, orig = got["windows"][0], doc["windows"][0]
    assert (win["title"], win["width"], win["height"]) == ("Round Trip", 1000, 700)
    assert sorted(win["pages"]) == sorted(orig["pages"])
    assert got["theme"] == doc["theme"]
    assert result["diagnostics"] == []


# ------------------------------------------------------------ hand-written
def test_hand_written_app_is_adopted_and_written(tmp_path: Path) -> None:
    root = _copy("adopt_hand", tmp_path)
    app_py = (root / "handapp" / "app.py").read_bytes()
    dry = adopt(root)
    assert [(p["route"], p["adopted"]) for p in dry["pages"]] == [("/", True), ("/settings", True)]
    home = dry["design"]["pages"][0]["root"]
    assert home["type"] == "AppShell"
    stack = home["children"][0]
    assert [c["type"] for c in stack["children"]] == ["Title", "TextInput", "Button", "Grid"]
    assert stack["children"][1]["id"] == "name"  # the variable name became the id
    assert stack["children"][1]["slots"]["right_section"][0]["props"] == {"text": "?"}
    assert stack["children"][2]["slots"]["left_section"][0]["type"] == "Badge"
    assert dry["design"]["windows"][0]["title"] == "Hand App"
    assert not (root / "design").exists()
    written = adopt(root, dry_run=False)["written"]
    assert "design/project.json" in written and "handapp/ui/home.py" in written
    assert DesignProject(root).validate() == []
    assert (root / "handapp" / "app.py").read_bytes() == app_py  # the user's code is kept
    with pytest.raises(ProjectError) as e:
        adopt(root, dry_run=False)
    assert e.value.code == "CONFLICT"


def test_writing_refuses_to_replace_existing_code(tmp_path: Path) -> None:
    root = _copy("adopt_hand", tmp_path)
    (root / "handapp" / "ui").mkdir()
    (root / "handapp" / "ui" / "__init__.py").write_text("# mine\n")
    with pytest.raises(ProjectError, match=r"ui/__init__\.py exists"):
        adopt(root, dry_run=False)
    assert (root / "handapp" / "ui" / "__init__.py").read_text() == "# mine\n"
    assert not (root / "design").exists()


# ------------------------------------------------------------ unsupported
def test_unsupported_constructs_are_diagnosed_with_file_and_line(tmp_path: Path) -> None:
    root = _copy("adopt_mixed", tmp_path)
    result = adopt(root)
    by = {p["route"]: p for p in result["pages"]}
    assert by["/"]["adopted"] and by["/"]["diagnostics"] == []
    codes = {r: [(d["code"], d["line"]) for d in p["diagnostics"]] for r, p in by.items()}
    assert codes["/loop"] == [("UNSUPPORTED", 26), ("UNSUPPORTED", 28)]
    assert [c for c, _ in codes["/callback"]] == [
        "UNSUPPORTED",
        "CALLBACK",
        "NOT_LITERAL",
        "UNKNOWN_KEYWORD",
    ]
    assert codes["/roots"] == [("NO_ROOT", 45)]
    assert all(d["file"] == "mixapp/app.py" for p in by.values() for d in p["diagnostics"])
    assert [p["id"] for p in result["design"]["pages"]] == ["static"]


def test_adoption_imports_and_runs_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = _copy("adopt_mixed", tmp_path)
    real_import, real_compile = builtins.__import__, builtins.compile
    real_import_module = importlib.import_module

    def guard_import(name: str, *args: Any, **kw: Any) -> Any:
        if name.split(".")[0] == "mixapp":
            raise AssertionError(f"adopt imported {name}")
        return real_import(name, *args, **kw)

    def guard_compile(
        source: Any, filename: Any, mode: str, flags: int = 0, *a: Any, **k: Any
    ) -> Any:
        if not flags & ast.PyCF_ONLY_AST:
            raise AssertionError(f"adopt compiled {filename} to code")
        return real_compile(source, filename, mode, flags, *a, **k)

    def forbidden(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("adopt executed code")

    def guard_import_module(name: str, package: str | None = None) -> Any:
        if name.split(".")[0] == "mixapp":
            raise AssertionError(f"adopt imported {name}")
        return real_import_module(name, package)

    monkeypatch.setattr(builtins, "__import__", guard_import)
    monkeypatch.setattr(builtins, "compile", guard_compile)
    monkeypatch.setattr(builtins, "exec", forbidden)
    monkeypatch.setattr(builtins, "eval", forbidden)
    monkeypatch.setattr(importlib, "import_module", guard_import_module)
    result = adopt(root)
    monkeypatch.undo()
    assert result["pages"][0]["adopted"]
    assert not (root / "mixapp" / "IMPORTED").exists()
    assert "mixapp" not in sys.modules


def test_not_a_project_or_nothing_adoptable(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        adopt(tmp_path)
    root = _uv_package(tmp_path)
    (root / "demo_app" / "broken.py").write_text("def (:\n")
    result = adopt(root)
    assert result["pages"] == [] and result["design"] is None
    assert result["diagnostics"][0]["code"] == "SYNTAX"
    with pytest.raises(ValidationError, match="no page could be adopted"):
        adopt(root, dry_run=False)


# -------------------------------------------------------------- CLI / RPC
def test_cli_adopt(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = _copy("adopt_mixed", tmp_path)
    assert cli.main(["adopt", "--project", str(root), "--dry-run", "--json"]) == cli.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert [p["adopted"] for p in data["pages"]] == [True, False, False, False]
    assert cli.main(["adopt", "--project", str(root), "--dry-run"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "1 of 4 page(s) adopted" in out and "mixapp/app.py:26: UNSUPPORTED" in out
    assert not (root / "design").exists()
    assert cli.main(["adopt", "--project", str(tmp_path / "nope")]) == cli.EXIT_VALIDATION
    assert cli.main(["adopt", "--project", str(root)]) == cli.EXIT_OK
    assert "wrote design/project.json" in capsys.readouterr().out
    assert cli.main(["adopt", "--project", str(root)]) == cli.EXIT_VALIDATION


def test_designer_adopt_rpc(tmp_path: Path) -> None:
    root = _copy("adopt_hand", tmp_path)
    svc = DesignerService()
    out = svc.adopt(str(root), True)
    assert out["design"] and "written" not in out
    for args, code in (
        ((str(root), "no"), "INVALID_PARAMS"),
        ((str(tmp_path / "missing"), True), "NOT_FOUND"),
        ((str(tmp_path), True), "INVALID_PARAMS"),
    ):
        with pytest.raises(RpcError) as e:
            svc.adopt(*args)
        assert e.value.code == code
    assert "design/project.json" in svc.adopt(str(root), False)["written"]
    with pytest.raises(RpcError) as e:
        svc.adopt(str(root), False)
    assert e.value.code == "CONFLICT"
    assert svc.open(str(root))["doc"]["pages"][0]["id"] == "home"

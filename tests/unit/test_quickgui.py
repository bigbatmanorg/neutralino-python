"""F05-03/04: Quick GUI (``development/forms.py``, ``development/quickgui.py``).

Forms and outputs inferred from descriptors, the plan as design commands,
and the file-processor fixture end to end: a new designer project is
written, its generated pages are built with the SDK, the bindings are
called, and the DataTable / LogViewer / Text outputs show the results."""

from __future__ import annotations

import importlib
import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from types import SimpleNamespace
from typing import Any

import pytest

from neutralino import ui
from neutralino.development import design, quickgui
from neutralino.development.design import apply_commands, errors, validate_design
from neutralino.development.discovery import discover, discover_source, inspect_dynamic
from neutralino.development.forms import form_fields, form_for
from neutralino.development.quickgui import create, infer_output, output_property, plan
from neutralino.errors import ValidationError

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "functions"
PROCESSOR = FIXTURES / "file_processor.py"

KINDS = """
import enum
from dataclasses import dataclass
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Literal

class Color(enum.Enum):
    RED = "red"
    BLUE = "blue"

class Size(enum.IntEnum):
    S = 1
    L = 2

@dataclass
class Box:
    width: int
    label: str = "box"

def every(
    name: str,
    count: int,
    ratio: float,
    flag: bool,
    where: Path,
    day: date,
    moment: datetime,
    at: time,
    tags: list[str],
    extra: dict[str, int],
    color: Color,
    size: Size,
    mode: Literal["a", "b"],
    box: Box,
    note: str | None = None,
    retries: int = 3,
    later: list[int] = list(),
    *args: int,
    ctx: Any = None,
    **kw: str,
) -> None: ...
"""


def descriptor() -> dict[str, Any]:
    out = discover_source(KINDS, PurePosixPath("app/kinds.py"))
    return out["functions"][0]


def test_form_widgets_follow_the_parameter_types() -> None:
    form = form_fields(descriptor())
    nodes = {f.name: f.node for f in form.fields}
    sources = {f.name: f.source for f in form.fields}
    types = {name: n["type"] for name, n in nodes.items()}
    assert types == {
        "name": "TextInput",
        "count": "NumberInput",
        "ratio": "NumberInput",
        "flag": "Switch",
        "where": "TextInput",
        "day": "DateInput",
        "moment": "DateTimePicker",
        "at": "TimeInput",
        "tags": "TagsInput",
        "extra": "JsonInput",
        "color": "Select",
        "size": "Select",
        "mode": "Select",
        "box": "Fieldset",
        "note": "TextInput",
        "retries": "NumberInput",
    }
    # ctx, *args, **kw get no field; a non-literal default keeps the function's
    assert form.skipped == ["later"]
    assert nodes["count"]["props"] == {"label": "Count", "required": True, "allow_decimal": False}
    assert nodes["retries"]["props"]["value"] == 3 and "required" not in nodes["retries"]["props"]
    assert sources["flag"] == {"kind": "component", "node": "in-flag", "property": "checked"}
    assert sources["where"]["transform"] == {"convert": "path"}
    assert sources["extra"]["transform"] == {"convert": "json"}
    assert sources["size"]["transform"] == {"convert": "int"}  # IntEnum values from a text
    assert "transform" not in sources["color"]
    assert nodes["size"]["props"]["data"] == [
        {"value": "1", "label": "1"},
        {"value": "2", "label": "2"},
    ]
    assert nodes["day"]["props"]["required"] is True
    box = nodes["box"]
    assert [c["id"] for c in box["children"]] == ["in-box-width", "in-box-label"]
    assert sources["box"] == {
        "kind": "fields",
        "fields": {
            "width": {"kind": "component", "node": "in-box-width", "property": "value"},
            "label": {"kind": "component", "node": "in-box-label", "property": "value"},
        },
    }
    assert box["children"][1]["props"]["value"] == "box"


def test_optional_secret_intent_and_widget_overrides() -> None:
    fn = descriptor()
    params = {p["name"]: p for p in fn["parameters"]}
    params["name"]["secret"] = True
    params["where"]["intent"] = "directory"
    params["ratio"]["widget"] = "Slider"
    params["mode"]["type"] = "Literal['a', 'b'] | None"
    nodes = {n["id"]: n for n in form_for(fn)}
    assert nodes["in-name"]["type"] == "PasswordInput"
    assert nodes["in-where"]["props"]["description"] == "Path of a folder"
    assert nodes["in-ratio"]["type"] == "Slider"
    assert nodes["in-mode"]["props"]["clearable"] is True
    assert "clearable" not in nodes["in-note"]["props"]  # TextInput has no clearable


def test_forms_bind_and_validate_in_a_design() -> None:
    doc = design.new_design(title="Kinds")
    fn = {**descriptor(), "module": "app.kinds"}
    form = form_fields(fn)
    doc["functions"] = [fn]
    doc["pages"][0]["root"]["children"] = [
        *[f.node for f in form.fields],
        {"id": "run", "type": "Button", "props": {"label": "Run"}},
    ]
    doc["bindings"] = [
        {
            "id": "go",
            "page": "main",
            "trigger": {"node": "run", "event": "click"},
            "function": "every",
            "arguments": {f.name: f.source for f in form.fields},
        }
    ]
    problems = [(d.code, d.path, d.severity) for d in validate_design(doc)]
    assert problems == []


@pytest.mark.parametrize(
    ("annotation", "sample", "expected"),
    [
        ("str", None, "Text"),
        ("str", "x\ny", "Code"),
        ("str", "x" * 300, "Code"),
        ("int", None, "Text"),
        ("float | None", None, "Text"),
        ("bool", None, "Text"),
        ("Path", None, "Text"),
        ("bytes", None, "Text"),
        ("datetime.date", None, "Text"),
        ("dict[str, int]", None, "JsonViewer"),
        ("list[dict[str, Any]]", None, "JsonViewer"),
        ("list[dict[str, Any]]", [{"a": 1}, {"b": 2}], "DataTable"),
        ("list[str]", None, "DataTable"),
        ("list[Row]", None, "DataTable"),
        ("list[Other]", None, "JsonViewer"),
        ("Row", None, "JsonViewer"),
        ("Iterator[str]", None, "LogViewer"),
        ("AsyncIterator[str]", None, "LogViewer"),
        ("Optional[list[int]]", None, "DataTable"),
        ("", None, "JsonViewer"),
        ("", [{"a": 1}], "DataTable"),
        ("", "text", "Text"),
        ("Any", None, "JsonViewer"),
        ("not valid ((", None, "JsonViewer"),
    ],
)
def test_infer_output(annotation: str, sample: Any, expected: str) -> None:
    node = infer_output(annotation, sample, records={"Row": ["name", "size"]})
    assert node is not None and node["type"] == expected and node["id"] == "result"


def test_inferred_columns_and_properties() -> None:
    table = infer_output("list[Row]", records={"Row": ["name", "size"]})
    assert table is not None
    assert table["props"]["columns"] == [
        {"key": "name", "title": "Name"},
        {"key": "size", "title": "Size"},
    ]
    sample = [{"a": 1, "bad key": 2}, {"b": 2, "a": 3}]
    cols = infer_output("list[dict]", sample)
    assert cols is not None and [c["key"] for c in cols["props"]["columns"]] == ["a", "b"]
    assert infer_output("None") is None
    assert infer_output("str | None") is not None
    for ann, prop in [("str", "text"), ("list[Row]", "rows"), ("dict", "value")]:
        node = infer_output(ann, records={"Row": ["x"]})
        assert node is not None and output_property(node) == prop
    log = infer_output("Iterator[str]")
    assert log is not None and output_property(log) == "log"


# ---------------------------------------------------------------- plan
@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "app").mkdir()
    shutil.copy(PROCESSOR, tmp_path / "app" / "file_processor.py")
    return tmp_path


def pages_of(doc: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["id"]: p for p in doc["pages"]}


def ids(node: dict[str, Any]) -> list[str]:
    out = [node["id"]]
    for c in node.get("children") or []:
        out += ids(c)
    return out


def test_plan_makes_a_valid_page_per_function(project: Path) -> None:
    doc = design.new_design(title="Files")
    commands = plan(project, "app/file_processor.py", doc=doc)
    new = apply_commands(doc, commands)
    assert errors(validate_design(new)) == []
    pages = pages_of(new)
    assert [(p["id"], p["route"]) for p in new["pages"]] == [
        ("main", "/"),
        ("follow", "/follow"),
        ("count", "/count"),
    ]
    assert pages["main"]["title"] == "Summarize"
    main = ids(pages["main"]["root"])
    assert main == [
        "root",
        "title",
        "nav",
        "nav-follow",
        "nav-count",
        "about",
        "in-folder",
        "in-pattern",
        "in-min_size",
        "actions",
        "run",
        "cancel",
        "result",
    ]
    nav = pages["follow"]["root"]["children"][1]
    assert [a["props"]["href"] for a in nav["children"]] == ["#/", "#/count"]
    bindings = {b["id"]: b for b in new["bindings"]}
    assert sorted(bindings) == ["count_run", "follow_run", "summarize_run"]
    s = bindings["summarize_run"]
    assert s["outputs"] == [{"kind": "component", "node": "result", "property": "rows"}]
    assert s["loading"] == {"node": "run"} and s["error"] == {"kind": "notify"}
    assert s["cancel"] == {"node": "cancel", "event": "click"}
    assert "ctx" not in s["arguments"]
    assert bindings["follow_run"]["outputs"][0]["property"] == "log"
    assert [f["id"] for f in new["functions"]] == ["summarize", "follow", "count"]


def test_plan_twice_keeps_functions_and_adds_pages(project: Path) -> None:
    again = design.new_design(title="Files")
    for _ in range(3):  # the empty home page first, then new pages
        commands = plan(project, "app/file_processor.py", ["count"], doc=again)
        again = apply_commands(again, commands)
    assert errors(validate_design(again)) == []
    assert [f["id"] for f in again["functions"]] == ["count"]
    assert [p["route"] for p in again["pages"]] == ["/", "/count", "/count-2"]
    assert sorted(b["id"] for b in again["bindings"]) == [
        "count_run",
        "count_run-2",
        "count_run-3",
    ]
    # one function, no navigation
    assert "nav" not in ids(pages_of(again)["count"]["root"])


def test_plan_refusals(project: Path) -> None:
    with pytest.raises(ValidationError, match="no top-level function 'nope'"):
        plan(project, "app/file_processor.py", ["nope"])
    (project / "app" / "empty.py").write_text("X = 1\n", "utf-8")
    with pytest.raises(ValidationError, match="no public top-level function"):
        plan(project, "app/empty.py")
    (project / "app" / "bad.py").write_text("def f(:\n", "utf-8")
    with pytest.raises(ValidationError, match=r"bad\.py:1"):
        plan(project, "app/bad.py")


# ---------------------------------------------------------------- end to end
class FakeWindow:
    def __init__(self) -> None:
        self.notes: list[tuple[Any, dict[str, Any]]] = []

    def notify(self, message: Any, **kw: Any) -> None:
        self.notes.append((message, kw))


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[SimpleNamespace]:
    """A Quick GUI project of the fixture (shim mode), its pages imported."""
    src = tmp_path / "tools" / "file_processor.py"
    src.parent.mkdir()
    shutil.copy(PROCESSOR, src)
    dest = tmp_path / "fp_app"
    result = create(dest, src)
    window = FakeWindow()
    monkeypatch.setattr(ui, "current_window", lambda: window)
    sys.path.insert(0, str(dest))
    try:
        yield SimpleNamespace(result=result, dest=dest, src=src, window=window)
    finally:
        sys.path.remove(str(dest))
        for name in [m for m in sys.modules if m == "fp_app" or m.startswith("fp_app.")]:
            del sys.modules[name]
        importlib.invalidate_caches()


def build(dest: Path, page_id: str) -> dict[str, Any]:
    """The built page's components by design node id (both trees in
    document order)."""
    doc = json.loads((dest / "design" / "project.json").read_text("utf-8"))
    page = next(p for p in doc["pages"] if p["id"] == page_id)
    module = importlib.import_module(f"fp_app.ui.{page_id}")
    with ui.detached():
        root = module.build()

    def order(c: Any) -> list[Any]:
        return [c, *(x for k in getattr(c, "children", []) or [] for x in order(k))]

    built = order(root)
    designed = ids(page["root"])
    assert len(built) == len(designed)
    return dict(zip(designed, built, strict=True))


def click(component: Any) -> None:
    for h in component.handlers("click"):
        h.fn(None)


def test_create_writes_a_project_that_calls_the_file(app: SimpleNamespace) -> None:
    r = app.result
    assert r["package"] == "fp_app" and r["module"] == "fp_app/functions/file_processor.py"
    assert r["functions"] == ["summarize", "follow", "count"] and r["copied"] is False
    assert r["routes"] == ["/", "/follow", "/count"]
    shim = (app.dest / r["module"]).read_text("utf-8")
    assert "QUICKGUI_SOURCE = '../../../tools/file_processor.py'" in shim
    found = discover(app.dest, r["module"])
    assert found["reference"] == str(app.src.resolve())

    data = app.dest / "data"
    data.mkdir()
    (data / "a.txt").write_text("one\ntwo\n", "utf-8")
    (data / "b.txt").write_text("three\n", "utf-8")
    (data / "c.md").write_text("skip\n", "utf-8")
    main = build(app.dest, "main")
    main["in-folder"].set_prop("value", str(data))
    click(main["run"])
    assert main["result"].get_prop("rows") == [
        {"name": "a.txt", "size": 8, "lines": 2},
        {"name": "b.txt", "size": 6, "lines": 1},
    ]
    assert main["run"].get_prop("loading") is False
    assert app.window.notes == []

    follow = build(app.dest, "follow")
    follow["in-path"].set_prop("value", str(data / "a.txt"))
    click(follow["run"])
    assert [rec["message"] for rec in follow["result"].records()] == ["one", "two"]

    count = build(app.dest, "count")
    count["in-text"].set_prop("value", "a b c")
    click(count["run"])
    assert count["result"].get_prop("text") == "3"
    count["in-mode"].set_prop("value", "chars")
    click(count["run"])
    assert count["result"].get_prop("text") == "5"


def test_errors_are_notified_and_loading_is_reset(app: SimpleNamespace) -> None:
    main = build(app.dest, "main")
    click(main["run"])  # the required folder is empty
    assert app.window.notes == [("folder is required", {"title": "Error", "color": "red"})]
    follow = build(app.dest, "follow")
    follow["in-path"].set_prop("value", str(app.dest / "missing.txt"))
    click(follow["run"])
    assert "missing.txt" in str(app.window.notes[-1][0])
    assert follow["run"].get_prop("loading") is False


def test_create_with_copy_and_far_files(tmp_path: Path) -> None:
    r = create(tmp_path / "copied", PROCESSOR, ["count"], copy=True)
    assert r["copied"] is True and r["functions"] == ["count"]
    copied = tmp_path / "copied" / r["module"]
    assert copied.read_bytes() == PROCESSOR.read_bytes()
    assert "reference" not in discover(tmp_path / "copied", r["module"])
    far = create(tmp_path / "far", PROCESSOR, ["count"])  # not beside the project
    shim = (tmp_path / "far" / far["module"]).read_text("utf-8")
    assert f"QUICKGUI_SOURCE = {PROCESSOR.resolve().as_posix()!r}" in shim


def test_create_refuses_before_writing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    busy = tmp_path / "busy"
    busy.mkdir()
    (busy / "keep.txt").write_text("x", "utf-8")
    with pytest.raises(ValidationError, match="not an empty folder"):
        create(busy, PROCESSOR)
    assert [p.name for p in busy.iterdir()] == ["keep.txt"]
    with pytest.raises(ValidationError, match="no function 'nope'"):
        create(tmp_path / "a", PROCESSOR, ["nope"])
    bad = tmp_path / "bad.py"
    bad.write_text("def f(:\n", "utf-8")
    with pytest.raises(ValidationError, match=r"bad\.py:1"):
        create(tmp_path / "b", bad)
    with pytest.raises(ValidationError, match=r"not a \.py file"):
        create(tmp_path / "c", tmp_path / "missing.py")
    assert not (tmp_path / "a").exists() and not (tmp_path / "b").exists()
    # a failure after writing started leaves the folder as it was
    empty = tmp_path / "empty"
    empty.mkdir()

    def boom(*a: Any, **k: Any) -> Any:
        raise RuntimeError("planned failure")

    monkeypatch.setattr(quickgui, "plan", boom)
    with pytest.raises(RuntimeError, match="planned failure"):
        create(empty, PROCESSOR)
    assert empty.is_dir() and list(empty.iterdir()) == []
    with pytest.raises(RuntimeError):
        create(tmp_path / "new", PROCESSOR)
    assert not (tmp_path / "new").exists()


def test_dynamic_inspection_of_a_shim_imports_the_referenced_file(
    app: SimpleNamespace,
) -> None:
    out = inspect_dynamic(
        app.dest, app.result["module"], approved=True, interpreter="current", timeout=60
    )
    assert [d for d in out["diagnostics"] if d["severity"] == "error"] == []
    fns = {f["callable"]: f for f in out["functions"]}
    assert sorted(fns) == ["count", "follow", "summarize"]
    assert fns["summarize"]["returns"] == "list[FileInfo]"
    assert fns["count"]["module"] == "fp_app.functions.file_processor"


# ---------------------------------------------------------------- CLI
def test_cli_discover(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from neutralino import cli

    src = tmp_path / "pkg" / "file_processor.py"
    src.parent.mkdir()
    shutil.copy(PROCESSOR, src)
    monkeypatch.chdir(tmp_path)
    assert cli.main(["discover", "pkg/file_processor.py", "--json"]) == cli.EXIT_OK
    data = json.loads(capsys.readouterr().out)
    assert data["module"] == "pkg.file_processor"
    assert [f["id"] for f in data["functions"]] == ["summarize", "follow", "count"]
    assert cli.main(["discover", str(src)]) == cli.EXIT_OK  # absolute, inside the cwd
    out = capsys.readouterr().out
    assert "summarize(folder: Path, pattern: str = '*.txt', *, min_size: int = 0, ctx: Any" in out
    assert "-> list[FileInfo]  [sync]" in out
    assert "follow(path: Path, delay: float = 0.0) -> Iterator[str]  [generator]" in out
    assert "PATH_INTENT" in out and "3 function(s)" in out
    # a file outside the cwd: discovered from its own folder
    monkeypatch.chdir(tmp_path / "pkg")
    assert cli.main(["discover", str(FIXTURES / "side_effects.py"), "--json"]) == cli.EXIT_OK
    assert json.loads(capsys.readouterr().out)["module"] == "side_effects"
    bad = tmp_path / "bad.py"
    bad.write_text("def f(:\n", "utf-8")
    assert cli.main(["discover", str(bad)]) == cli.EXIT_VALIDATION
    assert "SYNTAX_ERROR" in capsys.readouterr().out
    assert cli.main(["discover", str(tmp_path / "missing.py")]) == cli.EXIT_VALIDATION


def test_cli_quickgui(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from neutralino import cli

    out = tmp_path / "counter"
    argv = ["quickgui", str(PROCESSOR), "--function", "count", "--out", str(out), "--copy"]
    assert cli.main(argv) == cli.EXIT_OK
    text = capsys.readouterr().out
    assert "counter/functions/file_processor.py (copied)" in text
    assert "/  count" in text and "uv run counter" in text
    assert (out / "counter" / "ui" / "main.py").is_file()
    assert (out / "counter" / "functions" / "file_processor.py").read_bytes() == (
        PROCESSOR.read_bytes()
    )
    assert cli.main(argv) == cli.EXIT_VALIDATION  # not empty any more
    assert "not an empty folder" in capsys.readouterr().err
    missing = ["quickgui", str(PROCESSOR), "--function", "nope", "--out", str(tmp_path / "x")]
    assert cli.main(missing) == cli.EXIT_VALIDATION
    assert not (tmp_path / "x").exists()

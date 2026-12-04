"""Editors family (P04.05): Python-side validation, events and commands."""

from __future__ import annotations

from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui.components._editors import LANGUAGES, RICH_TEXT_CONTROLS


def _calls(monkeypatch: pytest.MonkeyPatch, comp: ui.Component) -> list[tuple[str, Any]]:
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(comp, "_command", lambda c, a=None: calls.append((c, a)))
    return calls


def test_code_editor_props_wire_and_language_allowlist() -> None:
    with ui.detached():
        ed = ui.CodeEditor("print(1)", language="python", read_only=True, tab_size=2)
    w = ed.to_node()
    assert w["props"]["value"] == "print(1)"
    assert w["props"]["language"] == "python"
    assert w["props"]["readOnly"] is True and w["props"]["tabSize"] == 2
    assert "python" in LANGUAGES and "plain" in LANGUAGES
    with pytest.raises(ValidationError):
        ed.language = "cobol"  # type: ignore[assignment]
    with pytest.raises(ValidationError):
        ed.tab_size = 0
    with pytest.raises(ValidationError):
        ed.value = "x" * 1_000_001
    assert ed.SYNC == "debounce" and ed.CHANGE_EVENT == "change"


def test_code_editor_change_save_and_selection_events() -> None:
    with ui.detached():
        ed = ui.CodeEditor("a")
    ev = ed._on_client_event("change", {"value": "abc"})  # pyright: ignore[reportPrivateUsage]
    assert ed.value == "abc" and ev.value == "abc" and ev.previous == "a"
    save = ed._on_client_event("save", {"value": "abc"})  # pyright: ignore[reportPrivateUsage]
    assert save.payload == {"value": "abc"}
    with pytest.raises(ValidationError):
        ed._on_client_event("save", {"value": 3})  # pyright: ignore[reportPrivateUsage]
    assert ed.selection is None
    sel = ed._on_client_event(  # pyright: ignore[reportPrivateUsage]
        "selection_change", {"value": {"anchor": 1, "head": 3}}
    )
    assert sel.payload["value"] == {"anchor": 1, "head": 3}
    assert ed.selection == (1, 3)
    for bad in (
        {"value": {"anchor": -1, "head": 0}},
        {"value": {"anchor": 1}},
        {"value": {"anchor": 1, "head": 2, "x": 0}},
        {"value": {"anchor": True, "head": 0}},
        {"value": [1, 2]},
    ):
        with pytest.raises(ValidationError):
            ed._on_client_event("selection_change", bad)  # pyright: ignore[reportPrivateUsage]
    assert ed.selection == (1, 3)


def test_editor_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    with ui.detached():
        ed = ui.CodeEditor("hello")
        me = ui.MarkdownEditor("# x")
        rte = ui.RichTextEditor("<p>x</p>")
    calls = _calls(monkeypatch, ed)
    ed.undo()
    ed.redo()
    ed.set_selection(2)
    ed.set_selection(1, 4)
    assert calls == [
        ("custom", {"name": "undo", "data": None}),
        ("custom", {"name": "redo", "data": None}),
        ("custom", {"name": "set_selection", "data": {"anchor": 2, "head": 2}}),
        ("custom", {"name": "set_selection", "data": {"anchor": 1, "head": 4}}),
    ]
    for bad in (-1, 1.5, True, 10**7):
        with pytest.raises(ValidationError):
            ed.set_selection(bad)  # type: ignore[arg-type]
    mcalls = _calls(monkeypatch, me)
    me.undo()
    assert mcalls == [("custom", {"name": "undo", "data": None})]
    rcalls = _calls(monkeypatch, rte)
    rte.undo()
    rte.redo()
    assert [c[1]["name"] for c in rcalls] == ["undo", "redo"]
    # not mounted: the real command path is a silent no-op
    with ui.detached():
        lone = ui.CodeEditor("x")
    lone.undo()


def test_rich_text_editor_value_toolbar_and_json() -> None:
    doc = {"type": "doc", "content": [{"type": "paragraph"}]}
    with ui.detached():
        rte = ui.RichTextEditor("<p>x</p>", toolbar=["bold", "|", "link"], output_format="json")
        rj = ui.RichTextEditor(doc)
    assert rj.value == doc
    for bad in ({"type": "paragraph"}, 3, ["<p>"]):
        with pytest.raises(ValidationError):
            rte.value = bad  # type: ignore[assignment]
    with pytest.raises(ValidationError, match="unknown controls"):
        rte.toolbar = ["bold", "script"]
    assert {"bold", "link", "undo", "|"} <= RICH_TEXT_CONTROLS
    rte.set_content("<p>y</p>")
    assert rte.value == "<p>y</p>"
    ev = rte._on_client_event("change", {"value": doc})  # pyright: ignore[reportPrivateUsage]
    assert ev.value == doc
    with pytest.raises(ValidationError):
        rte._on_client_event("change", {"value": {"type": "x"}})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError):
        ui.RichTextEditor("<p/>", output_format="markdown")  # type: ignore[arg-type]


def test_markdown_components() -> None:
    with ui.detached():
        md = ui.Markdown("# Title")
        me = ui.MarkdownEditor("x", mode="preview")
    assert md.to_node()["props"] == {"markdown": "# Title"}
    with pytest.raises(ValidationError):
        me.mode = "wysiwyg"  # type: ignore[assignment]
    with pytest.raises(ValidationError):
        ui.Markdown(3)  # type: ignore[arg-type]


def test_code_highlight_tabs_files_are_validated() -> None:
    files = [{"code": "x", "language": "python", "file_name": "a.py"}, {"code": "{}"}]
    with ui.detached():
        t = ui.CodeHighlightTabs(code=files, value=1)
        ui.CodeHighlight("x", language="sql", inline=True)
    assert t.code == files
    for bad in (
        "x",
        [{"language": "python"}],
        [{"code": "x", "language": "brainfuck"}],
        [{"code": "x", "icon": "<svg>"}],
        [{"code": "x", "file_name": 3}],
        [{"code": "x"}] * 51,
    ):
        with pytest.raises(ValidationError):
            t.code = bad  # type: ignore[assignment]
    ev = t._on_client_event("change", {"value": 0})  # pyright: ignore[reportPrivateUsage]
    assert t.value == 0 and ev.value == 0
    with pytest.raises(ValidationError):
        t._on_client_event("change", {"value": -1})  # pyright: ignore[reportPrivateUsage]


def test_diff_viewer_and_json_viewer() -> None:
    data = {"a": {"b": [10, {"c": "x"}]}, "n": None}
    with ui.detached():
        d = ui.DiffViewer("a\n", "b\n", mode="split", diff_method="lines")
        jv = ui.JsonViewer(data, highlight_items={ui.JsonViewer.path_key("a", "b", 0): "added"})
    assert d.to_node()["props"]["previousValue"] == "a\n"
    assert ui.JsonViewer.path_key("a", "b", 0) == "a\0b\x000"
    assert jv.value_at(["a", "b", "1", "c"]) == "x"
    with pytest.raises(KeyError):
        jv.value_at(["a", "zz"])
    with pytest.raises(ValidationError):
        jv.highlight_items = {"a": "changed"}
    with pytest.raises(ValidationError):
        jv.value = float("nan")
    ev = jv._on_client_event("select", {"value": ["a", "b", "0"]})  # pyright: ignore[reportPrivateUsage]
    assert ev.payload == {"value": ["a", "b", "0"]}
    with pytest.raises(ValidationError):
        jv._on_client_event("select", {"value": "a.b"})  # pyright: ignore[reportPrivateUsage]
    with pytest.raises(ValidationError):
        d.mode = "inline"  # type: ignore[assignment]

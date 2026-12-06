"""F04: designer_meta classification, skeletons, the coverage ledger tool and
the catalogue fields it adds."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino.designer import DesignerService
from neutralino.development import design, designer_meta, structure

REPO = Path(__file__).resolve().parents[3]


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "designer_coverage", REPO / "tools/designer_coverage.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_every_type_and_kind_is_covered() -> None:
    comps = design.contracts()
    assert designer_meta.gaps(comps) == []
    led = designer_meta.coverage(comps, design.contract_digest())
    assert led["types"] == len(comps) == len(led["by_type"])
    assert sum(led["classes"].values()) == len(comps)
    assert all(k["editor"] for k in led["kinds"].values())
    assert len(led["kinds"]) == 21


def test_gaps_are_reported() -> None:
    comps = copy.deepcopy(dict(design.contracts()))
    comps["Button"] = {**comps["Button"], "family": "brand-new"}
    comps["Text"] = {**comps["Text"], "props": [{"name": "x", "kind": "hologram"}]}
    found = designer_meta.gaps(comps)
    assert any("brand-new" in g for g in found) and any("hologram" in g for g in found)
    del comps["Hotkeys"]
    assert any(g.startswith("Hotkeys: classified but not") for g in designer_meta.gaps(comps))


def test_coverage_tool_check_passes_and_detects_a_stale_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    tool = _tool()
    assert tool.main(["--check"]) == 0
    monkeypatch.setattr(tool, "LEDGER", tmp_path / "coverage.json")
    assert tool.main(["--check"]) == 1
    assert "stale" in capsys.readouterr().err
    assert tool.main([]) == 0 and tool.main(["--check"]) == 0
    monkeypatch.setitem(designer_meta.KIND_EDITORS, "json", None)  # type: ignore[arg-type]
    monkeypatch.delitem(designer_meta.KIND_EDITORS, "url")
    assert tool.main([]) == 1
    assert "has no editor" in capsys.readouterr().err


def test_skeletons_paste_under_their_parents() -> None:
    bad: list[Any] = []
    for name, c in design.contracts().items():
        meta = designer_meta.classify(c)
        if "skeleton" not in meta:
            continue
        node = meta["skeleton"]
        needs = structure.allowed_parents(name)
        depth = 0
        while needs:
            depth += 1
            node = {"id": f"p{depth}", "type": needs[0], "props": {}, "children": [node]}
            needs = structure.allowed_parents(needs[0])
        doc = design.new_design()
        cmd = {"op": "paste_nodes", "page": "main", "parent": "root", "slot": "children"}
        try:
            design.apply_commands(doc, [{**cmd, "index": 0, "nodes": [node]}])
        except design.DesignError as e:
            bad.append((name, e.diagnostics[0].as_dict()))
    assert bad == []


def test_catalogue_entries_carry_class_and_unsupported_is_not_insertable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from neutralino.designer import _service

    by = {c["name"]: c for c in DesignerService().catalogue()["components"]}
    assert by["Button"]["class"] == "visual" and by["Button"]["category"] == "Buttons"
    assert by["Hotkeys"]["class"] == "behavior" and by["Hotkeys"]["reason"]
    assert by["Tabs"]["class"] == "structural" and by["Tabs"]["skeleton"]["type"] == "Tabs"
    assert by["GridColumn"]["insertable"] is True  # probed under a Grid
    monkeypatch.setitem(designer_meta.CLASS_OVERRIDES, "Button", ("unsupported", "test"))
    _service._palette.cache_clear()  # pyright: ignore[reportPrivateUsage]
    try:
        entry = next(
            c for c in DesignerService().catalogue()["components"] if c["name"] == "Button"
        )
        assert entry["class"] == "unsupported" and entry["insertable"] is False
    finally:
        monkeypatch.undo()
        _service._palette.cache_clear()  # pyright: ignore[reportPrivateUsage]


def test_ledger_on_disk_is_json() -> None:
    data = json.loads((REPO / "reports/final-cycle/F04/coverage.json").read_text("utf-8"))
    assert data["gaps"] == []

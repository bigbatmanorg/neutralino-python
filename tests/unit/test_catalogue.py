"""tools/generate_catalogue.py: the Explorer catalogue is a faithful, complete,
relocatable copy of the coverage rows, and drift is detected."""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location(
    "generate_catalogue", REPO / "tools" / "generate_catalogue.py"
)
assert _spec and _spec.loader
gen: Any = importlib.util.module_from_spec(_spec)
sys.modules["generate_catalogue"] = gen
_spec.loader.exec_module(gen)
ROWS: list[dict[str, Any]] = json.loads(gen.COVERAGE.read_text("utf-8"))["entries"]


@pytest.fixture(scope="module")
def built() -> tuple[dict[str, Any], dict[str, bytes]]:
    return gen.build()


def test_every_row_present_exactly_once(built: tuple[dict[str, Any], dict[str, bytes]]) -> None:
    cat, _ = built
    ids = [e["id"] for e in cat["entries"]]
    assert len(ROWS) == 449
    # the frozen rows first, unchanged; then what no row names (group "additions")
    assert ids[:449] == [r["id"] for r in ROWS]
    added = cat["entries"][449:]
    assert all(e["group"] == "additions" for e in added)
    assert len(set(ids)) == len(ids) == cat["count"] == 449 + len(added)
    assert sum(g["count"] for g in cat["groups"]) == cat["count"]


def test_additions_cover_every_contract_and_rowless_block(
    built: tuple[dict[str, Any], dict[str, bytes]],
) -> None:
    cat, _ = built
    added = {e["id"]: e for e in cat["entries"] if e["group"] == "additions"}
    assert set(added) == {
        "additions.components.code-editor",
        "additions.components.custom-component",
        "additions.components.markdown-editor",
        "additions.components.search-input",
        "additions.components.terminal",
        "additions.components.streaming-text",
        "additions.components.streaming-markdown",
        "additions.components.log-viewer",
        "additions.blocks.empty-state",
        "additions.blocks.filter-panel",
        "additions.blocks.process-output",
        "additions.blocks.terminal-panel",
    }
    contracts = json.loads(gen.CONTRACTS.read_text("utf-8"))["components"]
    assert {c["name"] for c in contracts} == set(cat["components"])  # every contract shown
    term = added["additions.components.terminal"]
    assert term["components"] == ["Terminal"] and term["implementation_phase"] == "F02A"
    for name in ("streaming-text", "streaming-markdown", "log-viewer"):
        assert added[f"additions.components.{name}"]["implementation_phase"] == "F02C"
    panel = added["additions.blocks.terminal-panel"]
    assert panel["block"] == {"name": "TerminalPanel", "variant": None}
    assert panel["public_api"] == ["ui.blocks.TerminalPanel"]


def test_statuses_copied_faithfully(built: tuple[dict[str, Any], dict[str, bytes]]) -> None:
    cat, _ = built
    for row, e in zip(ROWS, cat["entries"][: len(ROWS)], strict=True):
        for k in gen.ROW_KEYS:
            assert e[k] == row[k], (row["id"], k)
        for text in (row["exclusion_reason"], row["freeze_notes"]):
            if text:
                assert text in e["limitations"], row["id"]


def test_examples_resolved_copied_or_marked_missing(
    built: tuple[dict[str, Any], dict[str, bytes]],
) -> None:
    cat, files = built
    with_example = [e for e in cat["entries"] if e["example"]]
    assert any(e["id"] == "native.app.broadcast" for e in with_example)
    for e in with_example:
        ex = e["example"]
        exists = (REPO / ex["path"]).exists()
        assert ex["missing"] is not exists, e["id"]
        for rel in ex["files"]:
            assert files[rel] == (REPO / "examples" / rel.removeprefix("sources/")).read_bytes()
        if ex["runnable"]:
            assert ex["source"] in ex["files"]
    copied = {rel for e in with_example for rel in e["example"]["files"]}
    assert copied == set(files), "only what rows reference is copied"
    bc = next(e for e in cat["entries"] if e["id"] == "native.app.broadcast")["example"]
    assert bc == {
        "path": "examples/native/broadcast.py",
        "missing": False,
        "source": "sources/native/broadcast.py",
        "files": ["sources/native/broadcast.py"],
        "runnable": True,
    }


def test_components_and_blocks(built: tuple[dict[str, Any], dict[str, bytes]]) -> None:
    cat, _ = built
    e = next(e for e in cat["entries"] if e["id"] == "core.buttons.action-icon")
    assert {"ActionIcon", "ActionIconGroup"} <= set(e["components"])
    comp = cat["components"]["ActionIcon"]
    assert comp["examples"] and comp["props"] and "click" in [ev["name"] for ev in comp["events"]]
    nav = next(e for e in cat["entries"] if e["id"] == "ui.application.navbars.navbar-search")
    assert nav["block"]["name"] == "Sidebar" and nav["block"]["variant"] == "search"
    assert all(set(e["components"]) <= set(cat["components"]) for e in cat["entries"])
    assert all(e["id"] not in e["related"] for e in cat["entries"])


def test_no_absolute_or_dev_paths(built: tuple[dict[str, Any], dict[str, bytes]]) -> None:
    cat, files = built
    text = gen.render(cat).decode()
    for bad in (str(REPO), "/home/", "src/neutralino", "file://", ".venv"):
        assert bad not in text, bad
    for rel in files:
        assert rel.startswith("sources/") and ".." not in rel.split("/")

    def walk(v: Any) -> None:
        if isinstance(v, str):
            assert not v.startswith("/"), v
        elif isinstance(v, dict):
            for x in v.values():  # pyright: ignore[reportUnknownVariableType]
                walk(x)
        elif isinstance(v, list):
            for x in v:  # pyright: ignore[reportUnknownVariableType]
                walk(x)

    walk(cat["entries"])


def test_output_is_deterministic_and_committed() -> None:
    assert gen.render(gen.build()[0]) == gen.render(gen.build()[0])
    assert gen.drift() == [], "run: uv run python tools/generate_catalogue.py"


def test_drift_detected(tmp_path: Path) -> None:
    out = tmp_path / "explorer"
    gen.write(out)
    assert gen.drift(out) == []
    cat = out / "catalogue.json"
    cat.write_text(cat.read_text().replace('"implemented"', '"done"', 1))
    assert gen.drift(out) == ["catalogue.json"]
    gen.write(out)
    stale = out / "sources" / "native" / "stale.py"
    stale.write_text("x = 1\n")
    assert gen.drift(out) == ["sources/native/stale.py"]
    gen.write(out)
    assert not stale.exists() and gen.drift(out) == []
    shutil.rmtree(out / "sources" / "native")
    assert "sources/native/broadcast.py" in gen.drift(out)

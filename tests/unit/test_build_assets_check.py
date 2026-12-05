"""P05.05: ``tools/build_assets.py --check`` (integrity and staleness of the
packaged renderer) on a copy of the staged assets: missing, modified and
unexpected files, stale sources and a broken licence manifest all fail."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tests.unit.test_licences import RENDERER, ba


@pytest.fixture
def staged(tmp_path: Path) -> Path:
    if not (RENDERER / "manifest.json").is_file():
        pytest.skip("renderer assets not staged (run tools/build_assets.py)")
    dest = tmp_path / "renderer"
    shutil.copytree(RENDERER, dest)
    return dest


def test_intact_copy_passes(staged: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert ba.check(staged) == 0
    assert "renderer assets OK" in capsys.readouterr().out


def test_modified_missing_and_unexpected_files_fail(
    staged: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    files = sorted(json.loads((staged / "manifest.json").read_text())["files"])
    js = next(f for f in files if f.endswith(".js"))
    (staged / js).write_bytes((staged / js).read_bytes() + b"\n")
    (staged / "index.html").unlink()
    (staged / "assets" / "extra.js").write_text("x")
    assert ba.check(staged) == 1
    err = capsys.readouterr().err
    assert f"modified or missing: {js}" in err
    assert "modified or missing: index.html" in err
    assert "unexpected file: assets/extra.js" in err


def test_stale_sources_fail(
    staged: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ba, "source_digest", lambda target="renderer": "0" * 64)
    assert ba.check(staged) == 1
    assert "stale" in capsys.readouterr().err


def test_missing_manifest_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert ba.check(tmp_path) == 1
    assert "missing" in capsys.readouterr().err

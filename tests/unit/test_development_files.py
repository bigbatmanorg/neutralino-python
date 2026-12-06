"""The shared project writer (``neutralino.development.files``): every target is
checked before anything is written; ``strict`` writes nothing when any file
conflicts; links are never followed (spec 04, A-F01-01)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from neutralino.development import files
from neutralino.errors import ValidationError


def test_lenient_mode_writes_the_others_and_reports_the_conflict(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("mine\n")
    report = files.write_files(tmp_path, {"a.txt": "theirs\n", "b.txt": "new\n"}, force=False)
    assert report.conflicts.keys() == {"a.txt"} and report.created == ["b.txt"]
    assert (tmp_path / "a.txt").read_text() == "mine\n"
    assert (tmp_path / "b.txt").read_text() == "new\n"


def test_strict_mode_writes_nothing_when_one_file_conflicts(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("mine\n")
    report = files.write_files(
        tmp_path, {"a.txt": "theirs\n", "b.txt": "new\n", "c/d.txt": "x"}, force=False, strict=True
    )
    assert report.conflicts.keys() == {"a.txt"}
    assert "-mine" in report.conflicts["a.txt"] and "+theirs" in report.conflicts["a.txt"]
    assert report.created == [] and report.overwritten == []
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.txt"]  # no b.txt, no c/


def test_strict_mode_without_conflicts_writes_everything(tmp_path: Path) -> None:
    (tmp_path / "same.txt").write_text("same")
    report = files.write_files(
        tmp_path, {"same.txt": "same", "new.txt": b"\x00bin"}, force=False, strict=True
    )
    assert report.unchanged == ["same.txt"] and report.created == ["new.txt"]
    assert (tmp_path / "new.txt").read_bytes() == b"\x00bin"


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_link_anywhere_refuses_the_whole_write(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    proj = tmp_path / "proj"
    proj.mkdir()
    os.symlink(outside, proj / "linked")
    with pytest.raises(ValidationError, match="symlink"):
        files.write_files(proj, {"ok.txt": "1", "linked/x.txt": "2"}, force=True)
    assert not (proj / "ok.txt").exists() and list(outside.iterdir()) == []


@pytest.mark.parametrize("rel", ["../x.txt", "a/../../x.txt", "/abs/x.txt", "", "."])
def test_writers_refuse_a_path_that_leaves_the_root(tmp_path: Path, rel: str) -> None:
    # Review R1 (defence in depth): the low-level writers accepted '..' parts.
    from pathlib import PurePosixPath

    proj = tmp_path / "a" / "proj"
    proj.mkdir(parents=True)
    with pytest.raises(ValidationError, match="inside"):
        files.write_files(proj, {rel: "x"}, force=True)
    with pytest.raises(ValidationError, match="inside"):
        files.safe_write(proj, PurePosixPath(rel), b"x", replace=True)
    with pytest.raises(ValidationError, match="inside"):
        files.check_target(proj, PurePosixPath(rel))
    assert sorted(p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*")) == [
        "a",
        "a/proj",
    ]


def test_create_only_refuses_an_existing_file(tmp_path: Path) -> None:
    (tmp_path / "app.py").write_text("keep")
    with pytest.raises(ValidationError, match="already exists"):
        files.create_files(tmp_path, {"app.py": "new"})
    assert (tmp_path / "app.py").read_text() == "keep"
    files.create_files(tmp_path / "fresh", {"app.py": "new"})
    assert (tmp_path / "fresh" / "app.py").read_text() == "new"

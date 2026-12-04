"""PMO-002: every active bridge copy equals the canonical SDK bridge, and the
drift gate (``tools/sync_bridge.py --check``, run by check_all.sh) really
fails on a diverged copy. Also: no dependency is fetched from git (the
former PMO project was a git dependency)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[3]
GIT_DEP = re.compile(r"git\+|source\s*=\s*\{\s*git\s*=|\"git\"\s*:", re.I)


def _sync_bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("sync_bridge", REPO / "tools/sync_bridge.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("sync_bridge", mod)
    spec.loader.exec_module(mod)
    return mod


def test_active_bridge_copies_match_the_canonical_bridge() -> None:
    assert _sync_bridge().main(["--check"]) == 0


def test_bridge_drift_gate_fails_on_a_diverged_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sb = _sync_bridge()
    copy = tmp_path / "python-bridge.mjs"
    copy.write_bytes(sb.JS.read_bytes() + b"\n// local edit\n")
    monkeypatch.setattr(sb, "REPO", tmp_path)
    monkeypatch.setattr(sb, "pairs", lambda: [(sb.JS, copy)])
    assert sb.main(["--check"]) == 1


@pytest.mark.parametrize("name", ["pyproject.toml", "uv.lock", "package.json", "package-lock.json"])
def test_no_dependency_comes_from_git(name: str) -> None:
    assert not GIT_DEP.search((REPO / name).read_text(encoding="utf-8"))


def test_git_dependency_pattern_matches() -> None:
    assert GIT_DEP.search('source = { git = "https://example.test/x.git" }')
    assert GIT_DEP.search('"x": "git+https://example.test/x.git"')

"""One knowledge catalogue (spec 09, A-F01-04): every packaged skill, doc and
example file has one URI and digest, and the bytes served for a URI are the
bytes the exports write and the canonical sources hold."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from neutralino import __version__
from neutralino.development import catalogue
from neutralino.errors import ValidationError

REPO = Path(__file__).resolve().parents[2]


def test_index_covers_skills_docs_and_examples() -> None:
    index = catalogue.knowledge_index()
    kinds = {r.kind for r in index}
    assert kinds == {"skill", "doc", "example"}
    uris = [r.uri for r in index]
    assert len(uris) == len(set(uris)) and uris == sorted(uris)
    skills = {r.name for r in index if r.kind == "skill"}
    assert {"neutralino-python", "neutralino-ui", "neutralino-packaging"} <= skills
    assert "skill://neutralino-ui/SKILL.md" in uris
    assert "neutralino://docs/llms.txt" in uris


def test_skill_bytes_match_the_canonical_source_and_the_export(tmp_path: Path) -> None:
    catalogue.export_skills(tmp_path)
    skills = [r for r in catalogue.knowledge_index() if r.kind == "skill"]
    assert skills
    for r in skills:
        data = catalogue.read_resource(r.uri)
        assert hashlib.sha256(data).hexdigest() == r.sha256 and len(data) == r.size
        assert (REPO / "skills" / r.name / r.rel).read_bytes() == data, r.uri
        assert (tmp_path / r.name / r.rel).read_bytes() == data, r.uri


def test_manifest_carries_the_sdk_version() -> None:
    manifest = catalogue.knowledge_manifest()
    assert manifest["sdk_version"] == __version__
    assert len(manifest["resources"]) == len(catalogue.knowledge_index())


@pytest.mark.parametrize(
    "uri",
    [
        "file:///etc/passwd",
        "skill://neutralino-ui/../../../etc/passwd",
        "skill://neutralino-ui/SKILL.md/../SKILL.md",
        "neutralino://docs/../ui/contracts.json",
        "skill://unknown/SKILL.md",
        "neutralino://examples/",
    ],
)
def test_only_indexed_uris_are_served(uri: str) -> None:
    with pytest.raises(ValidationError):
        catalogue.read_resource(uri)

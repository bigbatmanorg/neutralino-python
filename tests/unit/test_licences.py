"""P05.05: licence manifest of the packaged renderer (tools/build_assets.py).

The SPDX evaluation and the staged-manifest check run without Node; the
packaged manifest itself is checked against the allow list, the texts on disk
and the bundle's own module graph record (what the Vite plugin emitted).
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]
RENDERER = REPO / "src" / "neutralino" / "_data" / "renderer"


def _tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "build_assets", REPO / "tools" / "build_assets.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["build_assets"] = mod
    spec.loader.exec_module(mod)
    return mod


ba = _tool()


@pytest.mark.parametrize(
    ("expr", "ok"),
    [
        ("MIT", True),
        ("ISC", True),
        ("0BSD", True),
        ("Apache-2.0", True),
        ("BSD-2-Clause", True),
        ("BSD-3-Clause", True),
        ("(MPL-2.0 OR Apache-2.0)", True),
        ("MIT AND ISC AND BSD-3-Clause", True),
        ("MIT OR GPL-3.0-only", True),
        ("MPL-2.0", False),
        ("GPL-3.0-only", False),
        ("LGPL-2.1-or-later", False),
        ("MIT AND GPL-2.0-only", False),
        ("(MIT OR GPL-2.0-only) AND CC-BY-4.0", False),
        ("Apache-2.0 WITH LLVM-exception", False),
        ("UNLICENSED", False),
        ("SEE LICENSE IN LICENSE.txt", False),
    ],
)
def test_spdx_allow_list(expr: str, ok: bool) -> None:
    try:
        result = ba.spdx_allowed(expr)
    except ba.LicenceError:
        result = False
    assert result is ok


@pytest.mark.parametrize("expr", ["", "(MIT", "MIT OR", "AND MIT", "MIT)"])
def test_malformed_spdx_is_an_error(expr: str) -> None:
    with pytest.raises(ba.LicenceError):
        ba.spdx_allowed(expr)


def _staged() -> Path:
    if not (RENDERER / "LICENSES" / "packages.json").is_file():
        pytest.skip("renderer assets not staged (run tools/build_assets.py)")
    return RENDERER


def test_packaged_licence_manifest_is_complete_and_allowed() -> None:
    base = _staged()
    assert ba.check_licences(base) == []
    data = json.loads((base / "LICENSES" / "packages.json").read_text())
    names = {e["name"] for e in data["packages"]}
    # spot checks: the renderer's own stack and the official client are listed
    for must in ("react", "react-dom", "@mantine/core", "dompurify", "dayjs", "recharts"):
        assert must in names
    assert any(n.startswith("neutralino.js") for n in names)
    manifest = json.loads((base / "manifest.json").read_text())
    for e in data["packages"]:
        assert e["files"], e
        for f in e["files"]:
            assert f in manifest["files"], f  # integrity-checked like every asset
        for chunk in e["chunks"]:
            assert chunk == "neutralino.js" or chunk in manifest["files"], chunk
    supplements = [e for e in data["packages"] if e["source"] == "supplement"]
    assert {e["name"] for e in supplements} <= {
        "embla-carousel",
        "embla-carousel-react",
        "embla-carousel-reactive-utils",
        "react-remove-scroll-bar",
    }


def _copy(tmp_path: Path) -> Path:
    base = _staged()
    dest = tmp_path / "renderer"
    shutil.copytree(base / "LICENSES", dest / "LICENSES")
    return dest


def test_check_fails_on_a_disallowed_licence(tmp_path: Path) -> None:
    dest = _copy(tmp_path)
    mf = dest / "LICENSES" / "packages.json"
    data = json.loads(mf.read_text())
    data["packages"][0]["license"] = "GPL-3.0-only"
    mf.write_text(json.dumps(data))
    problems = ba.check_licences(dest)
    assert len(problems) == 1 and "not on the allow list" in problems[0]


def test_check_fails_on_a_missing_or_empty_text(tmp_path: Path) -> None:
    dest = _copy(tmp_path)
    data = json.loads((dest / "LICENSES" / "packages.json").read_text())
    first, second = data["packages"][0], data["packages"][1]
    (dest / first["files"][0]).unlink()
    (dest / second["files"][0]).write_text("")
    problems = ba.check_licences(dest)
    assert len(problems) >= 2 and all("missing or empty" in p for p in problems)


def test_check_fails_without_a_manifest(tmp_path: Path) -> None:
    assert ba.check_licences(tmp_path) == ["missing LICENSES/packages.json (licence manifest)"]


def _fake_package(root: Path, name: str, licence: str, text: bool) -> str:
    d = root / "node_modules" / name
    d.mkdir(parents=True)
    (d / "package.json").write_text(
        json.dumps({"name": name, "version": "1.0.0", "license": licence})
    )
    if text:
        (d / "LICENSE").write_text(f"{licence} text")
    return f"node_modules/{name}"


def test_install_licences_rejects_bad_packages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """install_licences on a synthetic module graph: a GPL package, a package
    without a text, an unattributed module; one good package."""
    monkeypatch.setattr(ba, "REPO", tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    graph = {
        "packages": [
            {"root": _fake_package(tmp_path, "good", "MIT", True), "chunks": ["a.js"]},
            {"root": _fake_package(tmp_path, "copyleft", "GPL-3.0-only", True), "chunks": ["a.js"]},
            {"root": _fake_package(tmp_path, "textless", "ISC", False), "chunks": ["a.js"]},
        ],
        "unknown": ['"\\\\0weird-virtual"'],
    }
    (build / "bundle-packages.json").write_text(json.dumps(graph))
    with pytest.raises(ba.LicenceError) as info:
        ba.install_licences(build, tmp_path / "dest")
    msg = str(info.value)
    assert "copyleft@1.0.0: licence 'GPL-3.0-only' is not on the allow list" in msg
    assert "textless@1.0.0: no licence text" in msg
    assert "unattributed bundled module" in msg
    assert "good@" not in msg


def test_install_licences_writes_the_manifest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lic_dir = tmp_path / "licences"
    lic_dir.mkdir()
    (lic_dir / "supplements.json").write_text(json.dumps({"packages": {}}))
    monkeypatch.setattr(ba, "LICENCES", lic_dir)
    monkeypatch.setattr(
        ba, "UPSTREAM_LOCK", REPO / "src" / "neutralino" / "_data" / "upstream-lock.json"
    )
    monkeypatch.setattr(ba, "REPO", tmp_path)
    build = tmp_path / "build"
    build.mkdir()
    graph = {
        "packages": [
            {
                "root": _fake_package(tmp_path, "@scope/good", "(MPL-2.0 OR Apache-2.0)", True),
                "chunks": ["a.js"],
            }
        ],
        "unknown": [],
    }
    (build / "bundle-packages.json").write_text(json.dumps(graph))
    entries = ba.install_licences(build, tmp_path / "dest")
    assert [e["name"] for e in entries] == [
        "@scope/good",
        "neutralino.js (@neutralinojs/lib client)",
    ]
    assert (
        (tmp_path / "dest" / "LICENSES" / "@scope__good@1.0.0" / "LICENSE")
        .read_text()
        .startswith("(MPL")
    )
    assert ba.check_licences(tmp_path / "dest") == []


@pytest.mark.parametrize(
    ("text", "copyright_line"),
    [
        ("MIT-embla-carousel.txt", "Copyright (c) David Jerleke."),
        (
            "MIT-react-remove-scroll-bar.txt",
            "Copyright (c) 2025 Anton Korzunov <thekashey@gmail.com>",
        ),
    ],
)
def test_supplied_licence_texts_carry_the_upstream_copyright_line(
    text: str, copyright_line: str
) -> None:
    """LIC-002: the supplied texts are copies of the upstream LICENSE files
    (compared 2026-12-04), not a template with a guessed holder."""
    body = (REPO / "tools" / "licences" / text).read_text(encoding="utf-8")
    assert body.startswith(f"MIT License\n\n{copyright_line}\n")
    assert "Permission is hereby granted, free of charge" in body

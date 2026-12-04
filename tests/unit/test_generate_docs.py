"""tools/generate_docs.py: the docs/skills/examples generator refuses invented API,
broken links, malformed skills and unknown CLI commands, and detects drift."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("generate_docs", REPO / "tools/generate_docs.py")
assert _spec and _spec.loader
gd: Any = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = gd
_spec.loader.exec_module(gd)


def test_inline_api_names_must_exist() -> None:
    assert gd.check_inline("use `ui.Button` and `neutralino.Application`") == []
    assert gd.check_inline("a prop `ui.Button.full_width`, a file `neutralino.js`") == []
    assert gd.check_inline("`ui.NoSuchWidget` and `neutralino.nope`") == [
        "`neutralino.nope`: neutralino.nope does not exist",
        "`ui.NoSuchWidget`: ui.NoSuchWidget does not exist",
    ]


def test_python_blocks_check_imports_and_call_signatures() -> None:
    ok = "from neutralino import ui\nui.Button('Save', variant='light', on_click=print)\n"
    assert gd.check_python(ok) == []
    assert gd.check_python("async for x in y():\n    ...\n") == []  # top-level await is fine
    bad_kw = gd.check_python("from neutralino import ui\nui.Button('x', colour='red')\n")
    assert len(bad_kw) == 1 and "colour" in bad_kw[0]
    bad_import = gd.check_python("from neutralino import NoSuchThing\n")
    assert bad_import == ["import neutralino.NoSuchThing: neutralino.NoSuchThing does not exist"]
    assert "does not exist" in gd.check_python("from neutralino import ui\nui.Nope()\n")[0]
    assert gd.check_python("def f(:\n")[0].startswith("syntax error")


def test_cli_lines_parse_with_the_real_parser() -> None:
    assert gd.check_cli("neutralino skills export ./out") == []
    assert gd.check_cli("neutralino components describe Button --json") == []
    bad = gd.check_cli("neutralino deploy --everywhere")
    assert len(bad) == 1 and "deploy" in bad[0]


def _skill(root: Path, name: str, front: str, body: str = "") -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\n{front}\n---\n\n{body}\n")
    return d


def test_skill_frontmatter_and_links_stay_inside_the_skill(tmp_path: Path) -> None:
    ok = _skill(tmp_path, "neutralino-ui", "name: neutralino-ui\ndescription: UI.", "[r](ref.md)")
    (ok / "ref.md").write_text("Use `ui.Stack`.\n")
    assert gd.check_skill(ok) == []
    wrong = _skill(tmp_path, "other", "name: something-else\ndescription: x")
    assert any("frontmatter name" in p for p in gd.check_skill(wrong))
    nodesc = _skill(tmp_path, "nodesc", "name: nodesc")
    assert any("description" in p for p in gd.check_skill(nodesc))
    leaks = _skill(tmp_path, "leaks", "name: leaks\ndescription: x", "[d](../../docs/guide.md)")
    assert any("leaves leaks/" in p for p in gd.check_skill(leaks))
    gone = _skill(tmp_path, "gone", "name: gone\ndescription: x", "[d](references/none.md)")
    assert any("missing" in p for p in gd.check_skill(gone))
    inv = _skill(tmp_path, "inv", "name: inv\ndescription: x", "`ui.Invented`")
    assert any("ui.Invented does not exist" in p for p in gd.check_skill(inv))


def test_build_covers_manifests_references_and_index() -> None:
    out = gd.build()
    for key in ("components", "native", "examples", "schema"):
        assert f"docs/manifests/{key}.json" in out
    index = out["docs/llms.txt"].decode()
    assert "reference/components.md" in index and "manifests/native.json" in index
    assert "### ui.Button" in out["docs/reference/components.md"].decode()
    assert "`window.setTitle`" in out["docs/reference/native.md"].decode()
    assert all(not k.startswith(("docs/../", "/")) for k in out)


def test_repository_is_valid_and_generated_output_is_committed(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert gd.validate() == []
    assert gd.main(["--check"]) == 0, capsys.readouterr().err


def test_packaged_examples_take_a_path_and_an_optional_name(tmp_path: Path) -> None:
    for d in ("monitor", "workspace/settings"):
        (tmp_path / d).mkdir(parents=True)
        (tmp_path / d / "README.md").write_text("# x\n")
    listing = tmp_path / "packaged.txt"
    listing.write_text("# comment\nmonitor\nworkspace/settings settings  # nested, renamed\n")
    assert gd.packaged_examples(listing) == [
        ("monitor", "monitor"),
        ("settings", "workspace/settings"),
    ]
    for bad in ("nope", "../outside x", "monitor\nmonitor", "monitor a b"):
        listing.write_text(bad + "\n")
        with pytest.raises(SystemExit):
            gd.packaged_examples(listing)


def test_tree_leaves_out_git_ignored_files(tmp_path: Path) -> None:
    """Build output an example ignores (the React bridge copy) is not packaged."""
    import subprocess

    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    ex = tmp_path / "ex"
    (ex / "gen").mkdir(parents=True)
    (ex / ".gitignore").write_text("gen/\n")
    (ex / "app.py").write_text("print(1)\n")
    (ex / "gen" / "bridge.mjs").write_text("// generated\n")
    assert sorted(gd._tree(ex)) == [".gitignore", "app.py"]

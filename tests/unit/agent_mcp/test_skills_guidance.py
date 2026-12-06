"""The canonical skills and the MCP doc match the code they describe (F08-01)."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest

from neutralino.cli import build_parser
from neutralino.development.apptemplates import list_templates
from neutralino.development.features import FEATURES
from neutralino.mcp._service import TOOLS

REPO = Path(__file__).resolve().parents[3]
SKILLS = REPO / "skills"


def subparser(name: str) -> argparse.ArgumentParser:
    parser = build_parser()
    for action in parser._actions:  # pyright: ignore[reportPrivateUsage]
        if isinstance(action, argparse._SubParsersAction):  # pyright: ignore[reportPrivateUsage]
            return action.choices[name]  # pyright: ignore[reportUnknownVariableType]
    raise AssertionError("no subcommands")


def options(name: str, *, hidden: bool = False) -> set[str]:
    out: set[str] = set()
    for a in subparser(name)._actions:  # pyright: ignore[reportPrivateUsage]
        if a.help == argparse.SUPPRESS and not hidden:
            continue
        out.update(o for o in a.option_strings if o.startswith("--") and o != "--help")
    return out


def text(rel: str) -> str:
    return (REPO / rel).read_text("utf-8")


@pytest.mark.parametrize(
    "rel",
    [
        "skills/neutralino-python/references/cli.md",
        "skills/neutralino-packaging/references/templates-and-config.md",
    ],
)
def test_init_synopsis_matches_the_parser(rel: str) -> None:
    line = next(ln for ln in text(rel).splitlines() if ln.startswith("neutralino init "))
    assert set(re.findall(r"--[a-z][a-z-]*", line)) == options("init")
    assert "{python-ui" not in line, "templates are listed by `neutralino templates list`"


def test_templates_and_features_are_all_described() -> None:
    body = text("skills/neutralino-packaging/references/templates-and-config.md")
    for t in list_templates():
        assert f"`{t['id']}`" in body, t["id"]
    for name in FEATURES:
        assert f"`{name}`" in body, name


def test_every_reference_is_linked_from_its_skill() -> None:
    for skill in sorted(p for p in SKILLS.iterdir() if (p / "SKILL.md").is_file()):
        body = (skill / "SKILL.md").read_text("utf-8")
        for ref in sorted((skill / "references").glob("*.md")):
            assert f"(references/{ref.name})" in body, f"{skill.name}: {ref.name} is not linked"


def test_entry_skill_routes_to_the_new_guidance() -> None:
    body = text("skills/neutralino-python/SKILL.md")
    for needle in (
        "neutralino templates list",
        "neutralino designer",
        "neutralino mcp",
        "references/projects-designer-testing.md",
        "references/terminal-and-processes.md",
        "references/streaming-and-logs.md",
    ):
        assert needle in body, needle


def test_mcp_doc_lists_every_tool_scope_and_option() -> None:
    body = text("docs/mcp.md")
    rows = dict(re.findall(r"^\| `([a-z_]+)` \| (read|write|exec) \|", body, re.M))
    assert rows == TOOLS
    for opt in options("mcp"):
        assert f"`{opt}`" in body, opt
    assert "There is no shell, eval or URL-fetch tool" in body

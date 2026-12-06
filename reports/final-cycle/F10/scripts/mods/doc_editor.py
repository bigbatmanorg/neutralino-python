# ruff: noqa: E501 (long lines are code text written verbatim into the app)
"""F10 user change for a document editor with the multi_window feature: an
outline window (headings of the current document; Python state shared between
the windows)."""

from pathlib import Path

p = Path("doc_editor/documents.py")
s = p.read_text(encoding="utf-8")
s = (
    s.rstrip("\n")
    + '''


def outline(text: str) -> list[str]:
    """User change (F10): the Markdown headings, indented by level."""
    out: list[str] = []
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            title = stripped[level:].strip()
            if title and level <= 6:
                out.append("  " * (level - 1) + title)
    return out
'''
)
p.write_text(s, encoding="utf-8")

p = Path("doc_editor/features.py")
s = p.read_text(encoding="utf-8")
old = "LINKS: list[tuple[str, str]] = [('Open a second window', 'window:/second')]"
assert old in s
s = s.replace(
    old,
    "LINKS: list[tuple[str, str]] = [('Open a second window', 'window:/second'), ('Open the outline', 'window:/outline')]",
)
p.write_text(s, encoding="utf-8")

p = Path("doc_editor/app.py")
s = p.read_text(encoding="utf-8")
old = """FILTERS = [("Markdown", ["md", "txt"])]
"""
assert old in s
s = s.replace(
    old,
    old
    + """# User change (F10): the text of the editor, shared with the outline window.
SHARED: dict[str, str] = {"text": documents.WELCOME}


@app.page("/outline")
def outline_page() -> None:
    with ui.Stack(gap="xs", p="lg"):
        ui.Title("Outline", order=3)
        for heading in documents.outline(SHARED["text"]) or ["(no headings)"]:
            ui.Text(heading, styles={"whiteSpace": "pre"})
""",
)
old = """            preview.update(markdown=editor.value)"""
assert old in s
s = s.replace(
    old,
    """            SHARED["text"] = str(editor.value or "")
            preview.update(markdown=editor.value)""",
)
p.write_text(s, encoding="utf-8")
Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change."""

from doc_editor.documents import outline


def test_outline() -> None:
    text = "# Title\\nbody\\n## Part\\n#not a heading? yes\\n####### seven\\n"
    assert outline(text) == ["Title", "  Part", "not a heading? yes"]
''',
    encoding="utf-8",
)

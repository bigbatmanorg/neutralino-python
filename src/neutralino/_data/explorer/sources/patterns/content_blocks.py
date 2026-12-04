"""Server-driven content: a document of typed blocks mapped to components.

Blocks are data from a CMS, an API or an AI model, so they are untrusted:
each block kind maps to a registered component; HTML is rendered by
``ui.Html`` (sanitized in the page with DOMPurify: no scripts, frames or
inline handlers survive); markdown is shown with ``ui.Markdown`` when the
application has it, else as plain text; a block that fails validation (for
example a ``javascript:`` link) is replaced by a notice, and an unknown block
kind becomes a neutral placeholder. Nothing in a block is executed.

Run: ``uv run python examples/patterns/content_blocks.py``
"""

from __future__ import annotations

from typing import Any

from neutralino import ui

BLOCKS: list[dict[str, Any]] = [
    {"kind": "heading", "text": "Release notes", "level": 2},
    {"kind": "paragraph", "text": "Version 2 brings <b>faster</b> sync."},
    {"kind": "markdown", "text": "## Changes\n\n- **Sync** is faster\n- Fixed _export_"},
    {
        "kind": "html",
        "html": (
            "<p>Rich <em>text</em> from the CMS.</p>"
            "<script>window.__pwned = 1</script>"
            "<img src='x' onerror='window.__pwned = 2' alt='pic'>"
            "<iframe src='https://example.org/'></iframe>"
            "<a href='javascript:alert(1)'>bad link</a>"
        ),
    },
    {"kind": "alert", "title": "Heads up", "text": "Restart after updating.", "color": "yellow"},
    {"kind": "code", "code": "pip install --upgrade app", "language": "bash"},
    {"kind": "quote", "text": "It just works.", "cite": "A user"},
    {"kind": "link", "text": "Docs", "href": "https://example.org/docs"},
    {"kind": "link", "text": "Click me", "href": "javascript:alert(1)"},
    {"kind": "poll", "question": "Do you like it?"},
]

CONTENT_TYPES = [
    "Stack",
    "Title",
    "Text",
    "Html",
    "Alert",
    "Code",
    "Blockquote",
    "Anchor",
    "Markdown",
]


def to_node(block: dict[str, Any]) -> dict[str, Any]:
    """Map one block to a schema node (unknown kinds keep an unknown type)."""
    kind = block.get("kind")
    if kind == "heading":
        return {"type": "Title", "props": {"text": block["text"], "order": block.get("level", 2)}}
    if kind == "paragraph":
        return {"type": "Text", "props": {"text": block["text"]}}  # text, never markup
    if kind == "markdown":
        if "Markdown" in ui.schema.registered_types():
            return {"type": "Markdown", "props": {"markdown": block["text"]}}
        return {
            "type": "Text",
            "props": {"text": block["text"], "styles": {"whiteSpace": "pre-wrap"}},
        }
    if kind == "html":
        return {"type": "Html", "props": {"html": block["html"]}}  # sanitized in the page
    if kind == "alert":
        return {
            "type": "Alert",
            "props": {k: block[k] for k in ("title", "text", "color") if k in block},
        }
    if kind == "code":
        return {"type": "Code", "props": {"text": block["code"], "block": True}}
    if kind == "quote":
        return {
            "type": "Blockquote",
            "props": {"text": block["text"], "cite": block.get("cite", "")},
        }
    if kind == "link":
        return {"type": "Anchor", "props": {"text": block["text"], "href": block["href"]}}
    return {"type": f"block.{kind}"}


def build(blocks: list[dict[str, Any]] | None = None) -> tuple[ui.Stack, list[str]]:
    """Render the document; returns the stack and a log of replaced blocks."""
    notes: list[str] = []
    allowed = [t for t in CONTENT_TYPES if t in ui.schema.registered_types()]
    with ui.Stack(gap="sm") as doc:
        for i, block in enumerate(blocks if blocks is not None else BLOCKS):
            try:
                tree = ui.schema.build(to_node(block), unknown="placeholder", types=allowed)
            except ui.schema.SchemaError as err:
                notes.append(f"block {i} rejected: {err}")
                ui.Alert(
                    title="Blocked content",
                    text="This block was not shown because it failed validation.",
                    color="red",
                    variant="light",
                )
                continue
            if tree.placeholders:
                notes.append(f"block {i} unknown: {block.get('kind')}")
    assert isinstance(doc, ui.Stack)
    return doc, notes


def main() -> None:
    app = ui.Application(title="Content blocks", width=800, height=900)
    with app.page("/"), ui.Container(size="sm"):
        build()
    app.run()


if __name__ == "__main__":
    main()

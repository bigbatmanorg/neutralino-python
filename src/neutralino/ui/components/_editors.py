"""Editors and content components (P04.05): domain validation and commands.

The generated classes declare the contracts; these subclasses add the checks
that the generic prop kinds cannot express (toolbar allowlist, tab files,
JSON documents, selection payloads) and the editor commands (undo, redo,
set_selection) that run in the page.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, cast

from ...errors import ValidationError
from .._component import Component, PropSpec
from ._generated import CodeEditor as _CodeEditor
from ._generated import CodeHighlightTabs as _CodeHighlightTabs
from ._generated import JsonViewer as _JsonViewer
from ._generated import MarkdownEditor as _MarkdownEditor
from ._generated import RichTextEditor as _RichTextEditor

__all__ = [
    "LANGUAGES",
    "RICH_TEXT_CONTROLS",
    "CodeEditor",
    "CodeHighlightTabs",
    "JsonViewer",
    "MarkdownEditor",
    "RichTextEditor",
]

#: Languages of CodeEditor/CodeHighlight (CodeMirror packs bundled in the renderer).
LANGUAGES: tuple[str, ...] = cast("tuple[str, ...]", _CodeEditor.PROPS["language"].values)
#: Toolbar controls of RichTextEditor (Tiptap StarterKit features); "|" separates groups.
RICH_TEXT_CONTROLS: frozenset[str] = frozenset(
    {
        "bold",
        "italic",
        "underline",
        "strikethrough",
        "clear_formatting",
        "code",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "hr",
        "bullet_list",
        "ordered_list",
        "code_block",
        "link",
        "unlink",
        "undo",
        "redo",
        "|",
    }
)
_MAX_POS = 1_000_000
_MAX_TABS = 50


def _position(v: Any, path: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= _MAX_POS:
        raise ValidationError(f"{path}: expected a string index 0..{_MAX_POS}")
    return v


class _EditorCommands(Component):
    """Commands of the CodeMirror based editors (fire-and-forget, no-op when not shown)."""

    def undo(self) -> None:
        """Undo the last edit in the page (the change then commits to Python)."""
        self._command("custom", {"name": "undo", "data": None})

    def redo(self) -> None:
        """Redo the last undone edit in the page."""
        self._command("custom", {"name": "redo", "data": None})

    def set_selection(self, anchor: int, head: int | None = None) -> None:
        """Select ``anchor..head`` (Python string indices; clamped to the document)."""
        a = _position(anchor, "set_selection.anchor")
        h = a if head is None else _position(head, "set_selection.head")
        self._command("custom", {"name": "set_selection", "data": {"anchor": a, "head": h}})


class CodeEditor(_EditorCommands, _CodeEditor):
    __doc__ = _CodeEditor.__doc__

    _selection: tuple[int, int] | None = None

    @property
    def selection(self) -> tuple[int, int] | None:
        """Last ``(anchor, head)`` reported by ``selection_change`` (None before any)."""
        return self._selection

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name == "selection_change":
            sel = payload.get("value")
            if not isinstance(sel, Mapping) or set(cast("Mapping[str, Any]", sel)) != {
                "anchor",
                "head",
            }:
                raise ValidationError("CodeEditor.selection_change: expected {anchor, head}")
            m = cast("Mapping[str, Any]", sel)
            self._selection = (
                _position(m["anchor"], "selection.anchor"),
                _position(m["head"], "selection.head"),
            )
        return super()._on_client_event(name, payload)


class MarkdownEditor(_EditorCommands, _MarkdownEditor):
    __doc__ = _MarkdownEditor.__doc__


def _rich_value(v: Any, path: str) -> None:
    if isinstance(v, str):
        return
    if isinstance(v, Mapping) and cast("Mapping[str, Any]", v).get("type") == "doc":
        return
    raise ValidationError(f"{path}: expected an HTML string or a JSON document {{'type': 'doc'}}")


class RichTextEditor(_RichTextEditor):
    __doc__ = _RichTextEditor.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "value":
            _rich_value(value, "RichTextEditor.value")
        elif name == "toolbar" and not isinstance(value, str) and isinstance(value, Sequence):
            unknown = [c for c in cast("Sequence[Any]", value) if c not in RICH_TEXT_CONTROLS]
            if unknown:
                raise ValidationError(
                    f"RichTextEditor.toolbar: unknown controls {unknown}; "
                    f"use {sorted(RICH_TEXT_CONTROLS)}"
                )
        return super()._convert(name, value, spec)

    def _check_client_value(self, value: Any) -> None:
        _rich_value(value, "RichTextEditor.change")
        super()._check_client_value(value)

    def set_content(self, content: str | Mapping[str, Any]) -> None:
        """Replace the document (HTML or JSON); same as assigning ``value``."""
        self.value = cast("Any", content)

    def undo(self) -> None:
        """Undo the last edit in the page."""
        self._command("custom", {"name": "undo", "data": None})

    def redo(self) -> None:
        """Redo the last undone edit in the page."""
        self._command("custom", {"name": "redo", "data": None})


class CodeHighlightTabs(_CodeHighlightTabs):
    __doc__ = _CodeHighlightTabs.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "code":
            if isinstance(value, (str, Mapping)) or not isinstance(value, Sequence):
                raise ValidationError("CodeHighlightTabs.code: expected a list of files")
            files = list(cast("Sequence[Any]", value))
            if len(files) > _MAX_TABS:
                raise ValidationError(f"CodeHighlightTabs.code: more than {_MAX_TABS} files")
            for i, f in enumerate(files):
                p = f"CodeHighlightTabs.code[{i}]"
                if not isinstance(f, Mapping):
                    raise ValidationError(f"{p}: expected {{code, language?, file_name?}}")
                m = cast("Mapping[str, Any]", f)
                extra = set(m) - {"code", "language", "file_name"}
                if extra:
                    raise ValidationError(f"{p}: unknown keys {sorted(extra)}")
                if not isinstance(m.get("code"), str):
                    raise ValidationError(f"{p}.code: expected str")
                if "language" in m and m["language"] not in LANGUAGES:
                    raise ValidationError(f"{p}.language: one of {list(LANGUAGES)}")
                fn = m.get("file_name")
                if fn is not None and not (isinstance(fn, str) and len(fn) <= 200):
                    raise ValidationError(f"{p}.file_name: a string up to 200 characters")
        return super()._convert(name, value, spec)


class JsonViewer(_JsonViewer):
    __doc__ = _JsonViewer.__doc__

    @staticmethod
    def path_key(*segments: str | int) -> str:
        """Key of ``highlight_items`` for a path (segments joined with NUL)."""
        return "\0".join(str(s) for s in segments)

    def value_at(self, path: Sequence[str]) -> Any:
        """Resolve a ``select`` event path against the current ``value``."""
        cur: Any = self.value
        for seg in path:
            if isinstance(cur, Mapping):
                cur = cast("Mapping[str, Any]", cur)[seg]
            elif isinstance(cur, Sequence) and not isinstance(cur, str) and seg.isdigit():
                cur = cast("Sequence[Any]", cur)[int(seg)]
            else:
                raise KeyError(seg)
        return cur

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "highlight_items":
            if not isinstance(value, Mapping):
                raise ValidationError("JsonViewer.highlight_items: expected {path: kind}")
            for k, v in cast("Mapping[Any, Any]", value).items():
                if not isinstance(k, str) or v not in ("added", "removed"):
                    raise ValidationError(
                        "JsonViewer.highlight_items: keys are path strings, values "
                        "'added' or 'removed'"
                    )
        return super()._convert(name, value, spec)

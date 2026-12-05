"""Typed UI components (generated wrappers plus hand-written extensions)."""

# ruff: noqa: E402  (hand-written replacements must follow the generated star import)

from __future__ import annotations

from ._dates import EventProvider
from ._extras import HtmlFile
from ._generated import *  # noqa: F403
from ._generated import __all__ as _generated_all
from ._types import Option

# isort: split
from ._extras import FieldList as FieldList  # replaces the generated class (typed)

# Hand-written subclasses that add domain validation replace the generated
# classes of the same name (same TYPE and contract). They are imported after
# the generated star import (this statement keeps import sorting from moving
# them before it); from-imports keep them usable in type annotations.
_HAND_WRITTEN = (
    "Portal",
    "ThemeScope",
    "CodeEditor",
    "MarkdownEditor",
    "RichTextEditor",
    "CodeHighlightTabs",
    "JsonViewer",
    # extensions (P04.06)
    "Carousel",
    "Dropzone",
    "DropzoneFullScreen",
    "EmojiPicker",
    "EmojiPickerInput",
    "EmojiPickerPopover",
    "Lightbox",
    "Spotlight",
    "DragDropList",
)
# typed date/time values, time zones, schedule providers and payloads
from ._dates import *  # noqa: F403
from ._editors import CodeEditor as CodeEditor
from ._editors import CodeHighlightTabs as CodeHighlightTabs
from ._editors import JsonViewer as JsonViewer
from ._editors import MarkdownEditor as MarkdownEditor
from ._editors import RichTextEditor as RichTextEditor
from ._extensions import Carousel as Carousel
from ._extensions import DragDropList as DragDropList
from ._extensions import DropEvent as DropEvent
from ._extensions import DroppedFile as DroppedFile
from ._extensions import Dropzone as Dropzone
from ._extensions import DropzoneFullScreen as DropzoneFullScreen
from ._extensions import EmojiEvent as EmojiEvent
from ._extensions import EmojiPicker as EmojiPicker
from ._extensions import EmojiPickerInput as EmojiPickerInput
from ._extensions import EmojiPickerPopover as EmojiPickerPopover
from ._extensions import Lightbox as Lightbox
from ._extensions import RejectedFile as RejectedFile
from ._extensions import ReorderEvent as ReorderEvent
from ._extensions import Spotlight as Spotlight
from ._extensions import SpotlightActionEvent as SpotlightActionEvent
from ._extensions import check_file_name as check_file_name
from ._extensions import emoji_char as emoji_char
from ._extensions import file_type_allowed as file_type_allowed
from ._extras import Portal as Portal
from ._extras import ThemeScope as ThemeScope
from ._logviewer import LogViewer as LogViewer
from ._streaming import StreamingMarkdown as StreamingMarkdown
from ._streaming import StreamingText as StreamingText
from ._terminal import Terminal as Terminal

__all__ = [  # pyright: ignore[reportUnsupportedDunderAll]
    *_generated_all,
    "DropEvent",
    "DroppedFile",
    "EmojiEvent",
    "EventProvider",
    "HtmlFile",
    "Option",
    "RejectedFile",
    "ReorderEvent",
    "SpotlightActionEvent",
    "check_file_name",
    "emoji_char",
    "file_type_allowed",
]

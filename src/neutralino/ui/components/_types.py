"""Shared typed shapes for component arguments."""

from __future__ import annotations

from typing import NotRequired, TypedDict

__all__ = ["Option"]


class Option(TypedDict):
    """A choice of Select/MultiSelect/SegmentedControl...: ``value`` is sent back."""

    value: str
    label: NotRequired[str]
    disabled: NotRequired[bool]
    group: NotRequired[str]
    description: NotRequired[str]

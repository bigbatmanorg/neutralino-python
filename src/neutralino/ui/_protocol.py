"""UI wire protocol v1 (frozen in P00, ADR-018).

All UI traffic travels over the existing SDK RPC v1 channel (no new
transport, listener or JSON-RPC server). The names below live in the reserved
``ui_internal.`` namespace; application methods must not use it.

page -> Python (requests, answered by Python)
    ``ui_internal.hello``   {protocol, renderer, token, capabilities}
                            -> {protocol, generation, revision, root, theme, route,
                                limits, assets, title}
    ``ui_internal.events``  {generation, revision, events: [Event]} -> {accepted, rejected}
    ``ui_internal.submit``  {generation, revision, form, submission, values}
                            -> {ok, errors, error}
    ``ui_internal.query``   {generation, id, query} -> {rows, total, cursor}
    ``ui_internal.resync``  {generation, reason} -> snapshot (same shape as hello)
    ``ui_internal.dispose`` {generation, reason} -> null

Python -> page (reverse requests, answered by the page)
    ``ui_internal.patch``   {generation, base, revision, ops}
                            -> {ok, revision} | {ok: false, reason}
    ``ui_internal.command`` {generation, id, command, args} -> any JSON
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final, cast

from ..errors import ValidationError

PROTOCOL_VERSION: Final = 1
NAMESPACE: Final = "ui_internal."

M_HELLO: Final = "ui_internal.hello"
M_EVENTS: Final = "ui_internal.events"
M_SUBMIT: Final = "ui_internal.submit"
M_QUERY: Final = "ui_internal.query"
M_RESYNC: Final = "ui_internal.resync"
M_DISPOSE: Final = "ui_internal.dispose"
M_PATCH: Final = "ui_internal.patch"
M_COMMAND: Final = "ui_internal.command"
# Terminal wire format v1 (reports/final-cycle/F02A/DESIGN.md)
M_TERMINAL_STREAM: Final = "ui_internal.terminal_stream"
M_TERMINAL_ACK: Final = "ui_internal.terminal_ack"
M_TERMINAL_INPUT: Final = "ui_internal.terminal_input"
M_TERMINAL_RESIZE: Final = "ui_internal.terminal_resize"
# Streaming text and log viewer, wire v1 (reports/final-cycle/F02C/DESIGN.md)
M_TEXT_STREAM: Final = "ui_internal.text_stream"
M_LOG_QUERY: Final = "ui_internal.log_query"

PAGE_TO_PYTHON: Final = (
    M_HELLO,
    M_EVENTS,
    M_SUBMIT,
    M_QUERY,
    M_RESYNC,
    M_DISPOSE,
    M_TERMINAL_STREAM,
    M_TERMINAL_ACK,
    M_TERMINAL_INPUT,
    M_TERMINAL_RESIZE,
    M_TEXT_STREAM,
    M_LOG_QUERY,
)
PYTHON_TO_PAGE: Final = (M_PATCH, M_COMMAND)

OPS: Final = frozenset(
    {"set", "insert", "remove", "move", "replace", "append", "theme", "route", "snapshot", "title"}
)
COMMANDS: Final = frozenset(
    {
        "focus",
        "blur",
        "select",
        "scroll_into_view",
        "reset",
        "get_value",
        "notify",
        "clipboard",
        "custom",
        # window behaviours (ADR-018 Amendment 2)
        "scroll_to",
        "idle_timeout",
        "update_notification",
        "hide_notification",
        "clean_notifications",
        "navigation_progress",
    }
)

ID_RE: Final = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
EVENT_NAME_RE: Final = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
# Logical routes: "/", "/a/b" (optional trailing "/"); no empty, "." or ".." segments.
ROUTE_RE: Final = re.compile(r"^(?=.{1,256}$)/(?:(?!\.{1,2}(?:/|$))[A-Za-z0-9_\-.~%]+(?:/|$))*$")


@dataclass(frozen=True)
class UiLimits:
    """Bounds of the UI protocol. Derived from (and never above) the RPC limits.

    ``max_nodes`` bounds one window's live tree; ``max_events`` the events of
    one batch; ``max_pending_ops`` the structural operations waiting for the
    next patch (beyond it the session falls back to a fresh snapshot).

    A failed or rejected patch is retried as a fresh snapshot after
    ``patch_backoff`` seconds, doubling up to ``patch_backoff_max``; after
    ``patch_retries`` consecutive failed retries the window is *stalled*
    (``WindowSession.stalled``): it stops sending and recovers with the next
    page load or resync.
    """

    max_nodes: int = 20_000
    max_events: int = 256
    max_pending_ops: int = 5_000
    max_prop_bytes: int = 1_000_000
    max_depth: int = 64
    max_list_items: int = 10_000
    patch_timeout: float = 30.0
    event_dedupe: int = 2_048
    max_query_rows: int = 1_000
    max_callbacks: int = 256
    patch_retries: int = 5
    patch_backoff: float = 0.1
    patch_backoff_max: float = 5.0

    def __post_init__(self) -> None:
        for name in (
            "max_nodes",
            "max_events",
            "max_pending_ops",
            "max_prop_bytes",
            "max_depth",
            "max_list_items",
            "event_dedupe",
            "max_query_rows",
            "max_callbacks",
        ):
            v = getattr(self, name)
            if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
                raise ValidationError(f"UiLimits.{name} must be a positive integer")
        for name in ("patch_timeout", "patch_backoff", "patch_backoff_max"):
            pt: Any = getattr(self, name)
            if (
                isinstance(pt, bool)
                or not isinstance(pt, (int, float))
                or pt <= 0
                or (name != "patch_timeout" and not math.isfinite(pt))
            ):
                raise ValidationError(f"UiLimits.{name} must be > 0")
        r: Any = self.patch_retries
        if not isinstance(r, int) or isinstance(r, bool) or r < 0:
            raise ValidationError("UiLimits.patch_retries must be an integer >= 0")

    def to_json(self) -> dict[str, Any]:
        return {
            "maxNodes": self.max_nodes,
            "maxEvents": self.max_events,
            "maxListItems": self.max_list_items,
            "maxQueryRows": self.max_query_rows,
        }


def check_value(
    value: Any, *, max_depth: int = 64, max_items: int = 10_000, path: str = "value"
) -> None:
    """Validate that ``value`` is plain, finite, bounded JSON (wire-safe).

    Rejects NaN/Infinity, non-string keys, unsupported objects (functions,
    sets, datetimes: encode them explicitly), integers outside the JavaScript
    safe range, and lists/objects larger than ``max_items``.
    """
    stack: list[tuple[Any, str, int]] = [(value, path, 0)]
    while stack:
        v, p, depth = stack.pop()
        if depth > max_depth:
            raise ValidationError(f"{p}: nested deeper than {max_depth}")
        if v is None or isinstance(v, (bool, str)):
            continue
        if isinstance(v, int):
            if not -(2**53 - 1) <= v <= 2**53 - 1:
                raise ValidationError(f"{p}: integer outside the JavaScript safe range")
            continue
        if isinstance(v, float):
            if not math.isfinite(v):
                raise ValidationError(f"{p}: NaN/Infinity is not allowed")
            continue
        if isinstance(v, Mapping):
            m = cast("Mapping[object, Any]", v)
            if len(m) > max_items:
                raise ValidationError(f"{p}: more than {max_items} keys")
            for k, item in m.items():
                if not isinstance(k, str):
                    raise ValidationError(f"{p}: object keys must be strings")
                stack.append((item, f"{p}.{k}", depth + 1))
            continue
        if isinstance(v, (list, tuple)):
            seq = cast("list[Any] | tuple[Any, ...]", v)
            if len(seq) > max_items:
                raise ValidationError(f"{p}: more than {max_items} items")
            for i, item in enumerate(seq):
                stack.append((item, f"{p}[{i}]", depth + 1))
            continue
        raise ValidationError(f"{p}: {type(v).__name__} is not JSON (encode it explicitly)")


def to_wire(value: Any) -> Any:
    """Plain JSON copy (tuples become lists). Assumes ``check_value`` passed."""
    if isinstance(value, Mapping):
        return {k: to_wire(v) for k, v in cast("Mapping[str, Any]", value).items()}
    if isinstance(value, (list, tuple)):
        return [to_wire(v) for v in cast("list[Any]", value)]
    return value


def require(params: Mapping[str, Any], key: str, kind: type | tuple[type, ...]) -> Any:
    v = params.get(key)
    if not isinstance(v, kind) or (kind is int and isinstance(v, bool)):
        raise ValidationError(f"{key}: invalid or missing")
    return v

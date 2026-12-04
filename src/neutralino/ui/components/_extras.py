"""Hand-written components built on generated ones."""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, cast

from ...errors import ValidationError
from ...types import UNSET, Unset
from .._component import TREE_LOCK, Breakpoint, Component, PropSpec
from .._events import Event, Handler
from .._forms import build_item, collect, mark_pristine, nest
from .._theme import normalize_theme
from ._generated import FieldList as _FieldList
from ._generated import FieldListItem, Html
from ._generated import Portal as _Portal
from ._generated import ThemeScope as _ThemeScope

__all__ = ["FieldList", "HtmlFile", "Portal", "ThemeScope"]

_MAX_HTML = 2_000_000


class HtmlFile(Html):
    """Trusted HTML read from a local file of the application (UTF-8).

    The markup is the developer's own (``trusted=True``); scripts and inline
    event handlers still do not run under the page CSP. Use ``Html`` (not
    trusted) for content from users, files you did not write, AI or network.

    The path follows the rules of ``app.add_css_file``: relative paths start at
    the application's directory (no ``..``), the real path must be inside it
    (or one of ``asset_roots``) and outside the installed package. Built
    outside a page (no current window), the directory of the calling file is
    the application directory.
    """

    def __init__(
        self,
        path: str | os.PathLike[str],
        *,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
        visible_from: Breakpoint | Unset = UNSET,
        hidden_from: Breakpoint | Unset = UNSET,
    ) -> None:
        from .._assets import check_app_path
        from .._session import current_window

        w = current_window()
        if w is not None:
            roots = w.core.asset_roots
        else:
            caller = sys._getframe(1).f_code.co_filename  # pyright: ignore[reportPrivateUsage]
            roots = (Path.cwd() if caller.startswith("<") else Path(caller).resolve().parent,)
        p = check_app_path(path, roots, "HTML file")
        if not p.is_file():
            raise ValidationError(f"{p} is not a file")
        if p.stat().st_size > _MAX_HTML:
            raise ValidationError(f"{p} is larger than {_MAX_HTML} bytes")
        super().__init__(
            p.read_text("utf-8"),
            trusted=True,
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
            visible_from=visible_from,
            hidden_from=hidden_from,
        )
        self.path = p


# A DOM id or component id; never a selector (the renderer looks it up by id).
_TARGET_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,63}$")


class Portal(_Portal):
    __doc__ = _Portal.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "target" and not (isinstance(value, str) and _TARGET_RE.fullmatch(value)):
            raise ValidationError(
                "Portal.target: a DOM id or component id (letters, digits, '-', '_'), "
                "not a CSS selector"
            )
        return super()._convert(name, value, spec)


class ThemeScope(_ThemeScope):
    __doc__ = _ThemeScope.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "theme":
            # the same rules as ui.theme()/Application(theme=...); only the
            # given keys are kept so the rest inherits from the page theme
            value = normalize_theme(value, partial=True)
        return super()._convert(name, value, spec)


# ------------------------------------------------------------------ forms
class FieldList(_FieldList):
    """Repeated field groups inside a ``ui.Form`` (order lines, contacts).

    Each item is a ``ui.FieldListItem`` whose inputs are created by
    ``template`` (called inside the new item, with the item's initial values
    when it takes one argument); ``initial`` builds the first items. The page
    asks to add, remove and move items; Python applies it (``min_items`` /
    ``max_items`` enforced here), keeps each item's key (its id) stable and
    then calls ``on_add`` / ``on_remove`` / ``on_move`` with ``payload``
    ``{"key": item_id[, "index": n]}``. Values submit as a list of objects
    (``lines.0.sku``); ``Form.reset()`` rebuilds the initial items::

        def line(values):
            ui.TextInput(name="sku", label="SKU")
            ui.NumberInput(name="qty", label="Qty", value=1)

        ui.FieldList(name="lines", template=line, initial=[{"sku": "A-1", "qty": 2}])
    """

    def __init__(
        self,
        *,
        name: str | Unset = UNSET,
        template: Callable[..., Any] | None = None,
        initial: Sequence[Mapping[str, Any]] = (),
        label: str | Unset = UNSET,
        description: str | Unset = UNSET,
        error: str | Unset = UNSET,
        add_label: str | Unset = UNSET,
        min_items: int | Unset = UNSET,
        max_items: int | Unset = UNSET,
        addable: bool | Unset = UNSET,
        removable: bool | Unset = UNSET,
        reorderable: bool | Unset = UNSET,
        empty_text: str | Unset = UNSET,
        children: Sequence[Component] | None = None,
        on_add: Handler[Event] | None = None,
        on_remove: Handler[Event] | None = None,
        on_move: Handler[Event] | None = None,
        visible: bool | Unset = UNSET,
        classes: str | Sequence[str] | Unset = UNSET,
        styles: Mapping[str, str | int | float] | Unset = UNSET,
        aria_label: str | Unset = UNSET,
        visible_from: Breakpoint | Unset = UNSET,
        hidden_from: Breakpoint | Unset = UNSET,
    ) -> None:
        if template is not None and not callable(template):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("FieldList.template must be callable")
        super().__init__(
            name=name,
            label=label,
            description=description,
            error=error,
            add_label=add_label,
            min_items=min_items,
            max_items=max_items,
            addable=(template is not None)
            if addable is UNSET
            else (addable and template is not None),
            removable=removable,
            reorderable=reorderable,
            empty_text=empty_text,
            children=children,
            on_add=on_add,
            on_remove=on_remove,
            on_move=on_move,
            visible=visible,
            classes=classes,
            styles=styles,
            aria_label=aria_label,
            visible_from=visible_from,
            hidden_from=hidden_from,
        )
        self.template = template
        self._initial_items: list[dict[str, Any]] = [dict(v) for v in initial]
        for values in self._initial_items:
            self._new_item(values)
        mark_pristine(self)
        self._initial_ids = [c.id for c in self.children]

    def _link(self, child: Component, slot: str, index: int | None) -> None:
        if not isinstance(child, FieldListItem):
            raise ValidationError("FieldList items are ui.FieldListItem components")
        super()._link(child, slot, index)

    # ---------------------------------------------------------------- items
    @property
    def items(self) -> tuple[FieldListItem, ...]:
        return cast("tuple[FieldListItem, ...]", self.children)

    @property
    def dirty(self) -> bool:
        """Items were added, removed or reordered since the initial state."""
        return [c.id for c in self.children] != self._initial_ids

    def _limit(self, name: str) -> int | None:
        v = self.get_prop(name)
        return v if isinstance(v, int) else None

    def _new_item(
        self, values: Mapping[str, Any] | None, index: int | None = None
    ) -> FieldListItem:
        item = build_item(self, self.template, values, FieldListItem)
        self.add(item, index=index)
        return cast("FieldListItem", item)

    def append(
        self, values: Mapping[str, Any] | None = None, *, index: int | None = None
    ) -> FieldListItem:
        """Add an item built by ``template`` (``values`` set its fields by relative path)."""
        if self.template is None:
            raise ValidationError("FieldList has no template")
        mx = self._limit("max_items")
        with TREE_LOCK:
            if mx is not None and len(self.children) >= mx:
                raise ValidationError(f"at most {mx} items")
            return self._new_item(values, index)

    def _item(self, key: FieldListItem | str) -> FieldListItem:
        for c in self.children:
            if c is key or c.id == key:
                return cast("FieldListItem", c)
        raise ValidationError(f"no item {key!r} in this list")

    def remove_item(self, key: FieldListItem | str) -> None:
        """Remove (and dispose) an item; ``min_items`` is enforced."""
        mn = self._limit("min_items")
        with TREE_LOCK:
            item = self._item(key)
            if mn is not None and len(self.children) <= mn:
                raise ValidationError(f"at least {mn} items")
            item.remove()

    def move_item(self, key: FieldListItem | str, index: int) -> None:
        """Move an item to ``index`` (0-based, clamped to the list)."""
        if isinstance(index, bool) or not isinstance(index, int):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise ValidationError("index must be an int")
        with TREE_LOCK:
            item = self._item(key)
            index = max(0, min(index, len(self.children) - 1))
            item.move_to(self, index=index)

    def values(self) -> list[dict[str, Any]]:
        """Committed values of the items (relative paths, nested)."""
        out: list[dict[str, Any]] = []
        for item in self.children:
            lay = collect(item)
            out.append(
                nest(
                    {
                        p: (None if (v := f.get_prop(f.VALUE_PROP)) is UNSET else v)
                        for p, f in lay.fields.items()
                        if p not in lay.hidden
                    },
                    lay.lists,
                )
            )
        return out

    def reset_items(self) -> None:
        """Rebuild the initial items (used by ``Form.reset``)."""
        with TREE_LOCK:
            if [c.id for c in self.children] == self._initial_ids:
                return
            self.clear()
            for values in self._initial_items:
                self._new_item(values)
            mark_pristine(self)
            self._initial_ids = [c.id for c in self.children]

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        extra = set(payload) - {"key", "index"}
        if extra:
            raise ValidationError(f"FieldList.{name}: unexpected payload keys {sorted(extra)}")
        if name == "add":
            if self.get_prop("addable") is False:
                raise ValidationError("this list does not accept new items")
            item = self.append()
            return Event(name=name, sender=self, payload={"key": item.id})
        key = payload.get("key")
        if not isinstance(key, str):
            raise ValidationError(f"FieldList.{name} needs an item key")
        if name == "remove":
            if self.get_prop("removable") is False:
                raise ValidationError("items of this list cannot be removed")
            self.remove_item(key)
            return Event(name=name, sender=self, payload={"key": key})
        if name == "move":
            if self.get_prop("reorderable") is False:
                raise ValidationError("items of this list cannot be reordered")
            index = payload.get("index")
            if isinstance(index, bool) or not isinstance(index, int):
                raise ValidationError("FieldList.move needs an int index")
            self.move_item(key, index)
            return Event(name=name, sender=self, payload={"key": key, "index": index})
        return super()._on_client_event(name, payload)

"""Interaction blocks built on the P04.06 extensions (P04.07).

* :class:`CardCarousel` - a carousel of cards (``variant="cards"``) or an
  image carousel inside a product card with quantity/option controls
  (``variant="card"``); ``action`` reports the chosen card.
* :class:`SortableList` - a reorderable list (``"list"``, ``"handle"``) or
  table (``"table"``) of items; ``reorder`` reports the new key order.
* :class:`UploadPanel` - a Dropzone with a "Select files" button, the allowed
  types/limits and a table of received/rejected files with read progress;
  ``upload`` delivers the validated files with their content.

Blocks are plain compositions of ``neutralino.ui`` components: each instance
owns its components, keeps no module state and dispatches its own typed
events from Python (the page cannot send block events).
"""

from __future__ import annotations

import os
import stat
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar, Literal, cast

from ...errors import RpcError, ValidationError
from ...types import UNSET, Unset
from .._component import TREE_LOCK, Component, EventSpec
from .._events import ChangeEvent, Event, Handler
from ..components import (
    Badge,
    Button,
    Card,
    CardSection,
    Carousel,
    CarouselSlide,
    Code,
    DragDropList,
    Dropzone,
    Group,
    Image,
    NumberInput,
    Paper,
    Progress,
    Select,
    Stack,
    Table,
    Text,
    Title,
    VisuallyHidden,
)
from ..components._extensions import (
    _MIME,  # pyright: ignore[reportPrivateUsage]
    DEFAULT_MAX_FILES,
    DEFAULT_MAX_SIZE,
    DropEvent,
    DroppedFile,
    ReorderEvent,
    _display_name,  # pyright: ignore[reportPrivateUsage]
    check_file_name,
    file_type_allowed,
    safe_src,
)

__all__ = [
    "CardActionEvent",
    "CardCarousel",
    "SortableList",
    "UploadEvent",
    "UploadPanel",
    "UploadedFile",
]


class _PythonEvents(Component):
    """Block events are dispatched from Python only (never from the page)."""

    def wire_events(self) -> list[str]:
        return []

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        raise ValidationError(f"{self.TYPE}.{name}: not a page event")

    def _dispatch(self, event: Event) -> None:
        with TREE_LOCK:
            w = self._window
        if w is not None and w.live:
            event.window = w
            w.dispatch(self, event)


def _text(v: Any, path: str, max_len: int = 2000) -> str:
    if not isinstance(v, str) or len(v) > max_len:
        raise ValidationError(f"{path}: expected a string up to {max_len} characters")
    return v


# ================================================================ CardCarousel
_CARD_KEYS = {"key", "title", "description", "image", "category", "action_label"}


@dataclass
class CardActionEvent(Event):
    """``action`` of a CardCarousel: the card ``key`` (and its ``index``);
    for ``variant="card"`` also the chosen ``quantity`` and ``option``."""

    key: str = ""
    index: int = 0
    quantity: int | None = None
    option: str | None = None


def _card_items(items: Any) -> list[dict[str, Any]]:
    if isinstance(items, (str, Mapping)) or not isinstance(items, Sequence):
        raise ValidationError("CardCarousel.items: expected a list of mappings")
    seq = list(cast("Sequence[Any]", items))
    if not seq or len(seq) > 200:
        raise ValidationError("CardCarousel.items: 1..200 items")
    out: list[dict[str, Any]] = []
    keys: set[str] = set()
    for i, it in enumerate(seq):
        p = f"CardCarousel.items[{i}]"
        if not isinstance(it, Mapping):
            raise ValidationError(f"{p}: expected a mapping")
        m = cast("Mapping[str, Any]", it)
        extra = set(m) - _CARD_KEYS
        if extra:
            raise ValidationError(f"{p}: unknown keys {sorted(extra)}")
        key = _text(m.get("key"), f"{p}.key", 200)
        if not key or key in keys:
            raise ValidationError(f"{p}.key: empty or duplicate")
        keys.add(key)
        d: dict[str, Any] = {"key": key, "title": _text(m.get("title"), f"{p}.title", 300)}
        for k in ("description", "category", "action_label"):
            if m.get(k) is not None:
                d[k] = _text(m[k], f"{p}.{k}")
        if m.get("image") is not None:
            d["image"] = safe_src(m["image"], f"{p}.image")
        out.append(d)
    return out


class CardCarousel(_PythonEvents, Stack):
    """Carousel of cards (``variant="cards"``: one Paper card per item with
    image, category, title, description and an action button) or a product
    card whose image carousel shows the items (``variant="card"``: title,
    price, description, quantity and option controls, one action button).

    ``items``: ``{key, title, description?, image?, category?, action_label?}``
    (``image`` is an app asset path or http(s) URL). ``on_action`` receives a
    :class:`CardActionEvent`; ``on_slide_change`` an Event with
    ``payload["value"]`` = the slide index.
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {
        "action": EventSpec("action", "CardActionEvent"),
        "slide_change": EventSpec("slide_change"),
    }

    def __init__(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        variant: Literal["cards", "card"] = "cards",
        title: str | None = None,
        description: str | None = None,
        price: str | None = None,
        options: Sequence[str] | None = None,
        with_quantity: bool = True,
        action_label: str = "Select",
        slide_size: str | float | Unset = UNSET,
        height: str | float | Unset = UNSET,
        loop: bool = False,
        on_action: Handler[CardActionEvent] | None = None,
        on_slide_change: Handler[Event] | None = None,
        visible: bool | Unset = UNSET,
        aria_label: str | Unset = UNSET,
    ) -> None:
        if variant not in ("cards", "card"):
            raise ValidationError("CardCarousel.variant: 'cards' or 'card'")
        cards = _card_items(items)
        super().__init__(gap="sm", visible=visible, aria_label=aria_label)
        self.variant = variant
        self._items = cards
        self.quantity: NumberInput | None = None
        self.option: Select | None = None
        self.buttons: dict[str, Button] = {}
        with self:
            if variant == "cards":
                self.carousel = Carousel(
                    slide=0,
                    slide_size="70%" if slide_size is UNSET else slide_size,
                    slide_gap="md",
                    align="start",
                    loop=loop,
                    with_indicators=True,
                    height=height,
                    on_slide_change=self._slide_changed,
                )
                with self.carousel:
                    for i, c in enumerate(cards):
                        with (
                            CarouselSlide(),
                            Paper(shadow="md", p="lg", radius="md", with_border=True),
                            Stack(gap="xs"),
                        ):
                            if c.get("image"):
                                Image(
                                    src=c["image"], alt=c["title"], h=140, radius="sm", fit="cover"
                                )
                            if c.get("category"):
                                Text(c["category"], size="xs", c="dimmed", fw=700)
                            Title(c["title"], order=4)
                            if c.get("description"):
                                Text(c["description"], size="sm")
                            self.buttons[c["key"]] = Button(
                                c.get("action_label") or action_label,
                                variant="light",
                                on_click=self._clicker(i),
                            )
            else:
                with Card(with_border=True, radius="md", padding="md"):
                    with CardSection():
                        self.carousel = Carousel(
                            slide=0,
                            loop=loop,
                            with_indicators=True,
                            height=220 if height is UNSET else height,
                            on_slide_change=self._slide_changed,
                        )
                        with self.carousel:
                            for c in cards:
                                with CarouselSlide():
                                    if c.get("image"):
                                        Image(src=c["image"], alt=c["title"], h=220, fit="cover")
                                    else:
                                        Text(c["title"], ta="center")
                    with Stack(gap="xs", p="sm"):
                        with Group(justify="space-between"):
                            Title(
                                _text(title, "title", 300) if title else cards[0]["title"], order=4
                            )
                            if price:
                                Badge(_text(price, "price", 100), variant="light", size="lg")
                        if description:
                            Text(_text(description, "description"), size="sm", c="dimmed")
                        with Group(align="flex-end", gap="sm"):
                            if with_quantity:
                                self.quantity = NumberInput(
                                    label="Quantity", value=1, min=1, max=999
                                )
                            if options:
                                opts = [_text(o, "options[]", 200) for o in options]
                                self.option = Select(label="Option", data=opts, value=opts[0])
                            self.buttons[""] = Button(action_label, on_click=self._clicker(None))
        if on_action is not None:
            self.on("action", on_action)
        if on_slide_change is not None:
            self.on("slide_change", on_slide_change)

    @property
    def items(self) -> list[dict[str, Any]]:
        return [dict(c) for c in self._items]

    @property
    def slide(self) -> int:
        v = self.carousel.slide
        return v if isinstance(v, int) else 0

    @slide.setter
    def slide(self, index: int) -> None:
        self.carousel.slide = index

    async def _slide_changed(self, e: ChangeEvent[int]) -> None:
        self._dispatch(Event(name="slide_change", sender=self, payload={"value": e.value}))

    def _clicker(self, index: int | None) -> Callable[[], Any]:
        async def click() -> None:
            i = self.slide if index is None else index
            i = min(max(i, 0), len(self._items) - 1)
            q = self.quantity.value if self.quantity is not None else None
            o = self.option.value if self.option is not None else None
            key = cast("str", self._items[i]["key"])
            self._dispatch(
                CardActionEvent(
                    name="action",
                    sender=self,
                    payload={"value": key},
                    key=key,
                    index=i,
                    quantity=int(q) if isinstance(q, (int, float)) else None,
                    option=o if isinstance(o, str) else None,
                )
            )

        return click


# ================================================================ SortableList
class SortableList(_PythonEvents, Stack):
    """Reorderable items: ``variant="list"`` (drag whole rows), ``"handle"``
    (drag by the grip) or ``"table"`` (table rows with ``columns``, drag
    handle column with a hidden accessible label). ``items`` as in
    :class:`neutralino.ui.DragDropList`; ``on_reorder`` receives the
    :class:`neutralino.ui.ReorderEvent` (``order``, ``key``, ``from_index``,
    ``to_index``) after Python stored the new order.
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {"reorder": EventSpec("reorder", "ReorderEvent")}

    def __init__(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        variant: Literal["list", "handle", "table"] = "list",
        columns: Sequence[str] | None = None,
        title: str | None = None,
        on_reorder: Handler[ReorderEvent] | None = None,
        visible: bool | Unset = UNSET,
    ) -> None:
        if variant not in ("list", "handle", "table"):
            raise ValidationError("SortableList.variant: 'list', 'handle' or 'table'")
        if variant == "table" and not columns:
            raise ValidationError("SortableList: variant 'table' needs columns")
        super().__init__(gap="xs", visible=visible)
        self.variant = variant
        with self:
            if title:
                if variant == "table":
                    with VisuallyHidden():
                        Text(title)
                else:
                    Title(title, order=4)
            self.list = DragDropList(
                items=items,
                columns=list(columns) if variant == "table" and columns else UNSET,
                with_handle=variant in ("handle", "table"),
                label=title or "Sortable list",
                on_reorder=self._reordered,
            )
        if on_reorder is not None:
            self.on("reorder", on_reorder)

    @property
    def keys(self) -> list[str]:
        """Item keys in the current order."""
        return self.list.keys

    @property
    def items(self) -> list[dict[str, Any]]:
        v = self.list.items
        return [dict(x) for x in v] if isinstance(v, Sequence) else []

    @items.setter
    def items(self, value: Sequence[Mapping[str, Any]]) -> None:
        self.list.items = value

    def move(self, key: str, index: int) -> None:
        """Move item ``key`` to ``index`` (the page follows)."""
        self.list.move(key, index)

    async def _reordered(self, e: ReorderEvent) -> None:
        self._dispatch(
            ReorderEvent(
                name="reorder",
                sender=self,
                payload=dict(e.payload),
                order=list(e.order),
                previous=list(e.previous),
                key=e.key,
                from_index=e.from_index,
                to_index=e.to_index,
            )
        )


# ================================================================= UploadPanel
@dataclass(frozen=True)
class UploadedFile:
    """A validated file with its content: dropped/chosen in the page
    (``path`` None) or picked with the native dialog (``path`` set)."""

    name: str
    size: int
    mime: str
    content: bytes = field(repr=False)
    path: str | None = None


@dataclass
class UploadEvent(Event):
    """``upload`` of an UploadPanel: validated ``files`` with content and the
    ``rejected`` ones as ``(name, reasons)``."""

    files: list[UploadedFile] = field(default_factory=list[UploadedFile])
    rejected: list[tuple[str, tuple[str, ...]]] = field(
        default_factory=list[tuple[str, tuple[str, ...]]]
    )


def _human(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    size = n / 1024
    for unit in ("KB", "MB"):
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


class UploadPanel(_PythonEvents, Stack):
    """Dropzone with a "Select files" button (``variant="dropzone-button"``),
    the accepted types and limits, a progress bar while content is read and a
    table of received and rejected files. Every file is validated in Python
    (see :class:`neutralino.ui.Dropzone`); content is read in bounded chunks
    and delivered with ``on_upload`` (:class:`UploadEvent`). Files chosen in
    the native dialog (``await app.open_file(multiple=True)``) go through the
    same checks with :meth:`add_paths`. ``max_total`` bounds one batch.
    """

    EVENTS: ClassVar[Mapping[str, EventSpec]] = {"upload": EventSpec("upload", "UploadEvent")}

    def __init__(
        self,
        *,
        variant: Literal["dropzone-button"] = "dropzone-button",
        accept: Sequence[str] | None = None,
        max_size: int = DEFAULT_MAX_SIZE,
        max_files: int = DEFAULT_MAX_FILES,
        max_total: int = 50 * 1024 * 1024,
        title: str = "Upload files",
        description: str | None = None,
        button_label: str = "Select files",
        on_upload: Handler[UploadEvent] | None = None,
        visible: bool | Unset = UNSET,
    ) -> None:
        if variant != "dropzone-button":
            raise ValidationError("UploadPanel.variant: 'dropzone-button'")
        mt: Any = max_total
        if isinstance(mt, bool) or not isinstance(mt, int) or not 1 <= mt <= 512 * 1024 * 1024:
            raise ValidationError("UploadPanel.max_total: 1 byte .. 512 MiB")
        super().__init__(gap="sm", visible=visible)
        self.max_total = max_total
        self._rows: list[list[str]] = []
        self.received: list[UploadedFile] = []
        with self:
            self.dropzone = Dropzone(
                accept=list(accept) if accept else UNSET,
                max_size=max_size,
                max_files=max_files,
                min_height=140,
                on_drop=self._dropped,
            )
            with self.dropzone, Stack(gap=4, align="center"):
                Title(title, order=4)
                Text(
                    description or f"Up to {max_files} files, {_human(max_size)} each",
                    size="sm",
                    c="dimmed",
                )
                if accept:
                    Code(", ".join(cast("list[str]", self.dropzone.accept)))
            with Group(justify="center"):
                self.button = Button(button_label, on_click=self.dropzone.open_picker)
            self.progress = Progress(value=0, size="sm", visible=False)
            self.table = Table(
                data={"head": ["File", "Size", "Status"], "body": []},
                striped=True,
                visible=False,
            )
        if on_upload is not None:
            self.on("upload", on_upload)

    # ------------------------------------------------------------ table
    def _set_rows(self) -> None:
        del self._rows[:-200]
        self.table.update(
            data={"head": ["File", "Size", "Status"], "body": [list(r) for r in self._rows]},
            visible=bool(self._rows),
        )

    def clear_files(self) -> None:
        """Forget the table and the received files."""
        self._rows = []
        self.received = []
        self._set_rows()
        self.progress.update(value=0, visible=False)

    def _reject_row(self, name: str, size: int | None, reasons: Sequence[str]) -> None:
        self._rows.append(
            [name, _human(size) if size is not None else "", "rejected: " + ", ".join(reasons)]
        )

    # ------------------------------------------------------------- drops
    async def _dropped(self, e: DropEvent) -> None:
        rejected = [(r.name, r.reasons) for r in e.rejected]
        for r in e.rejected:
            self._reject_row(r.name, r.size, r.reasons)
        total = 0
        todo: list[DroppedFile] = []
        for f in e.files:
            if total + f.size > self.max_total:
                rejected.append((f.name, ("total-too-large",)))
                self._reject_row(f.name, f.size, ("total-too-large",))
                f.release()
                continue
            total += f.size
            todo.append(f)
        self._set_rows()
        done: list[UploadedFile] = []
        if todo:
            self.progress.update(value=0, visible=True)
            got = 0
            for f in todo:
                try:
                    data = await f.read()
                except (RpcError, ValidationError):
                    # the page dropped the file or reported inconsistent content
                    rejected.append((f.name, ("read-failed",)))
                    self._reject_row(f.name, f.size, ("read-failed",))
                    continue
                finally:
                    f.release()
                got += len(data)
                done.append(UploadedFile(f.name, f.size, f.mime, data))
                self._rows.append([f.name, _human(f.size), "received"])
                self.progress.value = round(100 * got / max(total, 1), 1)
            self._set_rows()
        self._finish(done, rejected)

    def _finish(
        self, done: list[UploadedFile], rejected: list[tuple[str, tuple[str, ...]]]
    ) -> None:
        self.received.extend(done)
        del self.received[:-500]
        summary = {
            "files": [{"name": f.name, "size": f.size, "mime": f.mime} for f in done],
            "rejected": [{"name": n, "reasons": list(r)} for n, r in rejected],
        }
        self._dispatch(
            UploadEvent(
                name="upload",
                sender=self,
                payload={"value": summary},
                files=done,
                rejected=rejected,
            )
        )

    # ------------------------------------------------------- native paths
    def add_paths(self, paths: Sequence[str | os.PathLike[str]]) -> list[UploadedFile]:
        """Validate and read files chosen in the native dialog (same limits
        as drops: count, size, type, safe name; regular files only, symlinks
        refused). Blocking file reads: call it from a sync callback or a
        worker thread. Returns the accepted files and dispatches ``upload``."""
        accept = cast("list[str]", self.dropzone.accept) if self.dropzone.accept else []
        max_size = cast("int", self.dropzone.max_size)
        max_files = cast("int", self.dropzone.max_files)
        if isinstance(paths, (str, os.PathLike)):
            raise ValidationError("add_paths: expected a list of paths")
        plist = list(paths)
        done: list[UploadedFile] = []
        rejected: list[tuple[str, tuple[str, ...]]] = []
        if len(plist) > max_files:
            # Like a drop: the first max_files are considered, the rest refused.
            for p in plist[max_files:]:
                label = _display_name(Path(p).name)
                rejected.append((label, ("too-many-files",)))
                self._reject_row(label, None, ("too-many-files",))
            plist = plist[:max_files]
        total = 0
        for raw in plist:
            p = Path(raw)
            reasons: list[str] = []
            try:
                name: str | None = check_file_name(p.name)
            except ValidationError:
                name = None
                reasons.append("invalid-name")
            try:
                st: os.stat_result | None = os.lstat(p)
            except OSError:
                st = None
                reasons.append("not-found")
            regular = st is not None and stat.S_ISREG(st.st_mode)
            if st is not None and not regular:
                reasons.append("not-a-regular-file")
            size = st.st_size if st is not None and regular else 0
            if size > max_size:
                reasons.append("file-too-large")
            if name is not None and not file_type_allowed(name, "", accept):
                reasons.append("file-invalid-type")
            if not reasons and total + size > self.max_total:
                reasons.append("total-too-large")
            if reasons or name is None:
                label = name or _display_name(p.name)
                rejected.append((label, tuple(reasons)))
                self._reject_row(label, size, reasons)
                continue
            try:
                fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                with os.fdopen(fd, "rb") as fh:
                    if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                        raise OSError("not a regular file")
                    data = fh.read(max_size + 1)
            except OSError:
                # replaced by a link/special file after the check, or unreadable
                rejected.append((name, ("unreadable",)))
                self._reject_row(name, size, ("unreadable",))
                continue
            if len(data) > max_size:
                rejected.append((name, ("file-too-large",)))
                self._reject_row(name, len(data), ("file-too-large",))
                continue
            total += len(data)
            mime = _MIME.guess_type(name.lower(), strict=False)[0] or "application/octet-stream"
            done.append(UploadedFile(name, len(data), mime, data, str(p)))
            self._rows.append([name, _human(len(data)), "received"])
        self._set_rows()
        self._finish(done, rejected)
        return done

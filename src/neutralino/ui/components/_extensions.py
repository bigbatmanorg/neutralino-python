"""Extension components (P04.06): domain validation, typed events, commands.

The generated classes declare the contracts; these subclasses add what the
generic prop kinds cannot express:

* ``Carousel`` - slide index bounded by the slides that exist;
* ``Dropzone``/``DropzoneFullScreen`` - every dropped file is re-validated in
  Python (count, size, MIME/extension allowlist, safe name); content is pulled
  from the page in bounded chunks on demand (:meth:`DroppedFile.read`), never
  as a local path the page could choose;
* ``EmojiPicker``/``EmojiPickerInput``/``EmojiPickerPopover`` - picks and
  values are checked against the bundled emoji data (``_data/ui/emoji.json``);
* ``Lightbox`` - slide data allowlist and safe sources, index bounds;
* ``Spotlight`` - typed actions, hotkeys, trigger validation;
* ``DragDropList`` - typed items, reorder accepted only as a one-item move of
  the current keys.
"""

from __future__ import annotations

import base64
import functools
import json
import mimetypes
import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from importlib.resources import files
from typing import TYPE_CHECKING, Any, cast

from ...errors import RpcError, ValidationError
from .._behaviours import Pending, normalize_bindings, run_on_window
from .._component import TREE_LOCK, Component, PropSpec
from .._events import DropEvent, EmojiEvent, Event, ReorderEvent, SpotlightActionEvent
from ._generated import Carousel as _Carousel
from ._generated import DragDropList as _DragDropList
from ._generated import Dropzone as _Dropzone
from ._generated import DropzoneFullScreen as _DropzoneFullScreen
from ._generated import EmojiPicker as _EmojiPicker
from ._generated import EmojiPickerInput as _EmojiPickerInput
from ._generated import EmojiPickerPopover as _EmojiPickerPopover
from ._generated import Lightbox as _Lightbox
from ._generated import Spotlight as _Spotlight

if TYPE_CHECKING:
    from .._session import WindowSession

__all__ = [
    "DEFAULT_MAX_FILES",
    "DEFAULT_MAX_SIZE",
    "Carousel",
    "DragDropList",
    "DropEvent",
    "DroppedFile",
    "Dropzone",
    "DropzoneFullScreen",
    "EmojiEvent",
    "EmojiPicker",
    "EmojiPickerInput",
    "EmojiPickerPopover",
    "Lightbox",
    "RejectedFile",
    "ReorderEvent",
    "Spotlight",
    "SpotlightActionEvent",
    "check_file_name",
    "emoji_char",
    "file_type_allowed",
]


def _str(v: Any, path: str, *, max_len: int, required: bool = True) -> str | None:
    if v is None and not required:
        return None
    if not isinstance(v, str):
        raise ValidationError(f"{path}: expected str")
    if len(v) > max_len:
        raise ValidationError(f"{path}: longer than {max_len} characters")
    return v


def _records(value: Any, path: str, max_items: int) -> list[Mapping[str, Any]]:
    if isinstance(value, (str, Mapping)) or not isinstance(value, Sequence):
        raise ValidationError(f"{path}: expected a list of mappings")
    items = list(cast("Sequence[Any]", value))
    if len(items) > max_items:
        raise ValidationError(f"{path}: more than {max_items} items")
    for i, it in enumerate(items):
        if not isinstance(it, Mapping):
            raise ValidationError(f"{path}[{i}]: expected a mapping")
    return cast("list[Mapping[str, Any]]", items)


def _keys(m: Mapping[str, Any], allowed: set[str], path: str) -> None:
    extra = set(m) - allowed
    if extra:
        raise ValidationError(f"{path}: unknown keys {sorted(extra)} (allowed: {sorted(allowed)})")


# ===================================================================== Carousel
class Carousel(_Carousel):
    __doc__ = _Carousel.__doc__

    @property
    def count(self) -> int:
        """Number of slides (CarouselSlide children)."""
        return len(self.children)

    def _check_client_value(self, value: Any) -> None:
        super()._check_client_value(value)
        n = self.count
        if not isinstance(value, int) or not 0 <= value < max(n, 1):
            raise ValidationError(
                f"Carousel.slide_change: {value!r} is not a slide index (0..{n - 1})"
            )

    def _step(self, delta: int) -> None:
        n = self.count
        if n == 0:
            return
        cur = self.slide
        i = (0 if not isinstance(cur, int) else cur) + delta
        i = i % n if self.loop is True else min(max(i, 0), n - 1)
        self.slide = i

    def next(self) -> None:
        """Scroll to the next slide (wraps around when ``loop``)."""
        self._step(1)

    def previous(self) -> None:
        """Scroll to the previous slide (wraps around when ``loop``)."""
        self._step(-1)


# ===================================================================== Dropzone
#: Default and hard limits of dropped files.
DEFAULT_MAX_SIZE = 10 * 1024 * 1024
DEFAULT_MAX_FILES = 10
_MAX_REPORTED = 200
_CHUNK = 512 * 1024
_TOKEN_RE = re.compile(r"^f[0-9a-z]{1,24}$")
_PAGE_CODES = frozenset({"file-too-large", "file-too-small", "file-invalid-type", "too-many-files"})
_WIN_RESERVED = re.compile(r"^(con|prn|aux|nul|com[0-9]|lpt[0-9])(\..*)?$", re.IGNORECASE)
_BIDI = frozenset("‪‫‬‭‮⁦⁧⁨⁩‎‏")
# Deterministic MIME table (the built-in one, not the machine's /etc/mime.types).
_MIME = mimetypes.MimeTypes(filenames=())
_ACCEPT_RE = re.compile(
    r"^(\.[a-z0-9][a-z0-9_+\-]{0,31}|[a-z0-9][a-z0-9.+\-]{0,63}/(\*|[a-z0-9][a-z0-9.+\-]{0,126}))$"
)


def check_file_name(name: Any) -> str:
    """Return ``name`` (NFC) if it is a safe plain file name, else raise.

    Refused: empty or longer than 255 UTF-8 bytes, path separators (``/``,
    ``\\``), ``.``/``..``, NUL, control and bidi-override characters,
    trailing dots/spaces and Windows device names (``CON``, ``NUL``, ...).
    """
    if not isinstance(name, str):
        raise ValidationError("file name must be a string")
    n = unicodedata.normalize("NFC", name)
    if not n or len(n.encode("utf-8")) > 255:
        raise ValidationError("file name is empty or longer than 255 bytes")
    if "/" in n or "\\" in n:
        raise ValidationError("file name contains a path separator")
    if n in (".", ".."):
        raise ValidationError("file name is '.' or '..'")
    for ch in n:
        if unicodedata.category(ch) in ("Cc", "Cs") or ch in _BIDI:
            raise ValidationError("file name contains control characters")
    if n != n.rstrip(". ") or n != n.lstrip(" "):
        raise ValidationError("file name starts with a space or ends with a dot or space")
    if _WIN_RESERVED.fullmatch(n):
        raise ValidationError("file name is a reserved device name")
    return n


def _display_name(name: Any) -> str:
    """A harmless label for a rejected name (never used as a path)."""
    if not isinstance(name, str):
        return "(invalid name)"
    s = name.replace("\\", "/").rsplit("/", 1)[-1]
    s = "".join("�" if unicodedata.category(c) in ("Cc", "Cs") or c in _BIDI else c for c in s)
    return (s[:120] or "(invalid name)").strip() or "(invalid name)"


def _normalize_accept(value: Any) -> list[str]:
    if isinstance(value, str) or not isinstance(value, Sequence):
        raise ValidationError("accept: expected a list like ['image/*', '.csv']")
    out: list[str] = []
    for i, v in enumerate(cast("Sequence[Any]", value)):
        if not isinstance(v, str):
            raise ValidationError(f"accept[{i}]: expected str")
        e = v.strip().lower()
        if not _ACCEPT_RE.fullmatch(e):
            raise ValidationError(
                f"accept[{i}]: {v!r} is not a MIME type ('image/png'), wildcard ('image/*') "
                "or extension ('.csv')"
            )
        if e not in out:
            out.append(e)
    return out


def _mime_match(mime: str, entry: str) -> bool:
    if entry.endswith("/*"):
        return mime.startswith(entry[:-1])
    return mime == entry


def file_type_allowed(name: str, declared_type: str, accept: Sequence[str]) -> bool:
    """Whether a file passes the ``accept`` allowlist.

    The type is derived from the file name's extension (Python's built-in
    table); for MIME entries the extension's type must match and a type the
    page declared, if any, must match too. Extension entries match by
    extension. An empty allowlist accepts any type.
    """
    if not accept:
        return True
    lower = name.lower()
    ext = "." + lower.rsplit(".", 1)[1] if "." in lower else ""
    guessed = _MIME.guess_type(lower, strict=False)[0] or ""
    declared = declared_type.strip().lower()
    for entry in accept:
        if entry.startswith("."):
            if ext == entry:
                return True
        elif (
            guessed
            and _mime_match(guessed, entry)
            and (not declared or _mime_match(declared, entry))
        ):
            return True
    return False


@dataclass(frozen=True)
class RejectedFile:
    """A file the page or Python refused: ``name`` is a display label only."""

    name: str
    size: int | None
    reasons: tuple[str, ...]


@dataclass(eq=False)
class DroppedFile:
    """An accepted file: validated safe ``name``, ``size`` in bytes, ``mime``
    derived from the extension and the page's ``declared_type``.

    The content stays in the page until :meth:`read` pulls it (bounded,
    chunked); there is no local path. The page keeps the last 64 files of a
    dropzone while it is mounted; :meth:`release` frees one earlier.
    """

    name: str
    size: int
    mime: str
    declared_type: str
    token: str
    _source: Component = field(repr=False)
    _limit: int = field(repr=False, default=DEFAULT_MAX_SIZE)

    def _session(self) -> WindowSession:
        w = self._source._window  # pyright: ignore[reportPrivateUsage]
        if w is None or not w.live:
            raise RpcError("DISCONNECTED", "the dropzone is not shown in a mounted window")
        return w

    def read(self) -> Pending[bytes]:
        """Content (``await`` it, or ``.result(timeout)`` in sync callbacks).

        Pulled in chunks of at most 512 KiB; fails if the page returns more
        or less than the validated size, or no longer has the file.
        """
        w = self._session()
        return run_on_window(w, "DroppedFile.read", lambda: self._read(w))

    async def _read(self, w: WindowSession) -> bytes:
        if self.size > self._limit:
            raise ValidationError(f"{self.name}: larger than the dropzone limit")
        out = bytearray()
        while len(out) < self.size:
            want = min(_CHUNK, self.size - len(out))
            r = await w.command(
                self._source,
                "custom",
                {"name": "read", "data": {"token": self.token, "offset": len(out), "length": want}},
            )
            if not isinstance(r, Mapping) or not isinstance(
                cast("Mapping[str, Any]", r).get("data"), str
            ):
                raise RpcError("PROTOCOL_ERROR", f"{self.name}: the page sent no data")
            m = cast("Mapping[str, Any]", r)
            if m.get("size") != self.size:
                raise ValidationError(f"{self.name}: the file changed size in the page")
            raw = cast("str", m["data"])
            if len(raw) > (want + 2) // 3 * 4:
                raise ValidationError(f"{self.name}: the page sent more than requested")
            try:
                chunk = base64.b64decode(raw, validate=True)
            except ValueError:
                raise ValidationError(f"{self.name}: invalid chunk encoding") from None
            if len(chunk) != want:
                raise ValidationError(f"{self.name}: short or oversized chunk from the page")
            out += chunk
        return bytes(out)

    def text(self, encoding: str = "utf-8") -> Pending[str]:
        """Content decoded as text (strict decoding)."""
        w = self._session()

        async def run() -> str:
            return (await self._read(w)).decode(encoding)

        return run_on_window(w, "DroppedFile.text", run)

    def release(self) -> None:
        """Let the page forget the file (later reads fail)."""
        self._source._command("custom", {"name": "release", "data": {"tokens": [self.token]}})  # pyright: ignore[reportPrivateUsage]


def _int(v: Any, path: str, lo: int = 0, hi: int = 2**53 - 1) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValidationError(f"{path}: expected an integer {lo}..{hi}")
    return v


class _DropzoneLogic(Component):
    """Validation and commands shared by Dropzone and DropzoneFullScreen."""

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "accept":
            value = _normalize_accept(value)
        return super()._convert(name, value, spec)

    def _limits(self) -> tuple[list[str], int, int]:
        with TREE_LOCK:
            accept = cast("list[str]", self._props.get("accept") or [])
            size = self._props.get("max_size")
            count = self._props.get("max_files")
            multiple = self._props.get("multiple")
        max_size = size if isinstance(size, int) else DEFAULT_MAX_SIZE
        max_files = count if isinstance(count, int) else DEFAULT_MAX_FILES
        if multiple is False:
            max_files = 1
        return accept, max_size, max_files

    def open_picker(self) -> None:
        """Open the page's file chooser (as a click on the dropzone does)."""
        self._command("custom", {"name": "open", "data": None})

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name != "drop":
            return super()._on_client_event(name, payload)
        _keys(payload, {"value"}, f"{self.TYPE}.drop")
        v = payload.get("value")
        if not isinstance(v, Mapping):
            raise ValidationError(f"{self.TYPE}.drop: expected {{files, rejected}}")
        m = cast("Mapping[str, Any]", v)
        _keys(m, {"files", "rejected"}, f"{self.TYPE}.drop")
        raw_files = _records(m.get("files", []), "drop.files", _MAX_REPORTED)
        raw_rej = _records(m.get("rejected", []), "drop.rejected", _MAX_REPORTED)
        accept, max_size, max_files = self._limits()
        files: list[DroppedFile] = []
        rejected: list[RejectedFile] = []
        tokens: set[str] = set()
        for i, f in enumerate(raw_files):
            p = f"drop.files[{i}]"
            _keys(f, {"token", "name", "size", "type"}, p)
            token = f.get("token")
            if not isinstance(token, str) or not _TOKEN_RE.fullmatch(token) or token in tokens:
                raise ValidationError(f"{p}.token: invalid")
            tokens.add(token)
            size = _int(f.get("size"), f"{p}.size")
            declared = cast("str", _str(f.get("type", ""), f"{p}.type", max_len=255))
            reasons: list[str] = []
            try:
                safe = check_file_name(f.get("name"))
            except ValidationError:
                safe = None
                reasons.append("invalid-name")
            if size > max_size:
                reasons.append("file-too-large")
            if safe is not None and not file_type_allowed(safe, declared, accept):
                reasons.append("file-invalid-type")
            if reasons or safe is None:
                rejected.append(RejectedFile(_display_name(f.get("name")), size, tuple(reasons)))
                continue
            mime = _MIME.guess_type(safe.lower(), strict=False)[0] or "application/octet-stream"
            files.append(DroppedFile(safe, size, mime, declared, token, self, max_size))
        if len(files) > max_files:
            # Like the page (react-dropzone 20): the first max_files are kept,
            # the rest are refused as too-many-files.
            rejected = [
                *rejected,
                *(RejectedFile(f.name, f.size, ("too-many-files",)) for f in files[max_files:]),
            ]
            files = files[:max_files]
        for i, r in enumerate(raw_rej):
            p = f"drop.rejected[{i}]"
            _keys(r, {"name", "size", "type", "codes"}, p)
            size = r.get("size")
            codes_raw = r.get("codes", [])
            if isinstance(codes_raw, str) or not isinstance(codes_raw, Sequence):
                raise ValidationError(f"{p}.codes: expected a list")
            codes = tuple(
                c if c in _PAGE_CODES else "rejected" for c in cast("Sequence[Any]", codes_raw)[:8]
            )
            rejected.append(
                RejectedFile(
                    _display_name(r.get("name")),
                    size
                    if isinstance(size, int) and not isinstance(size, bool) and size >= 0
                    else None,
                    codes or ("rejected",),
                )
            )
        summary: dict[str, Any] = {
            "files": [{"name": f.name, "size": f.size, "mime": f.mime} for f in files],
            "rejected": [
                {"name": r.name, "size": r.size, "reasons": list(r.reasons)} for r in rejected
            ],
        }
        if not files and tokens:
            self._command("custom", {"name": "release", "data": {"tokens": sorted(tokens)}})
        elif len(files) < len(tokens):
            gone = sorted(tokens - {f.token for f in files})
            self._command("custom", {"name": "release", "data": {"tokens": gone}})
        return DropEvent(
            name=name, sender=self, payload={"value": summary}, files=files, rejected=rejected
        )


class Dropzone(_DropzoneLogic, _Dropzone):
    __doc__ = _Dropzone.__doc__


class DropzoneFullScreen(_DropzoneLogic, _DropzoneFullScreen):
    __doc__ = _DropzoneFullScreen.__doc__


# ======================================================================== Emoji
@functools.cache
def _emoji_data() -> tuple[dict[str, tuple[str, ...]], frozenset[str]]:
    raw = json.loads((files("neutralino") / "_data/ui/emoji.json").read_text("utf-8"))
    emojis = {k: tuple(v) for k, v in raw["emojis"].items()}
    return emojis, frozenset(raw["categories"])


def emoji_char(emoji_id: str) -> str:
    """The character of a bundled emoji id (default skin tone)."""
    emojis, _ = _emoji_data()
    if emoji_id not in emojis:
        raise ValidationError(f"unknown emoji id {emoji_id!r}")
    return emojis[emoji_id][0]


def _emoji_id(v: Any, path: str) -> str:
    emojis, _ = _emoji_data()
    if not isinstance(v, str) or v not in emojis:
        raise ValidationError(f"{path}: {v!r} is not a known emoji id")
    return v


class _EmojiLogic(Component):
    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "recent" and isinstance(value, Sequence) and not isinstance(value, str):
            for i, e in enumerate(cast("Sequence[Any]", value)):
                _emoji_id(e, f"{self.TYPE}.recent[{i}]")
        elif name == "categories" and isinstance(value, Sequence) and not isinstance(value, str):
            _, cats = _emoji_data()
            bad = [c for c in cast("Sequence[Any]", value) if c not in cats]
            if bad:
                raise ValidationError(f"{self.TYPE}.categories: unknown {bad}; use {sorted(cats)}")
        return super()._convert(name, value, spec)

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name != "select":
            return super()._on_client_event(name, payload)
        _keys(payload, {"value"}, f"{self.TYPE}.select")
        v = payload.get("value")
        if not isinstance(v, Mapping):
            raise ValidationError(f"{self.TYPE}.select: expected {{id, emoji, name}}")
        m = cast("Mapping[str, Any]", v)
        _keys(m, {"id", "emoji", "name"}, f"{self.TYPE}.select")
        eid = _emoji_id(m.get("id"), f"{self.TYPE}.select.id")
        ch = m.get("emoji")
        if ch not in _emoji_data()[0][eid]:
            raise ValidationError(f"{self.TYPE}.select: {ch!r} is not a form of {eid!r}")
        nm = cast("str", _str(m.get("name", ""), f"{self.TYPE}.select.name", max_len=200))
        return EmojiEvent(
            name=name,
            sender=self,
            payload={"value": {"id": eid, "emoji": ch, "name": nm}},
            id=eid,
            emoji=cast("str", ch),
            emoji_name=nm,
        )


class EmojiPicker(_EmojiLogic, _EmojiPicker):
    __doc__ = _EmojiPicker.__doc__


class EmojiPickerPopover(_EmojiLogic, _EmojiPickerPopover):
    __doc__ = _EmojiPickerPopover.__doc__


class EmojiPickerInput(_EmojiPickerInput):
    __doc__ = _EmojiPickerInput.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "value" and value is not None:
            _emoji_id(value, "EmojiPickerInput.value")
        return super()._convert(name, value, spec)

    def _check_client_value(self, value: Any) -> None:
        if value is not None:
            _emoji_id(value, "EmojiPickerInput.change")
        super()._check_client_value(value)

    @property
    def emoji(self) -> str | None:
        """Character of the current value (None when empty)."""
        v = self.value
        return emoji_char(v) if isinstance(v, str) else None


# ===================================================================== Lightbox
_SAFE_SRC = re.compile(
    r"^(?:(?i:https?)://[^\s<>\"'`\\]{1,2000}|/?(?!/)[A-Za-z0-9_\-./~%+]{1,1000})$"
)


def safe_src(v: Any, path: str) -> str:
    """App-relative asset path ('custom/files/a.png') or an http(s) URL."""
    s = cast("str", _str(v, path, max_len=2000))
    if not _SAFE_SRC.fullmatch(s) or (
        "://" not in s and any(seg in ("..", ".") for seg in s.split("/"))
    ):
        raise ValidationError(f"{path}: only app asset paths or http(s) URLs are allowed")
    return s


_SLIDE_KEYS = {"type", "src", "alt", "caption", "thumb_src", "poster", "label"}


class Lightbox(_Lightbox):
    __doc__ = _Lightbox.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "slides":
            out: list[dict[str, Any]] = []
            for i, s in enumerate(_records(value, "Lightbox.slides", 1000)):
                p = f"Lightbox.slides[{i}]"
                _keys(s, _SLIDE_KEYS, p)
                kind = s.get("type", "image")
                if kind not in ("image", "video"):
                    raise ValidationError(f"{p}.type: 'image' or 'video'")
                d: dict[str, Any] = {"type": kind, "src": safe_src(s.get("src"), f"{p}.src")}
                for k in ("thumb_src", "poster"):
                    if s.get(k) is not None:
                        d[k] = safe_src(s[k], f"{p}.{k}")
                for k in ("alt", "caption", "label"):
                    if s.get(k) is not None:
                        d[k] = _str(s[k], f"{p}.{k}", max_len=2000)
                out.append(d)
            value = out
        return super()._convert(name, value, spec)

    @property
    def count(self) -> int:
        s = self.slides
        return len(s) if isinstance(s, Sequence) else 0

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name == "index_change":
            v = payload.get("value")
            if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v < max(self.count, 1):
                raise ValidationError(f"Lightbox.index_change: {v!r} is not a slide index")
        return super()._on_client_event(name, payload)

    def show(self, index: int = 0) -> None:
        """Open at ``index``."""
        i: Any = index
        if isinstance(i, bool) or not isinstance(i, int) or not 0 <= i < max(self.count, 1):
            raise ValidationError(f"Lightbox.show: {index!r} is not a slide index")
        self.update(index=index, opened=True)

    def next(self) -> None:
        n = self.count
        if n:
            cur = self.index if isinstance(self.index, int) else 0
            self.index = (cur + 1) % n if self.loop is True else min(cur + 1, n - 1)

    def previous(self) -> None:
        n = self.count
        if n:
            cur = self.index if isinstance(self.index, int) else 0
            self.index = (cur - 1) % n if self.loop is True else max(cur - 1, 0)


# ==================================================================== Spotlight
_ACTION_ID = re.compile(r"^[A-Za-z0-9_.:\-/#@+]{1,200}$")
_ACTION_KEYS = {"id", "label", "description", "group", "keywords", "icon", "disabled", "hotkey"}


class Spotlight(_Spotlight):
    __doc__ = _Spotlight.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "shortcut":
            value = normalize_bindings(value)
        elif name == "actions":
            out: list[dict[str, Any]] = []
            seen: set[str] = set()
            for i, a in enumerate(_records(value, "Spotlight.actions", 1000)):
                p = f"Spotlight.actions[{i}]"
                _keys(a, _ACTION_KEYS, p)
                aid = a.get("id")
                if not isinstance(aid, str) or not _ACTION_ID.fullmatch(aid):
                    raise ValidationError(f"{p}.id: 1-200 characters of [A-Za-z0-9_.:-/#@+]")
                if aid in seen:
                    raise ValidationError(f"{p}.id: duplicate {aid!r}")
                seen.add(aid)
                d: dict[str, Any] = {
                    "id": aid,
                    "label": _str(a.get("label"), f"{p}.label", max_len=500),
                }
                for k, n in (("description", 1000), ("group", 200), ("icon", 64), ("hotkey", 40)):
                    if a.get(k) is not None:
                        d[k] = _str(a[k], f"{p}.{k}", max_len=n)
                if a.get("keywords") is not None:
                    kw = a["keywords"]
                    if isinstance(kw, str) or not isinstance(kw, Sequence):
                        raise ValidationError(f"{p}.keywords: expected a list of str")
                    kws = list(cast("Sequence[Any]", kw))
                    if len(kws) > 50:
                        raise ValidationError(f"{p}.keywords: more than 50")
                    d["keywords"] = [_str(k, f"{p}.keywords", max_len=100) for k in kws]
                if a.get("disabled") is not None:
                    if not isinstance(a["disabled"], bool):
                        raise ValidationError(f"{p}.disabled: expected bool")
                    d["disabled"] = a["disabled"]
                out.append(d)
            value = out
        return super()._convert(name, value, spec)

    def toggle(self) -> None:
        self.opened = self.opened is not True

    def action(self, action_id: str) -> dict[str, Any] | None:
        """The current action with this id (None if absent)."""
        acts = self.actions
        if isinstance(acts, Sequence):
            for a in cast("Sequence[Mapping[str, Any]]", acts):
                if a.get("id") == action_id:
                    return dict(a)
        return None

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name == "action":
            ev = cast("Event", super()._on_client_event(name, payload))  # typed string payload
            aid = cast("str", ev.payload["value"])
            item = self.action(aid)
            if item is None or item.get("disabled") is True:
                raise ValidationError(f"Spotlight.action: {aid!r} is not an enabled action")
            return SpotlightActionEvent(
                name=name, sender=self, payload=ev.payload, action=aid, item=item
            )
        return super()._on_client_event(name, payload)


# ================================================================= DragDropList
_ITEM_KEY = re.compile(r"^[A-Za-z0-9_.:\-/#@+]{1,200}$")
_ITEM_KEYS = {"key", "label", "description", "icon", "disabled", "cells"}


def _single_move(old: list[str], new: list[str]) -> tuple[str, int, int] | None:
    """(key, from, to) when ``new`` is ``old`` with one item moved (linear time)."""
    if len(old) != len(new) or set(old) != set(new) or old == new:
        return None
    a = next(i for i in range(len(old)) if old[i] != new[i])
    b = next(i for i in range(len(old) - 1, -1, -1) if old[i] != new[i])
    if new[b] == old[a] and new[a:b] == old[a + 1 : b + 1]:
        return old[a], a, b  # moved down
    if new[a] == old[b] and new[a + 1 : b + 1] == old[a:b]:
        return old[b], b, a  # moved up
    return None


class DragDropList(_DragDropList):
    __doc__ = _DragDropList.__doc__

    def _convert(self, name: str, value: Any, spec: PropSpec | None = None) -> Any:
        if name == "items":
            out: list[dict[str, Any]] = []
            seen: set[str] = set()
            for i, it in enumerate(_records(value, "DragDropList.items", 1000)):
                p = f"DragDropList.items[{i}]"
                _keys(it, _ITEM_KEYS, p)
                key = it.get("key")
                if not isinstance(key, str) or not _ITEM_KEY.fullmatch(key):
                    raise ValidationError(f"{p}.key: 1-200 characters of [A-Za-z0-9_.:-/#@+]")
                if key in seen:
                    raise ValidationError(f"{p}.key: duplicate {key!r}")
                seen.add(key)
                d: dict[str, Any] = {
                    "key": key,
                    "label": _str(it.get("label"), f"{p}.label", max_len=500),
                }
                for k, n in (("description", 2000), ("icon", 64)):
                    if it.get(k) is not None:
                        d[k] = _str(it[k], f"{p}.{k}", max_len=n)
                if it.get("disabled") is not None:
                    if not isinstance(it["disabled"], bool):
                        raise ValidationError(f"{p}.disabled: expected bool")
                    d["disabled"] = it["disabled"]
                if it.get("cells") is not None:
                    cells = it["cells"]
                    if isinstance(cells, str) or not isinstance(cells, Sequence):
                        raise ValidationError(f"{p}.cells: expected a list of str")
                    cl = list(cast("Sequence[Any]", cells))
                    if len(cl) > 20:
                        raise ValidationError(f"{p}.cells: more than 20")
                    d["cells"] = [_str(c, f"{p}.cells", max_len=1000) for c in cl]
                out.append(d)
            value = out
        return super()._convert(name, value, spec)

    def _items(self) -> list[dict[str, Any]]:
        with TREE_LOCK:
            v = self._props.get("items")
        return [dict(x) for x in cast("list[dict[str, Any]]", v or [])]

    @property
    def keys(self) -> list[str]:
        """Item keys in their current order."""
        return [cast("str", x["key"]) for x in self._items()]

    def move(self, key: str, index: int) -> None:
        """Move the item ``key`` to ``index`` (the page follows)."""
        items = self._items()
        pos = next((i for i, x in enumerate(items) if x["key"] == key), None)
        if pos is None:
            raise ValidationError(f"DragDropList.move: no item {key!r}")
        ix: Any = index
        if isinstance(ix, bool) or not isinstance(ix, int) or not 0 <= ix < len(items):
            raise ValidationError(f"DragDropList.move: index {index!r} out of range")
        it = items.pop(pos)
        items.insert(index, it)
        self.items = items

    def _resend(self) -> None:
        with TREE_LOCK:
            w = self._window
            if w is not None and "items" in self._props:
                w.queue_set(self, {"items": self._props["items"]})

    def _on_client_event(self, name: str, payload: Mapping[str, Any]) -> Any:
        if name != "reorder":
            return super()._on_client_event(name, payload)
        ev = cast("Event", super()._on_client_event(name, payload))  # typed string_list
        new = list(cast("list[str]", ev.payload["value"]))
        items = self._items()
        old = [cast("str", x["key"]) for x in items]
        mv = _single_move(old, new)
        if (
            self.disabled is True
            or mv is None
            or any(x.get("disabled") is True and x["key"] == mv[0] for x in items)
        ):
            self._resend()  # put the page back to Python's order
            raise ValidationError("DragDropList.reorder: not a one-item move of the current keys")
        key, i, j = mv
        by = {x["key"]: x for x in items}
        self._commit_from_client("items", [by[k] for k in new])
        return ReorderEvent(
            name=name,
            sender=self,
            payload={"value": new},
            order=new,
            previous=old,
            key=key,
            from_index=i,
            to_index=j,
        )

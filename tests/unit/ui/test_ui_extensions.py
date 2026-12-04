"""Extensions family (P04.06) and interaction blocks (P04.07): Python-side
validation of names, types, drop payloads, chunked reads, emoji picks,
lightbox slides, spotlight actions, drag-drop reorders and native paths."""

from __future__ import annotations

import base64
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError, ValidationError
from neutralino.ui.components._extensions import (
    _CHUNK,  # pyright: ignore[reportPrivateUsage]
    _display_name,  # pyright: ignore[reportPrivateUsage]
    _normalize_accept,  # pyright: ignore[reportPrivateUsage]
    _single_move,  # pyright: ignore[reportPrivateUsage]
    safe_src,
)

# ------------------------------------------------------------------ helpers


def _calls(monkeypatch: pytest.MonkeyPatch, comp: ui.Component) -> list[tuple[str, Any]]:
    calls: list[tuple[str, Any]] = []
    monkeypatch.setattr(comp, "_command", lambda c, a=None: calls.append((c, a)))
    return calls


def _event(comp: ui.Component, name: str, payload: Mapping[str, Any]) -> Any:
    return comp._on_client_event(name, payload)  # pyright: ignore[reportPrivateUsage]


def _meta(token: str, name: str, size: int = 3, typ: str = "") -> dict[str, Any]:
    return {"token": token, "name": name, "size": size, "type": typ}


def _drop(files: list[dict[str, Any]], rejected: list[dict[str, Any]] | None = None) -> Any:
    return {"value": {"files": files, "rejected": rejected or []}}


# ------------------------------------------------------------ file names


@pytest.mark.parametrize(
    "name",
    [
        "",
        ".",
        "..",
        "../../x",
        "..\\..\\x",
        "a/b.txt",
        "/etc/passwd",
        "C:\\x.txt",
        "a\0b.txt",
        "tab\there.txt",
        "new\nline.txt",
        "\x7f.txt",
        "a\u202egnp.txt",
        "a\u2066b.txt",
        "trailing.",
        "trailing ",
        " leading.txt",
        "CON",
        "con.txt",
        "LPT1.csv",
        "nul",
        "x" * 256,
        "\u00e9" * 128,
        5,
        None,
    ],
)
def test_check_file_name_rejects_hostile_names(name: Any) -> None:
    with pytest.raises(ValidationError):
        ui.check_file_name(name)


def test_check_file_name_accepts_plain_names_and_normalizes() -> None:
    assert ui.check_file_name("report 2024.csv") == "report 2024.csv"
    assert ui.check_file_name(".env") == ".env"
    assert ui.check_file_name("x" * 255) == "x" * 255
    assert ui.check_file_name("e\u0301.txt") == "\u00e9.txt"  # NFC
    assert ui.check_file_name("console.txt") == "console.txt"  # not a device name


def test_display_name_is_a_harmless_label() -> None:
    assert _display_name("../../etc/passwd") == "passwd"
    assert _display_name("..\\..\\x.txt") == "x.txt"
    assert _display_name("a\0b") == "a\ufffdb"
    assert _display_name("a\u202eb") == "a\ufffdb"
    assert _display_name(3) == "(invalid name)"
    assert _display_name("") == "(invalid name)"
    assert len(_display_name("y" * 1000)) == 120


# ----------------------------------------------------------- types / accept


def test_accept_normalization() -> None:
    assert _normalize_accept([" Image/PNG ", ".CSV", "image/*", ".csv"]) == [
        "image/png",
        ".csv",
        "image/*",
    ]
    for bad in ("image/png", ["*/*x"], ["png"], [".a b"], [3], ["text/plain;x=1"]):
        with pytest.raises(ValidationError):
            _normalize_accept(bad)
    with ui.detached():
        dz = ui.Dropzone(accept=["IMAGE/*", ".TXT"])
    assert dz.accept == ["image/*", ".txt"]
    with pytest.raises(ValidationError):
        dz.accept = ["exe"]


def test_file_type_allowed() -> None:
    allowed = ui.file_type_allowed
    assert allowed("a.png", "image/png", ["image/png"])
    assert allowed("a.PNG", "", ["image/*"])
    assert allowed("a.csv", "application/vnd.ms-excel", [".csv"])  # extension entry
    assert not allowed("a.exe", "image/png", ["image/*"])  # declared type cannot override
    assert not allowed("a.png", "application/x-msdownload", ["image/*"])  # declared mismatch
    assert not allowed("noext", "image/png", ["image/png"])
    assert not allowed("a.png.exe", "", ["image/*", ".png"])
    assert allowed("anything.bin", "", [])  # empty allowlist: any type


# -------------------------------------------------------------- drop payload


def _dropzone(**kw: Any) -> ui.Dropzone:
    with ui.detached():
        return ui.Dropzone(accept=["image/png", ".csv"], max_size=100, max_files=3, **kw)


def test_drop_accepts_valid_files_and_reports_page_rejections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dz = _dropzone()
    calls = _calls(monkeypatch, dz)
    e = _event(
        dz,
        "drop",
        _drop(
            [_meta("f1", "a.png", 10, "image/png"), _meta("f2", "b.csv", 5, "text/csv")],
            [
                {"name": "x.exe", "size": 2, "type": "", "codes": ["file-invalid-type"]},
                {"name": "../y", "size": None, "type": "", "codes": ["weird-code"]},
            ],
        ),
    )
    assert isinstance(e, ui.DropEvent)
    assert [(f.name, f.size, f.mime, f.token) for f in e.files] == [
        ("a.png", 10, "image/png", "f1"),
        ("b.csv", 5, "text/csv", "f2"),
    ]
    assert e.rejected == [
        ui.RejectedFile("x.exe", 2, ("file-invalid-type",)),
        ui.RejectedFile("y", None, ("rejected",)),
    ]
    assert not hasattr(e.files[0], "path")
    assert e.payload["value"]["files"][0] == {"name": "a.png", "size": 10, "mime": "image/png"}
    assert calls == []  # nothing to release


def test_drop_rechecks_size_type_names_and_releases_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dz = _dropzone()
    calls = _calls(monkeypatch, dz)
    e = _event(
        dz,
        "drop",
        _drop(
            [
                _meta("f1", "big.png", 101, "image/png"),  # oversize
                _meta("f2", "evil.exe", 3, "image/png"),  # wrong type (declared lies)
                _meta("f3", "../../x.csv", 3),  # traversal
                _meta("f4", "a\0b.csv", 3),  # NUL
                _meta("f5", "ctl\x1b.csv", 3),  # control character
                _meta("f6", "ok.csv", 3),
            ]
        ),
    )
    assert [f.name for f in e.files] == ["ok.csv"]
    assert [(r.name, r.reasons) for r in e.rejected] == [
        ("big.png", ("file-too-large",)),
        ("evil.exe", ("file-invalid-type",)),
        ("x.csv", ("invalid-name",)),
        ("a\ufffdb.csv", ("invalid-name",)),
        ("ctl\ufffd.csv", ("invalid-name",)),
    ]
    assert calls == [
        ("custom", {"name": "release", "data": {"tokens": ["f1", "f2", "f3", "f4", "f5"]}})
    ]


def test_drop_too_many_files_keeps_the_first(monkeypatch: pytest.MonkeyPatch) -> None:
    dz = _dropzone()
    calls = _calls(monkeypatch, dz)
    e = _event(dz, "drop", _drop([_meta(f"f{i}", f"{i}.csv") for i in range(5)]))
    assert [f.name for f in e.files] == ["0.csv", "1.csv", "2.csv"]
    assert [(r.name, r.reasons) for r in e.rejected] == [
        ("3.csv", ("too-many-files",)),
        ("4.csv", ("too-many-files",)),
    ]
    assert calls == [("custom", {"name": "release", "data": {"tokens": ["f3", "f4"]}})]
    single = _dropzone(multiple=False)
    _calls(monkeypatch, single)
    e = _event(single, "drop", _drop([_meta("f1", "a.csv"), _meta("f2", "b.csv")]))
    assert [f.name for f in e.files] == ["a.csv"]


@pytest.mark.parametrize(
    "payload",
    [
        {"value": "x"},
        {"value": {"files": [], "extra": 1}},
        {"value": {"files": "nope"}},
        {"value": {"files": []}, "more": 1},
        _drop([{"token": "../x", "name": "a.csv", "size": 1, "type": ""}]),
        _drop([{"token": "F1", "name": "a.csv", "size": 1, "type": ""}]),
        _drop([_meta("f1", "a.csv"), _meta("f1", "b.csv")]),  # duplicate token
        _drop([{"token": "f1", "name": "a.csv", "size": -1, "type": ""}]),
        _drop([{"token": "f1", "name": "a.csv", "size": True, "type": ""}]),
        _drop([{"token": "f1", "name": "a.csv", "size": 1, "type": "", "path": "/etc"}]),
        _drop([{"token": "f1", "name": "a.csv", "size": 1, "type": "x" * 256}]),
        _drop([], [{"name": "a", "size": 1, "type": "", "codes": "file-too-large"}]),
        _drop([], [{"name": "a", "size": 1, "type": "", "codes": [], "path": "/"}]),
        _drop([_meta(f"f{i}", f"{i}.csv") for i in range(201)]),
    ],
)
def test_drop_malformed_payloads_are_refused(
    monkeypatch: pytest.MonkeyPatch, payload: dict[str, Any]
) -> None:
    dz = _dropzone()
    _calls(monkeypatch, dz)
    with pytest.raises(ValidationError):
        _event(dz, "drop", payload)


def test_dropzone_limits_and_commands(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError):
        ui.Dropzone(max_size=64 * 1024 * 1024 + 1)
    with pytest.raises(ValidationError):
        ui.Dropzone(max_files=101)
    with ui.detached():
        dz = ui.Dropzone()
    calls = _calls(monkeypatch, dz)
    dz.open_picker()
    assert calls == [("custom", {"name": "open", "data": None})]
    e = _event(dz, "drop", _drop([_meta(f"f{i}", f"{i}.bin") for i in range(11)]))
    assert len(e.files) == 10  # DEFAULT_MAX_FILES; any type without accept


# ------------------------------------------------------------ chunked reads


class _FakeWindow:
    live = True

    def __init__(self, content: bytes, *, size: int | None = None, mutate: Any = None) -> None:
        self.content = content
        self.size = len(content) if size is None else size
        self.mutate = mutate
        self.requests: list[dict[str, Any]] = []

    async def command(self, comp: Any, name: str, args: dict[str, Any]) -> Any:
        assert name == "custom" and args["name"] == "read"
        d = args["data"]
        self.requests.append(d)
        chunk = self.content[d["offset"] : d["offset"] + d["length"]]
        r: dict[str, Any] = {"size": self.size, "data": base64.b64encode(chunk).decode()}
        return self.mutate(r) if self.mutate else r


def _file(dz: ui.Dropzone, size: int, limit: int = 10 * 1024 * 1024) -> ui.DroppedFile:
    return ui.DroppedFile("a.bin", size, "application/octet-stream", "", "f1", dz, limit)


async def test_dropped_file_read_is_chunked_and_verified() -> None:
    with ui.detached():
        dz = ui.Dropzone()
    data = os.urandom(_CHUNK * 2 + 17)
    w = _FakeWindow(data)
    got = await _file(dz, len(data))._read(w)  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    assert got == data
    assert [(r["offset"], r["length"]) for r in w.requests] == [
        (0, _CHUNK),
        (_CHUNK, _CHUNK),
        (2 * _CHUNK, 17),
    ]
    assert all(r["token"] == "f1" for r in w.requests)

    bad: list[tuple[_FakeWindow, type[Exception], str]] = [
        (_FakeWindow(b"abc", size=4), ValidationError, "changed size"),
        (_FakeWindow(b"abc", mutate=lambda r: {**r, "data": "!!"}), ValidationError, "encoding"),
        (
            _FakeWindow(b"abc", mutate=lambda r: {**r, "data": base64.b64encode(b"ab").decode()}),
            ValidationError,
            "short",
        ),
        (
            _FakeWindow(
                b"abc", mutate=lambda r: {**r, "data": base64.b64encode(b"x" * 9).decode()}
            ),
            ValidationError,
            "more than requested",
        ),
        (_FakeWindow(b"abc", mutate=lambda r: None), RpcError, "no data"),
    ]
    for win, exc, msg in bad:
        with pytest.raises(exc, match=msg):
            await _file(dz, 3)._read(win)  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    with pytest.raises(ValidationError, match="limit"):
        await _file(dz, 11, limit=10)._read(_FakeWindow(b"x" * 11))  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    with pytest.raises(RpcError, match="not shown"):
        _file(dz, 3).read()


# --------------------------------------------------------------------- emoji


def test_emoji_data_and_pick_validation() -> None:
    assert ui.emoji_char("rocket") == "\U0001f680"
    assert ui.emoji_char("+1") == "\U0001f44d"
    with pytest.raises(ValidationError):
        ui.emoji_char("nope")
    with ui.detached():
        p = ui.EmojiPicker(recent=["heart", "+1"], categories=["people", "foods"])
        pop = ui.EmojiPickerPopover()
    with pytest.raises(ValidationError):
        p.recent = ["heart", "<script>"]
    with pytest.raises(ValidationError):
        p.categories = ["weapons"]
    e = _event(p, "select", {"value": {"id": "+1", "emoji": "\U0001f44d\U0001f3fd", "name": "x"}})
    assert isinstance(e, ui.EmojiEvent) and (e.id, e.emoji) == ("+1", "\U0001f44d\U0001f3fd")
    for bad in (
        {"value": {"id": "nope", "emoji": "x", "name": ""}},
        {"value": {"id": "rocket", "emoji": "\U0001f600", "name": ""}},
        {"value": {"id": "rocket", "emoji": "\U0001f680", "name": "", "html": "<b>"}},
        {"value": {"id": "rocket", "emoji": "\U0001f680", "name": "x" * 201}},
        {"value": "rocket"},
    ):
        with pytest.raises(ValidationError):
            _event(pop, "select", bad)


def test_emoji_input_value() -> None:
    with ui.detached():
        inp = ui.EmojiPickerInput(value="tada")
    assert inp.emoji == "\U0001f389"
    inp.value = None
    assert inp.emoji is None
    with pytest.raises(ValidationError):
        inp.value = "\U0001f389"  # a character is not an id
    with pytest.raises(ValidationError):
        inp._check_client_value("nope")  # pyright: ignore[reportPrivateUsage]


# ------------------------------------------------------------------ lightbox


def test_safe_src() -> None:
    for ok in ("gallery/a.png", "/custom/a.png", "https://example.org/a.png?x=1", "a%20b.png"):
        assert safe_src(ok, "src") == ok
    for bad in (
        "javascript:alert(1)",
        "data:image/png;base64,AAAA",
        "file:///etc/passwd",
        "../secret.png",
        "a/../../b.png",
        "./a.png",
        "//evil.example/a.png",
        "a b.png",
        "",
        3,
    ):
        with pytest.raises(ValidationError):
            safe_src(bad, "src")


def test_lightbox_slides_and_index() -> None:
    with ui.detached():
        lb = ui.Lightbox(slides=[{"src": "a.png", "alt": "A"}, {"src": "b.png", "caption": "B"}])
    assert lb.count == 2
    assert lb.slides == [
        {"type": "image", "src": "a.png", "alt": "A"},
        {"type": "image", "src": "b.png", "caption": "B"},
    ]
    for bad in (
        [{"src": "a.png", "onload": "x"}],
        [{"src": "javascript:x"}],
        [{"src": "a.png", "type": "iframe"}],
        [{"src": "a.png", "thumb_src": "../x"}],
    ):
        with pytest.raises(ValidationError):
            lb.slides = bad
    lb.show(1)
    assert lb.opened is True and lb.index == 1
    lb.next()
    assert lb.index == 1  # no loop
    lb.loop = True
    lb.next()
    assert lb.index == 0
    lb.previous()
    assert lb.index == 1
    with pytest.raises(ValidationError):
        lb.show(2)
    for bad in (2, -1, True, "1"):
        with pytest.raises(ValidationError):
            _event(lb, "index_change", {"value": bad})


def test_carousel_slide_bounds() -> None:
    with ui.detached():
        car = ui.Carousel(slide=0)
        with car:
            for _ in range(3):
                ui.CarouselSlide()
    assert car.count == 3
    car.next()
    car.next()
    car.next()
    assert car.slide == 2
    car.loop = True
    car.next()
    assert car.slide == 0
    car.previous()
    assert car.slide == 2
    with pytest.raises(ValidationError):
        car._check_client_value(3)  # pyright: ignore[reportPrivateUsage]


# ----------------------------------------------------------------- spotlight


def test_spotlight_actions_shortcut_and_triggers() -> None:
    with ui.detached():
        sp = ui.Spotlight(
            shortcut=["mod+K"],
            actions=[
                {"id": "home", "label": "Home", "keywords": ["start"]},
                {"id": "off", "label": "Off", "disabled": True},
            ],
        )
    assert sp.action("home") == {"id": "home", "label": "Home", "keywords": ["start"]}
    assert sp.action("nope") is None
    e = _event(sp, "action", {"value": "home"})
    assert isinstance(e, ui.SpotlightActionEvent) and e.action == "home"
    for bad in ("off", "nope", 3):
        with pytest.raises(ValidationError):
            _event(sp, "action", {"value": bad})
    for bad in (
        [{"id": "a b", "label": "x"}],
        [{"id": "a", "label": "x"}, {"id": "a", "label": "y"}],
        [{"id": "a"}],
        [{"id": "a", "label": "x", "onclick": "y"}],
        [{"id": "a", "label": "x", "keywords": "k"}],
        [{"id": "a", "label": "x", "disabled": "yes"}],
    ):
        with pytest.raises(ValidationError):
            sp.actions = bad
    with pytest.raises(ValidationError):
        sp.shortcut = ["mod+notakey+"]
    sp.toggle()
    assert sp.opened is True
    sp.toggle()
    assert sp.opened is False


# ------------------------------------------------------------- drag and drop


def test_single_move() -> None:
    old = ["a", "b", "c", "d"]
    assert _single_move(old, ["b", "c", "a", "d"]) == ("a", 0, 2)
    assert _single_move(old, ["a", "d", "b", "c"]) == ("d", 3, 1)
    for bad in (old, ["d", "c", "b", "a"], ["a", "b", "c"], ["a", "b", "c", "x"]):
        assert _single_move(old, bad) is None
    big = [f"k{i}" for i in range(1000)]
    moved = [*big[1:999], big[0], big[999]]
    assert _single_move(big, moved) == ("k0", 0, 998)


def test_drag_drop_list_items_and_reorder(monkeypatch: pytest.MonkeyPatch) -> None:
    with ui.detached():
        dl = ui.DragDropList(
            items=[
                {"key": "a", "label": "A"},
                {"key": "b", "label": "B", "disabled": True},
                {"key": "c", "label": "C", "cells": ["C", "3"]},
            ]
        )
    assert dl.keys == ["a", "b", "c"]
    e = _event(dl, "reorder", {"value": ["c", "a", "b"]})
    assert isinstance(e, ui.ReorderEvent)
    assert (e.key, e.from_index, e.to_index, e.previous) == ("c", 2, 0, ["a", "b", "c"])
    assert dl.keys == ["c", "a", "b"]
    resent: list[bool] = []
    monkeypatch.setattr(dl, "_resend", lambda: resent.append(True))
    for bad in (["b", "c", "a"], ["b", "a", "c"], ["c", "a", "x"], ["c", "a"]):
        with pytest.raises(ValidationError):
            _event(dl, "reorder", {"value": bad})
    assert dl.keys == ["c", "a", "b"] and len(resent) == 4  # page put back each time
    dl.disabled = True
    with pytest.raises(ValidationError):
        _event(dl, "reorder", {"value": ["a", "c", "b"]})
    dl.move("b", 0)
    assert dl.keys == ["b", "c", "a"]
    for args in (("x", 0), ("a", 3), ("a", True)):
        with pytest.raises(ValidationError):
            dl.move(*args)  # type: ignore[arg-type]
    for bad in (
        [{"key": "a", "label": "A"}, {"key": "a", "label": "B"}],
        [{"key": "a b", "label": "A"}],
        [{"key": "a", "label": "A", "html": "<b>"}],
        [{"key": "a", "label": "A", "cells": ["x"] * 21}],
        [{"key": "a"}],
    ):
        with pytest.raises(ValidationError):
            dl.items = bad


# -------------------------------------------------------------------- blocks


def test_blocks_reject_page_events_and_validate_input() -> None:
    with ui.detached():
        cc = ui.blocks.CardCarousel([{"key": "a", "title": "A"}])
        sl = ui.blocks.SortableList([{"key": "a", "label": "A"}])
        up = ui.blocks.UploadPanel()
    for comp, name in ((cc, "action"), (sl, "reorder"), (up, "upload")):
        assert comp.wire_events() == []
        with pytest.raises(ValidationError):
            _event(comp, name, {"value": None})
    for bad in (
        [],
        [{"key": "a", "title": "A"}, {"key": "a", "title": "B"}],
        [{"key": "a", "title": "A", "image": "javascript:x"}],
        [{"key": "a", "title": "A", "onclick": "x"}],
    ):
        with pytest.raises(ValidationError):
            ui.blocks.CardCarousel(bad)
    with pytest.raises(ValidationError):
        ui.blocks.SortableList([{"key": "a", "label": "A"}], variant="table")
    with pytest.raises(ValidationError):
        ui.blocks.UploadPanel(max_total=0)


def test_upload_panel_add_paths(tmp_path: Path) -> None:
    got: list[ui.blocks.UploadEvent] = []
    with ui.detached():
        up = ui.blocks.UploadPanel(accept=[".csv"], max_size=10, max_files=4, max_total=12)
    up._dispatch = got.append  # type: ignore[method-assign]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    a = tmp_path / "a.csv"
    a.write_bytes(b"1234567")
    b = tmp_path / "b.csv"
    b.write_bytes(b"123456")  # a + b > max_total
    big = tmp_path / "big.csv"
    big.write_bytes(b"x" * 11)
    link = tmp_path / "link.csv"
    link.symlink_to(a)
    done = up.add_paths([a, b, big, link])
    assert [(f.name, f.content, f.path, f.mime) for f in done] == [
        ("a.csv", b"1234567", str(a), "text/csv")
    ]
    assert got[-1].rejected == [
        ("b.csv", ("total-too-large",)),
        ("big.csv", ("file-too-large",)),
        ("link.csv", ("not-a-regular-file",)),
    ]
    (tmp_path / "sub.csv").mkdir()
    txt = tmp_path / "t.txt"
    txt.write_text("x")
    up.add_paths([tmp_path / "sub.csv", txt, tmp_path / "none.csv"])
    assert got[-1].rejected == [
        ("sub.csv", ("not-a-regular-file",)),
        ("t.txt", ("file-invalid-type",)),
        ("none.csv", ("not-found",)),
    ]
    up.add_paths([a, a, a, a, b])
    assert got[-1].rejected[0] == ("b.csv", ("too-many-files",))
    with pytest.raises(ValidationError):
        up.add_paths(str(a))  # type: ignore[arg-type]
    assert len(up.received) == 2  # a, then a again (max_total bounds each batch)

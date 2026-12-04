"""Real-runtime behaviour of the extensions family (P04.06, WebKitGTK).

Carousel (controls, indicators, real arrow/Home keys, Python scroll without
echo), Lightbox (open from Python, real arrow keys and Escape, index from
Python), Notifications host options (position, limit, reset on removal),
Dropzone/DropzoneFullScreen (real File objects dropped through a
DataTransfer; limits, type allowlist and hostile names re-checked in Python;
bounded chunked content reads), emoji pickers (bundled data, typed picks,
value input), Spotlight (Python open, real shortcut, page and Python
filtering, typed action trigger) and DragDropList (real pointer drag, real
keyboard sorting, Python reorder). Every test checks that the page loaded
nothing from outside its origin and logged no error or CSP violation.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import ValidationError
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

# 1x1 PNG
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2a1b7"
    "0b0000000049454e44ae426082"
)


def make_app(
    sandbox: native.Sandbox, runtime_bin: Path, title: str, **kw: Any
) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1000, height=800, runtime=runtime_bin, env=sandbox.env(), **kw
    )
    app.add_js_module(DRIVER)
    return app


async def mount(app: ui.AsyncApplication) -> WindowSession:
    await app.start()
    s = (await app.wait_for_window()).session
    await wait_driver(s)
    await s.drain()
    return s


async def settle(s: WindowSession) -> None:
    await drive(s, "flush")
    await s.drain()
    await asyncio.sleep(0.1)
    await s.drain()


def _xdo(sandbox: native.Sandbox, title: str, *args: str) -> None:
    """Real X input to the app window (private Xvfb)."""
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    win = subprocess.run(
        ["xdotool", "search", "--name", title], env=env, capture_output=True, text=True, check=True
    ).stdout.split()[-1]
    subprocess.run(["xdotool", "windowfocus", "--sync", win], env=env, check=True)
    subprocess.run(["xdotool", *[a.replace("WIN", win) for a in args]], env=env, check=True)


def press(sandbox: native.Sandbox, title: str, *keys: str) -> None:
    for k in keys:
        _xdo(sandbox, title, "key", "--clearmodifiers", k)


async def pointer_drag(
    s: WindowSession,
    sandbox: native.Sandbox,
    title: str,
    start: list[int],
    end: list[int],
    steps: int = 10,
) -> None:
    """Real X pointer: press at ``start``, move in steps, release at ``end``
    (window-relative coordinates). After each phase the page renders two
    frames before the next one, so a busy page never sees the release before
    it handled the press and the moves."""
    x0, y0 = start
    x1, y1 = end
    _xdo(sandbox, title, "mousemove", "--window", "WIN", str(x0), str(y0), "mousedown", "1")
    await drive(s, "frames")
    for i in range(1, steps + 1):
        x = x0 + (x1 - x0) * i // steps
        y = y0 + (y1 - y0) * i // steps
        _xdo(sandbox, title, "mousemove", "--window", "WIN", str(x), str(y))
        await drive(s, "frames")
    _xdo(sandbox, title, "mouseup", "1")


async def clean(s: WindowSession) -> None:
    """No request left the app's origin, no CSP violation, no page error."""
    res = await drive(s, "ext_resources")
    foreign = [u for u in res["urls"] if not u.startswith(res["origin"] + "/")]
    assert not foreign, foreign
    st = await drive(s, "state")
    assert not st["errors"], st["errors"]


async def wait_page(s: WindowSession, op: str, want: dict[str, Any], **params: Any) -> Any:
    last: Any = None

    async def ok() -> bool:
        nonlocal last
        try:
            last = await drive(s, op, **params)
        except Exception:
            return False
        return all(last.get(k) == v for k, v in want.items())

    try:
        await until(ok, timeout=15)
    except TimeoutError:
        raise AssertionError(f"{op}: {last} does not match {want}") from None
    return last


# ------------------------------------------- Carousel, Lightbox, Notifications
async def test_carousel_lightbox_notifications(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "ext carousel lightbox"
    app = make_app(sandbox, runtime_bin, title, asset_roots=[tmp_path])
    srcs = []
    for n in ("a", "b", "c"):
        f = tmp_path / f"{n}.png"
        f.write_bytes(PNG)
        srcs.append(app.add_asset(f, f"gallery/{n}.png"))
    changes: list[Any] = []
    lb_changes: list[Any] = []
    closes: list[bool] = []
    with app.page("/"), ui.Stack() as root:
        car = ui.Carousel(
            slide=0,
            slide_size="100%",
            height=120,
            with_indicators=True,
            on_slide_change=lambda e: changes.append(e.value),
        )
        with car:
            for i in range(4):
                with ui.CarouselSlide():
                    ui.Text(f"Slide {i}")
        lb = ui.Lightbox(
            slides=[
                {"src": src, "alt": f"Image {i}", "caption": f"Caption {i}"}
                for i, src in enumerate(srcs)
            ],
            index=0,
            on_index_change=lambda e: lb_changes.append(e.value),
            on_close=lambda: closes.append(True),
        )
        notes = ui.Notifications(position="top-left", limit=2, auto_close=0)
    s = await mount(app)
    try:
        cid = car.id
        st = await wait_page(s, "ext_carousel", {"indicators": 4, "active": 0}, id=cid)
        assert st["status"] == "Slide 1 of 4"

        # page control -> Python (typed int)
        await drive(
            s,
            "ext_click",
            selector=f'[data-ui-id="{cid}"] .mantine-Carousel-control[data-type="next"]',
        )
        await until(lambda: car.slide == 1 and changes == [1])

        # Python -> page, no echo back
        car.slide = 3
        await wait_page(s, "ext_carousel", {"active": 3}, id=cid)
        await settle(s)
        assert changes == [1]

        # real keyboard: ArrowLeft, then Home
        car.focus()
        await asyncio.sleep(0.2)
        press(sandbox, title, "Left")
        await until(lambda: car.slide == 2 and changes[-1] == 2)
        press(sandbox, title, "Home")
        await until(lambda: car.slide == 0 and changes[-2:] == [2, 0])

        # indicator click
        await drive(
            s, "ext_click", selector=f'[data-ui-id="{cid}"] .mantine-Carousel-indicator', index=2
        )
        await until(lambda: car.slide == 2 and changes == [1, 2, 0, 2])

        # a forged out-of-range commit is rejected in Python
        n = len(changes)
        await drive(s, "ext_emit", id=cid, name="slide_change", payload={"value": 9})
        await settle(s)
        assert car.slide == 2 and len(changes) == n

        # ---- Lightbox: open from Python, real keys, Python index, Escape
        lb.show(0)
        st = await wait_page(s, "ext_lightbox", {"open": True, "counter": "1 / 3"})
        assert all(
            i.startswith("custom/files/gallery/") or "/custom/files/gallery/" in i
            for i in st["images"]
            if i
        )
        await asyncio.sleep(0.3)
        press(sandbox, title, "Right")
        await until(lambda: lb.index == 1 and lb_changes == [1])
        lb.index = 2
        await wait_page(s, "ext_lightbox", {"counter": "3 / 3"})
        await settle(s)
        assert lb_changes == [1]  # no echo
        await drive(s, "ext_emit", id=lb.id, name="index_change", payload={"value": 7})
        await settle(s)
        assert lb.index == 2
        press(sandbox, title, "Escape")
        await wait_page(s, "ext_lightbox", {"open": False})
        await until(lambda: closes == [True])
        assert lb.opened is False

        # ---- Notifications host: position + limit while mounted
        w = app.main_window
        for i in range(3):
            w.notify(f"note {i}", id=f"n{i}")
        await until(lambda: drive(s, "ext_count", selector="[data-ui-notification]"), timeout=5)
        await asyncio.sleep(0.5)
        assert await drive(s, "ext_count", selector="[data-ui-notification]") == 2
        pos = await drive(
            s,
            "ext_attr",
            selector="[data-position] [data-ui-notification]",
            name="data-ui-notification",
        )
        assert pos in ("n0", "n1")
        assert (
            await drive(
                s, "ext_count", selector='[data-position="top-left"] [data-ui-notification]'
            )
            == 2
        )
        w.hide_notification("n0")
        await until(
            lambda: drive(s, "ext_count", selector='[data-ui-notification="n2"]'), timeout=5
        )
        # removing the component restores the default host (bottom-right)
        w.clean_notifications()
        notes.remove()
        await settle(s)
        w.notify("after", id="n9")
        await until(
            lambda: drive(
                s,
                "ext_count",
                selector='[data-position="bottom-right"] [data-ui-notification="n9"]',
            ),
            timeout=5,
        )
        assert root.children  # page intact
        await clean(s)
    finally:
        await app.shutdown()


# --------------------------------------------------------------- Dropzone
async def test_dropzone_limits_types_names_and_chunked_content(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "ext dropzone")
    drops: list[ui.DropEvent] = []
    contents: dict[str, bytes] = {}
    full_drops: list[ui.DropEvent] = []

    async def on_drop(e: ui.DropEvent) -> None:
        drops.append(e)
        for f in e.files:
            if not f.token.startswith("fzz"):  # forged tokens are read by the test itself
                contents[f.name] = await f.read()

    with app.page("/"), ui.Stack():
        dz = ui.Dropzone(
            accept=["image/png", ".csv", "text/plain"],
            max_size=1_200_000,
            max_files=3,
            on_drop=on_drop,
        )
        with dz:
            ui.Text("Drop here")
        fs = ui.DropzoneFullScreen(accept=["image/*"], max_files=2, on_drop=full_drops.append)
        with fs:
            ui.Text("Drop images on the window")
    s = await mount(app)
    try:
        await until(lambda: drive(s, "exists", id=dz.id), timeout=15)

        # accepted: text and a 1 MB binary file read back in bounded chunks
        await drive(
            s,
            "ext_drop",
            id=dz.id,
            files=[
                {"name": "notes.txt", "type": "text/plain", "text": "hello dropzone"},
                {"name": "big.png", "type": "image/png", "size": 1_100_000, "byte": 7},
            ],
        )
        await until(lambda: len(contents) == 2, timeout=20)
        e = drops[-1]
        assert [(f.name, f.size, f.mime) for f in e.files] == [
            ("notes.txt", 14, "text/plain"),
            ("big.png", 1_100_000, "image/png"),
        ]
        assert not e.rejected
        assert contents["notes.txt"] == b"hello dropzone"
        assert contents["big.png"] == bytes([7]) * 1_100_000
        assert all(not hasattr(f, "path") for f in e.files)

        # page-side rejections are reported with their codes (wrong type, oversize)
        await drive(
            s,
            "ext_drop",
            id=dz.id,
            files=[
                {"name": "evil.exe", "type": "application/x-msdownload", "text": "MZ"},
                {"name": "huge.png", "type": "image/png", "size": 1_300_000},
            ],
        )
        await until(lambda: len(drops) == 2)
        e = drops[-1]
        assert not e.files
        assert {(r.name, r.reasons) for r in e.rejected} == {
            ("evil.exe", ("file-invalid-type",)),
            ("huge.png", ("file-too-large",)),
        }

        # too many: the first max_files are kept, the rest are refused
        await drive(
            s,
            "ext_drop",
            id=dz.id,
            files=[{"name": f"{i}.txt", "type": "text/plain", "text": "x"} for i in range(4)],
        )
        await until(lambda: len(drops) == 3)
        assert [f.name for f in drops[-1].files] == ["0.txt", "1.txt", "2.txt"]
        assert [(r.name, r.reasons) for r in drops[-1].rejected] == [("3.txt", ("too-many-files",))]
        await until(lambda: "2.txt" in contents)
        for f in drops[-1].files:
            f.release()

        # hostile names from real File objects: refused in Python
        await drive(
            s,
            "ext_drop",
            id=dz.id,
            files=[
                {"name": "..\\..\\x.txt", "type": "text/plain", "text": "a"},
                {"name": "a‮gnp.txt", "type": "text/plain", "text": "b"},
            ],
        )
        await until(lambda: len(drops) == 4)
        assert not drops[-1].files
        assert [r.reasons for r in drops[-1].rejected] == [("invalid-name",), ("invalid-name",)]
        assert all("\\" not in r.name and "/" not in r.name for r in drops[-1].rejected)

        # a compromised page: Python re-checks size, type, count, names and tokens
        n = len(drops)

        def meta(i: int, name: str, size: int = 3, typ: str = "text/plain") -> dict[str, Any]:
            return {"token": f"fzz{i}", "name": name, "size": size, "type": typ}

        forged = [
            meta(1, "../../etc/passwd"),
            meta(2, "ok\x00.txt"),
            meta(3, "tab\there.txt"),
            meta(4, "big.csv", size=5_000_000),
            meta(5, "image.png", typ="text/html"),  # declared type contradicts the allowlist
            meta(6, "script.js", typ="text/plain"),  # extension not allowed
            meta(7, "CON.txt"),
            meta(8, "fine.csv", typ="text/csv"),
        ]
        await drive(
            s,
            "ext_emit",
            id=dz.id,
            name="drop",
            payload={"value": {"files": forged, "rejected": []}},
        )
        await until(lambda: len(drops) == n + 1)
        e = drops[-1]
        assert [f.name for f in e.files] == ["fine.csv"]
        reasons = {r.name: r.reasons for r in e.rejected}
        assert reasons["passwd"] == ("invalid-name",)
        assert reasons["ok�.txt"] == ("invalid-name",)
        assert reasons["tab�here.txt"] == ("invalid-name",)
        assert reasons["big.csv"] == ("file-too-large",)
        assert reasons["image.png"] == ("file-invalid-type",)
        assert reasons["script.js"] == ("file-invalid-type",)
        assert reasons["CON.txt"] == ("invalid-name",)
        # the page never had "fzz8": reading the forged token fails, nothing is read from disk
        with pytest.raises(Exception, match="no longer available"):
            await e.files[0].read()

        too_many = [meta(10 + i, f"f{i}.csv", typ="text/csv") for i in range(4)]
        await drive(
            s,
            "ext_emit",
            id=dz.id,
            name="drop",
            payload={"value": {"files": too_many, "rejected": []}},
        )
        await until(lambda: len(drops) == n + 2)
        assert [f.name for f in drops[-1].files] == ["f0.csv", "f1.csv", "f2.csv"]
        assert [(r.name, r.reasons) for r in drops[-1].rejected] == [
            ("f3.csv", ("too-many-files",))
        ]
        # malformed payloads are rejected outright (no event)
        for bad in (
            {"value": {"files": [{"token": "../x", "name": "a.txt", "size": 1, "type": ""}]}},
            {"value": {"files": [{"token": "fa", "name": "a.txt", "size": -1, "type": ""}]}},
            {"value": {"files": [], "extra": 1}},
            {"value": "x"},
        ):
            await drive(s, "ext_emit", id=dz.id, name="drop", payload=bad)
        await settle(s)
        assert len(drops) == n + 2

        # a file grown in the page after the drop (size mismatch) is refused
        await drive(
            s, "ext_drop", id=dz.id, files=[{"name": "t.txt", "type": "text/plain", "text": "abc"}]
        )
        await until(lambda: len(drops) == n + 3 and "t.txt" in contents)
        f0 = drops[-1].files[0]
        liar = ui.DroppedFile("t.txt", 2, "text/plain", "text/plain", f0.token, dz)
        with pytest.raises(Exception, match="changed size"):
            await liar.read()

        # open_picker asks the page to open its file chooser (OS dialog not driven)
        await drive(s, "ext_trapFileInput")
        dz.open_picker()
        await until(lambda: drive(s, "ext_fileClicks"), timeout=5)

        # DropzoneFullScreen: dropping on the window, same validation
        await drive(
            s,
            "ext_drop",
            files=[
                {"name": "pic.png", "type": "image/png", "size": 10},
                {"name": "doc.txt", "type": "text/plain", "text": "no"},
            ],
        )
        await until(lambda: full_drops, timeout=10)
        fe = full_drops[-1]
        assert [f.name for f in fe.files] == ["pic.png"]
        assert [(r.name, r.reasons) for r in fe.rejected] == [("doc.txt", ("file-invalid-type",))]
        assert await fe.files[0].read() == bytes([65]) * 10
        await clean(s)
    finally:
        await app.shutdown()


# ------------------------------------------------------------------- Emoji
async def test_emoji_pickers_typed_and_validated(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = make_app(sandbox, runtime_bin, "ext emoji")
    picks: list[ui.EmojiEvent] = []
    pop_picks: list[ui.EmojiEvent] = []
    values: list[Any] = []
    with app.page("/"), ui.Stack():
        picker = ui.EmojiPicker(recent=["rocket", "+1"], on_select=picks.append, with_preview=False)
        inp = ui.EmojiPickerInput(
            label="Status", value="tada", on_change=lambda e: values.append(e.value)
        )
        pop = ui.EmojiPickerPopover(recent=["heart"], on_select=pop_picks.append)
        with pop:
            ui.Button("React")
    s = await mount(app)
    try:
        pid = picker.id
        await until(
            lambda: drive(s, "ext_count", selector=f'[data-ui-id="{pid}"] [role="gridcell"]'),
            timeout=15,
        )
        # the 'Recent' category comes first, from Python's ids
        await drive(
            s, "ext_click", selector=f'[data-ui-id="{pid}"] [role="gridcell"][aria-label="Rocket"]'
        )
        await until(lambda: picks)
        e = picks[-1]
        assert (e.id, e.emoji, e.emoji_name) == ("rocket", "\U0001f680", "Rocket")
        assert e.payload == {"value": {"id": "rocket", "emoji": "\U0001f680", "name": "Rocket"}}

        # forged picks are rejected: unknown id, character of another emoji, extra keys
        for bad in (
            {"id": "not-an-emoji", "emoji": "x", "name": "x"},
            {"id": "rocket", "emoji": "\U0001f600", "name": "Rocket"},
            {"id": "rocket", "emoji": "\U0001f680", "name": "Rocket", "html": "<b>"},
        ):
            await drive(s, "ext_emit", id=pid, name="select", payload={"value": bad})
        await settle(s)
        assert len(picks) == 1

        # bundled data is searchable offline
        sel = f'[data-ui-id="{pid}"] input'
        await drive(s, "ext_focus", selector=sel)
        await drive(s, "type", id=pid, text="pizza")
        await drive(
            s, "ext_click", selector=f'[data-ui-id="{pid}"] [role="gridcell"][aria-label="Pizza"]'
        )
        await until(lambda: len(picks) == 2)
        assert picks[-1].id == "pizza"

        # EmojiPickerInput: value is a validated emoji id; Python update reaches the page
        assert inp.emoji == "\U0001f389"
        await drive(s, "ext_click", selector=f'[data-ui-id="{inp.id}"]')
        await drive(
            s,
            "ext_click",
            selector='.mantine-EmojiPickerInput-dropdown [role="gridcell"][aria-label="Grinning Face"]',
        )
        await until(lambda: inp.value == "grinning" and values == ["grinning"])
        inp.value = "fire"
        txt = ""
        for _ in range(100):
            txt = await drive(s, "text", id=inp.id)
            if "\U0001f525" in txt:
                break
            await asyncio.sleep(0.05)
        assert "\U0001f525" in txt
        with pytest.raises(ValidationError):
            inp.value = "nope"
        await drive(s, "ext_emit", id=inp.id, name="change", payload={"value": "nope"})
        await settle(s)
        assert inp.value == "fire"

        # EmojiPickerPopover: target opens the picker, a pick is typed
        await drive(s, "ext_click", selector=f'[data-ui-id="{pop.id}"] button')
        await drive(
            s,
            "ext_click",
            selector='.mantine-Popover-dropdown [role="gridcell"][aria-label="Red Heart"]',
        )
        await until(lambda: pop_picks)
        assert pop_picks[-1].id == "heart"
        await clean(s)
    finally:
        await app.shutdown()


# --------------------------------------------------------------- Spotlight
async def test_spotlight_open_hotkey_search_and_actions(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "ext spotlight"
    app = make_app(sandbox, runtime_bin, title)
    triggered: list[ui.SpotlightActionEvent] = []
    queries: list[str] = []
    events: list[str] = []
    catalogue = [f"Report {i}" for i in range(50)]

    def search(e: ui.ChangeEvent[str]) -> None:
        q = (e.value or "").lower()
        queries.append(q)
        pyspot.actions = [
            {"id": f"r{i}", "label": name} for i, name in enumerate(catalogue) if q in name.lower()
        ][:5]

    with app.page("/"), ui.Stack():
        ui.Text("Spotlight page")
        spot = ui.Spotlight(
            shortcut=["mod+j"],
            actions=[
                {"id": "home", "label": "Home", "description": "Start page", "icon": "home"},
                {
                    "id": "settings",
                    "label": "Settings",
                    "group": "App",
                    "keywords": ["preferences"],
                },
                {"id": "danger", "label": "Delete all", "group": "App", "disabled": True},
            ],
            on_action=triggered.append,
            on_open=lambda: events.append("open"),
            on_close=lambda: events.append("close"),
        )
        pyspot = ui.Spotlight(
            shortcut=[],
            filter="python",
            debounce=100,
            actions=[],
            on_query_change=search,
            on_action=triggered.append,
        )
    s = await mount(app)
    try:
        await settle(s)
        # open from Python (ui.Spotlight.open)
        spot.open()
        st = await wait_page(s, "ext_spotlight", {"open": True})
        assert st["actions"] == ["home", "settings", "danger"]
        assert events == []  # Python-initiated: no echo
        # page filter
        await drive(s, "ext_spotlightType", text="prefer")
        await wait_page(s, "ext_spotlight", {"actions": ["settings"]})
        await drive(s, "ext_click", selector='[data-action-id="settings"]')
        await until(lambda: triggered)
        a = triggered[-1]
        assert (a.action, a.item["label"]) == ("settings", "Settings")
        await wait_page(s, "ext_spotlight", {"open": False})
        await until(lambda: spot.opened is False)
        await until(lambda: events == ["close"])  # on_close runs on a worker thread
        assert events == ["close"]

        # a disabled or unknown action from a forged page is refused
        await drive(s, "ext_emit", id=spot.id, name="action", payload={"value": "danger"})
        await drive(s, "ext_emit", id=spot.id, name="action", payload={"value": "nope"})
        await settle(s)
        assert len(triggered) == 1

        # real shortcut (mod+j = ctrl+j) opens it and reports 'open'; Escape closes
        press(sandbox, title, "ctrl+j")
        await wait_page(s, "ext_spotlight", {"open": True})
        await until(lambda: spot.opened is True)
        await until(lambda: events[-1:] == ["open"])
        assert events[-1] == "open"
        press(sandbox, title, "Escape")
        await wait_page(s, "ext_spotlight", {"open": False})
        await until(lambda: spot.opened is False)
        await until(lambda: events[-1:] == ["close"])
        assert events[-1] == "close"

        # Python search: the query reaches Python (debounced), Python replaces the actions
        pyspot.open()
        await wait_page(s, "ext_spotlight", {"open": True, "actions": []})
        await drive(s, "ext_spotlightType", text="report 1")
        await until(lambda: pyspot.query == "report 1", timeout=10)
        await wait_page(s, "ext_spotlight", {"actions": ["r1", "r10", "r11", "r12", "r13"]})
        assert queries[-1] == "report 1" and len(queries) <= 3
        await drive(s, "ext_click", selector='[data-action-id="r12"]')
        await until(lambda: triggered[-1].action == "r12")
        pyspot.close()
        await wait_page(s, "ext_spotlight", {"open": False})
        await clean(s)
    finally:
        await app.shutdown()


# ------------------------------------------------------------ DragDropList
async def test_drag_drop_list_pointer_keyboard_and_python(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "ext dnd list"
    app = make_app(sandbox, runtime_bin, title)
    events: list[ui.ReorderEvent] = []
    items = [
        {"key": k, "label": k.upper(), "description": f"item {k}"} for k in ("a", "b", "c", "d")
    ]
    with app.page("/"), ui.Stack():
        lst = ui.DragDropList(
            items=items, with_handle=True, label="Tasks", on_reorder=events.append
        )
    s = await mount(app)
    try:
        lid = lst.id
        await until(lambda: drive(s, "ext_dndOrder", id=lid), timeout=15)
        assert await drive(s, "ext_dndOrder", id=lid) == ["a", "b", "c", "d"]

        # real pointer drag of a's handle below c
        start = await drive(s, "ext_center", selector=f'[data-ui-id="{lid}"] [data-dnd-handle="a"]')
        end = await drive(s, "ext_center", selector=f'[data-ui-id="{lid}"] [data-dnd-key="c"]')
        await pointer_drag(s, sandbox, title, start, [start[0], end[1] + 8])
        await until(lambda: events, timeout=10)
        e = events[-1]
        assert e.order == ["b", "c", "a", "d"] and (e.key, e.from_index, e.to_index) == ("a", 0, 2)
        assert lst.keys == ["b", "c", "a", "d"]
        assert e.previous == ["a", "b", "c", "d"]

        # real keyboard sorting: focus d's handle, Space, Up, Up, Space
        assert await drive(s, "ext_focus", selector=f'[data-ui-id="{lid}"] [data-dnd-handle="d"]')
        press(sandbox, title, "space")
        await asyncio.sleep(0.2)
        press(sandbox, title, "Up")
        await asyncio.sleep(0.2)
        press(sandbox, title, "Up")
        await asyncio.sleep(0.2)
        press(sandbox, title, "space")
        await until(lambda: len(events) == 2, timeout=10)
        assert lst.keys == ["b", "d", "c", "a"]
        assert (events[-1].key, events[-1].from_index, events[-1].to_index) == ("d", 3, 1)
        # Escape cancels a keyboard drag (no event)
        await drive(s, "ext_focus", selector=f'[data-ui-id="{lid}"] [data-dnd-handle="b"]')
        press(sandbox, title, "space", "Down", "Escape")
        await settle(s)
        assert len(events) == 2 and await drive(s, "ext_dndOrder", id=lid) == ["b", "d", "c", "a"]

        # Python reorder reaches the page
        lst.move("a", 0)
        for _ in range(100):
            if await drive(s, "ext_dndOrder", id=lid) == ["a", "b", "d", "c"]:
                break
            await asyncio.sleep(0.05)
        assert await drive(s, "ext_dndOrder", id=lid) == ["a", "b", "d", "c"]

        # a forged order (not a one-item move / unknown keys) is refused and the page is reset
        await drive(s, "ext_emit", id=lid, name="reorder", payload={"value": ["c", "d", "b", "a"]})
        await drive(s, "ext_emit", id=lid, name="reorder", payload={"value": ["a", "b", "x", "c"]})
        await settle(s)
        assert len(events) == 2 and lst.keys == ["a", "b", "d", "c"]
        await clean(s)
    finally:
        await app.shutdown()

"""F03 Designer on the real runtime (private Xvfb, WebKitGTK, X11): acceptance evidence.

The staged Designer page (``src/neutralino/_data/designer``) runs in a real runtime
window on a designer project made by ``DesignerService.new``, with the Python side
wired by ``neutralino.designer.app.expose_methods`` (every ``designer_*`` handler is
wrapped to record the call). Gestures use real X11 input (xdotool, XTEST): canvas
pick, palette click and drag, outline keyboard move, inspector typing, simulate
clicks and typing, Run / Screenshot / Stop. The checks read the page through
``designer_driver.mjs`` (its own bridge peer) and the project files on disk; the
canvas is compared with the generated app's page in the stock runtime renderer.

To load the driver, the tests serve a copy of the staged Designer with one extra
``<script type="module">`` line and the stock ``python-bridge.mjs`` next to it; every
other file is byte-identical to the staged build (checked).
``test_designer_main_closes_cleanly`` runs ``neutralino.designer.app.main`` itself
on the unmodified staged build and closes its window as a window manager does
(``WM_DELETE_WINDOW``).

Screenshots and ``rpc_trace.json`` go to ``reports/final-cycle/F03/evidence/linux/``
when ``NEUTRALINO_DESIGNER_EVIDENCE=1``, otherwise to the test's temporary directory.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import ctypes
import ctypes.util
import filecmp
import hashlib
import importlib.util
import inspect
import json
import logging
import os
import shutil
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, cast

import pytest

from neutralino import AsyncApplication, ui
from neutralino.designer._run import AppRun
from neutralino.designer._service import DesignerService
from neutralino.designer._tools import DesignerTools
from neutralino.designer.app import designer_assets, expose_methods
from tests.support import native
from tests.support.apps import x11_property, x11_window_ids

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
DRIVER = Path(__file__).with_name("designer_driver.mjs")
BRIDGE = REPO / "src" / "neutralino" / "frontend" / "python-bridge.mjs"
EVIDENCE = REPO / "reports" / "final-cycle" / "F03" / "evidence" / "linux"
EVIDENCE_F04 = REPO / "reports" / "final-cycle" / "F04" / "evidence" / "linux"
EVIDENCE_F05 = REPO / "reports" / "final-cycle" / "F05" / "evidence" / "linux"
EVIDENCE_F06 = REPO / "reports" / "final-cycle" / "F06" / "evidence" / "linux" / "page"
TITLE = "Designer under test"
APP_TITLE = "Demo"  # the designed window title: the child app's window
WIDTH, HEIGHT = 1260, 900  # inside the private 1280x1024 screen
RUN_HEIGHT, APP_SIZE = 600, (900, 380)  # the run test: Designer above, the app below
DRIVER_TAG = '<script type="module" src="./designer_driver.mjs"></script>'

SEED = [
    {"id": "title1", "type": "Title", "props": {"text": "Designer native", "order": 2}},
    {"id": "button1", "type": "Button", "props": {"label": "Press"}},
    {"id": "textinput1", "type": "TextInput", "props": {"label": "Name", "value": "Ada"}},
]


# ---------------------------------------------------------------- output
def out_dir(tmp_path: Path, evidence: Path = EVIDENCE) -> Path:
    if os.environ.get("NEUTRALINO_DESIGNER_EVIDENCE") == "1":
        evidence.mkdir(parents=True, exist_ok=True)
        return evidence
    return tmp_path


def merge_trace(tmp_path: Path, name: str, value: Any, evidence: Path = EVIDENCE) -> None:
    """Merge one test's RPC trace into ``rpc_trace.json`` (keyed by test)."""
    path = out_dir(tmp_path, evidence) / "rpc_trace.json"
    data: dict[str, Any] = json.loads(path.read_text("utf-8")) if path.exists() else {}
    data[name] = value
    path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", "utf-8")


# ---------------------------------------------------------------- X11 helpers
def xdo(sandbox: native.Sandbox, *args: str) -> str:
    return subprocess.run(
        ["xdotool", *args],
        env=sandbox.env(),
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout


def window_geometry(display: str, wid: str) -> tuple[int, int]:
    out = subprocess.run(
        ["xwininfo", "-root"] if wid == "root" else ["xwininfo", "-id", wid],
        env={"DISPLAY": display, "PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    ).stdout
    fields = dict(
        (k.strip(), v.strip()) for k, _, v in (ln.partition(":") for ln in out.splitlines())
    )
    return int(fields["Width"]), int(fields["Height"])


def x_screenshot(display: str, wid: str, path: Path, *, blank_ok: bool = False) -> None:
    subprocess.run(
        ["import", "-display", display, "-window", wid, str(path)],
        check=True,
        timeout=30,
        capture_output=True,
    )
    assert blank_ok or path.stat().st_size > 2000, f"{path} is a blank image"


_last_capture: dict[str, bytes] = {}


def settled(display: str, wid: str, path: Path) -> bool:
    """Capture ``wid`` into ``path``; true once two captures in a row are equal and
    not blank (a window shows its page only after WebKit painted it). Poll it
    with a deadline."""
    x_screenshot(display, wid, path, blank_ok=True)
    cur = path.read_bytes()
    same = _last_capture.get(wid) == cur and len(cur) > 2000
    _last_capture[wid] = cur
    return same


def toplevel(display: str, title: str) -> str | None:
    """The window named ``title`` that speaks WM_DELETE_WINDOW (GTK's toplevel)."""
    for wid in x11_window_ids(display, title):
        if "WM_DELETE_WINDOW" in x11_property(display, wid, "WM_PROTOCOLS"):
            return wid
    return None


def x11_delete_window(display: str, wid: str) -> None:
    """Send WM_DELETE_WINDOW to ``wid``: what a window manager's close button does
    (the private display has no window manager)."""
    name = ctypes.util.find_library("X11")
    assert name, "libX11 not found"
    x = ctypes.CDLL(name)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]

    class ClientMessage(ctypes.Structure):
        _fields_ = [
            ("type", ctypes.c_int),
            ("serial", ctypes.c_ulong),
            ("send_event", ctypes.c_int),
            ("display", ctypes.c_void_p),
            ("window", ctypes.c_ulong),
            ("message_type", ctypes.c_ulong),
            ("format", ctypes.c_int),
            ("data", ctypes.c_long * 5),
        ]

    class XEvent(ctypes.Union):
        _fields_ = [("xclient", ClientMessage), ("pad", ctypes.c_long * 24)]

    x.XSendEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_long,
        ctypes.POINTER(XEvent),
    ]
    x.XFlush.argtypes = [ctypes.c_void_p]
    x.XCloseDisplay.argtypes = [ctypes.c_void_p]
    dpy = x.XOpenDisplay(display.encode())
    assert dpy, f"cannot open {display}"
    try:
        ev = XEvent()
        ev.xclient.type = 33  # ClientMessage
        ev.xclient.window = int(wid, 16)
        ev.xclient.message_type = x.XInternAtom(dpy, b"WM_PROTOCOLS", 0)
        ev.xclient.format = 32
        ev.xclient.data[0] = x.XInternAtom(dpy, b"WM_DELETE_WINDOW", 0)
        ev.xclient.data[1] = 0  # CurrentTime
        assert x.XSendEvent(dpy, int(wid, 16), 0, 0, ctypes.byref(ev)) != 0
        x.XFlush(dpy)
    finally:
        x.XCloseDisplay(dpy)


def proc_table() -> dict[int, tuple[int, int]]:
    """pid -> (ppid, pgid) of every live (non-zombie) process."""
    out: dict[int, tuple[int, int]] = {}
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            fields = (d / "stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        if fields[0] != "Z":
            out[int(d.name)] = (int(fields[1]), int(fields[2]))
    return out


def group_members(pgid: int) -> list[int]:
    """Live processes in process group ``pgid``."""
    return [pid for pid, (_, g) in proc_table().items() if g == pgid]


def descendants(root: int) -> list[int]:
    """``root`` and its live descendants (by parent pid)."""
    table = proc_table()
    out = [root] if root in table else []
    frontier = list(out)
    while frontier:
        parent = frontier.pop()
        kids = [pid for pid, (ppid, _) in table.items() if ppid == parent]
        out += kids
        frontier += kids
    return out


def alive(pids: list[int]) -> list[int]:
    table = proc_table()
    return [p for p in pids if p in table]


async def until(fn: Callable[[], Any], timeout: float, what: str, interval: float = 0.05) -> Any:
    """Wait for a condition with a deadline (``fn`` may be a coroutine function)."""
    deadline = time.monotonic() + timeout
    last: Any = None
    while True:
        last = fn()
        if inspect.isawaitable(last):
            last = await last
        if last:
            return last
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out after {timeout}s waiting for {what} (last: {last!r})")
        await asyncio.sleep(interval)


# ---------------------------------------------------------------- project
def design_ids(node: dict[str, Any]) -> list[str]:
    out = [str(node["id"])]
    for c in node.get("children") or []:
        out += design_ids(c)
    for items in (node.get("slots") or {}).values():
        for c in items:
            out += design_ids(c)
    return out


def seed_project(path: Path) -> Path:
    """A designer project (``DesignerService.new``) with a title, a button and a
    text input saved in it."""
    svc = DesignerService()
    st = svc.new(str(path), APP_TITLE)
    cmds = [
        {
            "op": "insert_node",
            "page": "main",
            "parent": "root",
            "slot": "children",
            "index": i,
            "node": node,
        }
        for i, node in enumerate(SEED)
    ]
    svc.edit(st["revision"], cmds)
    svc.save()
    return path


def disk_doc(project: Path) -> dict[str, Any]:
    return json.loads((project / "design" / "project.json").read_text("utf-8"))


def page_root(doc: dict[str, Any]) -> dict[str, Any]:
    return cast("dict[str, Any]", doc["pages"][0]["root"])


def find_node(node: dict[str, Any], nid: str) -> dict[str, Any] | None:
    if node["id"] == nid:
        return node
    kids = list(node.get("children") or [])
    for items in (node.get("slots") or {}).values():
        kids += items
    for c in kids:
        if (got := find_node(c, nid)) is not None:
            return got
    return None


def child_ids(doc: dict[str, Any]) -> list[str]:
    return [str(c["id"]) for c in page_root(doc).get("children") or []]


def staged_overlay(tmp_path: Path) -> Path:
    """A copy of the staged Designer plus the driver (one extra script line)."""
    src = designer_assets()
    dst = tmp_path / "designer-res"
    shutil.rmtree(dst, ignore_errors=True)  # a second Designer in the same test
    shutil.copytree(src, dst)
    shutil.copy(DRIVER, dst / DRIVER.name)
    shutil.copy(BRIDGE, dst / BRIDGE.name)
    index = (dst / "index.html").read_text("utf-8")
    assert index.count("</head>") == 1
    (dst / "index.html").write_text(index.replace("</head>", f"  {DRIVER_TAG}\n</head>"), "utf-8")
    cmp = filecmp.dircmp(src, dst)
    assert cmp.left_only == [] and set(cmp.right_only) == {DRIVER.name, BRIDGE.name}
    _, mismatch, errors = filecmp.cmpfiles(
        src, dst, [p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file()], False
    )
    assert mismatch == ["index.html"] and errors == []
    return dst


# ---------------------------------------------------------------- the Designer
@dataclass
class Call:
    name: str
    params: dict[str, Any]
    t: float
    ok: bool = True
    error: str | None = None
    result: Any = None


@dataclass
class Designer:
    app: AsyncApplication
    svc: DesignerService
    run: AppRun
    sandbox: native.Sandbox
    project: Path
    out: Path
    height: int = HEIGHT
    peer: str = ""
    wid: str = ""
    calls: list[Call] = field(default_factory=list[Call])
    # the page's 2 s ``designer_external`` poll (F04), kept out of ``calls`` so
    # the gesture checks see exactly the calls a gesture makes
    polls: list[Call] = field(default_factory=list[Call])
    t0: float = field(default_factory=time.monotonic)
    # the text field the last click focused (``type`` checks the text arrived)
    typing_into: tuple[str, int] | None = None

    # ---------------------------------------------------- page probes
    async def op(self, name: str, /, **params: Any) -> Any:
        return await self.app.frontend.invoke(f"dz.{name}", params, peer=self.peer, timeout=20)

    async def state(self) -> dict[str, Any]:
        return cast("dict[str, Any]", await self.op("state"))

    async def tid(self, testid: str, what: str = "rect") -> Any:
        return await self.op(what, selector=f'[data-testid="{testid}"]')

    async def attr(self, testid: str, name: str) -> str | None:
        return await self.op("attr", selector=f'[data-testid="{testid}"]', name=name)

    def designer_calls(self, name: str | None = None) -> list[Call]:
        return [c for c in self.calls if name is None or c.name == name]

    async def idle(self) -> dict[str, Any]:
        """The page has no edit in flight; returns its state."""

        async def check() -> dict[str, Any] | None:
            st = await self.state()
            return st if st["pending"] == 0 else None

        return await until(check, 20, "no pending edit")

    async def quiet(self) -> None:
        """Let anything the last gesture queued reach Python: a page round trip
        over 10 animation frames (bounded), so a stray call would be recorded."""
        await self.op("frames", n=10)

    # ---------------------------------------------------- real input
    def x(self, *args: str) -> str:
        return xdo(self.sandbox, *args)

    async def center(self, selector: str, index: int = 0) -> tuple[int, int]:
        r = await self.op("rect", selector=selector, index=index)
        if r is not None and not (r["y"] >= 0 and r["y"] + r["h"] <= self.height):
            await self.op("reveal", selector=selector, index=index)
            r = await self.op("rect", selector=selector, index=index)
        assert r is not None and r["w"] > 0 and r["h"] > 0, f"{selector} is not shown: {r!r}"
        x, y = int(r["x"] + r["w"] / 2), int(r["y"] + r["h"] / 2)
        assert 0 <= x < WIDTH and 0 <= y < self.height, f"{selector} is outside the window: {r!r}"
        return x, y

    async def click(self, selector: str, index: int = 0) -> None:
        x, y = await self.center(selector, index)
        await asyncio.to_thread(self.click_at, x, y)
        # A click on a text field: typing goes to whatever has the focus, so wait
        # until the field has it (under load WebKit moves the focus late).
        self.typing_into = None
        if await self.op("field", selector=selector, index=index) is not None:

            async def focused() -> bool:
                f = await self.op("field", selector=selector, index=index)
                return bool(f and f["focused"])

            await until(focused, 10, f"the focus on {selector}")
            self.typing_into = (selector, index)

    def click_at(self, x: int, y: int) -> None:
        self.x("windowfocus", "--sync", self.wid)
        self.x("mousemove", "--window", self.wid, str(x), str(y), "click", "1")

    # Keys and text go through XTEST to the focused window (``--window`` would
    # send synthetic XSendEvent events instead).
    async def key(self, *names: str) -> None:
        await asyncio.to_thread(self.x, "windowfocus", "--sync", self.wid)
        await asyncio.to_thread(self.x, "key", "--delay", "60", *names)

    async def type(self, text: str) -> None:
        await asyncio.to_thread(self.x, "windowfocus", "--sync", self.wid)
        await asyncio.to_thread(self.x, "type", "--delay", "30", text)
        if self.typing_into is not None:
            # XTEST input is queued; wait until the page's field holds the text,
            # so the next gesture never overtakes the typing.
            selector, index = self.typing_into

            async def arrived() -> bool:
                f = await self.op("field", selector=selector, index=index)
                return bool(f and str(f["value"]).endswith(text))

            await until(arrived, 10, f"{text!r} in {selector}")

    async def palette_item(self, type_: str) -> str:
        """Filter the palette with its search field (real typing) until the item
        ``type_`` is in view; returns its selector."""
        await self.click('[data-testid="palette-search"]')
        await self.key("ctrl+a")
        await self.type(type_)
        sel = f'[data-testid="palette-item-{type_}"]'

        async def in_view() -> bool:
            r = await self.op("rect", selector=sel)
            return bool(r and r["h"] > 0 and r["y"] >= 0 and r["y"] + r["h"] <= self.height)

        await until(in_view, 10, f"palette item {type_} in view")
        return sel

    async def drag(self, src: str, dst: str) -> None:
        """Press on ``src``, move in 20 steps to ``dst``, release (dnd-kit needs
        moves past its 5 px activation distance and a frame between moves)."""
        (x0, y0), (x1, y1) = await self.center(src), await self.center(dst)
        await asyncio.to_thread(self.x, "windowfocus", "--sync", self.wid)
        await asyncio.to_thread(self.x, "mousemove", "--window", self.wid, str(x0), str(y0))
        await asyncio.to_thread(self.x, "mousedown", "1")
        for k in range(1, 21):
            xk, yk = x0 + (x1 - x0) * k / 20, y0 + (y1 - y0) * k / 20
            await asyncio.to_thread(
                self.x, "mousemove", "--window", self.wid, str(int(xk)), str(int(yk))
            )
            await self.op("frames", n=1)
        await self.op("frames", n=2)
        await asyncio.to_thread(self.x, "mouseup", "1")

    async def screenshot(self, name: str) -> Path:
        await self.op("frames", n=3)
        path = self.out / f"designer-{name}.png"
        await asyncio.to_thread(x_screenshot, self.sandbox.display, self.wid, path)
        return path

    def trace(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for c in self.calls:
            entry: dict[str, Any] = {
                "t": round(c.t - self.t0, 3),
                "method": c.name,
                "params": c.params,
                "ok": c.ok,
            }
            if c.error:
                entry["error"] = c.error
            if isinstance(c.result, dict):
                r = cast("dict[str, Any]", c.result)
                short: dict[str, Any] = {
                    k: v for k, v in r.items() if k not in ("doc", "wires", "png_base64")
                }
                if "png_base64" in r:
                    short["png_bytes"] = len(base64.b64decode(r["png_base64"]))
                if "components" in r:
                    short["components"] = len(r["components"])
                entry["result"] = short
            out.append(entry)
        # no local paths in the evidence: the temporary project is "<project>",
        # other temporary folders "<tmp>"
        text = json.dumps(out).replace(json.dumps(str(self.project.resolve()))[1:-1], "<project>")
        for tmp in {str(self.project.resolve().parent), str(self.sandbox.home)}:
            text = text.replace(json.dumps(tmp)[1:-1], "<tmp>")
        # job argv (F06): the interpreter and this checkout
        text = text.replace(json.dumps(sys.executable)[1:-1], "<python>")
        text = text.replace(json.dumps(str(REPO))[1:-1], "<repo>")
        return cast("list[dict[str, Any]]", json.loads(text))


def recorder(d: Designer, app: AsyncApplication) -> Callable[[str, Callable[..., Any]], None]:
    """``expose(name, fn)`` that registers ``fn`` wrapped to record each call."""

    def expose(name: str, fn: Callable[..., Any]) -> None:
        def note(kw: dict[str, Any]) -> Call:
            c = Call(name, json.loads(json.dumps(kw)), time.monotonic())
            (d.polls if name == "designer_external" else d.calls).append(c)
            return c

        def done(c: Call, result: Any) -> Any:
            c.result = result
            return result

        if inspect.iscoroutinefunction(fn):

            async def awrapped(**kw: Any) -> Any:
                c = note(kw)
                try:
                    return done(c, await fn(**kw))
                except Exception as e:
                    c.ok, c.error = False, f"{getattr(e, 'code', type(e).__name__)}: {e}"
                    raise

            app.register(name, awrapped)
        else:

            def wrapped(**kw: Any) -> Any:
                c = note(kw)
                try:
                    return done(c, fn(**kw))
                except Exception as e:
                    c.ok, c.error = False, f"{getattr(e, 'code', type(e).__name__)}: {e}"
                    raise

            app.register(name, wrapped)

    return expose


@contextlib.asynccontextmanager
async def designer(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    project: Path | None,
    tmp_path: Path,
    height: int = HEIGHT,
    evidence: Path = EVIDENCE,
    folder: Path | None = None,
    folders: list[Path] | None = None,
) -> AsyncIterator[Designer]:
    """The Designer page in a real window on ``project`` (None: no project, the
    launcher shows), wired as ``neutralino.designer.app._main`` wires it (every
    handler recorded). The folder dialog answers ``folders`` in order, then
    ``folder``; recent projects go to a settings file in ``tmp_path``."""
    res = staged_overlay(tmp_path)
    svc = DesignerService()
    if project is not None:
        svc.open(str(project))
    run = AppRun(interpreter="current")  # `uv run` would resolve the project on PyPI
    tools = DesignerTools(svc, run.jobs, settings_path=tmp_path / "designer-settings.json")
    if project is not None:
        tools.remember(project)
    queue = list(folders or [])
    app = AsyncApplication(
        resources=res,
        title=TITLE,
        width=WIDTH,
        height=height,
        runtime=runtime_bin,
        env=sandbox.env(),
    )
    where = project if project is not None else tmp_path / "no-project"
    d = Designer(app, svc, run, sandbox, where, out_dir(tmp_path, evidence), height)
    hello: asyncio.Future[str] = asyncio.get_running_loop().create_future()

    async def dz_hello(peer: str) -> bool:
        if not hello.done():
            hello.set_result(peer)
        return True

    async def choose_folder(title: Any = "") -> dict[str, Any]:
        del title
        # no native dialog in these tests: the folder the test chose, or none
        if queue:
            return {"path": str(queue.pop(0))}
        return {"path": str(folder) if folder else None}

    app.register("dz_hello", dz_hello)
    expose_methods(recorder(d, app), svc, run, choose_folder, tools)
    await app.start()
    try:
        d.peer = await asyncio.wait_for(hello, 60)
        d.wid = await until(
            lambda: toplevel(sandbox.display, TITLE), 30, "the Designer's X11 window"
        )

        async def loaded() -> bool:
            st = await d.state()
            if project is None:
                r = await d.tid("launcher")
                return bool(st and r and r["w"] > 0)
            ids = await d.op("canvasIds")
            return bool(st and st["project"] and ids and "root" in ids)

        await until(loaded, 60, "the Designer page with the project on its canvas")
        yield d
    finally:
        await asyncio.to_thread(run.jobs.close)  # the preview and every other job
        await app.shutdown()


async def capture_runtime_page(
    sandbox: native.Sandbox, runtime_bin: Path, project: Path, width: int, height: int
) -> dict[str, Any]:
    """The generated app's page (``<pkg>/ui/main.py`` from the saved design) in the
    stock runtime renderer: its wire tree and DOM semantics."""
    mains = sorted(project.glob("*/ui/main.py"))
    assert len(mains) == 1, mains
    spec = importlib.util.spec_from_file_location("designer_native_generated_main", mains[0])
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    app = ui.AsyncApplication(
        title="Designer parity", width=width, height=height, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    app.page(mod.ROUTE)(mod.build)
    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session

        async def capture() -> dict[str, Any] | None:
            if not s.live or s.endpoint is None or s.peer is None:
                return None
            try:
                got = await s.endpoint.invoke("dz.capture", {}, peer=s.peer, timeout=5)
            except Exception:
                return None  # the module registers after the renderer started
            got = cast("dict[str, Any]", got)
            return got if got["root"] and got["semantics"] else None

        await until(capture, 30, "the runtime page's driver")
        await s.drain()  # every tree update reached the page
        return cast("dict[str, Any]", await until(capture, 10, "the drained runtime page"))
    finally:
        await app.shutdown()


def runtime_to_design(wire: dict[str, Any], design: dict[str, Any]) -> dict[str, str]:
    """Runtime id -> design id, by walking both trees in the same order (the
    generated code builds the design's tree)."""
    while wire["type"] != design["type"]:  # a page wrapper around the designed root
        kids = wire["slots"].get("children") or []
        assert len(kids) == 1, (wire["type"], design["type"])
        wire = kids[0]
    out = {wire["id"]: design["id"]}
    parts = [("children", design.get("children") or [])]
    parts += list((design.get("slots") or {}).items())
    for slot, items in parts:
        got = wire["slots"].get(slot) or []
        assert len(got) == len(items), (wire["id"], slot)
        for w, n in zip(got, items, strict=True):
            assert w["type"] == n["type"], (w, n)
            out |= runtime_to_design(w, n)
    return out


# ---------------------------------------------------------------- tests
async def test_designer_edits_save_and_parity(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Launch, canvas ids, pick without Python, palette click and drag, outline
    keyboard move, inspector edit, save to disk with its transaction, and parity of
    the canvas with the generated page in the stock runtime."""
    caplog.set_level(logging.INFO, logger="neutralino.designer")
    project = seed_project(tmp_path / "proj")
    rev0 = int(json.loads((project / "design" / "manifest.json").read_text("utf-8"))["revision"])
    async with designer(sandbox, runtime_bin, project, tmp_path) as d:
        # 1. the canvas renders the page; its data-ui-ids are the design ids
        st = await d.state()
        assert st["project"]["root"] == str(project.resolve())
        assert st["mode"] == "design" and st["dirty"] is False
        want = design_ids(page_root(st["doc"]))
        assert set(want) == {"root", "title1", "button1", "textinput1"}
        assert sorted(await d.op("canvasIds")) == sorted(want)
        assert [c.name for c in d.calls[:2]] in (
            ["designer_catalogue", "designer_state"],
            ["designer_state", "designer_catalogue"],
        )
        assert await d.op("errors") == []
        await d.screenshot("01-initial")

        # 2. a click on a canvas node selects it; no Python call
        n = len(d.calls)
        await d.click('[data-testid="canvas"] [data-ui-id="button1"]')
        await until(lambda: d.attr("inspector", "data-node"), 10, "the inspector to show a node")
        assert await d.attr("inspector", "data-node") == "button1"
        assert (await d.state())["selected"] == "button1"
        sel = await d.tid("selection")
        btn = await d.op("rect", selector='[data-testid="canvas"] [data-ui-id="button1"]')
        assert sel is not None and abs(sel["w"] - btn["w"]) <= 2 and abs(sel["h"] - btn["h"]) <= 2
        await d.quiet()
        assert d.calls[n:] == [], [c.name for c in d.calls[n:]]

        # 3a. palette click inserts (one designer_edit, one insert_node)
        n = len(d.calls)
        rev = (await d.state())["revision"]
        await d.click(await d.palette_item("Badge"))

        async def confirmed_after(rev: int) -> dict[str, Any] | None:
            s = await d.state()
            return s if s["revision"] > rev and s["pending"] == 0 else None

        st = await until(lambda: confirmed_after(rev), 15, "the palette insert")
        await d.quiet()
        edits = d.designer_calls("designer_edit")[-1:]
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        cmds = edits[0].params["commands"]
        assert len(cmds) == 1 and cmds[0]["op"] == "insert_node"
        badge = cmds[0]["node"]["id"]
        assert cmds[0]["node"]["type"] == "Badge"
        assert badge in child_ids(st["doc"]) and st["selected"] == badge
        assert badge in await d.op("canvasIds")

        # 3b. palette drag that ends over the canvas inserts once and ends cleanly
        n, rev = len(d.calls), st["revision"]
        await d.drag(await d.palette_item("Text"), '[data-testid="canvas"]')
        st = await until(lambda: confirmed_after(rev), 15, "the palette drop on the canvas")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        cmds = d.calls[n].params["commands"]
        assert len(cmds) == 1 and cmds[0]["op"] == "insert_node"
        assert cmds[0]["node"]["type"] == "Text"
        text_id = cmds[0]["node"]["id"]
        assert text_id in child_ids(st["doc"]) and text_id in await d.op("canvasIds")
        # the drag ended: the palette item is opaque again, no drag in progress
        item = '[data-testid="palette-item-Text"]'
        assert await d.op("style", selector=item, name="opacity") == "1"
        assert await d.op("attr", selector=item, name="aria-pressed") in (None, "false")
        assert await d.op("errors") == []

        # 3c. outline keyboard move: Space, Down, Space -> one designer_edit (move_node)
        n, rev = len(d.calls), st["revision"]
        before = child_ids(st["doc"])
        moved = before[0]
        await d.click(f'[data-testid="outline-item-{moved}"]')
        await until(lambda: d.op("active"), 5, "focus on the outline row")
        active = await d.op("active")
        assert active["outline"] == moved, active
        await d.key("space")
        await d.op("frames", n=5)
        await d.key("Down")
        await d.op("frames", n=10)  # dnd-kit animates the sorted rows
        await d.key("space")
        st = await until(lambda: confirmed_after(rev), 15, "the outline move")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        cmds = d.calls[n].params["commands"]
        assert len(cmds) == 1 and cmds[0]["op"] == "move_node" and cmds[0]["node"] == moved
        after = child_ids(st["doc"])
        assert sorted(after) == sorted(before) and after.index(moved) == 1, (before, after)

        # 3d. inspector text edit -> one designer_edit (update_props)
        await d.click('[data-testid="outline-item-title1"]')
        await until(
            lambda: d.op("attr", selector='[data-testid="inspector"]', name="data-node"),
            10,
            "the inspector",
        )
        assert await d.attr("inspector", "data-node") == "title1"
        n, rev = len(d.calls), st["revision"]
        field_sel = 'input[data-testid="inspector-prop-text"]'
        await d.click(field_sel)
        await d.key("ctrl+a")
        await d.type("Hello designer")
        await d.key("Return")
        st = await until(lambda: confirmed_after(rev), 15, "the inspector edit")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        cmds = d.calls[n].params["commands"]
        assert cmds == [
            {
                "op": "update_props",
                "page": "main",
                "node": "title1",
                "props": {"text": "Hello designer"},
            }
        ]
        title_sel = '[data-testid="canvas"] [data-ui-id="title1"]'
        await until(
            lambda: _contains(d.op("text", selector=title_sel), "Hello designer"),
            10,
            "the canvas title text",
        )
        assert await d.attr("status-dirty", "data-dirty") == "true"
        await d.screenshot("02-after-edits")

        # 4. save: one designer_save; the file on disk has the changes
        n = len(d.calls)
        await d.click('[data-testid="btn-save"]')
        await until(lambda: _equals(d.attr("status-dirty", "data-dirty"), "false"), 15, "saved")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_save"]
        saved = d.calls[n].result
        doc = disk_doc(project)
        root = page_root(doc)
        assert child_ids(doc) == child_ids(st["doc"])
        assert {badge, text_id} <= set(design_ids(root))
        title = find_node(root, "title1")
        assert title is not None and title["props"]["text"] == "Hello designer"
        manifest = json.loads((project / "design" / "manifest.json").read_text("utf-8"))
        assert manifest["revision"] == saved["saved_revision"] == doc["revision"] > rev0
        assert await d.tid("status-revision", "text") == str(saved["saved_revision"])
        assert "design/project.json" in saved["written"]
        # the transaction trace: the project's journal holds this transaction
        journal = json.loads((project / ".neutralino" / "local.json").read_text("utf-8"))
        assert journal["tokens"][-1]["result"]["revision"] == saved["saved_revision"]
        assert sorted(journal["tokens"][-1]["result"]["written"]) == saved["written"]
        logged = [r.getMessage() for r in caplog.records if r.name == "neutralino.designer"]
        assert (
            f"save rev {rev0}->{saved['saved_revision']}, 4 commands, {saved['written']}" in logged
        )
        # the generated page follows the design
        gen = (project / "demo" / "ui" / "main.py").read_text("utf-8")
        assert "Hello designer" in gen and "ui.Badge(" in gen
        await d.screenshot("03-saved")

        # 5. parity: the canvas against the generated page in the stock runtime
        canvas = (await d.op("capture"))["semantics"]
        frame = await d.tid("canvas")
        merge_trace(tmp_path, "edits_save_parity", d.trace())

    rt = await capture_runtime_page(sandbox, runtime_bin, project, int(frame["w"]), int(frame["h"]))
    ids = runtime_to_design(rt["root"], root)
    runtime = {ids[k]: v for k, v in rt["semantics"].items() if k in ids}
    assert set(runtime) == set(canvas) == set(design_ids(root))
    diffs = {
        nid: {
            k: (runtime[nid][k], canvas[nid][k])
            for k in ("type", "tag", "role", "text", "value", "shown", "inPortal")
            if runtime[nid][k] != canvas[nid][k]
        }
        for nid in canvas
    }
    merge_trace(
        tmp_path,
        "parity",
        {"canvas": canvas, "runtime": runtime, "diffs": {k: v for k, v in diffs.items() if v}},
    )
    assert {k: v for k, v in diffs.items() if v} == {}


async def _contains(v: Awaitable[Any], text: str) -> bool:
    return text in str(await v)


async def _equals(v: Awaitable[Any], want: Any) -> bool:
    return await v == want


async def test_designer_simulate_mode(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Simulate: real clicks and typing reach the adapters and the page log, no
    Python call; back in design mode the canvas shows Python's tree again."""
    project = seed_project(tmp_path / "proj")
    async with designer(sandbox, runtime_bin, project, tmp_path) as d:
        n = len(d.calls)
        await d.click('[data-testid="btn-mode"]')
        await until(lambda: _equals(d.attr("btn-mode", "data-mode"), "simulate"), 10, "simulate")
        assert (await d.state())["mode"] == "simulate"
        assert await d.attr("sim-log", "data-count") == "0"

        # a real click on the canvas button reaches its adapter: logged in the page
        await d.click('[data-testid="canvas"] [data-ui-id="button1"]')
        await until(
            lambda: _equals(d.attr("sim-log", "data-count"), "1"), 10, "the click in the log"
        )
        log = await d.op("log")
        assert [(e["kind"], e["id"], e["name"]) for e in log] == [("event", "button1", "click")]
        assert (await d.state())["selected"] is None  # simulate input does not select

        # real typing into the canvas text input
        inp = '[data-testid="canvas"] [data-ui-id="textinput1"] input, [data-testid="canvas"] input[data-ui-id="textinput1"]'
        await d.click(inp)
        await d.key("ctrl+a")
        await d.type("typed")
        await until(
            lambda: _equals(d.op("canvasValue", id="textinput1"), "typed"), 10, "typed value"
        )
        await until(lambda: _more(d.attr("sim-log", "data-count"), 1), 10, "the change in the log")
        log = await d.op("log")
        assert any(e["id"] == "textinput1" for e in log), log
        await d.screenshot("04-simulate")
        await d.quiet()
        assert d.calls[n:] == [], [c.name for c in d.calls[n:]]

        # back to design: the typed value is gone, the canvas shows Python's tree
        await d.click('[data-testid="btn-mode"]')
        await until(lambda: _equals(d.attr("btn-mode", "data-mode"), "design"), 10, "design")
        await until(
            lambda: _equals(d.op("canvasValue", id="textinput1"), "Ada"), 10, "the reset value"
        )
        # and design-mode input selects again instead of reaching adapters
        count = await d.attr("sim-log", "data-count")
        await d.click('[data-testid="canvas"] [data-ui-id="button1"]')
        await until(lambda: _equals(d.attr("inspector", "data-node"), "button1"), 10, "pick")
        assert await d.attr("sim-log", "data-count") == count
        await d.quiet()
        assert d.calls[n:] == [], [c.name for c in d.calls[n:]]
        assert await d.op("errors") == []
        merge_trace(tmp_path, "simulate", d.trace())


async def _more(v: Awaitable[Any], than: int) -> bool:
    got = await v
    return got is not None and int(got) > than


@dataclass
class Running:
    pid: int  # the child, leader of its own process group
    wid: str  # the app's X11 window
    size: tuple[int, int]
    started: list[int]  # the child and its descendants (its runtime has its own session)


def child_environment(
    monkeypatch: pytest.MonkeyPatch, sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """The child inherits this process's environment: the private display and runtime."""
    for k, v in sandbox.env({"NEUTRALINO_RUNTIME": str(runtime_bin)}).items():
        monkeypatch.setenv(k, v)


async def run_app(d: Designer) -> Running:
    """Run app, approved in the page's dialog: one ``designer_run`` with
    ``approved: true``; the child's window appears.

    No window manager: windows open at 0,0 and overlap. The Designer takes the
    top of the 1280x1024 screen and the app's window is moved below it (as a user
    arranges windows), so clicks reach the Designer and X11 holds the app's pixels.
    """
    display = d.sandbox.display
    await d.click('[data-testid="btn-run"]')
    await until(lambda: _equals(d.op("modal"), "open"), 10, "the run confirmation")
    await d.click('[data-testid="btn-run-confirm"]')
    await until(lambda: d.designer_calls("designer_run"), 15, "designer_run")
    call = d.designer_calls("designer_run")[0]
    assert call.params == {"approved": True}
    await until(lambda: call.result is not None or not call.ok, 30, "designer_run result")
    assert call.ok, call.error
    pid = int(call.result["pid"])
    assert os.getpgid(pid) == pid != os.getpgid(0)  # its own process group
    await until(lambda: _equals(d.attr("run-state", "data-running"), "true"), 15, "running")
    wid = await until(lambda: toplevel(display, APP_TITLE), 60, "the app's own window")
    await asyncio.to_thread(d.x, "windowmove", "--sync", wid, "0", str(d.height + 20))

    async def sized() -> bool:
        # The runtime applies its own configured size once it has started, which
        # under load can come after ours: resize again until it stays.
        if await asyncio.to_thread(window_geometry, display, wid) == APP_SIZE:
            return True
        await asyncio.to_thread(d.x, "windowsize", "--sync", wid, *map(str, APP_SIZE))
        return False

    await until(sized, 10, "the app's size", interval=0.2)
    await until(
        lambda: asyncio.to_thread(settled, display, wid, d.out / "app-window-x11.png"),
        60,
        "the app's page to paint",
        interval=0.5,
    )
    await until(sized, 10, "the app's size after it painted", interval=0.2)
    window_pid = int(x11_property(display, wid, "_NET_WM_PID").split("=")[1])
    started = descendants(pid)
    assert window_pid in started  # the window is the child's (its runtime)
    return Running(pid, wid, APP_SIZE, started)


async def stop_app(d: Designer, r: Running) -> None:
    """Stop: the child's group ends, and with it everything the child started."""
    await d.click('[data-testid="btn-stop"]')
    await until(lambda: d.designer_calls("designer_stop"), 15, "designer_stop")
    await until(lambda: _equals(d.attr("run-state", "data-running"), "false"), 20, "stopped")
    assert group_members(r.pid) == []
    await until(lambda: toplevel(d.sandbox.display, APP_TITLE) is None, 20, "the window to close")
    await until(lambda: alive(r.started) == [], 20, "the child's processes to end")
    assert d.run.state()["running"] is False


async def test_designer_run_cancel_and_stop(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Run app: Cancel starts nothing; Run starts the project as its own process
    group with its own window; Stop ends the whole group."""
    child_environment(monkeypatch, sandbox, runtime_bin)
    project = seed_project(tmp_path / "proj")
    assert x11_window_ids(sandbox.display, APP_TITLE) == []
    async with designer(sandbox, runtime_bin, project, tmp_path, height=RUN_HEIGHT) as d:
        # Cancel: nothing starts
        await d.click('[data-testid="btn-run"]')
        await until(lambda: _equals(d.op("modal"), "open"), 10, "the run confirmation")
        await d.screenshot("05-run-confirm")
        await d.click('[data-testid="btn-run-cancel"]')
        await until(lambda: _equals(d.op("modal"), "none"), 10, "the dialog to close")
        await d.quiet()
        assert d.designer_calls("designer_run") == []
        assert d.run.state()["running"] is False
        assert x11_window_ids(sandbox.display, APP_TITLE) == []

        r = await run_app(d)
        assert await d.attr("btn-screenshot", "disabled") is None
        assert window_geometry(sandbox.display, r.wid) != window_geometry(sandbox.display, "root")
        await d.screenshot("06-running")
        await asyncio.to_thread(
            x_screenshot, sandbox.display, "root", d.out / "desktop-06-running.png"
        )
        await stop_app(d, r)
        await d.screenshot("07-stopped")
        assert await d.op("errors") == []
        merge_trace(tmp_path, "run", d.trace())
    assert group_members(r.pid) == [] and alive(r.started) == []


async def test_designer_screenshot_shows_the_app_window(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Screenshot: an image of the running app's window only (its size, not the
    screen's), shown in the page."""
    child_environment(monkeypatch, sandbox, runtime_bin)
    project = seed_project(tmp_path / "proj")
    async with designer(sandbox, runtime_bin, project, tmp_path, height=RUN_HEIGHT) as d:
        r = await run_app(d)
        n = len(d.calls)
        await d.click('[data-testid="btn-screenshot"]')
        shot = await until(
            lambda: [c for c in d.designer_calls("designer_screenshot") if c.result or not c.ok],
            30,
            "designer_screenshot to answer",
        )
        merge_trace(tmp_path, "screenshot", d.trace())
        assert [c.name for c in d.calls[n:] if c.name != "designer_run_state"] == [
            "designer_screenshot"
        ]
        assert shot[0].ok, shot[0].error
        img = await until(lambda: d.op("image"), 15, "the screenshot image in the page")
        res = shot[0].result
        assert (res["width"], res["height"]) == r.size
        assert (img["naturalWidth"], img["naturalHeight"]) == r.size
        (d.out / "app-window-screenshot.png").write_bytes(base64.b64decode(res["png_base64"]))
        await d.screenshot("08-run-screenshot")
        await stop_app(d, r)


async def test_designer_main_closes_cleanly(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """``neutralino.designer.app.main`` on the unmodified staged build: the window
    opens on the project; closing it (WM_DELETE_WINDOW) exits 0 and leaves no
    process of its group."""
    project = seed_project(tmp_path / "proj")
    # Observation only: the two startup calls of the page leave a marker file once
    # they returned (main() itself is unchanged).
    marks = tmp_path / "answered"
    marks.mkdir()
    code = (
        "import sys, pathlib\n"
        "from neutralino.designer import _service\n"
        "def mark(name):\n"
        "    orig = getattr(_service.DesignerService, name)\n"
        "    def wrapped(self):\n"
        "        out = orig(self)\n"
        f"        (pathlib.Path({str(marks)!r}) / name).touch()\n"
        "        return out\n"
        "    setattr(_service.DesignerService, name, wrapped)\n"
        "mark('state')\n"
        "mark('catalogue')\n"
        "from neutralino.designer.app import main\n"
        f"sys.exit(main({str(project)!r}, interpreter='current'))\n"
    )
    env = sandbox.env(
        {
            "NEUTRALINO_RUNTIME": str(runtime_bin),
            "NEUTRALINO_PYTHON_CACHE": os.environ["NEUTRALINO_PYTHON_CACHE"],
        }
    )
    log = (tmp_path / "designer.log").open("wb")
    proc = subprocess.Popen(
        [sys.executable, "-c", code],
        env=env,
        cwd=tmp_path,
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        start_new_session=True,
        preexec_fn=native.child_preexec(),
    )
    log.close()
    try:
        wid = await until(
            lambda: toplevel(sandbox.display, "Neutralino Designer"), 60, "the Designer window"
        )
        await until(
            lambda: (marks / "state").exists() and (marks / "catalogue").exists(),
            60,
            "designer_state and designer_catalogue to answer the page",
        )
        shot = out_dir(tmp_path) / "designer-00-main-installed.png"
        await until(
            lambda: asyncio.to_thread(settled, sandbox.display, wid, shot),
            30,
            "a settled frame",
            interval=0.5,
        )
        assert proc.poll() is None
        started = descendants(proc.pid)  # Python and its runtime (a session of its own)
        assert len(started) >= 2, started
        x11_delete_window(sandbox.display, wid)
        await until(lambda: proc.poll() is not None, 30, "the Designer to exit")
        assert proc.returncode == 0, (tmp_path / "designer.log").read_text(errors="replace")
        await until(lambda: alive(started) == [], 10, "no process of the Designer left")
        assert group_members(proc.pid) == []
        assert toplevel(sandbox.display, "Neutralino Designer") is None
    finally:
        if proc.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, 9)
            proc.wait(10)


# ---------------------------------------------------------------- F04
def make_project(path: Path, nodes: list[dict[str, Any]], title: str = APP_TITLE) -> Path:
    """A saved designer project whose main page root holds ``nodes``."""
    svc = DesignerService()
    st = svc.new(str(path), title)
    if nodes:
        cmds = [
            {"op": "insert_node", "page": "main", "parent": "root", "slot": "children"}
            | {"index": i, "node": node}
            for i, node in enumerate(nodes)
        ]
        svc.edit(st["revision"], cmds)
        svc.save()
    return path


TRUSTED_HTML = "<style>body{display:none}</style><a id=x href='https://example.test'>x</a>"


async def test_designer_trusted_code_and_links(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Trusted Html never renders in the Designer (a placeholder instead, in design
    and simulate mode); a link click in simulate mode is logged, never opened."""
    project = make_project(
        tmp_path / "proj",
        [
            {"id": "raw", "type": "Html", "props": {"html": TRUSTED_HTML, "trusted": True}},
            {
                "id": "link1",
                "type": "Anchor",
                "props": {"text": "Docs", "href": "https://example.test"},
            },
        ],
    )
    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F04) as d:
        for mode in ("design", "simulate"):
            if mode == "simulate":
                await d.click('[data-testid="btn-mode"]')
                await until(
                    lambda: _equals(d.attr("btn-mode", "data-mode"), "simulate"), 10, "mode"
                )
                await until(lambda: d.op("rect", selector='[data-ui-id="raw"]'), 10, "remount")
            assert await d.op("style", selector="body", name="display") == "block"
            toolbar = await d.op("rect", selector=".dz-toolbar")
            assert toolbar is not None and toolbar["h"] > 10
            assert await d.op("count", selector="#x") == 0
            assert await d.op("count", selector='a[href="https://example.test"]') == 1  # the Anchor
            assert "trusted" in str(await d.op("text", selector='[data-ui-id="raw"]')).lower()
        await d.screenshot("f04-trusted-placeholder")
        # simulate: the Anchor's click is logged; nothing opens, the page stays
        assert await d.op("spyOpen") is True
        where = await d.op("location")
        await d.click('[data-testid="canvas"] [data-ui-id="link1"]')
        await until(lambda: _more(d.attr("sim-log", "data-count"), 0), 10, "the link click logged")
        log = await d.op("log")
        assert [(e["kind"], e["id"], e["name"], e["payload"]) for e in log] == [
            ("event", "link1", "link", {"href": "https://example.test"})
        ]
        await d.quiet()
        assert await d.op("opened") == []
        assert await d.op("location") == where
        assert await d.op("errors") == []


COMPLEX = ("Grid", "SplitPane", "AppShell", "Tabs", "Accordion", "Stepper", "Modal")


def complex_project(path: Path) -> tuple[Path, dict[str, str]]:
    """A saved project built with DesignerService edits: the catalogue skeletons
    of ``COMPLEX`` pasted on the main page (fresh ids), plus a Text ``loose``.
    Returns the project and type -> id of each skeleton's root."""
    from neutralino.designer._service import _palette  # pyright: ignore[reportPrivateUsage]

    skeletons = {e["name"]: e["skeleton"] for e in _palette() if e["name"] in COMPLEX}
    svc = DesignerService()
    st = svc.new(str(path), APP_TITLE)
    cmds: list[dict[str, Any]] = [
        {"op": "paste_nodes", "page": "main", "parent": "root", "slot": "children"}
        | {"index": i, "nodes": [skeletons[t]]}
        for i, t in enumerate(COMPLEX)
    ]
    cmds.append(  # after the pastes: between the SplitPane and the AppShell
        {"op": "insert_node", "page": "main", "parent": "root", "slot": "children", "index": 2}
        | {"node": {"id": "loose", "type": "Text", "props": {"text": "move me"}}},
    )
    r = svc.edit(st["revision"], cmds)
    roots = {t: r["ids"][i]["ids"][skeletons[t]["id"]] for i, t in enumerate(COMPLEX)}
    svc.save()
    return path, roots


def slot_items(doc: dict[str, Any], nid: str, slot: str) -> list[str]:
    node = find_node(page_root(doc), nid)
    assert node is not None
    items = node.get("children") if slot == "children" else (node.get("slots") or {}).get(slot)
    return [str(c["id"]) for c in items or []]


async def keyboard_drag(d: Designer, row: str, target: str) -> None:
    """Outline keyboard drag: focus ``row``, Space, arrows until the dnd-kit
    ``over`` row is ``target`` (data-testid), Space."""
    await d.click(f'[data-testid="{row}"]')
    await d.key("space")
    await d.op("frames", n=5)

    async def over() -> str | None:
        return await d.op("attr", selector=".dz-outline-item.is-over", name="data-testid")

    async def top(testid: str) -> float:
        r = await d.op("rect", selector=f'[data-testid="{testid}"]')
        return float(r["y"]) if r else 0.0

    seen: list[str | None] = []
    for _ in range(25):
        cur = await over()
        seen.append(cur)
        if cur == target:
            break
        down = cur is None or await top(target) > await top(cur)
        await d.key("Down" if down else "Up")
        await d.op("frames", n=8)
    assert await over() == target, f"keyboard drag did not reach {target}: {seen}"
    await d.key("space")


async def confirmed(d: Designer, rev: int) -> dict[str, Any] | None:
    s = await d.state()
    return s if s["revision"] > rev and s["pending"] == 0 else None


async def test_designer_complex_structure(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Complex fixture (Grid, SplitPane, AppShell, Tabs, Accordion, Stepper, Modal):
    slot rows in the outline, keyboard move into a named slot, a refused move
    shown in the outline, a resize gesture as one update_props, the overlay
    toggle, and light and dark canvas screenshots (canvas-only, no Python call)."""
    project, ids = complex_project(tmp_path / "proj")
    shell, grid, modal = ids["AppShell"], ids["Grid"], ids["Modal"]
    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F04) as d:
        st = await d.state()
        shown = set(await d.op("canvasIds"))
        assert set(ids.values()) - {modal} <= shown and modal not in shown  # closed
        for slot in ("header", "navbar", "aside", "footer", "main"):
            assert await d.tid(f"slot-row-{shell}-{slot}") is not None, slot
        assert await d.op("errors") == []
        await d.screenshot("f04-01-complex-light")

        # 1. keyboard move of "loose" into the AppShell's navbar slot: one move_node
        n, rev = len(d.calls), st["revision"]
        await keyboard_drag(d, "outline-item-loose", f"slot-row-{shell}-navbar")
        st = await until(lambda: confirmed(d, rev), 15, "the move into the navbar slot")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        (cmd,) = d.calls[n].params["commands"]
        assert cmd | {"index": 0} == {
            "op": "move_node",
            "page": "main",
            "node": "loose",
            "parent": shell,
            "slot": "navbar",
            "index": 0,
        }
        assert slot_items(st["doc"], shell, "navbar")[-1] == "loose"
        assert "loose" in await d.op("canvasIds")

        # 2. a GridColumn moved out of its Grid is refused in the page: nothing sent
        col = slot_items(st["doc"], grid, "children")[0]
        n = len(d.calls)
        await keyboard_drag(d, f"outline-item-{col}", f"outline-item-{grid}")
        await until(lambda: d.tid("outline-rejected", "text"), 10, "the refusal in the outline")
        assert "must stand inside Grid" in await d.tid("outline-rejected", "text")
        assert await d.op("count", selector="[data-rejected]") == 1
        await d.quiet()
        assert d.calls[n:] == []
        await d.screenshot("f04-02-refused-move")

        # 3. resize: the GridColumn's handle dragged left -> one update_props {span}
        await d.click(f'[data-testid="outline-item-{col}"]')
        await until(lambda: d.tid("resize-handle"), 10, "the resize handle")
        h = await d.tid("resize-handle")
        assert h["w"] > 0, h
        colr = await d.op("rect", selector=f'[data-testid="canvas"] [data-ui-id="{col}"]')
        gridr = await d.op("rect", selector=f'[data-testid="canvas"] [data-ui-id="{grid}"]')
        dx = -int(gridr["w"] * 2 / 12)  # 6 of 12 -> 4 of 12
        n, rev = len(d.calls), (await d.state())["revision"]
        x0, y0 = int(h["x"] + h["w"] / 2), int(h["y"] + h["h"] / 2)
        await asyncio.to_thread(d.x, "windowfocus", "--sync", d.wid)
        await asyncio.to_thread(d.x, "mousemove", "--window", d.wid, str(x0), str(y0))
        await asyncio.to_thread(d.x, "mousedown", "1")
        for k in range(1, 11):
            await asyncio.to_thread(
                d.x, "mousemove", "--window", d.wid, str(x0 + dx * k // 10), str(y0)
            )
            await d.op("frames", n=1)
        await asyncio.to_thread(d.x, "mouseup", "1")
        st = await until(lambda: confirmed(d, rev), 15, "the resize edit")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        assert d.calls[n].params["commands"] == [
            {"op": "update_props", "page": "main", "node": col, "props": {"span": 4}}
        ], (colr, gridr, dx)
        node = find_node(page_root(st["doc"]), col)
        assert node is not None and node["props"]["span"] == 4
        await d.screenshot("f04-03-resized-column")

        # 4. overlay toggle: the Modal shows open on the canvas only
        n = len(d.calls)
        await d.click(f'[data-testid="outline-item-{modal}"]')
        await until(lambda: d.tid("btn-overlay"), 10, "the overlay toggle")
        await d.click('[data-testid="btn-overlay"]')
        content = '[data-testid="canvas"] .mantine-Modal-content'
        await until(lambda: d.op("rect", selector=content), 10, "the open Modal on the canvas")
        assert (await d.op("rect", selector=content))["h"] > 0
        await d.screenshot("f04-04-modal-open")
        await d.click('[data-testid="btn-overlay"]')
        await until(lambda: _equals(d.op("count", selector=content), 0), 10, "the Modal closed")

        # 5. light / dark canvas: the workbench stays light, nothing reaches Python
        frame = '[data-testid="canvas"]'
        light = await d.op("style", selector=frame, name="background-color")
        await d.click('[data-testid="theme-scheme"] label', index=2)  # Dark
        await until(
            lambda: _equals(d.attr("theme-scheme", "data-value"), "dark"), 10, "dark scheme"
        )
        await until(
            lambda: _differs(d.op("style", selector=frame, name="background-color"), light),
            10,
            "the dark canvas",
        )
        assert await d.op("style", selector=".dz-toolbar", name="background-color") in (
            "rgba(0, 0, 0, 0)",
            "rgb(255, 255, 255)",
        )
        await d.screenshot("f04-05-complex-dark")
        await d.quiet()
        assert d.calls[n:] == []
        assert (await d.state())["doc"] == st["doc"]
        assert await d.op("errors") == []
        merge_trace(tmp_path, "complex_structure", d.trace(), EVIDENCE_F04)


async def _differs(v: Awaitable[Any], other: Any) -> bool:
    return await v != other


async def blur_to_page(d: Designer) -> None:
    """Click a plain workbench label, so shortcuts go to the page, not a field."""
    await d.click(".dz-outline .dz-title")


async def test_designer_clipboard_undo_redo_fragments(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Ctrl+click multi-select; Ctrl+C / Ctrl+V (one paste_nodes, fresh ids);
    Ctrl+D (one batch of duplicate_node); Ctrl+Z / Ctrl+Y through designer_undo /
    designer_redo; a fragment saved from the selection and inserted with new ids;
    the external-change poll runs every 2 s."""
    project = seed_project(tmp_path / "proj")
    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F04) as d:
        # 1. multi-select in the outline (click, Ctrl+click): no Python call
        n = len(d.calls)
        await d.click('[data-testid="outline-item-button1"]')
        await asyncio.to_thread(d.x, "keydown", "ctrl")
        try:
            await d.click('[data-testid="outline-item-title1"]')
        finally:
            await asyncio.to_thread(d.x, "keyup", "ctrl")
        st = await until(
            lambda: _selection(d, ["button1", "title1"]), 10, "two selected components"
        )
        assert await d.op("count", selector='[data-testid="selection-extra"]') == 1
        await d.screenshot("f04-06-multi-select")

        # 2. Ctrl+C keeps the clip in the page; Ctrl+V on textinput1 pastes after it
        await blur_to_page(d)
        await d.key("ctrl+c")
        await until(lambda: _field(d, "clip", True), 10, "the copy")
        await d.click('[data-testid="outline-item-textinput1"]')
        await blur_to_page(d)
        await d.quiet()
        assert d.calls[n:] == []
        rev = st["revision"]
        await d.key("ctrl+v")
        st = await until(lambda: confirmed(d, rev), 15, "the paste")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        (cmd,) = d.calls[n].params["commands"]
        assert {k: cmd[k] for k in ("op", "parent", "slot", "index")} == {
            "op": "paste_nodes",
            "parent": "root",
            "slot": "children",
            "index": 3,
        }
        assert [x["id"] for x in cmd["nodes"]] == ["title1", "button1"]  # document order
        pasted = child_ids(st["doc"])[3:]
        assert len(pasted) == 2 and not set(pasted) & {"title1", "button1"}
        assert d.calls[n].result["ids"][0]["ids"] == {"title1": pasted[0], "button1": pasted[1]}
        assert sorted(st["selection"]) == sorted(pasted)
        assert set(pasted) <= set(await d.op("canvasIds"))

        # 3. Ctrl+D: one batch, a duplicate_node per selected component
        n, rev = len(d.calls), st["revision"]
        before_dup = st["doc"]
        await d.key("ctrl+d")
        st = await until(lambda: confirmed(d, rev), 15, "the duplicate")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        assert [c["op"] for c in d.calls[n].params["commands"]] == ["duplicate_node"] * 2
        after_dup = st["doc"]
        assert len(child_ids(after_dup)) == len(child_ids(before_dup)) + 2
        await d.screenshot("f04-07-pasted-duplicated")

        # 4. Ctrl+Z / Ctrl+Y: designer_undo / designer_redo, one step each
        n, rev = len(d.calls), st["revision"]
        await blur_to_page(d)
        await d.key("ctrl+z")
        st = await until(lambda: confirmed(d, rev), 15, "the undo")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_undo"]
        assert d.calls[n].params == {"base": rev}
        assert child_ids(st["doc"]) == child_ids(before_dup)
        assert st["can_redo"] is True
        n, rev = len(d.calls), st["revision"]
        await d.key("ctrl+y")
        st = await until(lambda: confirmed(d, rev), 15, "the redo")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_redo"]
        assert child_ids(st["doc"]) == child_ids(after_dup)
        assert await d.op("canvasIds") is not None
        assert set(child_ids(after_dup)) <= set(await d.op("canvasIds"))

        # 5. fragment: save title1 as "hdr", insert it back with a fresh id
        await d.click('[data-testid="outline-item-title1"]')
        await d.click('[data-testid="tab-fragments"]')
        await d.click('[data-testid="fragment-name"]')
        await d.type("hdr")
        n = len(d.calls)
        await d.click('[data-testid="btn-save-fragment"]')
        await until(lambda: d.tid("fragment-item-hdr"), 10, "the saved fragment")
        saved = [c for c in d.calls[n:] if c.name == "designer_save_fragment"]
        assert [c.params for c in saved] == [{"name": "hdr", "page": "main", "nodes": ["title1"]}]
        frag = json.loads((project / "design" / "fragments" / "hdr.json").read_text("utf-8"))
        assert [x["id"] for x in frag["nodes"]] == ["title1"]
        n, rev = len(d.calls), (await d.state())["revision"]
        await d.click('[data-testid="fragment-item-hdr"]')
        st = await until(lambda: confirmed(d, rev), 15, "the fragment insert")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_fragment", "designer_edit"]
        (cmd,) = d.calls[n + 1].params["commands"]
        assert cmd["op"] == "paste_nodes" and cmd["nodes"] == frag["nodes"]
        new = d.calls[n + 1].result["ids"][0]["ids"]["title1"]
        assert new != "title1" and new in child_ids(st["doc"])
        await d.screenshot("f04-08-fragment-inserted")

        # the page polled designer_external meanwhile (every 2 s)
        assert len(d.polls) >= 1, "no external-change poll"
        assert all(c.ok and c.result == {"changed": False, "disk_revision": 2} for c in d.polls)
        assert await d.op("errors") == []
        merge_trace(tmp_path, "clipboard_undo_fragments", d.trace(), EVIDENCE_F04)


async def _selection(d: Designer, ids: list[str]) -> dict[str, Any] | None:
    st = await d.state()
    return st if sorted(st["selection"]) == sorted(ids) else None


async def _field(d: Designer, name: str, want: Any) -> bool:
    return (await d.state())[name] == want


async def test_designer_draft_restore_and_external_change(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Unsaved edits survive a killed Designer: the window process is SIGKILLed
    and its service dropped without saving; the next Designer on the project
    shows the draft dialog, edits wait for the decision, Restore brings the edits
    back. Then a change to design/project.json on disk is noticed by the 2 s poll
    and Reload shows it."""
    project = seed_project(tmp_path / "proj")
    draft = project / ".neutralino" / "designer" / "draft.json"
    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F04) as d:
        rev = (await d.state())["revision"]
        await d.click(await d.palette_item("Badge"))
        st = await until(lambda: confirmed(d, rev), 15, "the palette insert")
        badge = next(
            i for i in child_ids(st["doc"]) if i not in ("title1", "button1", "textinput1")
        )
        assert st["dirty"] is True and draft.is_file()
        pid = int(await asyncio.to_thread(d.x, "getwindowpid", d.wid))
        assert pid in descendants(os.getpid()), "the window process is this test's child"
        os.kill(pid, 9)
        await until(lambda: pid not in alive([pid]), 10, "the killed Designer window")
        d.svc = DesignerService()  # the old service is dropped, nothing saved
    assert badge not in design_ids(page_root(disk_doc(project)))
    assert json.loads(draft.read_text("utf-8"))["commands"] == 1

    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F04) as d:
        await until(
            lambda: _equals(d.op("dialog", testid="dialog-draft"), "open"), 15, "the draft dialog"
        )
        st = await d.state()
        assert st["draft"] == {"commands": 1, "base_revision": 2} and st["dirty"] is False
        assert badge not in design_ids(page_root(st["doc"]))
        await d.screenshot("f04-09-draft-dialog")
        n = len(d.calls)
        await d.click('[data-testid="btn-draft-restore"]')
        st = await until(lambda: _draft_gone(d), 15, "the restored draft")
        await d.quiet()
        assert [(c.name, c.params) for c in d.calls[n:]] == [
            ("designer_restore_draft", {"accept": True})
        ]
        assert badge in design_ids(page_root(st["doc"])) and st["dirty"] is True
        assert badge in await d.op("canvasIds")
        assert await d.tid("dialog-draft") is None
        # save it, then another Designer changes the file on disk
        await d.click('[data-testid="btn-save"]')
        await until(lambda: _equals(d.attr("status-dirty", "data-dirty"), "false"), 15, "saved")
        other = DesignerService()
        o = other.open(str(project))
        other.edit(
            o["revision"],
            [
                {
                    "op": "update_props",
                    "page": "main",
                    "node": "title1",
                    "props": {"text": "On disk"},
                }
            ],
        )
        other.save()
        polls = len(d.polls)
        await until(
            lambda: _equals(d.op("dialog", testid="dialog-external"), "open"),
            10,
            "the external-change dialog",
        )
        assert len(d.polls) > polls and d.polls[-1].result["changed"] is True
        await d.screenshot("f04-10-external-change")
        n = len(d.calls)
        await d.click('[data-testid="btn-external-reload"]')
        title = '[data-testid="canvas"] [data-ui-id="title1"]'
        await until(lambda: _contains(d.op("text", selector=title), "On disk"), 15, "reloaded")
        await d.quiet()
        assert [(c.name, c.params) for c in d.calls[n:]] == [("designer_reload", {"discard": True})]
        assert await d.tid("dialog-external") is None
        assert await d.op("errors") == []
        merge_trace(tmp_path, "draft_external", d.trace(), EVIDENCE_F04)


async def _draft_gone(d: Designer) -> dict[str, Any] | None:
    st = await d.state()
    return st if st["draft"] is None and st["pending"] == 0 else None


ADOPT_FIXTURE = REPO / "tests" / "fixtures" / "design" / "adopt_mixed"


async def test_designer_adopt_pages_assets_docs_viewport_and_table_editor(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Adopt wizard on a mixed code-managed app (dry run with diagnostics, then
    adopt: the project's code is never imported); add a page; an asset Python
    refuses and one it accepts; the docs panel; the mobile viewport preset; the
    records table editor of a chart (one update_props)."""
    # under the sandbox home: the path is shown in the wizard (screenshot evidence)
    code = sandbox.home / f"adopt-{tmp_path.name}"
    shutil.rmtree(code, ignore_errors=True)
    shutil.copytree(ADOPT_FIXTURE, code)
    (code / "mixapp" / "assets").mkdir()
    (code / "mixapp" / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    project = seed_project(tmp_path / "proj")
    async with designer(
        sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F04, folder=code
    ) as d:
        # 1. adopt wizard: dry run, pages and diagnostics, nothing written
        await d.click('[data-testid="btn-adopt"]')
        await until(lambda: _equals(d.op("dialog", testid="adopt-wizard"), "open"), 10, "wizard")
        n = len(d.calls)
        await d.click('[data-testid="btn-adopt-choose"]')
        await until(lambda: d.tid("adopt-page-/"), 15, "the dry run")
        assert [(c.name, c.params) for c in d.calls[n:]] == [
            ("designer_choose_folder", {"title": "Choose a code-managed project to adopt"}),
            ("designer_adopt", {"path": str(code), "dry_run": True}),
        ]
        assert await d.attr("adopt-page-/", "data-adopted") == "true"
        for route in ("/loop", "/callback", "/roots"):
            assert await d.attr(f"adopt-page-{route}", "data-adopted") == "false", route
        assert await d.op("count", selector='[data-testid="adopt-diagnostic"]') >= 6
        assert not (code / "design").exists()
        await d.screenshot("f04-11-adopt-dry-run")
        n = len(d.calls)
        await d.click('[data-testid="btn-adopt-apply"]')
        await until(lambda: _equals(d.op("dialog", testid="adopt-wizard"), "none"), 15, "adopted")
        assert [c.name for c in d.calls[n:]][:2] == ["designer_adopt", "designer_open"]
        assert d.calls[n].params == {"path": str(code), "dry_run": False}
        st = await d.state()
        assert st["project"]["root"] == str(code.resolve())
        assert [p["route"] for p in st["doc"]["pages"]] == ["/"]
        assert (code / "design" / "project.json").is_file()
        assert not (code / "mixapp" / "IMPORTED").exists(), "adopt imported the project"

        # 2. pages panel: add a page (one add_page edit)
        await d.click('[data-testid="tab-pages"]')
        for tid, text in (("page-new-id", "about"), ("page-new-route", "/about")):
            await d.click(f'[data-testid="{tid}"]')
            await d.key("ctrl+a")
            await d.type(text)
        n, rev = len(d.calls), st["revision"]
        await d.click('[data-testid="btn-add-page"]')
        st = await until(lambda: confirmed(d, rev), 15, "the new page")
        (cmd,) = d.calls[n].params["commands"]
        assert cmd["op"] == "add_page" and cmd["page"]["id"] == "about"
        assert [p["id"] for p in st["doc"]["pages"]][-1] == "about" and st["page"] == "about"
        await d.screenshot("f04-12-pages-panel")

        # 3. assets: Python refuses a missing file (shown), accepts a real one
        await d.click('[data-testid="tab-assets"]')

        async def add_asset(aid: str, path: str) -> None:
            for tid, text in (("asset-new-id", aid), ("asset-new-path", path)):
                await d.click(f'[data-testid="{tid}"]')
                await d.key("ctrl+a")
                await d.type(text)
            await d.click('[data-testid="btn-add-asset"]')

        n = len(d.calls)
        await add_asset("ghost", "assets/missing.png")
        await until(lambda: _contains(d.tid("status-message", "text"), "missing"), 15, "refusal")
        assert d.calls[n].name == "designer_edit" and d.calls[n].ok is False
        assert await d.tid("asset-row-ghost") is None
        await add_asset("logo", "assets/logo.png")
        await until(lambda: d.tid("asset-row-logo"), 15, "the accepted asset")
        assert (await d.state())["doc"]["assets"] == [
            {"id": "logo", "path": "assets/logo.png", "kind": "image"}
        ]
        await d.screenshot("f04-13-assets-panel")

        # 4. a chart from the palette; its records editor edits one cell
        rev = (await d.state())["revision"]
        await d.click(await d.palette_item("AreaChart"))
        st = await until(lambda: confirmed(d, rev), 15, "the chart insert")
        chart = st["selected"]
        await d.click('[data-testid="tab-inspector"]')
        grid = '[data-testid="editor-records"][data-prop="data"]'
        await until(lambda: d.op("rect", selector=grid), 10, "the records editor")
        assert await d.op("count", selector='[data-testid="editor-series"]') == 1
        before = find_node(page_root_of(st["doc"], "about"), chart)
        assert before is not None
        rows = before["props"]["data"]
        col = list(rows[0])[1]
        n, rev = len(d.calls), st["revision"]
        await d.click(f'{grid} [data-testid="grid-cell-0-1"]')
        await d.key("ctrl+a")
        await d.type("99")
        await d.key("Return")
        st = await until(lambda: confirmed(d, rev), 15, "the cell edit")
        (cmd,) = d.calls[n].params["commands"]
        want = [{**rows[0], col: 99}, *rows[1:]]
        assert cmd == {
            "op": "update_props",
            "page": "about",
            "node": chart,
            "props": {"data": want},
        }

        # 5. docs panel of the chart, and the mobile viewport (canvas only)
        await d.click('[data-testid="tab-docs"]')
        await until(lambda: _equals(d.attr("docs-panel", "data-type"), "AreaChart"), 10, "docs")
        assert "data" in str(await d.tid("docs-panel", "text"))
        n = len(d.calls)
        await d.click('[data-testid="viewport-preset"]')
        for _ in range(4):  # Fit, Desktop, Laptop, Tablet, Mobile
            await d.key("Down")
        await d.key("Return")
        await until(lambda: _viewport(d, "mobile"), 10, "the mobile viewport")
        host = await d.tid("canvas-host")
        assert round(host["w"]) == 375, host
        await d.screenshot("f04-14-mobile-viewport-docs")
        await d.quiet()
        assert d.calls[n:] == []
        assert await d.op("errors") == []
        merge_trace(tmp_path, "adopt_panels", d.trace(), EVIDENCE_F04)
    shutil.rmtree(code, ignore_errors=True)


def page_root_of(doc: dict[str, Any], page: str) -> dict[str, Any]:
    return next(cast("dict[str, Any]", p["root"]) for p in doc["pages"] if p["id"] == page)


async def _viewport(d: Designer, want: str) -> bool:
    return (await d.state())["viewport"] == want


# ---------------------------------------------------------------- F05
F05_NODES = [
    {"id": "name1", "type": "TextInput", "props": {"label": "Name", "value": ""}},
    {"id": "button1", "type": "Button", "props": {"label": "Greet"}},
    {"id": "out1", "type": "Text", "props": {"text": "No greeting yet"}},
]

# The module the bindings call. Importing it leaves a marker file: discovery must
# not import it; an approved inspection (a separate process) and the running app do.
GREET_SRC = '''"""F05 native fixture: the function a Button binding calls."""

from pathlib import Path

HERE = Path(__file__).parent
(HERE / "imported.marker").write_text("imported", "utf-8")


def greet(name: str, punctuation: str = "!") -> str:
    """Greet someone by name."""
    with (HERE / "calls.log").open("a", encoding="utf-8") as f:
        f.write(name + "\\n")
    return f"Hello, {name}{punctuation}"
'''

# A small file processor for Quick GUI (it is never imported by the Designer).
FILES_SRC = '''"""F05 native fixture: a file processor for Quick GUI."""

from pathlib import Path
from typing import Literal

(Path(__file__).parent / "files.marker").write_text("imported", "utf-8")


def count_lines(path: Path, mode: Literal["all", "non_empty"] = "all") -> dict:
    """Count the lines of a text file."""
    lines = Path(path).read_text("utf-8").splitlines()
    if mode == "non_empty":
        lines = [x for x in lines if x.strip()]
    return {"file": str(path), "lines": len(lines)}


def shout(text: str, times: int = 1) -> str:
    """Upper-case a text, repeated."""
    return " ".join([text.upper()] * times)
'''


def package_dir(project: Path) -> Path:
    mains = sorted(project.glob("*/ui/main.py"))
    assert len(mains) == 1, mains
    return mains[0].parent.parent


async def pick(d: Designer, testid: str, text: str) -> None:
    """Choose in a searchable select by real input: click, replace the search
    text, highlight the first match, Enter."""
    await d.click(f'[data-testid="{testid}"]')
    await d.key("ctrl+a")
    await d.type(text)
    await d.op("frames", n=3)
    await d.key("Down", "Return")


async def _draft(d: Designer, check: Callable[[dict[str, Any]], bool]) -> dict[str, Any] | None:
    st = await d.state()
    b = st.get("binding_draft")
    return b if b is not None and check(b) else None


async def _call_done(d: Designer, name: str, k: int = 0) -> Call | None:
    calls = d.designer_calls(name)
    if len(calls) <= k:
        return None
    c = calls[k]
    return c if c.result is not None or not c.ok else None


async def test_designer_functions_and_bindings(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Functions panel: static discovery imports nothing; a discovered function is
    added (one set_function); inspect by running only after the approval dialog;
    a binding from a Button click to the function with a TextInput source and a
    Text output (one set_binding); a binding Python refuses shows its diagnostics;
    state panel (one set_state); a changed signature shows a stale warning."""
    project = make_project(tmp_path / "proj", F05_NODES)
    module = package_dir(project) / "functions" / "greet.py"
    module.write_text(GREET_SRC, "utf-8")
    marker = module.with_name("imported.marker")
    calls_log = module.with_name("calls.log")
    target = module.relative_to(project).as_posix()
    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F05) as d:
        # 1. the logic view: one stale check, nothing else
        n = len(d.calls)
        await d.click('[data-testid="btn-logic"]')
        await until(lambda: d.tid("functions-panel"), 10, "the functions panel")
        await until(lambda: _call_done(d, "designer_stale"), 15, "designer_stale")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_stale"]
        assert d.calls[n].result == {"diagnostics": []}
        await d.screenshot("f05-01-logic-view")

        # 2. static discovery: one designer_discover; the module is not imported
        n = len(d.calls)
        await d.click('[data-testid="discover-target"]')
        await d.type(target)
        await d.click('[data-testid="btn-discover"]')
        await until(lambda: d.tid("discovered-greet"), 15, "the discovered function")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_discover"]
        assert d.calls[n].params == {"target": target}
        found = d.calls[n].result["functions"]
        assert [f["callable"] for f in found] == ["greet"]
        assert found[0]["module"] == f"{package_dir(project).name}.functions.greet"
        assert [p["name"] for p in found[0]["parameters"]] == ["name", "punctuation"]
        assert not marker.exists(), "discovery imported the module"
        await d.screenshot("f05-02-discovered")

        # 3. add it: one set_function with the discovered descriptor
        rev = (await d.state())["revision"]
        n = len(d.calls)
        await d.click('[data-testid="btn-add-fn-greet"]')
        st = await until(lambda: confirmed(d, rev), 15, "the function in the design")
        await until(lambda: _call_done(d, "designer_stale", 1), 15, "the stale check after adding")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit", "designer_stale"]
        assert d.calls[n].params["commands"] == [{"op": "set_function", "function": found[0]}]
        assert [f["id"] for f in st["doc"]["functions"]] == ["greet"]
        assert await d.tid("fn-row-greet") is not None

        # 4. inspect by running: Cancel runs nothing; Confirm imports in a separate process
        n = len(d.calls)
        await d.click('[data-testid="btn-inspect"]')
        await until(lambda: _equals(d.op("dialog", testid="dialog-inspect"), "open"), 10, "dlg")
        await d.screenshot("f05-03-inspect-approval")
        await d.click('[data-testid="btn-inspect-cancel"]')
        await until(lambda: _equals(d.op("dialog", testid="dialog-inspect"), "none"), 10, "closed")
        await d.quiet()
        assert d.calls[n:] == [], [c.name for c in d.calls[n:]]
        assert not marker.exists()
        await d.click('[data-testid="btn-inspect"]')
        await until(lambda: _equals(d.op("dialog", testid="dialog-inspect"), "open"), 10, "dlg")
        await d.click('[data-testid="btn-inspect-confirm"]')
        call = await until(lambda: _call_done(d, "designer_inspect"), 60, "designer_inspect")
        assert call.ok, call.error
        assert call.params == {"target": target, "approved": True}
        await until(lambda: _equals(d.attr("discovery", "data-dynamic"), "true"), 10, "dynamic")
        await until(lambda: d.tid("discovered-greet"), 10, "the inspected function")
        assert [f["discovery"] for f in call.result["functions"]] == ["dynamic"]
        assert marker.exists(), "the approved inspection did not import the module"
        assert not calls_log.exists(), "inspection called the function"
        await d.screenshot("f05-04-inspected")
        marker.unlink()

        # 5. a binding: Button click -> greet(name=TextInput value) -> Text
        await d.click('[data-testid="outline-item-button1"]')
        await until(lambda: _field(d, "selected", "button1"), 10, "button1 selected")
        n = len(d.calls)
        await d.click('[data-testid="btn-bind-greet"]')
        await until(lambda: d.tid("binding-editor"), 10, "the binding editor")
        b = await d.state()
        assert b["binding_draft"]["node"] == "button1" and b["binding_draft"]["event"] == "click"
        await pick(d, "binding-arg-name-kind", "component")
        await until(lambda: _draft(d, lambda x: x["args"]["name"]["kind"] == "component"), 10, "k")
        await pick(d, "binding-arg-name-node", "name1")
        await until(
            lambda: _draft(d, lambda x: x["args"]["name"]["property"] == "value"), 10, "source"
        )
        await d.click('[data-testid="btn-add-output"]')
        await pick(d, "binding-output-0-node", "out1")
        await until(lambda: _draft(d, lambda x: x["outputs"][0]["property"] == "text"), 10, "out")
        await d.quiet()
        assert d.calls[n:] == [], [c.name for c in d.calls[n:]]  # editing is local
        await d.screenshot("f05-05-binding-editor")
        rev = (await d.state())["revision"]
        await d.click('[data-testid="btn-binding-save"]')
        st = await until(lambda: confirmed(d, rev), 15, "the binding in the design")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        want = {
            "id": "greet_button1",
            "page": "main",
            "trigger": {"node": "button1", "event": "click"},
            "function": "greet",
            "arguments": {"name": {"kind": "component", "node": "name1", "property": "value"}},
            "outputs": [{"kind": "component", "node": "out1", "property": "text"}],
            "loading": {"node": "button1"},
            "error": {"kind": "notify"},
        }
        assert d.calls[n].params["commands"] == [{"op": "set_binding", "binding": want}]
        assert st["doc"]["bindings"] == [want]
        assert st["binding_draft"] is None
        await until(lambda: d.tid("binding-row-greet_button1"), 10, "the binding row")
        await d.screenshot("f05-06-binding-saved")

        # 6. Python refuses a binding without the required argument: its diagnostic shows
        await d.click('[data-testid="logic-tabs"] label', 0)
        await until(lambda: d.tid("btn-bind-greet"), 10, "the functions panel")
        n, k = len(d.calls), len(d.designer_calls("designer_edit"))
        await d.click('[data-testid="btn-bind-greet"]')
        await until(lambda: _draft(d, lambda x: x["id"] == "greet_button12"), 10, "a new draft")
        await d.click('[data-testid="btn-binding-save"]')
        await until(lambda: _call_done(d, "designer_edit", k), 15, "the refused edit")
        refused = d.calls[n:]
        assert [c.name for c in refused] == ["designer_edit"] and not refused[0].ok
        assert refused[0].error and refused[0].error.startswith("INVALID_PARAMS")
        await until(
            lambda: _equals(d.attr("logic-diagnostics-item", "data-code"), "MISSING"), 10, "diag"
        )
        st = await d.idle()
        assert st["doc"]["bindings"] == [want]  # rolled back
        await d.screenshot("f05-07-python-diagnostic")
        await d.click('[data-testid="btn-binding-cancel"]')

        # 7. state panel: one set_state
        await d.click('[data-testid="logic-tabs"] label', 2)
        await until(lambda: d.tid("state-panel"), 10, "the state panel")
        await d.click('[data-testid="state-new-name"]')
        await d.type("greetings")
        await d.click('[data-testid="state-new-value"]')
        await d.type("0")
        rev, n = st["revision"], len(d.calls)
        await d.click('[data-testid="btn-add-state"]')
        st = await until(lambda: confirmed(d, rev), 15, "the state key")
        await d.quiet()
        assert [c.name for c in d.calls[n:]] == ["designer_edit"]
        assert d.calls[n].params["commands"] == [
            {"op": "set_state", "name": "greetings", "value": 0}
        ]
        assert st["doc"]["state"]["greetings"] == 0
        await d.screenshot("f05-08-state")

        # 8. save: the generated page calls the function
        n = len(d.calls)
        await d.click('[data-testid="btn-save"]')
        await until(lambda: _call_done(d, "designer_save"), 20, "designer_save")
        await until(lambda: _call_done(d, "designer_stale", 2), 15, "the stale check after save")
        main_py = (package_dir(project) / "ui" / "main.py").read_text("utf-8")
        assert "greet" in main_py, main_py
        assert disk_doc(project)["bindings"] == [want]

        # 9. the signature changes on disk: Check for changes shows STALE_FUNCTION
        module.write_text(
            GREET_SRC.replace(
                'punctuation: str = "!"', 'punctuation: str = "!", *, polite: bool = False'
            ),
            "utf-8",
        )
        await d.click('[data-testid="logic-tabs"] label', 0)
        await until(lambda: d.tid("functions-panel"), 10, "the functions panel")
        n = len(d.calls)
        await d.click('[data-testid="btn-stale"]')
        await until(
            lambda: _contains(d.attr("fn-row-greet", "data-stale"), "STALE_FUNCTION"), 15, "stale"
        )
        assert [c.name for c in d.calls[n:]] == ["designer_stale"]
        await d.screenshot("f05-09-stale")
        assert not marker.exists() and not calls_log.exists()
        assert await d.op("errors") == []
        merge_trace(tmp_path, "functions_bindings", d.trace(), EVIDENCE_F05)


def app_key(d: Designer, wid: str, *keys: str) -> None:
    d.x("windowfocus", "--sync", wid)
    d.x("key", "--delay", "80", *keys)


async def test_designer_binding_runs_in_the_app(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The saved binding in the running app: real keyboard input in the app's own
    window (type a name into the TextInput, press the Button) calls the function
    with the typed value, and its result appears in the Text (screenshots)."""
    child_environment(monkeypatch, sandbox, runtime_bin)
    project = make_project(tmp_path / "proj", F05_NODES)
    module = package_dir(project) / "functions" / "greet.py"
    module.write_text(GREET_SRC, "utf-8")
    calls_log = module.with_name("calls.log")
    svc = DesignerService()
    st = svc.open(str(project))
    found = discovery_of(project, module)
    binding = {
        "id": "greet_button1",
        "page": "main",
        "trigger": {"node": "button1", "event": "click"},
        "function": "greet",
        "arguments": {"name": {"kind": "component", "node": "name1", "property": "value"}},
        "outputs": [{"kind": "component", "node": "out1", "property": "text"}],
        "loading": {"node": "button1"},
        "error": {"kind": "notify"},
    }
    svc.edit(
        st["revision"],
        [{"op": "set_function", "function": found}, {"op": "set_binding", "binding": binding}],
    )
    svc.save()
    async with designer(
        sandbox, runtime_bin, project, tmp_path, height=RUN_HEIGHT, evidence=EVIDENCE_F05
    ) as d:
        r = await run_app(d)
        before = (d.out / "app-window-x11.png").read_bytes()
        (d.out / "f05-10-app-before.png").write_bytes(before)
        # focus the app's page (a click on its empty lower right), then Tab to the
        # TextInput, type, Tab to the Button, press Enter
        await asyncio.to_thread(
            d.x, "mousemove", "--window", r.wid, str(APP_SIZE[0] - 30), str(APP_SIZE[1] - 30)
        )
        await asyncio.to_thread(d.x, "click", "1")
        await asyncio.to_thread(app_key, d, r.wid, "Tab")
        await asyncio.to_thread(d.x, "windowfocus", "--sync", r.wid)
        await asyncio.to_thread(d.x, "type", "--delay", "60", "Ada")
        await asyncio.to_thread(app_key, d, r.wid, "Tab", "Return")
        await until(
            lambda: calls_log.exists() and calls_log.read_text("utf-8") == "Ada\n",
            30,
            "greet('Ada') in the app",
        )
        shot = d.out / "f05-11-app-after.png"

        async def painted() -> bool:
            return await asyncio.to_thread(settled, d.sandbox.display, r.wid, shot) and (
                shot.read_bytes() != before
            )

        await until(painted, 30, "the result painted in the app window", interval=0.5)
        await d.screenshot("f05-12-designer-running")
        await stop_app(d, r)
        merge_trace(tmp_path, "binding_run", d.trace(), EVIDENCE_F05)


def discovery_of(project: Path, module: Path) -> dict[str, Any]:
    from neutralino.development.discovery import discover

    got = discover(project, module.relative_to(project).as_posix())
    (f,) = got["functions"]
    return cast("dict[str, Any]", f)


async def test_designer_quick_gui(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Quick GUI wizard on a file processor: file -> static discovery (nothing
    imported) -> both functions -> parameters and results -> a dry-run preview
    (no change) -> apply (one designer_quickgui with dry_run false) -> new pages
    in the design; saving writes their code."""
    project = make_project(tmp_path / "proj", [])
    module = package_dir(project) / "functions" / "files.py"
    module.write_text(FILES_SRC, "utf-8")
    marker = module.with_name("files.marker")
    target = module.relative_to(project).as_posix()
    async with designer(sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F05) as d:
        rev0 = (await d.state())["revision"]
        await d.click('[data-testid="btn-quickgui"]')
        await until(lambda: _equals(d.op("dialog", testid="quickgui-wizard"), "open"), 10, "wiz")
        await d.click('[data-testid="quickgui-file"]')
        await d.type(target)
        n = len(d.calls)
        await d.click('[data-testid="btn-quickgui-discover"]')
        await until(lambda: _equals(d.attr("quickgui-wizard", "data-step"), "choose"), 15, "chose")
        assert [c.name for c in d.calls[n:]] == ["designer_discover"]
        assert d.calls[n].params == {"target": target}
        assert not marker.exists()
        await d.screenshot("f05-13-quickgui-choose")

        await d.click('[data-testid="btn-quickgui-next"]')
        await until(lambda: _equals(d.attr("quickgui-wizard", "data-step"), "confirm"), 10, "c")
        await d.screenshot("f05-14-quickgui-confirm")

        n = len(d.calls)
        await d.click('[data-testid="btn-quickgui-preview"]')
        await until(lambda: _equals(d.attr("quickgui-wizard", "data-step"), "preview"), 30, "pv")
        assert [c.name for c in d.calls[n:]] == ["designer_quickgui"]
        assert d.calls[n].params == {
            "file": target,
            "functions": ["count_lines", "shout"],
            "dry_run": True,
        }
        commands = d.calls[n].result["commands"]
        assert any(c["op"] == "set_binding" for c in commands)
        assert (await d.state())["revision"] == rev0  # a dry run changes nothing
        await d.screenshot("f05-15-quickgui-preview")

        n = len(d.calls)
        await d.click('[data-testid="btn-quickgui-apply"]')
        await until(lambda: _equals(d.attr("quickgui-wizard", "data-step"), "done"), 30, "done")
        st = await d.idle()
        assert [c.name for c in d.calls[n:]] == ["designer_quickgui", "designer_state"]
        assert d.calls[n].params["dry_run"] is False and d.calls[n].ok
        assert st["revision"] > rev0
        added = [c["page"]["id"] for c in commands if c["op"] == "add_page"]
        assert added and set(added) <= {p["id"] for p in st["doc"]["pages"]}
        assert {f["callable"] for f in st["doc"]["functions"]} == {"count_lines", "shout"}
        assert len(st["doc"]["bindings"]) >= 2
        assert not marker.exists(), "Quick GUI imported the module"
        await d.screenshot("f05-16-quickgui-done")
        await d.click('[data-testid="btn-quickgui-close"]')
        await until(lambda: _equals(d.op("dialog", testid="quickgui-wizard"), "none"), 10, "x")
        await d.screenshot("f05-17-quickgui-page")

        await d.click('[data-testid="btn-save"]')
        await until(lambda: _call_done(d, "designer_save"), 20, "designer_save")
        code = "\n".join(p.read_text("utf-8") for p in (package_dir(project) / "ui").glob("*.py"))
        assert "count_lines" in code and "shout" in code
        assert await d.op("errors") == []
        merge_trace(tmp_path, "quickgui", d.trace(), EVIDENCE_F05)


# ---------------------------------------------------------------- F06
async def _job_status(d: Designer, job: str, want: set[str]) -> str | None:
    s = await d.attr(f"job-{job}", "data-status")
    return s if s in want else None


async def _approve_job(d: Designer, kind: str) -> str:
    """Start a ``kind`` job through the Jobs panel and its approval dialog;
    returns the job id."""
    if await d.tid("job-kind", "value") != kind:
        await pick(d, "job-kind", kind)
    n = len(d.designer_calls("designer_job_start"))
    await d.click('[data-testid="btn-job-start"]')
    await until(lambda: _equals(d.op("dialog", testid="job-confirm-text"), "open"), 10, "ask")
    await d.click('[data-testid="btn-job-confirm"]')
    call = await until(lambda: _call_done(d, "designer_job_start", n), 30, "job start")
    assert call.ok, call.error
    assert call.params == {"kind": kind, "approved": True}
    return str(call.result["id"])


async def test_designer_launcher_template_test_job_and_build(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F06 workflow: launcher (no project) -> New wizard (folder, name, the
    designer template, features, a dry-run plan, approve) -> the project opens
    -> an edit -> a favourite -> an approved test job -> the build-only
    distribution wizard with artifacts and their sha256 on disk."""
    child_environment(monkeypatch, sandbox, runtime_bin)  # jobs inherit the private display
    dest = tmp_path / "newapp"
    async with designer(
        sandbox, runtime_bin, None, tmp_path, evidence=EVIDENCE_F06, folders=[dest]
    ) as d:
        st = await d.state()
        assert st["project"] is None and st["tools"]["recent"] == []
        await d.screenshot("f06-01-launcher-empty")

        await d.click('[data-testid="launcher-new"]')
        await until(lambda: _equals(d.op("dialog", testid="wizard-new"), "open"), 10, "wizard")
        await d.click('[data-testid="wizard-folder"]')
        await until(lambda: _contains(d.tid("wizard-path", "text"), "newapp"), 10, "folder")
        assert await d.tid("wizard-name", "value") == "newapp"
        await d.screenshot("f06-02-wizard-identity")
        await d.click('[data-testid="wizard-next"]')
        await until(lambda: _equals(d.attr("wizard-new", "data-step"), "template"), 10, "tmpl")
        await d.click('[data-testid="template-designer"]')
        await until(lambda: _equals(d.attr("template-designer", "aria-pressed"), "true"), 5, "t")
        await d.screenshot("f06-03-wizard-template")
        await d.click('[data-testid="wizard-next"]')
        await until(lambda: _equals(d.attr("wizard-new", "data-step"), "features"), 10, "feat")
        await d.screenshot("f06-04-wizard-features")
        n = len(d.calls)
        await d.click('[data-testid="wizard-next"]')
        await until(lambda: d.tid("wizard-plan"), 30, "the plan")
        assert [c.name for c in d.calls[n:]] == ["designer_create"]
        plan_call = d.calls[n]
        assert plan_call.params["dry_run"] is True and plan_call.params["template"] == "designer"
        assert plan_call.params["path"] == str(dest) and plan_call.params["name"] == "newapp"
        assert not dest.exists() or not any(dest.iterdir()), "a dry run wrote files"
        rows = await d.op("count", selector='[data-testid="wizard-plan-row"]')
        assert rows == len(plan_call.result["plan"]["files"]) > 0
        await d.screenshot("f06-05-wizard-plan")

        n = len(d.calls)
        await d.click('[data-testid="wizard-approve"]')

        async def opened() -> dict[str, Any] | None:
            s = await d.state()
            ids = await d.op("canvasIds")
            return s if s["project"] and ids and "root" in ids else None

        st = await until(opened, 60, "the new project on the canvas")
        create = d.calls[n]
        assert create.name == "designer_create" and create.params["dry_run"] is False
        assert create.ok and create.result["created"] is True
        assert (dest / "app.toml").is_file() and (dest / "design" / "project.json").is_file()
        await until(lambda: _equals(d.op("dialog", testid="wizard-new"), "none"), 10, "closed")
        await until(lambda: _recent_has(d, dest), 10, "the new project in the recent list")
        await d.screenshot("f06-06-project-opened")

        # an edit, saved
        rev0 = st["revision"]
        await d.click(await d.palette_item("Button"))
        await until(lambda: _revision_above(d, rev0), 20, "the inserted button")
        await d.click('[data-testid="btn-save"]')
        await until(lambda: _call_done(d, "designer_save"), 20, "designer_save")
        assert '"Button"' in (dest / "design" / "project.json").read_text("utf-8")

        # favourites: the star puts the type into the palette's favourites group
        await d.click('[data-testid="fav-Button"]')
        await until(lambda: d.tid("palette-fav-Button"), 10, "the favourite")
        assert (await d.state())["tools"]["favourites"] == ["Button"]
        await d.screenshot("f06-07-edit-and-favourite")

        # an approved test job: the project's own tests
        job = await _approve_job(d, "test")
        status = await until(lambda: _job_status(d, job, {"succeeded", "failed"}), 240, "tests")
        lines = await d.op("count", selector='[data-testid="job-line"]')
        await d.screenshot("f06-08-test-job")
        assert status == "succeeded", (await d.state())["tools"]
        assert lines > 0

        # build-only distribution
        await d.click('[data-testid="btn-distribute"]')
        await until(lambda: _equals(d.op("dialog", testid="distribute-wizard"), "open"), 10, "dw")
        await d.screenshot("f06-09-distribute-confirm")
        n = len(d.designer_calls("designer_build"))
        await d.click('[data-testid="distribute-build"]')
        call = await until(lambda: _call_done(d, "designer_build", n), 30, "designer_build")
        assert call.ok and call.params == {"approved": True}, call.error
        await until(lambda: _equals(d.attr("distribute-wizard", "data-state"), "done"), 600, "b")
        st = await d.state()
        build = next(j for j in st["tools"]["jobs"] if j["id"] == call.result["id"])
        await d.screenshot("f06-10-distribute-done")
        assert build["status"] == "succeeded", build
        artifacts = st["tools"]["artifacts"]
        assert artifacts, build
        assert await d.op("count", selector='[data-testid="artifact"]') == len(artifacts)
        for a in artifacts:
            p = Path(a["path"]) if Path(a["path"]).is_absolute() else dest / a["path"]
            if p.is_file():
                assert hashlib.sha256(p.read_bytes()).hexdigest() == a["sha256"]
            else:  # the portable build is a folder: sha256 of its sorted "path sha256" lines
                assert p.is_dir(), a
                files = sorted(f for f in p.rglob("*") if f.is_file() and not f.is_symlink())
                listing = "".join(
                    f"{f.relative_to(p).as_posix()} {hashlib.sha256(f.read_bytes()).hexdigest()}\n"
                    for f in files
                )
                assert (len(files), hashlib.sha256(listing.encode()).hexdigest()) == (
                    a["files"],
                    a["sha256"],
                ), a
                assert (p / "app.py").is_file() or any(p.glob("*/app.py")), sorted(p.iterdir())
        assert not [c for c in d.calls if "publish" in c.name or "release" in c.name]
        assert await d.op("errors") == []
        merge_trace(tmp_path, "launcher_template_test_build", d.trace(), EVIDENCE_F06)


async def _recent_has(d: Designer, path: Path) -> bool:
    st = await d.state()
    return any(p["path"] == str(path) for p in st["tools"]["recent"])


async def _revision_above(d: Designer, rev: int) -> bool:
    st = await d.state()
    return st["pending"] == 0 and st["revision"] > rev


async def test_designer_settings_diff_data_library_and_cancel(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """F06 panels on an open project: settings (name through app.toml), the
    generation diff, the data inspector on pasted sample data, the user
    fragment library (save, insert as a copy), docs with copyable source, and a
    run job (the app's window) cancelled from the Jobs panel."""
    child_environment(monkeypatch, sandbox, runtime_bin)  # jobs inherit the private display
    project = seed_project(tmp_path / "proj")
    lib = tmp_path / "library"
    lib.mkdir()
    async with designer(
        sandbox, runtime_bin, project, tmp_path, evidence=EVIDENCE_F06, folders=[lib]
    ) as d:
        # settings
        await d.click('[data-testid="tab-project"]')
        await until(lambda: d.tid("setting-name"), 20, "the settings panel")
        assert await d.tid("setting-name", "value") == APP_TITLE
        await d.click('[data-testid="setting-name"]')
        await d.key("ctrl+a")
        await d.type("Renamed")
        n = len(d.designer_calls("designer_project_settings"))
        await d.click('[data-testid="btn-settings-save"]')
        call = await until(lambda: _call_done(d, "designer_project_settings", n), 20, "save")
        assert call.ok, call.error
        assert call.params == {"changes": {"name": "Renamed"}}
        assert 'name = "Renamed"' in (project / "app.toml").read_text("utf-8")
        # the generation diff
        await d.click('[data-testid="btn-diff"]')
        await until(lambda: _call_done(d, "designer_plan_diff"), 20, "diff")
        await until(lambda: d.attr("diff-panel", "data-count"), 10, "diff count")
        await d.screenshot("f06-11-settings-and-diff")

        # data inspector: pasted sample data only
        await d.click('[data-testid="tab-data"]')
        await d.click('[data-testid="data-input"]')
        await d.type('[{"city": "Oslo", "n": 3}, {"city": "Lima", "n": 5}]')
        await d.click('[data-testid="btn-data-preview"]')
        await until(lambda: _equals(d.attr("data-preview", "data-kind"), "records"), 20, "pv")
        assert await d.op("count", selector='[data-testid="data-row"]') == 2
        await d.screenshot("f06-12-data-inspector")

        # user library: save the selected button, insert a copy
        await d.click('[data-testid="tab-library"]')
        await d.click('[data-testid="btn-library-choose"]')
        await until(lambda: _contains(d.tid("library-path", "text"), "fragments.json"), 10, "lib")
        await d.click('[data-testid="outline-item-button1"]')
        await d.click('[data-testid="library-name"]')
        await d.type("press_button")
        await d.click('[data-testid="btn-library-save"]')
        await until(lambda: d.tid("library-item-press_button"), 20, "the library item")
        saved = json.loads((lib / "neutralino-fragments.json").read_text("utf-8"))
        assert saved["schema_version"] == 1
        assert [f["name"] for f in saved["fragments"]] == ["press_button"]
        assert saved["fragments"][0]["nodes"][0]["id"] == "button1"
        rev = (await d.state())["revision"]
        n = len(d.calls)
        await d.click('[data-testid="library-item-press_button"]')
        await until(lambda: _revision_above(d, rev), 20, "the inserted copy")
        names = [c.name for c in d.calls[n:]]
        assert names[0] == "designer_library_fragment", names
        types = [c["type"] for c in page_root((await d.state())["doc"])["children"]]
        assert types.count("Button") == 2
        await d.screenshot("f06-13-library")

        # docs: copyable source of an example
        await d.click('[data-testid="tab-docs"]')
        await until(lambda: _equals(d.attr("docs-panel", "data-type"), "Button"), 10, "docs")
        assert await d.tid("docs-source-0", "text") == 'ui.Button(label="Save")'

        # a run job (the app, a separate process) cancelled from the Jobs panel
        job = await _approve_job(d, "run")
        await until(lambda: _job_status(d, job, {"running"}), 30, "the run job")
        await until(lambda: toplevel(sandbox.display, APP_TITLE), 60, "the app's window")
        pid = next(j["pid"] for j in (await d.state())["tools"]["jobs"] if j["id"] == job)
        assert alive([pid]) == [pid]
        await d.screenshot("f06-14-job-running")
        await d.click('[data-testid="btn-job-cancel"]')
        call = await until(lambda: _call_done(d, "designer_job_cancel"), 20, "cancel")
        assert call.params == {"id": job}
        await until(lambda: _job_status(d, job, {"cancelled"}), 60, "cancelled")
        await until(lambda: not alive([pid]), 10, "the app process gone")
        await d.screenshot("f06-15-job-cancelled")
        assert await d.op("errors") == []
        merge_trace(tmp_path, "settings_diff_data_library_cancel", d.trace(), EVIDENCE_F06)

"""P02 engine behaviour on the real runtime: local hash routing across
back/forward, links, Python navigation and reload; invalid routes refused."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from neutralino import ui
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]


async def test_hash_routing_back_forward_reload(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = ui.AsyncApplication(title="Routes", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    seen: list[str] = []
    texts: dict[str, str] = {}

    for route in ("/", "/b", "/c"):

        def build(route: str = route) -> None:
            texts[route] = ui.Text(f"page {route}").id

        app.page(route)(build)

    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session
        await wait_driver(s)
        assert await drive(s, "hash") == "#/"
        s.current_page().on("navigate", lambda ev: seen.append(ev.payload["value"]))

        # A "#/route" link / typed hash -> Python navigates.
        await drive(s, "setHash", hash="#/b")
        await until(lambda: w.route == "/b")
        await drive(s, "waitText", id=texts["/b"], text="page /b")
        assert seen == ["/b"]

        # Python navigation updates the hash (history entry).
        w.navigate("/c")
        await s.drain()
        await drive(s, "waitText", id=texts["/c"], text="page /c")
        assert await drive(s, "hash") == "#/c"

        # Back goes to /b, again to /.
        await drive(s, "historyBack")
        await until(lambda: w.route == "/b")
        await drive(s, "historyBack")
        await until(lambda: w.route == "/")
        await drive(s, "waitText", id=texts["/"], text="page /")

        # Invalid route is refused; route unchanged.
        await drive(s, "setHash", hash="#/../etc")
        await drive(s, "flush")
        await until(lambda: s.stats["rejected"] >= 1)
        assert w.route == "/"

        async def hash_is(v: str) -> bool:
            return await drive(s, "hash") == v

        await until(lambda: hash_is("#/"), timeout=5)  # the page's hash is put back

        # Reload keeps the Python route and restores the hash.
        w.navigate("/c")
        await s.drain()
        gen = s.generation
        await drive(s, "reload")
        await until(lambda: s.generation == gen + 1, timeout=20)
        await wait_driver(s)
        assert w.route == "/c"
        assert await drive(s, "hash") == "#/c"
        await drive(s, "waitText", id=texts["/c"], text="page /c")
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_malformed_oversized_and_spoofed_messages(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P02.07: the internal UI namespace validates every message; bad input is
    refused with structured errors and never changes state or kills the window."""
    app = ui.AsyncApplication(title="Hostile", runtime=runtime_bin, env=sandbox.env())
    app.add_js_module(DRIVER)
    clicks: list[int] = []
    with app.page("/"):
        name = ui.TextInput(label="Name", value="safe", debounce=50, max_length=100)
        btn = ui.Button("Go", on_click=lambda: clicks.append(1))
        out = ui.Text("ok")
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_driver(s)
        gen = s.generation

        async def raw(method: str, params: object) -> dict[str, object]:
            return await drive(s, "sendRaw", method=method, params=params)

        def ev(**kw: object) -> dict[str, object]:
            return {"eid": "e" + str(len(str(kw))) + str(abs(hash(str(kw))) % 10**8), **kw}

        # protocol mismatch -> clear diagnostic
        r = await raw("ui_internal.hello", {"protocol": 99, "renderer": "x"})
        assert not r["ok"] and r["code"] == "UNSUPPORTED" and "protocol" in str(r["message"])
        # unknown method in the reserved namespace
        r = await raw("ui_internal.eval", {"code": "1"})
        assert not r["ok"] and r["code"] == "METHOD_NOT_FOUND"
        # events must be a list, bounded in count
        r = await raw("ui_internal.events", {"generation": gen, "events": {"x": 1}})
        assert not r["ok"] and r["code"] == "INVALID_PARAMS"
        many = [ev(id=btn.id, name="click", payload={}, n=i) for i in range(300)]
        r = await raw("ui_internal.events", {"generation": gen, "events": many})
        assert not r["ok"] and r["code"] == "INVALID_PARAMS"
        assert clicks == []
        # malformed single events are rejected individually, the rest still apply
        bad = [
            "not an object",
            {"eid": "b1", "id": btn.id, "name": "click", "payload": {}, "extra": 1},
            {"eid": "b2", "id": "../etc", "name": "click", "payload": {}},
            {"eid": "b3", "id": btn.id, "name": "Click!", "payload": {}},
            {"eid": "b4", "id": btn.id, "name": "click", "payload": []},
            {"eid": "b5", "id": btn.id, "name": "not_declared", "payload": {}},
            {"eid": "b6", "id": "n999999", "name": "click", "payload": {}},
            {"eid": "b7", "id": name.id, "name": "change", "payload": {"value": 5}},
            {"eid": "b8", "id": name.id, "name": "change", "payload": {"value": "x" * 101}},
            {"eid": "ok1", "id": btn.id, "name": "click", "payload": {}},
            {"eid": "ok1", "id": btn.id, "name": "click", "payload": {}},  # duplicate delivery
        ]
        r = await raw("ui_internal.events", {"generation": gen, "events": bad})
        assert r["ok"], r
        assert r["result"] == {"accepted": 1, "rejected": 10}, r["result"]
        await until(lambda: clicks == [1])
        assert name.value == "safe"
        # deep nesting (built in the page) is refused by the transport limits, not processed
        r = await drive(s, "sendDeep", id=btn.id, depth=200)
        assert (not r["ok"]) or r["result"]["accepted"] == 0, r
        assert clicks == [1]
        # submit/query for components that are not forms/tables
        r = await raw("ui_internal.submit", {"generation": gen, "form": btn.id, "values": {}})
        assert not r["ok"] and r["code"] == "INVALID_PARAMS"
        r = await raw("ui_internal.query", {"generation": gen, "id": out.id, "query": {}})
        assert not r["ok"] and r["code"] == "INVALID_PARAMS"
        # a wrong generation is stale, never applied
        r = await raw(
            "ui_internal.events",
            {
                "generation": gen + 7,
                "events": [{"eid": "g1", "id": btn.id, "name": "click", "payload": {}}],
            },
        )
        assert r["ok"] and r["result"].get("stale") is True
        # the window still works normally afterwards
        await drive(s, "click", id=btn.id)
        await until(lambda: len(clicks) == 2)
        out.text = "still fine"
        await s.drain()
        assert await drive(s, "text", id=out.id) == "still fine"
        assert s.live
    finally:
        await app.shutdown()


async def test_theme_switch_and_focus_restoration(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P02.05: light/dark/custom theme from Python without globals; focus returns
    to the opener after a modal closes (keyboard)."""
    app = ui.AsyncApplication(
        title="Theme",
        runtime=runtime_bin,
        env=sandbox.env(),
        theme=ui.theme(
            color_scheme="light",
            primary_color="brand",
            colors={"brand": [f"#0000{i}{i}" for i in range(10)]},
        ),
    )
    app.add_js_module(DRIVER)
    with app.page("/"):
        with ui.Modal(title="Dialog", opened=False) as modal:
            ui.Text("inside")
        opener = ui.Button("Open", on_click=modal.open)
    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session
        await wait_driver(s)
        assert await drive(s, "htmlAttr", name="data-mantine-color-scheme") == "light"
        assert await drive(s, "cssVar", name="--mantine-primary-color-filled") != ""
        app.set_theme(
            color_scheme="dark",
            primary_color="brand",
            colors={"brand": [f"#0000{i}{i}" for i in range(10)]},
        )
        await s.drain()

        async def scheme_is(v: str) -> bool:
            return await drive(s, "htmlAttr", name="data-mantine-color-scheme") == v

        await until(lambda: scheme_is("dark"))

        assert await drive(s, "focusEl", id=opener.id)
        await drive(s, "click", id=opener.id)
        await until(lambda: modal.opened is True)
        await s.drain()
        await drive(s, "waitExists", id=modal.id)
        await drive(s, "pressEscape")
        await until(lambda: modal.opened is False)

        async def focus_back() -> bool:
            return await drive(s, "activeId") == opener.id

        await until(focus_back, timeout=5)
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


async def test_wait_for_window_returns_after_the_page_applied_its_tree(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P10 clean-room finding: ``wait_for_window`` returned at the handshake,
    while the page still showed the loading spinner, so an updater confirmed a
    release whose page had not rendered. It now returns once the page has
    applied the first tree and reported back (its environment)."""
    for i in range(3):
        app = ui.AsyncApplication(title=f"Ready {i}", runtime=runtime_bin, env=sandbox.env())
        app.page("/")(lambda: ui.Text("ready"))
        await app.start()
        try:
            w = await app.wait_for_window()
            assert w.session.live and w.environment is not None
        finally:
            await app.shutdown()


RED = {"red", "#FF0000"}


def _screen_pixel(display: str, x: int, y: int) -> str:
    out = subprocess.run(
        [
            "import",
            "-display",
            display,
            "-window",
            "root",
            "-crop",
            f"1x1+{x}+{y}",
            "-depth",
            "8",
            "txt:-",
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return out.splitlines()[-1].split()[-1]


async def test_wait_for_window_returns_when_the_page_is_on_screen(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P11 release check: right after ``wait_for_window`` a screenshot still
    showed the loading spinner. The page reported its environment as soon as
    the session became ready, before React had committed the tree. The first
    report now follows the committed tree's next painted frame. WebKitGTK's UI
    process may present that frame to X slightly later (measured: within one
    ~35 ms screen grab), which the page cannot observe, so the screen is
    polled with a short deadline (a state wait, not a fixed sleep)."""
    for i in range(3):
        app = ui.AsyncApplication(
            title=f"On screen {i}", runtime=runtime_bin, env=sandbox.env(), width=400, height=300
        )
        app.page("/")(lambda: ui.Box(bg="#ff0000", h="100vh", w="100vw"))
        await app.start()
        try:
            await app.wait_for_window()

            await until(lambda: _screen_pixel(sandbox.display, 200, 150) in RED, timeout=2)
        finally:
            await app.shutdown()


def test_sync_wait_for_window_returns_after_the_page_applied_its_tree(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = ui.Application(title="Ready sync", runtime=runtime_bin, env=sandbox.env())
    app.page("/")(lambda: ui.Text("ready"))
    app.start()
    try:
        w = app.wait_for_window()
        assert w.session.live and w.environment is not None
    finally:
        app.shutdown()


async def test_window_state_is_set_before_the_page_is_built(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P10 clean-room finding: a new window had no documented way to learn
    what to show; ``state=`` is in ``Window.state`` before its page builds."""
    app = ui.AsyncApplication(title="State", runtime=runtime_bin, env=sandbox.env())
    seen: list[object] = []
    app.page("/")(lambda: ui.Text("main"))

    @app.page("/folder")
    def folder() -> None:
        w = ui.current_window()
        assert w is not None
        seen.append(w.state.get("path"))
        ui.Text(f"folder {w.state.get('path')}")

    await app.start()
    try:
        await app.wait_for_window()
        w2 = await app.window("/folder", state={"path": "/srv/a"})
        await app.wait_for_window(w2)
        assert seen == ["/srv/a"] and w2.state == {"path": "/srv/a"}
    finally:
        await app.shutdown()


def test_sync_window_state_also_before_run(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = ui.Application(title="State sync", runtime=runtime_bin, env=sandbox.env())
    seen: list[object] = []
    app.page("/")(lambda: ui.Text("main"))

    @app.page("/folder")
    def folder() -> None:
        w = ui.current_window()
        assert w is not None
        seen.append(w.state.get("path"))

    assert app.window("/folder", state={"path": "before"}) is None  # opens at start
    app.start()
    try:
        app.wait_for_window()
        w2 = app.window("/folder", state={"path": "after"})
        assert w2 is not None
        app.wait_for_window(w2)
        extra = [w for w in app.windows if w.route == "/folder" and w is not w2]
        assert extra, app.windows
        app.wait_for_window(extra[0])
        assert sorted(map(str, seen)) == ["after", "before"]
    finally:
        app.shutdown()

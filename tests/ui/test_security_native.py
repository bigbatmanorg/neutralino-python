"""P05.04 security profile on the real runtime (pinned v6.11.0, private Xvfb).

Page script is driven by ``tests/ui/security_driver.mjs``: it acts as script
that already runs in the page (an XSS) and reports what the runtime, the CSP
and the UI protocol let it do. Every file the tests read lives in a temporary
tree; nothing outside the test's own directories is touched.

The ``test_adr016_*`` tests characterise the stock runtime's local HTTP server
(ADR-016). They assert the behaviour measured at the pinned version, including
the upstream exposure that the SDK cannot fix; they fail when a runtime
upgrade changes it, so the ADR and docs get revisited
(``reports/consolidation/p05/security/adr016-investigation.md``).
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import websockets

from neutralino import AsyncApplication as CoreAsyncApplication
from neutralino import ui
from neutralino.errors import NativeError, ValidationError
from neutralino.types import Credentials
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

SEC_DRIVER = Path(__file__).with_name("security_driver.mjs")
EVIDENCE_ENV = "NEUTRALINO_SECURITY_EVIDENCE"  # optional JSON file for the ADR-016 record


async def sec(session: Any, op: str, /, _timeout: float = 20.0, **params: Any) -> Any:
    assert session.endpoint is not None and session.peer is not None
    return await session.endpoint.invoke(
        f"sectest.{op}", params, peer=session.peer, timeout=_timeout
    )


async def wait_sec(session: Any, timeout: float = 20.0) -> None:
    await wait_driver(session, timeout)
    await until(lambda: _ready(session), timeout=timeout)


async def _ready(session: Any) -> bool:
    try:
        await sec(session, "generation", _timeout=2)
        return True
    except Exception:
        return False


@pytest.fixture(autouse=True)
def private_stage_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stage every app of this module in the test's own temporary tree."""
    cache = tmp_path / "cache"
    monkeypatch.setenv("NEUTRALINO_PYTHON_CACHE", str(cache))
    return cache


def _app(sandbox: native.Sandbox, runtime_bin: Path, **kw: Any) -> ui.AsyncApplication:
    kw.setdefault("profile", "restricted")
    app = ui.AsyncApplication(runtime=runtime_bin, env=sandbox.env(), **kw)
    app.add_js_module(DRIVER)
    app.add_js_module(SEC_DRIVER)
    return app


def _credentials(app: ui.AsyncApplication | CoreAsyncApplication) -> Credentials:
    core = app.native if isinstance(app, ui.AsyncApplication) else app
    return core.client._transport._credentials  # pyright: ignore[reportPrivateUsage]


def _record(key: str, value: Any) -> None:
    """Append an observation to the optional evidence file (ADR-016 report)."""
    path = os.environ.get(EVIDENCE_ENV)
    if not path:
        return
    p = Path(path)
    data: dict[str, Any] = json.loads(p.read_text()) if p.is_file() else {}
    data[key] = value
    p.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n")


async def http_raw(
    port: int, target: str, host: str = "127.0.0.1", extra: str = ""
) -> dict[str, Any]:
    """One raw HTTP/1.1 request to the runtime: the request target is sent
    byte-for-byte (no client-side normalisation, unlike a browser or curl)."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(
            f"GET {target} HTTP/1.1\r\nHost: {host}\r\n{extra}Connection: close\r\n\r\n".encode()
        )
        await writer.drain()
        data = await asyncio.wait_for(reader.read(1 << 20), 10)
    finally:
        writer.close()
        await writer.wait_closed()
    head, _, body = data.partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1]) if head.startswith(b"HTTP/") else 0
    return {"status": status, "body": body.decode("utf-8", "replace")}


def _native_code(msg: dict[str, Any]) -> str:
    """``"ok"`` or the error code of a native response frame ``{id, method, data}``."""
    data = msg.get("data")
    err = data.get("error") if isinstance(data, dict) else None
    if err is None:
        return "ok"
    return str(err.get("code")) if isinstance(err, dict) else str(err)


def _x11_window_names(display: str) -> list[str]:
    out = subprocess.run(
        ["xdotool", "search", "--name", "."],
        env={"DISPLAY": display, "PATH": os.environ.get("PATH", "/usr/bin")},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    names: list[str] = []
    for wid in out.stdout.split():
        n = subprocess.run(
            ["xdotool", "getwindowname", wid],
            env={"DISPLAY": display, "PATH": os.environ.get("PATH", "/usr/bin")},
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        names.append(n.stdout.strip())
    return names


# --------------------------------------------------------------------- profile
async def test_restricted_profile_runs_the_ui_and_refuses_other_native_routes(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """The template profile is enough for start-up, rendering, events,
    navigation and the native title; every other route is refused to page
    script and, through the same policy (ADR-006), to Python."""
    marker = tmp_path / "marker.txt"
    marker.write_text("outside-secret")
    app = _app(sandbox, runtime_bin, title="Restricted start")
    clicks: list[str] = []

    @app.page("/")
    def home() -> None:
        name = ui.TextInput(label="Name", value="", debounce=0)
        out = ui.Text("idle")

        def greet() -> None:
            clicks.append(name.value or "")
            out.text = f"Hello {name.value}"

        ui.Button("Greet", on_click=greet)
        ids.update(name=name.id, out=out.id)

    ids: dict[str, str] = {}

    @app.page("/b")
    def page_b() -> None:
        ids["b"] = ui.Text("page b").id

    await app.start()
    try:
        w = await app.wait_for_window()
        s = w.session
        await wait_sec(s)
        # render + events (page -> Python over extensions.dispatch)
        await drive(s, "type", id=ids["name"], text="Ada")
        await drive(s, "flush")
        await drive(s, "clickSelector", selector="button")
        await until(lambda: clicks == ["Ada"])
        await s.drain()
        await drive(s, "waitText", id=ids["out"], text="Hello Ada")
        # navigation both ways
        await drive(s, "setHash", hash="#/b")
        await until(lambda: w.route == "/b")
        await drive(s, "waitText", id=ids["b"], text="page b")
        w.navigate("/")
        await s.drain()
        assert await drive(s, "hash") == "#/"
        # native title through the allowed route, seen by the X server
        await w.set_title("Restricted title ✓")
        assert await drive(s, "docTitle") == "Restricted title ✓"
        if shutil.which("xdotool"):
            names = await asyncio.to_thread(_x11_window_names, sandbox.display)
            assert "Restricted title ✓" in names, names
        # page script: allowed routes work ...
        r = await sec(s, "nativeCall", ns="extensions", fn="getStats")
        assert r["ok"], r
        r = await sec(s, "nativeCall", ns="window", fn="setTitle", args=["from page"])
        assert r["ok"], r
        # ... everything else is refused by the runtime
        refused = {
            "os.execCommand": ("os", "execCommand", ["echo pwned"]),
            "os.spawnProcess": ("os", "spawnProcess", ["echo pwned"]),
            "os.getEnv": ("os", "getEnv", ["HOME"]),
            "filesystem.readFile": ("filesystem", "readFile", [str(marker)]),
            "filesystem.writeFile": ("filesystem", "writeFile", [str(tmp_path / "w"), "x"]),
            "storage.setData": ("storage", "setData", ["k", "v"]),
            "computer.getArch": ("computer", "getArch", []),
            "window.getTitle": ("window", "getTitle", []),
            "os.open": ("os", "open", ["https://example.invalid/"]),
            "clipboard.readText": ("clipboard", "readText", []),
        }
        results: dict[str, Any] = {}
        # the sandbox (and its stub log) is shared by the tests of this worker
        stubs_before = len(sandbox.stub_calls())
        for route, (ns, fn, args) in refused.items():
            r = await sec(s, "nativeCall", ns=ns, fn=fn, args=args)
            results[route] = r.get("code")
            assert not r["ok"] and r["code"] == "NE_RT_NATPRME", (route, r)
        assert not (tmp_path / "w").exists()
        new_stub_calls = sandbox.stub_calls()[stubs_before:]
        assert all("example.invalid" not in " ".join(c) for c in new_stub_calls), new_stub_calls
        _record("restricted_page_refusals", results)
        # Python's own native calls get the same policy (not a sandbox: ADR-006)
        with pytest.raises(NativeError) as ei:
            await app.native.os.get_env("HOME")
        assert ei.value.code == "NE_RT_NATPRME"
        st = await drive(s, "state")
        assert st["errors"] == [], st["errors"]
    finally:
        await app.shutdown()


# ---------------------------------------------------------------- CSP + token
async def test_csp_blocks_injected_inline_script_and_token_is_one_time(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app(sandbox, runtime_bin, title="CSP")
    with app.page("/"):
        trusted = ui.Html(
            '<b id="t">trusted</b><img src="missing.png" onerror="window.__trustedRan=1">',
            trusted=True,
        )
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        csp = await sec(s, "csp")
        assert csp is not None
        directives = {p.split()[0]: p.split()[1:] for p in csp.split(";") if p.strip()}
        assert directives["script-src"][0] == "'self'"
        assert all(v.startswith("'sha256-") for v in directives["script-src"][1:])
        assert "'unsafe-eval'" not in csp and directives["object-src"] == ["'none'"]
        # injected inline script and inline handler: blocked and reported
        r = await sec(s, "injectInline")
        assert r["inlineRan"] is False and r["handlerRan"] is False, r
        assert any(v["directive"].startswith("script-src") for v in r["violations"]), r
        # trusted developer markup still cannot run inline handlers
        await until(lambda: sec(s, "innerHTML", id=trusted.id), timeout=5)
        await asyncio.sleep(0.3)
        assert await sec(s, "flag", name="__trustedRan") is None
        assert any(v["directive"].startswith("script-src") for v in await sec(s, "violations"))
        _record("csp_inline_injection", r)
        # one-time token: the page has it; the runtime does not serve it again
        g = await sec(s, "globals")
        assert g["hasToken"] is True
        creds = _credentials(app)
        port = int((await sec(s, "location"))["port"])
        assert port == creds.port
        served = await http_raw(port, "/__neutralino_globals.js")
        assert creds.token not in served["body"] and creds.connect_token not in served["body"]
        _record(
            "token_after_page_load_window_mode",
            {"status": served["status"], "token_served": creds.token in served["body"]},
        )
    finally:
        await app.shutdown()


# ------------------------------------------------------------- sanitisation
EVIL_HTML = (
    '<p id="ok">fine</p>'
    "<script>window.__p1 = 1</script>"
    '<img src="x.png" onerror="window.__p2 = 1">'
    '<a id="jl" href="javascript:window.__p3 = 1">js link</a>'
    '<iframe src="index.html"></iframe>'
    '<svg onload="window.__p4 = 1"><circle r="1"/></svg>'
    '<div onclick="window.__p5 = 1" id="clk">click</div>'
)
EVIL_MD = (
    "fine **md**\n\n"
    "<script>window.__p6 = 1</script>\n\n"
    "[js](javascript:window.__p7=1)\n\n"
    '<iframe src="index.html"></iframe>\n\n'
    '<b onmouseover="window.__p8 = 1">hover</b>\n'
)
FORBIDDEN = ("<script", "onerror", "onload", "onclick", "onmouseover", "javascript:", "<iframe")


async def test_untrusted_markup_is_sanitised(sandbox: native.Sandbox, runtime_bin: Path) -> None:
    app = _app(sandbox, runtime_bin, title="Sanitise")
    with app.page("/"):
        html = ui.Html(EVIL_HTML)
        md = ui.Markdown(EVIL_MD)
        rte = ui.RichTextEditor(EVIL_HTML)
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        await drive(s, "waitExists", id=html.id)
        await drive(s, "waitExists", id=md.id)
        await drive(s, "waitExists", id=rte.id)
        await until(lambda: drive(s, "count", selector=".ProseMirror"), timeout=10)
        got: dict[str, str] = {}
        for name, comp in (("Html", html), ("Markdown", md), ("RichTextEditor", rte)):
            inner = await sec(s, "innerHTML", id=comp.id)
            assert inner, name
            got[name] = inner
            low = inner.lower()
            for bad in FORBIDDEN:
                assert bad not in low, (name, bad, inner[:400])
        assert "fine" in got["Html"] and "fine" in got["Markdown"]
        assert await drive(s, "count", selector="iframe") == 0
        # clicking what is left of the hostile elements runs nothing
        await drive(s, "clickSelector", selector="#jl")
        await drive(s, "clickSelector", selector="#clk")
        await asyncio.sleep(0.3)
        for flag in ("__p1", "__p2", "__p3", "__p4", "__p5", "__p6", "__p7", "__p8"):
            assert await sec(s, "flag", name=flag) is None, flag
        # rte.value is still the developer's own initial string (nothing was
        # committed); sanitising of committed edits: tests/ui/test_editors_native.py
    finally:
        await app.shutdown()


HOSTILE_LOG = (
    EVIL_HTML,
    "\x1b]0;owned title\x07\x1b[31mred\x1b[0m \x1b]52;c;b3duZWQ=\x07 clip",
    "\x1b]8;;javascript:window.__p9=1\x07osc link\x1b]8;;\x07",
)


async def test_log_viewer_shows_hostile_messages_as_inert_text(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """F09-04: LogViewer messages and sources are text, never HTML; ANSI/OSC
    escapes in them do nothing (no title, no clipboard, no link)."""
    app = _app(sandbox, runtime_bin, title="LogSanitise")
    with app.page("/"):
        lv = ui.LogViewer(height=300)
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        await drive(s, "waitExists", id=lv.id)
        for i, msg in enumerate(HOSTILE_LOG):
            lv.log(msg, level="error", source=f'<b onmouseover="window.__p10=1">s{i}</b>')

        async def all_rows() -> bool:
            n = await drive(s, "count", selector="[data-log-message]")
            return n == len(HOSTILE_LOG)

        await until(all_rows, timeout=10)
        # the row cells hold text nodes only: no element came from a message or source
        cells = "[data-log-message], [data-log-source]"
        assert await drive(s, "count", selector=f":is({cells}) *") == 0
        assert await drive(s, "count", selector=f"[data-ui-id='{lv.id}'] :is(script, iframe)") == 0
        inner = await sec(s, "innerHTML", id=lv.id)
        assert "&lt;script&gt;" in inner  # serialised as escaped text, not as markup
        texts = await drive(s, "selector", selector="[data-log-message]")
        assert texts[0] == EVIL_HTML, texts  # the message itself, unchanged
        assert any("\x1b]52;" in t for t in texts), texts  # kept as text, not acted on
        sources = await drive(s, "selector", selector="[data-log-source]")
        assert all(t.startswith("<b onmouseover=") for t in sources), sources
        await drive(s, "clickSelector", selector="[data-log-message]")
        await asyncio.sleep(0.3)
        for flag in ("__p1", "__p2", "__p3", "__p4", "__p5", "__p9", "__p10"):
            assert await sec(s, "flag", name=flag) is None, flag
        assert await drive(s, "count", selector="iframe") == 0
    finally:
        await app.shutdown()


# ------------------------------------------------------------- schema actions
async def test_schema_actions_dispatch_only_registered_names(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    actions = ui.schema.Actions()
    ran: list[tuple[str, dict[str, Any]]] = []

    @actions.action("save")
    def save(ev: ui.schema.ActionEvent) -> None:
        ran.append((ev.name, ev.args))

    def danger() -> None:  # registered in another registry, not in ``actions``
        ran.append(("danger", {}))

    other = ui.schema.Actions()
    other.add("danger", danger)
    assert "danger" in other and "danger" not in actions

    spec = {
        "type": "Stack",
        "children": [
            {
                "type": "Button",
                "key": "save",
                "props": {"label": "Save"},
                "on": {"click": {"action": "save", "args": {"id": 3}}},
            },
            {"type": "Text", "key": "info", "props": {"text": "schema"}},
        ],
    }
    for bad in (
        {"type": "Button", "props": {"label": "x"}, "on": {"click": "danger"}},
        {"type": "Button", "props": {"label": "x"}, "on": {"click": {"action": "os.system"}}},
        {"type": "Button", "props": {"label": "x"}, "on": {"hover_eval": "save"}},
        {"type": "CustomComponent", "props": {"name": "x"}},
        {"type": "Html", "props": {"html": "<b>x</b>", "trusted": True}},
        {"type": "Text", "props": {"text": "<script>alert(1)</script>"}},
    ):
        with pytest.raises(ValidationError):
            ui.schema.build(bad, actions=actions)

    app = _app(sandbox, runtime_bin, title="Schema")
    with app.page("/"):
        tree = ui.schema.build(spec, actions=actions)
    btn = tree.refs["save"]
    info = tree.refs["info"]
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        await drive(s, "click", id=btn.id)
        await until(lambda: ran == [("save", {"id": 3})])
        gen = await sec(s, "generation")
        # page script naming an action, an unregistered function or a
        # Python method directly gets nothing dispatched
        events = [
            {"eid": "x1", "id": btn.id, "name": "save", "payload": {}},
            {"eid": "x2", "id": btn.id, "name": "danger", "payload": {}},
            {"eid": "x3", "id": info.id, "name": "click", "payload": {}},
            {"eid": "x4", "id": btn.id, "name": "click", "payload": {"action": "danger"}},
        ]
        r = await sec(
            s, "raw", method="ui_internal.events", params={"generation": gen, "events": events}
        )
        assert r["ok"], r
        for method in ("save", "danger", "ui_internal.save", "actions.save", "ui_internal.action"):
            r = await sec(s, "raw", method=method, params={})
            assert not r["ok"] and r["code"] == "METHOD_NOT_FOUND", (method, r)
        await asyncio.sleep(0.3)
        assert ("danger", {}) not in ran
        # x4 is a real click of the registered binding: only "save" ever runs
        assert all(name == "save" for name, _ in ran)
    finally:
        await app.shutdown()


# ------------------------------------------------------------- peer isolation
async def test_second_window_cannot_drive_another_windows_components(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    app = _app(sandbox, runtime_bin, title="Peers")
    clicks: list[str] = []
    buttons: dict[str, str] = {}

    @app.page("/")
    def home() -> None:
        win = ui.current_window()
        tag = "main" if not buttons else "second"
        b = ui.Button(f"btn {tag}", on_click=lambda: clicks.append(tag))
        buttons[tag] = b.id
        assert win is not None

    await app.start()
    try:
        a = (await app.wait_for_window()).session
        await wait_sec(a)
        second = await app.window("/", title="Peers two")
        await app.wait_for_window(second)
        b = second.session
        await wait_sec(b)
        assert buttons["main"] != buttons["second"]
        assert a.endpoint is not b.endpoint
        gen_a, gen_b = await sec(a, "generation"), await sec(b, "generation")

        def click(nid: str, eid: str) -> dict[str, Any]:
            return {"eid": eid, "id": nid, "name": "click", "payload": {}}

        # window B sends A's generation and A's component id: the session is
        # chosen by B's verified endpoint, where A's node does not exist
        r = await sec(
            b,
            "raw",
            method="ui_internal.events",
            params={"generation": gen_a, "events": [click(buttons["main"], "s1")]},
        )
        assert r["ok"] and r["result"]["accepted"] == 0, r
        # a generation that matches no session of B's endpoint is stale
        for spoof in (gen_a + 7, gen_b - 1, -1, "1", None):
            r = await sec(
                b,
                "raw",
                method="ui_internal.events",
                params={"generation": spoof, "events": [click(buttons["second"], "s2")]},
            )
            assert r["ok"] is False or r["result"].get("stale") is True, (spoof, r)
        # B cannot attach to the main window (no token) ...
        r = await sec(b, "raw", method="ui_internal.hello", params={"protocol": 1, "renderer": "x"})
        assert not r["ok"] and r["code"] == "UNSUPPORTED", r
        # ... and A cannot take over B's window with B's token
        r = await sec(
            a,
            "raw",
            method="ui_internal.hello",
            params={"protocol": 1, "renderer": "x", "token": b.token},
        )
        assert not r["ok"] and r["code"] == "UNSUPPORTED", r
        # forms/tables/resync/dispose of the other window are refused or stale
        r = await sec(
            b,
            "raw",
            method="ui_internal.submit",
            params={"generation": gen_a, "form": buttons["main"], "values": {}},
        )
        assert not r["ok"], r
        r = await sec(b, "raw", method="ui_internal.resync", params={"generation": gen_b + 7})
        assert not r["ok"] and r["code"] == "UNSUPPORTED", r
        # A's page asks to dispose with a generation that is not its own: ignored
        r = await sec(a, "raw", method="ui_internal.dispose", params={"generation": gen_a + 7})
        assert r["ok"], r
        await asyncio.sleep(0.3)
        assert clicks == []
        assert a.live and b.live and a.generation == gen_a and b.generation == gen_b
        # both windows still work for their own pages
        await drive(a, "click", id=buttons["main"])
        await drive(b, "click", id=buttons["second"])
        await until(lambda: sorted(clicks) == ["main", "second"])
    finally:
        await app.shutdown()


# ------------------------------------------------------------- path traversal
async def test_path_traversal_against_app_assets_and_staging(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path, private_stage_cache: Path
) -> None:
    """The SDK's own resource API refuses traversal names and does not stage
    symlinks; URLs the page resolves stay inside the document root. The
    runtime's own handling of encoded slashes is in the ADR-016 test."""
    cache = private_stage_cache
    outside = tmp_path / "outside-marker.txt"
    outside.write_text("OUTSIDE-" + secrets.token_hex(8))
    site = tmp_path / "site"
    (site / "sub").mkdir(parents=True)
    (site / "inside.txt").write_text("inside")
    (site / "sub" / "deep.txt").write_text("deep")
    (site / "escape.txt").symlink_to(outside)
    (site / "escdir").symlink_to(tmp_path, target_is_directory=True)
    app = _app(sandbox, runtime_bin, title="Paths", asset_roots=[tmp_path])
    for name in ("../x.txt", "/abs.txt", "a/../../x.txt", "%2e%2e/x.txt", "..%2fx.txt", ".."):
        with pytest.raises(ValidationError):
            app.add_asset(site / "inside.txt", name)
    staged = sorted(app.add_asset_dir(site))
    assert staged == ["custom/files/inside.txt", "custom/files/sub/deep.txt"]
    with app.page("/"):
        ui.Text("paths")
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        stage_dirs = [p for p in (cache / "ui-stage").iterdir() if not p.name.startswith(".")]
        assert len(stage_dirs) == 1
        stage = stage_dirs[0]
        staged_files = {p.relative_to(stage).as_posix() for p in stage.rglob("*") if p.is_file()}
        assert not any(p.is_symlink() for p in stage.rglob("*"))
        assert {f for f in staged_files if f.startswith("custom/")} == {
            "custom/files/inside.txt",
            "custom/files/sub/deep.txt",
            "custom/js/driver.mjs",
            "custom/js/security_driver.mjs",
        }
        ok = await sec(s, "fetch", url="custom/files/inside.txt")
        assert ok["status"] == 200 and ok["text"] == "inside"
        rel = os.path.relpath(outside, stage)
        results: dict[str, Any] = {}
        for url in (
            "custom/files/escape.txt",
            "custom/files/escdir/outside-marker.txt",
            "custom/files/" + rel,
            "/" + rel,
            "custom/files/" + rel.replace("..", "%2e%2e"),
            "custom/files/" + rel.replace("..", ".%2e"),
        ):
            r = await sec(s, "fetch", url=url)
            results[url] = {"status": r.get("status"), "final": r.get("url", "")[-80:]}
            assert "OUTSIDE-" not in (r.get("text") or ""), (url, r)
        _record("page_fetch_dot_segments", results)
    finally:
        await app.shutdown()


# ------------------------------------------------------------------- logging
async def test_logs_never_contain_the_token_or_payload_secrets(
    sandbox: native.Sandbox, runtime_bin: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    secret = "S3CRET-" + secrets.token_hex(12)
    app = _app(sandbox, runtime_bin, title="Logs")
    got: list[str] = []
    with app.page("/"):
        field = ui.PasswordInput(label="Password", value="", debounce=0)
        with ui.Form(on_submit=lambda ev: got.append(str(ev.values))) as form:
            inner = ui.TextInput(label="Token", name="tok", value="")
            ui.Button("Send", type="submit")

        def boom() -> None:
            raise RuntimeError("handler failed")

        btn = ui.Button("Boom", on_click=boom)
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        creds = _credentials(app)
        await drive(s, "type", id=field.id, text=secret)
        await drive(s, "type", id=inner.id, text=secret)
        await drive(s, "flush")
        await until(lambda: field.value == secret)
        await drive(s, "submitForm", id=form.id)
        await until(lambda: got and secret in got[0])
        await drive(s, "click", id=btn.id)
        gen = await sec(s, "generation")
        hostile = [
            {"eid": "h1", "id": field.id, "name": "change", "payload": {"value": secret * 10}},
            {"eid": "h2", "id": field.id, "name": "change", "payload": {"value": secret, "x": 1}},
            {"eid": "h3", "id": field.id, "name": "change", "payload": {secret: 1}},
            {"eid": "h4", "id": btn.id, "name": secret.lower().replace("-", "_"), "payload": {}},
            {"eid": "h5", "id": field.id, "name": "change", "payload": {"value": [secret]}},
        ]
        await sec(
            s, "raw", method="ui_internal.events", params={"generation": gen, "events": hostile}
        )
        await sec(
            s, "raw", method="ui_internal.events", params={"generation": secret, "events": []}
        )
        await sec(
            s,
            "raw",
            method="ui_internal.submit",
            params={"generation": gen, "form": form.id, "values": {"tok": {"x": secret}}},
        )
        await sec(s, "raw", method=secret.lower().replace("-", "_"), params={"p": secret})
        await asyncio.sleep(0.5)
    finally:
        await app.shutdown()
    text = "\n".join(
        r.getMessage() + (logging.Formatter().formatException(r.exc_info) if r.exc_info else "")
        for r in caplog.records
    )
    assert text, "nothing was logged"
    assert "handler failed" in text  # the run did log (callback failure with traceback)
    for needle in (creds.token, creds.connect_token, secret):
        assert needle not in text, f"log leaks {needle[:6]}..."
    _record("log_records_checked", len(caplog.records))


# ---------------------------------------------------------- ADR-016 (upstream)
async def test_adr016_runtime_http_server_window_mode(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Characterises the pinned runtime's HTTP server for an SDK UI app in
    window mode (restricted profile, one-time token): resource traversal,
    Host/Origin checks and token delivery. See ADR-016."""
    marker_dir = tmp_path / "elsewhere"
    marker_dir.mkdir()
    marker = marker_dir / "marker.txt"
    token = "MARKER-" + secrets.token_hex(8)
    marker.write_text(token)
    app = _app(sandbox, runtime_bin, title="ADR016")
    with app.page("/"):
        ui.Text("adr016")
    await app.start()
    obs: dict[str, Any] = {}
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        creds = _credentials(app)
        port = creds.port
        up = "/" + "..%2f" * 40 + str(marker).lstrip("/")
        plain = "/" + "../" * 40 + str(marker).lstrip("/")
        dots = "/" + "%2e%2e%2f" * 40 + str(marker).lstrip("/")
        dots_only = "/" + "%2e%2e/" * 40 + str(marker).lstrip("/")
        absolute = str(marker)
        probes = {
            "encoded_slash ..%2f": up,
            "plain ../": plain,
            "fully_encoded %2e%2e%2f": dots,
            "encoded_dots %2e%2e/": dots_only,
            "absolute path": absolute,
        }
        for label, target in probes.items():
            r = await http_raw(port, target)
            obs[label] = {"status": r["status"], "marker_served": token in r["body"]}
        # page script (an XSS) can do the same with fetch(): a browser keeps
        # %2f, so the runtime decodes it. The profile does not stop this.
        r = await sec(s, "fetch", url=up)
        obs["page fetch() ..%2f"] = {
            "status": r.get("status"),
            "marker_served": token in (r.get("text") or ""),
        }
        # Host header is not checked on plain HTTP
        r = await http_raw(port, "/index.html", host="evil.example")
        obs["host evil.example /index.html"] = {"status": r["status"]}
        r = await http_raw(port, up, host="evil.example")
        obs["host evil.example + traversal"] = {
            "status": r["status"],
            "marker_served": token in r["body"],
        }
        # the same from another local process (curl keeps the path as sent)
        if shutil.which("curl"):
            out = subprocess.run(
                [
                    "curl",
                    "-s",
                    "--path-as-is",
                    "-H",
                    "Host: evil.example",
                    f"http://127.0.0.1:{port}{up}",
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
                env={"PATH": os.environ.get("PATH", "/usr/bin"), "HOME": str(tmp_path)},
            )
            obs["other process (curl) traversal"] = {"marker_served": token in out.stdout}
        # token delivery after the page took the one-time token
        g = await http_raw(port, "/__neutralino_globals.js")
        obs["globals after page load"] = {
            "status": g["status"],
            "token_served": creds.token in g["body"],
        }
        g2 = await http_raw(port, "/neutralino.js")
        obs["/neutralino.js after page load"] = {
            "status": g2["status"],
            "globals_prepended": "NL_TOKEN" in g2["body"][:4000],
            "token_served": creds.token in g2["body"],
        }
        # WebSocket: Host is checked, Origin is not
        ext = creds.extension_id or ""
        ws_target = f"/?extensionId={ext}&connectToken={creds.connect_token}"
        key = "dGhlIHNhbXBsZSBub25jZQ=="
        upgrade = (
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
        )
        bad_host = await http_raw(port, ws_target, host="evil.example", extra=upgrade)
        obs["ws upgrade Host evil.example"] = {"status": bad_host["status"]}
        good_host = await http_raw(
            port,
            ws_target,
            host=f"127.0.0.1:{port}",
            extra=upgrade + "Origin: http://evil.example\r\n",
        )
        obs["ws upgrade Origin evil.example"] = {"status": good_host["status"]}
        async with websockets.connect(
            f"ws://127.0.0.1:{port}{ws_target}", origin=websockets.Origin("http://evil.example")
        ) as ws:
            results: dict[str, Any] = {}
            for i, method in enumerate(("extensions.getStats", "os.execCommand")):
                await ws.send(
                    json.dumps(
                        {
                            "id": f"probe{i}",
                            "method": method,
                            "accessToken": creds.token,
                            "data": {"command": "echo pwned"} if method == "os.execCommand" else {},
                        }
                    )
                )
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
                    if msg.get("id") == f"probe{i}":
                        break
                results[method] = _native_code(msg)
            obs["ws with token + Origin evil.example"] = results
        # wrong token on the WebSocket path
        async with websockets.connect(f"ws://127.0.0.1:{port}{ws_target}") as ws:
            await ws.send(
                json.dumps(
                    {
                        "id": "bad",
                        "method": "extensions.getStats",
                        "accessToken": "x" * len(creds.token),
                        "data": {},
                    }
                )
            )
            while True:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 10))
                if msg.get("id") == "bad":
                    break
            obs["ws wrong access token"] = _native_code(msg)
    finally:
        await app.shutdown()
    _record("window_mode", obs)
    # Assertions: what the pinned runtime does (ADR-016).
    assert obs["encoded_slash ..%2f"]["marker_served"] is True  # upstream exposure
    assert obs["page fetch() ..%2f"]["marker_served"] is True  # XSS reads files despite profile
    assert obs["host evil.example /index.html"]["status"] == 200  # no Host check on HTTP
    assert obs["host evil.example + traversal"]["marker_served"] is True
    assert obs["globals after page load"]["token_served"] is False  # one-time token
    assert obs["/neutralino.js after page load"]["token_served"] is False
    assert obs["ws upgrade Host evil.example"]["status"] != 101  # Host checked on WS
    assert obs["ws upgrade Origin evil.example"]["status"] == 101  # Origin not checked
    ws_res = obs["ws with token + Origin evil.example"]
    assert ws_res["extensions.getStats"] == "ok"
    assert ws_res["os.execCommand"] == "NE_RT_NATPRME"  # the profile still limits a token holder
    assert obs["ws wrong access token"] == "NE_RT_INVTOKN"


async def test_adr016_token_is_served_to_the_first_requester_in_browser_mode(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Browser mode (explicit, never the SDK default): until a page asks,
    the one-time token goes to whoever asks first. xdg-open is a stub in the
    sandbox, so no browser takes it here."""
    fe = tmp_path / "fe"
    fe.mkdir()
    (fe / "index.html").write_text("<!doctype html><title>x</title>")
    app = CoreAsyncApplication(
        fe,
        mode="browser",
        runtime=runtime_bin,
        env=sandbox.env(),
        native_allow_list=list(ui.profile_routes("restricted")),
    )
    await app.start()
    try:
        creds = _credentials(app)
        first = await http_raw(creds.port, "/__neutralino_globals.js")
        second = await http_raw(creds.port, "/__neutralino_globals.js")
    finally:
        await app.shutdown()
    obs = {
        "first": {"status": first["status"], "token_served": creds.token in first["body"]},
        "second": {"status": second["status"], "token_served": creds.token in second["body"]},
    }
    _record("browser_mode_token", obs)
    assert obs["first"]["token_served"] is True
    assert obs["second"]["token_served"] is False


if sys.platform != "linux":  # pragma: no cover - the harness is Linux-only
    pytestmark.append(pytest.mark.skip(reason="Linux harness"))


async def test_adr016_bundle_mode_does_not_serve_files_outside_the_bundle(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Resources packed into resources.neu (``neutralino build --bundle``):
    the runtime looks paths up in the archive's file tree, so ``..`` segments
    find nothing (pinned ``resources.cpp::__seekFilePos``). Host is still not
    checked."""
    from neutralino.config import bundle_config
    from tests.support.apps import build_bundle

    marker = tmp_path / "marker.txt"
    token = "MARKER-" + secrets.token_hex(8)
    marker.write_text(token)
    project = tmp_path / "project"
    base = native.default_config("window")
    base.pop("extensions")
    packed = bundle_config(base, native_allow_list=list(ui.profile_routes("restricted")))
    native.write_app(project, packed, None, {"resources/a.txt": "inside"})
    shutil.rmtree(project / ".tmp")
    bundle = build_bundle(project)  # skips (BLOCKED) without the cached official neu
    app = CoreAsyncApplication(bundle, runtime=runtime_bin, env=sandbox.env())
    await app.start()
    obs: dict[str, Any] = {}
    try:
        port = _credentials(app).port
        inside = await http_raw(port, "/a.txt", host="evil.example")
        obs["inside, Host evil.example"] = {"status": inside["status"], "body": inside["body"]}
        for label, target in {
            "encoded_slash ..%2f": "/" + "..%2f" * 40 + str(marker).lstrip("/"),
            "plain ../": "/" + "../" * 40 + str(marker).lstrip("/"),
            "absolute path": str(marker),
        }.items():
            r = await http_raw(port, target)
            obs[label] = {"status": r["status"], "marker_served": token in r["body"]}
    finally:
        await app.shutdown()
    _record("bundle_mode", obs)
    assert obs["inside, Host evil.example"] == {"status": 200, "body": "inside"}
    for label in ("encoded_slash ..%2f", "plain ../", "absolute path"):
        assert obs[label]["marker_served"] is False, (label, obs[label])


async def test_ui_app_filesystem_scopes_through_config(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """P10 clean-room finding: the documented way to scope a ``ui`` app's file
    access works on the real runtime (``config=`` reaches the core app)."""
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    (allowed / "x.txt").write_text("ok", encoding="utf-8")
    (tmp_path / "secret.txt").write_text("no", encoding="utf-8")
    app = ui.AsyncApplication(
        title="Scopes",
        runtime=runtime_bin,
        env=sandbox.env(),
        profile="custom",
        native_allow_list=[*ui.profile_routes("restricted"), "filesystem.readFile"],
        config={"filesystemScopes": {str(allowed): "read"}},
    )
    app.page("/")(lambda: ui.Text("scopes"))
    await app.start()
    try:
        await app.wait_for_window()
        fs = app.native.client.filesystem
        assert await fs.read_file(allowed / "x.txt") == "ok"
        with pytest.raises(NativeError) as ei:
            await fs.read_file(tmp_path / "secret.txt")
        assert ei.value.code == "NE_FS_SCOPERR"
    finally:
        await app.shutdown()


async def test_untrusted_html_links_open_outside_the_app_window(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    """P11-A04: untrusted ``ui.Html`` kept remote links and forms and did not
    intercept clicks, so a click navigated the app window itself to the
    remote page. Links now open in the system browser (``os.open``) and forms
    are removed, as for Markdown and the rich-text editor."""
    import http.server
    import threading

    hits: list[str] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"remote page")

        def log_message(self, format: str, *args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}/remote"
    allow = [*ui.profile_routes("restricted"), "os.open"]
    app = _app(sandbox, runtime_bin, title="Links", profile="custom", native_allow_list=allow)
    with app.page("/"):
        html = ui.Html(
            f'<p>fine</p><a id="ext" href="{url}">remote</a>'
            f'<form id="frm" action="{url}/f"><button id="fb">go</button></form>'
        )
    await app.start()
    try:
        s = (await app.wait_for_window()).session
        await wait_sec(s)
        await drive(s, "waitExists", id=html.id)
        inner = (await sec(s, "innerHTML", id=html.id)).lower()
        assert "fine" in inner and "<form" not in inner and "<button" not in inner, inner
        before = await sec(s, "location")
        stubs_before = len(sandbox.stub_calls())

        def opened() -> bool:
            return any(url in " ".join(c) for c in sandbox.stub_calls()[stubs_before:])

        await drive(s, "clickSelector", selector="#ext")
        # Whichever comes first: the app window fetching the page (the bug) or
        # the system browser being asked to open it (the fix).
        await until(lambda: hits or opened(), timeout=10)
        assert hits == [] and opened()
        assert await sec(s, "location") == before
    finally:
        await app.shutdown()
        server.shutdown()

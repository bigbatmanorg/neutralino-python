"""Real-runtime behaviour of the editors family (P04.05, WebKitGTK).

CodeEditor (CodeMirror 6): real key presses reach Python debounced, Python
updates keep the caret, selection/selection_change, undo/redo by keys and
commands, Mod-S save, language switch with lazily loaded packs, read-only.
MarkdownEditor/Markdown, RichTextEditor: sanitised content in and out, links
limited to http(s)/mailto/#, malicious paste neutralised. CodeHighlight(Tabs),
DiffViewer, JsonViewer render offline. Every test checks that the page made no
request outside its own origin and reported no CSP violation or error.
"""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path
from typing import Any

import pytest

from neutralino import ui
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

EVIL_HTML = (
    "<p>safe <script>window.__pwned = 1</script>"
    '<img src="x" onerror="window.__pwned = 2">'
    '<a href="javascript:window.__pwned=3">bad link</a> '
    '<a href="https://ok.example/" onclick="window.__pwned = 4">good link</a>'
    '<iframe src="https://evil.example/"></iframe>'
    '<span onmouseover="window.__pwned = 5">hover</span></p>'
)
EVIL_MD = (
    "# Title\n\n"
    "<script>window.__pwned = 6</script>\n\n"
    '<img src="x" onerror="window.__pwned = 7">\n\n'
    "[js](javascript:window.__pwned=8) [web](https://ok.example/) [mail](mailto:a@b.example)\n\n"
    '<iframe src="https://evil.example/"></iframe>\n\n'
    '<div onclick="window.__pwned = 9">click</div>\n\n'
    "<style>body { display: none }</style>\n\n"
    "![remote](https://evil.example/x.png)\n\n"
    "**bold** and `code`\n"
)


def make_app(sandbox: native.Sandbox, runtime_bin: Path, title: str) -> ui.AsyncApplication:
    app = ui.AsyncApplication(
        title=title, width=1100, height=900, runtime=runtime_bin, env=sandbox.env()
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
    await asyncio.sleep(0.05)
    await s.drain()


def _xdo(sandbox: native.Sandbox, title: str, *args: str) -> None:
    """Real X input to the app window (private Xvfb)."""
    env = {**sandbox.env(), "DISPLAY": sandbox.display}
    win = subprocess.run(
        ["xdotool", "search", "--name", title], env=env, capture_output=True, text=True, check=True
    ).stdout.split()[-1]
    subprocess.run(["xdotool", "windowfocus", win], env=env, check=True)
    subprocess.run(["xdotool", *args], env=env, check=True)


def type_keys(sandbox: native.Sandbox, title: str, text: str) -> None:
    _xdo(sandbox, title, "type", "--delay", "15", text)


def press(sandbox: native.Sandbox, title: str, key: str) -> None:
    _xdo(sandbox, title, "key", "--clearmodifiers", key)


async def cm(s: WindowSession, comp: ui.Component) -> dict[str, Any]:
    return await drive(s, "ed_view", id=comp.id)


async def wait_cm(s: WindowSession, comp: ui.Component, **want: Any) -> dict[str, Any]:
    last: dict[str, Any] = {}

    async def ok() -> bool:
        nonlocal last
        try:
            last = await cm(s, comp)
        except Exception:
            return False
        return all(last.get(k) == v for k, v in want.items())

    try:
        await until(ok, timeout=15)
    except TimeoutError:
        raise AssertionError(f"{comp.TYPE} state {last} does not match {want}") from None
    return last


async def offline_and_clean(s: WindowSession) -> list[str]:
    """No request left the app's origin, no CSP violation, no page error."""
    res = await drive(s, "ed_resources")
    foreign = [u for u in res["urls"] if not u.startswith(res["origin"] + "/")]
    assert not foreign, foreign
    st = await drive(s, "state")
    assert not st["errors"], st["errors"]
    assert await drive(s, "ed_flag", name="__pwned") is None
    return list(res["urls"])


# ------------------------------------------------------------------ CodeEditor
async def test_code_editor_edit_caret_selection_undo_save_language_readonly(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "editors code editor"
    app = make_app(sandbox, runtime_bin, title)
    changes: list[str] = []
    saves: list[str] = []
    selections: list[Any] = []
    with app.page("/"), ui.Stack():
        ed = ui.CodeEditor(
            "x = 1\n",
            language="plain",
            label="Script",
            height=220,
            on_change=lambda e: changes.append(e.value),
            on_save=lambda e: saves.append(e.payload["value"]),
            on_selection_change=lambda e: selections.append(e.payload["value"]),
        )
    s = await mount(app)
    try:
        st = await wait_cm(s, ed, doc="x = 1\n")
        assert st["gutters"] == 1 and st["readOnly"] is None
        urls = (await drive(s, "ed_resources"))["urls"]
        assert not [u for u in urls if "/assets/python-" in u], "python pack loaded eagerly"

        # caret to the end via the Python command, then real typing
        ed.set_selection(6)
        ed.focus()
        await wait_cm(s, ed, head=6, focused=True)
        type_keys(sandbox, title, "y = 2")
        await until(lambda: ed.value == "x = 1\ny = 2", timeout=10)
        await settle(s)
        assert changes[-1] == "x = 1\ny = 2"
        assert 1 <= len(changes) <= 3, changes  # debounced, not one commit per key
        await until(lambda: ed.selection == (11, 11), timeout=10)
        assert selections[-1] == {"anchor": 11, "head": 11}

        # Python update before the caret: the caret moves with its text, no echo
        n_changes = len(changes)
        ed.value = "# head\n" + str(ed.value)
        st = await wait_cm(s, ed, doc="# head\nx = 1\ny = 2")
        assert (st["anchor"], st["head"]) == (18, 18)
        await settle(s)
        assert len(changes) == n_changes

        # undo by key: the typed run goes, the Python insert (not in history) stays
        press(sandbox, title, "ctrl+z")
        await wait_cm(s, ed, doc="# head\nx = 1\n")
        await until(lambda: ed.value == "# head\nx = 1\n", timeout=10)
        # redo / undo by command
        ed.redo()
        await until(lambda: ed.value == "# head\nx = 1\ny = 2", timeout=10)
        ed.undo()
        await until(lambda: ed.value == "# head\nx = 1\n", timeout=10)
        ed.redo()
        await until(lambda: ed.value == "# head\nx = 1\ny = 2", timeout=10)

        # Mod-S save carries the document (committed first)
        ed.focus()
        await wait_cm(s, ed, focused=True)
        press(sandbox, title, "ctrl+s")
        await until(lambda: saves, timeout=10)
        assert saves == ["# head\nx = 1\ny = 2"]

        # selection from Python (string indices, astral characters included)
        ed.value = "\U0001f600ab"
        await wait_cm(s, ed, doc="\U0001f600ab")
        ed.set_selection(1, 3)
        st = await wait_cm(s, ed, anchor=2, head=4)  # UTF-16 in the page
        await until(lambda: ed.selection == (1, 3), timeout=10)
        assert selections[-1] == {"anchor": 1, "head": 3}

        # language switch: the python pack is a lazy chunk of the packaged renderer
        ed.value = "def f(x):\n    return x\n"
        ed.language = "python"
        st = await wait_cm(s, ed, langReady="python")
        st = await cm(s, ed)
        assert st["keywords"] >= 2, st
        urls = await offline_and_clean(s)
        assert [u for u in urls if "/assets/python-" in u], urls

        # read-only: real typing does not change the document or reach Python
        ed.read_only = True
        await wait_cm(s, ed, readOnly="true")
        ed.focus()
        await wait_cm(s, ed, focused=True)
        n_changes = len(changes)
        type_keys(sandbox, title, "zzz")
        await asyncio.sleep(0.6)
        await settle(s)
        assert (await cm(s, ed))["doc"] == "def f(x):\n    return x\n"
        assert len(changes) == n_changes
        ed.line_numbers = False
        await wait_cm(s, ed, gutters=0)
        await offline_and_clean(s)
    finally:
        await app.shutdown()


def _assert_safe(html: str) -> None:
    low = html.lower()
    for bad in ("<script", "<iframe", "<style", "onerror", "onclick", "onmouseover", "javascript:"):
        assert bad not in low, (bad, html)


# ------------------------------------------------------- Markdown / MarkdownEditor
async def test_markdown_and_markdown_editor_render_sanitised_preview(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "editors markdown"
    app = make_app(sandbox, runtime_bin, title)
    changes: list[str] = []
    saves: list[str] = []
    with app.page("/"), ui.Stack():
        md = ui.Markdown(EVIL_MD)
        with ui.Typography():
            ui.Title("Typography wrapper", order=4)
        me = ui.MarkdownEditor(
            "# Notes\n",
            mode="split",
            height=200,
            on_change=lambda e: changes.append(e.value),
            on_save=lambda e: saves.append(e.payload["value"]),
        )
    s = await mount(app)
    try:
        sel = f'[data-ui-id="{md.id}"] [data-markdown]'
        await drive(s, "waitSelector", selector=sel, timeout=15000)
        html = await drive(s, "ed_html", selector=sel)
        _assert_safe(html)
        assert "<h1" in html and "<strong>bold</strong>" in html and "<code>code</code>" in html
        assert 'href="https://ok.example/"' in html and 'target="_blank"' in html
        assert 'href="mailto:a@b.example"' in html
        assert "evil.example" not in html  # remote image src and iframe removed
        assert "data-ui-blocked" in html  # the javascript: link kept its text, lost its href
        assert await drive(s, "count", selector=f'[data-ui-id="{md.id}"].mantine-Typography-root')
        # clicking the neutralised link does nothing (no navigation, no script)
        await drive(s, "clickSelector", selector=f"{sel} a[data-ui-blocked]")
        await asyncio.sleep(0.2)
        assert (await drive(s, "state"))["status"] == "ready"

        # Python update re-renders (still sanitised)
        md.markdown = "plain *after*"
        await drive(s, "waitSelector", selector=f"{sel} em", text="after", timeout=10000)

        # MarkdownEditor: real typing reaches Python and the live preview
        prev = f'[data-ui-id="{me.id}"] [data-markdown-preview]'
        await drive(s, "waitSelector", selector=f"{prev} h1", text="Notes", timeout=15000)
        me.set_selection(len("# Notes\n"))
        me.focus()
        await wait_cm(s, me, focused=True)
        type_keys(sandbox, title, "**hi** there")
        await drive(s, "waitSelector", selector=f"{prev} strong", text="hi", timeout=10000)
        await until(lambda: me.value == "# Notes\n**hi** there", timeout=10)
        await settle(s)
        assert changes and changes[-1] == "# Notes\n**hi** there"
        press(sandbox, title, "ctrl+s")
        await until(lambda: saves == ["# Notes\n**hi** there"], timeout=10)

        # hostile Markdown from Python: the preview is sanitised
        me.value = EVIL_MD
        await drive(s, "waitSelector", selector=f"{prev} h1", text="Title", timeout=10000)
        await asyncio.sleep(0.2)
        _assert_safe(await drive(s, "ed_html", selector=prev))
        me.mode = "preview"
        await drive(s, "waitSelector", selector=f'[data-ui-id="{me.id}"] .cm-editor', present=False)
        await offline_and_clean(s)
    finally:
        await app.shutdown()


# ------------------------------------------------------------------ RichTextEditor
async def test_rich_text_editor_toolbar_sanitising_paste_links_json(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "editors rich text"
    app = make_app(sandbox, runtime_bin, title)
    changes: list[Any] = []
    with app.page("/"), ui.Stack():
        rte = ui.RichTextEditor(
            "<p>hello world</p>", label="Body", on_change=lambda e: changes.append(e.value)
        )
        link_ed = ui.RichTextEditor("<p>site</p>", toolbar=["link", "unlink", "|", "bold"])
        rj = ui.RichTextEditor(
            {
                "type": "doc",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [
                            {
                                "type": "text",
                                "text": "bad",
                                "marks": [
                                    {"type": "link", "attrs": {"href": "javascript:alert(1)"}}
                                ],
                            },
                            {
                                "type": "text",
                                "text": " good",
                                "marks": [
                                    {"type": "link", "attrs": {"href": "https://ok.example/"}}
                                ],
                            },
                        ],
                    }
                ],
            },
            output_format="json",
        )
    s = await mount(app)
    pm = f'[data-ui-id="{rte.id}"] .ProseMirror'
    try:
        await drive(s, "waitSelector", selector=pm, timeout=15000)
        # formatting via the toolbar
        assert (await drive(s, "ed_selectAll", selector=pm)).strip() == "hello world"
        await asyncio.sleep(0.1)
        await drive(
            s, "clickSelector", selector=f'[data-ui-id="{rte.id}"] button[aria-label="Bold"]'
        )
        await until(lambda: rte.value == "<p><strong>hello world</strong></p>", timeout=10)

        # hostile HTML from Python: sanitised before the editor sees it
        rte.value = EVIL_HTML
        await drive(s, "waitSelector", selector=f"{pm} a", text="good link", timeout=10000)
        shown = await drive(s, "ed_html", selector=pm)
        _assert_safe(shown)
        assert 'href="https://ok.example/"' in shown and "bad link" in shown
        # ... and on the way out after a real edit
        rte.focus()
        await until(lambda: drive(s, "activeIn", id=rte.id))
        press(sandbox, title, "ctrl+End")
        type_keys(sandbox, title, "!")
        await until(lambda: isinstance(rte.value, str) and "!" in rte.value, timeout=10)
        out = str(rte.value)
        _assert_safe(out)
        assert 'href="https://ok.example/"' in out and "safe" in out

        # paste of malicious HTML is neutralised
        r = await drive(
            s,
            "ed_paste",
            selector=pm,
            html=(
                '<p>pasted <a href="javascript:window.__pwned=10">jslink</a>'
                '<img src="x" onerror="window.__pwned=11"><script>window.__pwned=12</script>'
                '<b onclick="window.__pwned=13">boldpaste</b></p>'
            ),
            text="pasted",
        )
        assert r["prevented"], r
        await until(lambda: "boldpaste" in str(rte.value), timeout=10)
        _assert_safe(str(rte.value))
        _assert_safe(await drive(s, "ed_html", selector=pm))

        # undo by command
        before = str(rte.value)
        rte.undo()
        await until(lambda: str(rte.value) != before and "boldpaste" not in str(rte.value))

        # link control: http(s) accepted, javascript: refused
        lpm = f'[data-ui-id="{link_ed.id}"] .ProseMirror'
        await drive(s, "ed_selectAll", selector=lpm)
        await asyncio.sleep(0.1)
        await drive(
            s, "clickSelector", selector=f'[data-ui-id="{link_ed.id}"] button[aria-label="Link"]'
        )
        await drive(
            s, "ed_fillEnter", selector='input[aria-label="Enter URL"]', text="javascript:alert(1)"
        )
        await asyncio.sleep(0.3)
        assert await drive(s, "count", selector=f"{lpm} a") == 0
        await drive(s, "ed_selectAll", selector=lpm)
        await asyncio.sleep(0.1)
        await drive(
            s, "clickSelector", selector=f'[data-ui-id="{link_ed.id}"] button[aria-label="Link"]'
        )
        await drive(
            s, "ed_fillEnter", selector='input[aria-label="Enter URL"]', text="https://ok.example/"
        )
        await until(lambda: 'href="https://ok.example/"' in str(link_ed.value), timeout=10)

        # JSON documents: unsafe link marks dropped on the way in and out
        jpm = f'[data-ui-id="{rj.id}"] .ProseMirror'
        await drive(s, "waitSelector", selector=f"{jpm} a", text="good", timeout=10000)
        assert await drive(s, "count", selector=f"{jpm} a") == 1
        rj.focus()
        await until(lambda: drive(s, "activeIn", id=rj.id))
        press(sandbox, title, "ctrl+End")
        type_keys(sandbox, title, "Z")
        await until(lambda: isinstance(rj.value, dict) and "Z" in str(rj.value), timeout=10)
        assert rj.value["type"] == "doc"  # type: ignore[index]
        assert "javascript" not in str(rj.value) and "https://ok.example/" in str(rj.value)

        # read-only: no toolbar, not editable
        rte.read_only = True
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{rte.id}"] .mantine-RichTextEditor-toolbar',
            present=False,
        )
        assert await drive(s, "selAttr", selector=pm, name="contenteditable") == "false"
        await offline_and_clean(s)
    finally:
        await app.shutdown()


# ------------------------------------------------- CodeHighlight / Diff / JsonViewer
async def test_code_highlight_tabs_diff_json_viewer_render_offline(
    sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    title = "editors highlight"
    app = make_app(sandbox, runtime_bin, title)
    tabs_log: list[Any] = []
    selected: list[Any] = []
    data = {"order": {"id": 7, "items": [{"sku": "A1", "qty": 2}]}, "user": None}
    with app.page("/"), ui.Stack():
        ch = ui.CodeHighlight(
            "def f():\n    return 'x'\n", language="python", with_line_numbers=True
        )
        inline = ui.CodeHighlight("SELECT 1", language="sql", inline=True)
        tabs = ui.CodeHighlightTabs(
            code=[
                {"file_name": "a.py", "language": "python", "code": "import os"},
                {"file_name": "b.json", "language": "json", "code": '{"k": true}'},
            ],
            on_change=lambda e: tabs_log.append(e.value),
        )
        diff = ui.DiffViewer("alpha\nbeta\ngamma\n", "alpha\nBETA\ngamma\ndelta\n")
        jv = ui.JsonViewer(
            data,
            default_expand_depth=3,
            with_types=True,
            on_select=lambda e: selected.append(e.payload["value"]),
        )
    s = await mount(app)
    try:
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{ch.id}"] [data-highlighted="python"]',
            timeout=15000,
        )
        assert await drive(s, "count", selector=f'[data-ui-id="{ch.id}"] .tok-keyword') >= 2
        await drive(
            s,
            "waitSelector",
            selector=f'[data-ui-id="{inline.id}"][data-highlighted="sql"]',
            timeout=15000,
        )
        # tabs: a click reaches Python, Python selects back
        tsel = f'[data-ui-id="{tabs.id}"]'
        await drive(s, "waitSelector", selector=f"{tsel} .tok-keyword", timeout=15000)
        await drive(s, "clickText", selector=f"{tsel} button, {tsel} [role=tab]", text="b.json")
        await until(lambda: tabs.value == 1, timeout=10)
        await until(lambda: tabs_log == [1], timeout=10)
        await drive(s, "waitSelector", selector=f"{tsel} [data-highlighted='json']", timeout=10000)
        tabs.value = 0
        await drive(
            s, "waitSelector", selector=f"{tsel} [data-highlighted='python']", timeout=10000
        )
        # diff: both versions shown, updates from Python
        dtext = await drive(s, "text", id=diff.id)
        assert "BETA" in dtext and "beta" in dtext and "delta" in dtext
        diff.current_value = "alpha\nomega\n"
        await until(lambda: _contains(s, diff, "omega"), timeout=10)
        # json viewer: clicking a value sends its path; Python resolves it
        await drive(s, "clickText", selector=f'[data-ui-id="{jv.id}"] *', text="7")
        await until(lambda: selected, timeout=10)
        assert selected[-1] == ["order", "id"]
        assert jv.value_at(selected[-1]) == 7
        await offline_and_clean(s)
    finally:
        await app.shutdown()


async def _contains(s: WindowSession, comp: ui.Component, text: str) -> bool:
    return text in (await drive(s, "text", id=comp.id))

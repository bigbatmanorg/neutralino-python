"""F02C ``ui.StreamingText``, ``ui.StreamingMarkdown`` and ``ui.LogViewer`` on the
real runtime (private Xvfb, WebKitGTK, X11).

Acceptance A-F02C-01 and A-F02C-02 (native part): 100,000 characters of Markdown in
token-sized deltas (final page HTML equal to ``ui.Markdown``'s, page update rate,
real clicks answered during the stream), 1 MB of multi-byte text with a page-side
SHA-256, three concurrent streams, sanitising of model text, reset, fail and reload,
scroll intent with real wheel input, the ``streaming_chat`` example end to end (real
clicks on Ask and Stop, a local fake SSE server), and a LogViewer with 100,000
records (dropped count, bounded DOM rows, filters, search, follow, scroll latency).

The page probes (``streaming_driver.mjs``) read the adapters' DOM and tap the text
stream items the page receives. Screenshots and ``measurements.json`` go to
``reports/final-cycle/F02C/evidence/linux/`` when ``NEUTRALINO_STREAMING_EVIDENCE=1``,
otherwise to the test's temporary directory (normal runs leave the repository
unchanged).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import importlib.util
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError
from neutralino.ui._session import WindowSession
from tests.support import native
from tests.ui.support import DRIVER, drive, until, wait_driver

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
PROBES = Path(__file__).with_name("streaming_driver.mjs")
EVIDENCE = REPO / "reports" / "final-cycle" / "F02C" / "evidence" / "linux"
PATTERNS = REPO / "examples" / "patterns"


# ---------------------------------------------------------------- harness
def out_dir(tmp_path: Path) -> Path:
    if os.environ.get("NEUTRALINO_STREAMING_EVIDENCE") == "1":
        EVIDENCE.mkdir(parents=True, exist_ok=True)
        return EVIDENCE
    return tmp_path


def record(tmp_path: Path, name: str, values: dict[str, Any]) -> None:
    """Merge one test's numbers into ``measurements.json`` (keyed by test)."""
    path = out_dir(tmp_path) / "measurements.json"
    data: dict[str, Any] = json.loads(path.read_text()) if path.exists() else {}
    data[name] = {**values, "python": sys.version.split()[0]}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


@contextlib.asynccontextmanager
async def stream_app(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    title: str,
    build: Callable[[], Any],
    **kwargs: Any,
) -> AsyncIterator[tuple[ui.AsyncApplication, ui.Window]]:
    app = ui.AsyncApplication(
        title=title,
        width=kwargs.pop("width", 900),
        height=kwargs.pop("height", 700),
        runtime=runtime_bin,
        env=sandbox.env(),
        **kwargs,
    )
    app.add_js_module(DRIVER)
    app.add_js_module(PROBES)
    app.page("/")(build)
    async with started(app) as w:
        yield app, w


@contextlib.asynccontextmanager
async def started(app: ui.AsyncApplication) -> AsyncIterator[ui.Window]:
    await app.start()
    try:
        w = await app.wait_for_window()
        await wait_driver(w.session)
        await w.session.drain()
        yield w
    finally:
        await app.shutdown()


async def info(s: WindowSession, c: ui.Component) -> dict[str, Any]:
    return await drive(s, "st_info", id=c.id)


async def mounted(s: WindowSession, *comps: ui.Component) -> None:
    """The adapters are a lazy chunk: wait until each body is in the DOM and its
    text stream is open."""

    async def ready(c: ui.Component) -> bool:
        try:
            got = await info(s, c)
            return bool(got and got["hasBody"]) and bool(
                (await drive(s, "st_tap", id=c.id))["streams"]
            )
        except RpcError:
            return False

    for c in comps:
        await until(lambda c=c: ready(c), timeout=20)


async def wait_status(s: WindowSession, c: ui.Component, want: str, timeout: float = 30) -> None:
    last: dict[str, Any] = {}

    async def check() -> bool:
        nonlocal last
        last = await info(s, c)
        return last["status"] == want

    try:
        await until(check, timeout=timeout, interval=0.05)
    except TimeoutError:
        raise AssertionError(f"{c.id}: status not {want!r}: {last!r}") from None


def xdo(sandbox: native.Sandbox, *args: str) -> str:
    return subprocess.run(
        ["xdotool", *args],
        env=sandbox.env(),
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout


def xwin(sandbox: native.Sandbox, title: str) -> str:
    return xdo(sandbox, "search", "--name", f"^{title}$").split()[-1]


def x_click_at(sandbox: native.Sandbox, title: str, x: float, y: float, button: str = "1") -> None:
    """A real X pointer click at window-relative page coordinates."""
    win = xwin(sandbox, title)
    xdo(sandbox, "windowfocus", "--sync", win)
    xdo(sandbox, "mousemove", "--window", win, str(int(x)), str(int(y)), "click", button)


async def click(s: WindowSession, sandbox: native.Sandbox, title: str, comp: ui.Component) -> None:
    r = await drive(s, "rect", id=comp.id)
    x_click_at(sandbox, title, r["x"] + r["w"] / 2, r["y"] + r["h"] / 2)


async def click_selector(
    s: WindowSession, sandbox: native.Sandbox, title: str, selector: str, index: int = 0
) -> None:
    r = await drive(s, "sel_rect", selector=selector, index=index)
    assert r is not None, selector
    x_click_at(sandbox, title, r["x"] + r["w"] / 2, r["y"] + r["h"] / 2)


def wheel(
    sandbox: native.Sandbox, title: str, x: float, y: float, button: str, repeat: int
) -> None:
    """Real wheel input: X buttons 4 (up) and 5 (down) over a point of the page."""
    win = xwin(sandbox, title)
    xdo(sandbox, "windowfocus", "--sync", win)
    xdo(sandbox, "mousemove", "--window", win, str(int(x)), str(int(y)))
    xdo(sandbox, "click", "--repeat", str(repeat), "--delay", "15", button)


async def screenshot(s: WindowSession, sandbox: native.Sandbox, path: Path) -> None:
    await drive(s, "st_frames", n=3)
    subprocess.run(
        ["import", "-display", sandbox.display, "-window", "root", str(path)],
        check=True,
        timeout=30,
    )
    assert path.stat().st_size > 2000, path


async def no_page_errors(s: WindowSession) -> None:
    st = await drive(s, "state")
    assert st["errors"] == [], st["errors"]


# ------------------------------------------------------------- test data
def mixed_markdown(total: int, seed: int) -> str:
    """``total`` characters of mixed GitHub-flavoured Markdown: headings, lists,
    tables, code fences, links, quotes, Unicode and emoji (cut at ``total``)."""
    rng = random.Random(seed)
    words = [
        "stream",
        "token",
        "delta",
        "frame",
        "page",
        "Python",
        "é",
        "中文",
        "😀",
        "naïve",
        "Ωμέγα",
    ]
    parts: list[str] = []
    size = 0
    i = 0
    while size < total:
        w = " ".join(rng.choice(words) for _ in range(8))
        kind = i % 7
        if kind == 0:
            block = f"## Section {i} 🚀 {w}\n\n"
        elif kind == 1:
            block = f"Paragraph {i}: **bold {w}** and `code {i}` with a [link {i}](https://example.org/p/{i}) — {w}.\n\n"
        elif kind == 2:
            block = f"- item {i} {w}\n- second *{w}*\n  - nested {i}\n- third ✓\n\n"
        elif kind == 3:
            block = f"| col {i} | value | note |\n|---|---:|:---:|\n| a{i} | {i * 3} | {w} |\n| b{i} | {i * 7} | 😀 |\n\n"
        elif kind == 4:
            block = f"```python\ndef f_{i}(x):\n    return x * {i}  # {w}\n```\n\n"
        elif kind == 5:
            block = f"1. first {i}\n2. second {w}\n3. third\n\n> quote {i}: {w}\n\n"
        else:
            block = (
                f"Mixed {i}: <em>inline html</em> ~~struck~~ {w} https://example.org/auto/{i}\n\n"
            )
        parts.append(block)
        size += len(block)
        i += 1
    return "".join(parts)[:total]


def token_deltas(text: str, seed: int, lo: int = 1, hi: int = 8) -> list[str]:
    rng = random.Random(seed)
    out: list[str] = []
    i = 0
    while i < len(text):
        n = rng.randint(lo, hi)
        out.append(text[i : i + n])
        i += n
    return out


def multibyte_text(nbytes: int, seed: int) -> str:
    """About ``nbytes`` of UTF-8 lines mixing 1-, 2-, 3- and 4-byte characters."""
    rng = random.Random(seed)
    alphabet = "abcdefghij KLMNOP 0123 éüßñ Ωπλ 中文字符 日本語 😀🎉🚀 𝄞"
    lines: list[str] = []
    size = 0
    n = 0
    while size < nbytes:
        line = (
            f"{n:06d} " + "".join(rng.choice(alphabet) for _ in range(rng.randint(10, 90))) + "\n"
        )
        lines.append(line)
        size += len(line.encode())
        n += 1
    return "".join(lines)


# ============================================ 1. 100k Markdown in token deltas
@pytest.mark.serial  # click-latency bound: measured without parallel gate load
async def test_markdown_100k_token_deltas_equals_markdown_rate_and_clicks(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream md 100k"
    text = mixed_markdown(100_000, seed=20261206)
    deltas = token_deltas(text, seed=7)
    holder: dict[str, Any] = {}
    clicks: list[float] = []

    def build() -> None:
        holder["b"] = ui.Button("ping", on_click=lambda: clicks.append(time.monotonic()))
        holder["paced"] = ui.StreamingMarkdown(height=300)
        holder["fast"] = ui.StreamingMarkdown(height=120)
        holder["md"] = ui.Markdown("")

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, paced, fast, button = w.session, holder["paced"], holder["fast"], holder["b"]
        await mounted(s, paced, fast)
        await drive(s, "obs_start", id=paced.id, key="paced")
        await drive(s, "obs_start", id=fast.id, key="fast")
        # baseline: the same real click with nothing streaming (xdotool start-up included)
        baseline: list[float] = []
        for _ in range(3):
            n = len(clicks)
            c0 = time.monotonic()
            await click(s, sandbox, title, button)
            await until(lambda n=n: len(clicks) > n, timeout=5)
            baseline.append(clicks[-1] - c0)

        # (a) paced at PACE characters per second (a stream that lasts a few
        # seconds, far faster than a model): update rate and clicks during it
        def produce_paced() -> float:
            t0 = time.monotonic()
            sent = 0
            for i, d in enumerate(deltas):
                paced.append(d)
                sent += len(d)
                if i % 32 == 31:
                    ahead = sent / PACE - (time.monotonic() - t0)
                    if ahead > 0:
                        time.sleep(ahead)
            return time.monotonic() - t0

        t0 = time.monotonic()
        producer = asyncio.create_task(asyncio.to_thread(produce_paced))
        latencies: list[float] = []
        shot_mid = False
        try:
            # real X clicks while the stream runs: each must reach the Python handler
            while not producer.done():
                if not shot_mid and paced_progress(paced) > 0.3:
                    await screenshot(s, sandbox, out_dir(tmp_path) / "01-markdown-mid-stream.png")
                    shot_mid = True
                n = len(clicks)
                c0 = time.monotonic()
                await click(s, sandbox, title, button)
                await until(lambda n=n: len(clicks) > n, timeout=5)
                latencies.append(clicks[-1] - c0)
                await asyncio.sleep(0.15)
            paced_s = await producer
        finally:
            producer.cancel()
        paced.finish()
        await wait_status(s, paced, "finished", timeout=60)
        paced_total_s = time.monotonic() - t0
        obs_paced = await drive(s, "obs_get", key="paced")
        tap_paced = await drive(s, "st_tap", id=paced.id)

        # (b) as fast as possible: every delta appended back to back, then finish
        def produce_fast() -> float:
            t0 = time.monotonic()
            for d in deltas:
                fast.append(d)
            fast.finish()
            return time.monotonic() - t0

        t1 = time.monotonic()
        fast_append_s = await asyncio.to_thread(produce_fast)
        await wait_status(s, fast, "finished", timeout=60)
        fast_total_s = time.monotonic() - t1
        obs_fast = await drive(s, "obs_get", key="fast")
        tap_fast = await drive(s, "st_tap", id=fast.id)

        assert paced.markdown == text and fast.markdown == text
        md = holder["md"]
        md.update(markdown=text)
        want = await markdown_html(s, md)
        assert await drive(s, "st_html", id=paced.id, _timeout=30) == want
        assert await drive(s, "st_html", id=fast.id, _timeout=30) == want
        for tap in (tap_paced, tap_fast):
            assert tap["chars"] == len(text) and tap["resets"] == 0
            assert tap["finishes"] == [{"status": "finished", "message": ""}]
            assert [x["from"] for x in tap["streams"]] == [0]
        assert obs_paced["violations"] == [] and obs_fast["violations"] == []
        assert obs_paced["callbacks"] >= 20, obs_paced  # progressive, not one final paint
        assert obs_paced["rateHz"] <= 60, obs_paced
        assert obs_fast["rateHz"] <= 60, obs_fast
        assert len(latencies) >= 3, latencies
        assert max(latencies) < CLICK_BOUND_S, latencies
        await no_page_errors(s)
        await screenshot(s, sandbox, out_dir(tmp_path) / "02-markdown-final.png")
        record(
            tmp_path,
            "markdown_100k",
            {
                "characters": len(text),
                "deltas": len(deltas),
                "delta_chars": "1..8",
                "paced": {
                    "chars_per_s": PACE,
                    "append_s": round(paced_s, 3),
                    "total_s": round(paced_total_s, 3),
                    "text_stream_items": tap_paced["textItems"],
                    "item_rate_hz": round(
                        (tap_paced["textItems"] - 1) / (tap_paced["spanMs"] / 1000), 1
                    ),
                    "dom_update_callbacks": obs_paced["callbacks"],
                    "dom_update_rate_hz": round(obs_paced["rateHz"], 1),
                    "click_latency_s": [round(x, 3) for x in latencies],
                    "idle_click_latency_s": [round(x, 3) for x in baseline],
                },
                "unpaced": {
                    "append_s": round(fast_append_s, 3),
                    "total_s": round(fast_total_s, 3),
                    "text_stream_items": tap_fast["textItems"],
                    "dom_update_callbacks": obs_fast["callbacks"],
                    "dom_update_span_s": round(obs_fast["spanMs"] / 1000, 3),
                    "dom_update_rate_hz": round(obs_fast["rateHz"], 1),
                },
                "final_html_equals_markdown": True,
            },
        )


PACE = 25_000
"""Characters per second of the paced producer (about 6,000 tokens per second)."""
CLICK_BOUND_S = 0.5
"""A real click must reach its Python handler within this while text streams."""


def paced_progress(c: ui.StreamingMarkdown) -> float:
    return len(c.markdown) / 100_000


async def markdown_html(s: WindowSession, md: ui.Markdown, timeout: float = 20) -> str:
    """innerHTML of a ``ui.Markdown`` once it shows ``md``'s current text."""
    await s.drain()
    want = md.get_prop("markdown")

    async def ready() -> bool:
        # a Markdown added after mount waits for its lazy chunk: no element yet
        return await drive(s, "propOf", id=md.id, prop="markdown", _timeout=30) == want and (
            await drive(s, "exists", id=md.id)
        )

    await until(ready, timeout=timeout, interval=0.1)
    await drive(s, "st_frames", n=2)  # React commits the new prop within a frame
    return await drive(s, "md_html", id=md.id, _timeout=30)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ===================================================== 2. 1 MB of StreamingText
async def test_text_one_megabyte_multibyte_page_hash_equals_python(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream text 1mb"
    text = multibyte_text(1_000_000, seed=11)
    assert len(text) < 1_000_000 < len(text.encode())  # fewer code points than bytes
    rng = random.Random(3)
    holder: dict[str, ui.StreamingText] = {}

    def build() -> None:
        holder["t"] = ui.StreamingText(height=400, monospace=True)

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, st = w.session, holder["t"]
        await mounted(s, st)

        def produce() -> int:
            n = i = 0
            while i < len(text):
                k = rng.randint(1, 4000)
                st.append(text[i : i + k])
                i += k
                n += 1
            st.finish()
            return n

        t0 = time.monotonic()
        appends = await asyncio.to_thread(produce)
        await wait_status(s, st, "finished", timeout=120)
        duration = time.monotonic() - t0
        assert st.text == text
        page = await drive(s, "st_digest", id=st.id, _timeout=60)
        assert page == {
            "codePoints": len(text),
            "bytes": len(text.encode()),
            "sha256": sha(text),
        }
        tap = await drive(s, "st_tap", id=st.id)
        assert tap["chars"] == len(text) and tap["resets"] == 0
        assert [x["from"] for x in tap["streams"]] == [0]
        await no_page_errors(s)
        record(
            tmp_path,
            "text_1mb",
            {
                "utf8_bytes": len(text.encode()),
                "code_points": len(text),
                "appends": appends,
                "text_stream_items": tap["textItems"],
                "total_s": round(duration, 3),
                "page_sha256_matches": True,
            },
        )


# ================================================ 3. three concurrent streams
async def test_three_concurrent_markdown_streams_each_complete_and_in_order(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream three"
    texts = [f"# Stream {k}\n\n" + mixed_markdown(20_000, seed=100 + k) for k in range(3)]
    holder: dict[str, list[Any]] = {"sm": [], "md": []}

    def build() -> None:
        with ui.Group(grow=True, align="flex-start"):
            for _ in range(3):
                holder["sm"].append(ui.StreamingMarkdown(height=260))
        for _ in range(3):
            holder["md"].append(ui.Markdown(""))

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s = w.session
        sms: list[ui.StreamingMarkdown] = holder["sm"]
        await mounted(s, *sms)

        def produce(k: int) -> None:
            for i, d in enumerate(token_deltas(texts[k], seed=k)):
                sms[k].append(d)
                if i % 16 == 15:
                    time.sleep(0.004)
            sms[k].finish()

        t0 = time.monotonic()
        await asyncio.gather(*(asyncio.to_thread(produce, k) for k in range(3)))
        for c in sms:
            await wait_status(s, c, "finished", timeout=60)
        duration = time.monotonic() - t0
        items: list[int] = []
        for k, c in enumerate(sms):
            md = holder["md"][k]
            md.update(markdown=texts[k])
            want = await markdown_html(s, md)
            assert c.markdown == texts[k]
            assert await drive(s, "st_html", id=c.id, _timeout=30) == want, k
            shown = await drive(s, "st_text", id=c.id)
            assert shown.startswith(f"Stream {k}")
            # sections appear in their source order
            nums = [int(m) for m in re.findall(r"Section (\d+) ", shown)]
            assert nums == sorted(nums) and len(nums) > 10
            tap = await drive(s, "st_tap", id=c.id)
            assert tap["chars"] == len(texts[k]) and tap["resets"] == 0
            items.append(tap["textItems"])
        await no_page_errors(s)
        record(
            tmp_path,
            "three_concurrent",
            {
                "characters_each": [len(t) for t in texts],
                "text_stream_items": items,
                "total_s": round(duration, 3),
                "final_html_equals_markdown": True,
            },
        )


# ============================================================ 4. sanitizer
HOSTILE = (
    "Model says hello.\n\n"
    "<script>window.__pwned=1</script>\n\n"
    'Inline <img src=x onerror="window.__pwned=1"> image.\n\n'
    "[x](javascript:window.__pwned=1) and [ok](https://example.org/ok)\n\n"
    '<iframe src="https://example.org/frame" onload="window.__pwned=1"></iframe>\n\n'
    "<div><script>window.__pwned=2</script></div>\n\n"
    "The end.\n"
)


async def test_hostile_model_text_is_sanitized_during_and_after_the_stream(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream hostile"
    holder: dict[str, Any] = {}

    def build() -> None:
        holder["sm"] = ui.StreamingMarkdown(height=240)
        holder["st"] = ui.StreamingText(height=160)
        holder["md"] = ui.Markdown("")

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, sm, st = w.session, holder["sm"], holder["st"]
        await mounted(s, sm, st)
        await drive(s, "obs_start", id=sm.id, key="sm")
        await drive(s, "obs_start", id=st.id, key="st")

        def produce() -> None:
            # 3-character deltas split every tag; the pauses let the page apply
            # many partial states (an open "<scr", a half attribute, ...)
            for d in token_deltas(HOSTILE, seed=5, lo=3, hi=3):
                sm.append(d)
                st.append(d)
                time.sleep(0.01)
            sm.finish()
            st.finish()

        await asyncio.to_thread(produce)
        await wait_status(s, sm, "finished")
        await wait_status(s, st, "finished")

        # the image's load ends (an error for "x"); a kept onerror would run then
        async def images_done() -> bool:
            imgs = await drive(s, "images", id=sm.id)
            return bool(imgs) and all(i["complete"] for i in imgs)

        await until(images_done, timeout=10)
        await drive(s, "st_frames", n=3)
        imgs = await drive(s, "images", id=sm.id)
        assert all(a in ("src", "alt") for i in imgs for a in i["attrs"]), imgs
        obs = await drive(s, "obs_get", key="sm")
        assert obs["checks"] >= 20, obs  # many intermediate states were inspected
        assert obs["violations"] == [], obs["violations"]
        assert (await drive(s, "obs_get", key="st"))["violations"] == []
        assert await drive(s, "forbidden", id=sm.id) == []
        assert await drive(s, "forbidden", id=st.id) == []
        assert await drive(s, "pwned") is None
        html = await drive(s, "st_html", id=sm.id)
        assert "javascript:" not in html and "onerror" not in html
        assert 'href="https://example.org/ok"' in html
        # StreamingText shows the text itself, as text
        assert await drive(s, "st_text", id=st.id) == HOSTILE
        md = holder["md"]
        md.update(markdown=HOSTILE)
        assert html == await markdown_html(s, md)
        await no_page_errors(s)
        record(
            tmp_path,
            "sanitizer",
            {"intermediate_states_checked": obs["checks"], "violations": 0, "pwned": None},
        )


# ================================================ 5. reset, fail and reload
async def test_reset_mid_stream_after_finish_and_fail(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream reset"
    holder: dict[str, Any] = {}

    def build() -> None:
        holder["st"] = ui.StreamingText(height=160)
        holder["sm"] = ui.StreamingMarkdown(height=160)
        holder["md"] = ui.Markdown("")

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, st, sm = w.session, holder["st"], holder["sm"]
        await mounted(s, st, sm)

        # reset in the middle of a stream: nothing of the old text survives
        stop = threading.Event()

        def old_lines() -> None:
            i = 0
            while not stop.is_set():
                st.append(f"old line {i:05d}\n")
                i += 1
                time.sleep(0.005)

        producer = asyncio.create_task(asyncio.to_thread(old_lines))
        try:
            await until(lambda: len(st.text) > 2000, timeout=10)

            async def page_has_old() -> bool:
                return "old line" in await drive(s, "st_text", id=st.id)

            await until(page_has_old, timeout=10)
            stop.set()
            await producer
        finally:
            stop.set()
        st.reset("NEW START\n")
        for i in range(200):
            st.append(f"new line {i:03d}\n")
        st.finish()
        await wait_status(s, st, "finished")
        want = "NEW START\n" + "".join(f"new line {i:03d}\n" for i in range(200))
        assert st.text == want
        assert await drive(s, "st_text", id=st.id) == want
        tap = await drive(s, "st_tap", id=st.id)
        assert tap["resets"] >= 1, tap

        # reset after finish: the ended stream learns of it from textEpoch
        st.reset("after finish\n")
        st.append("more after finish\n")

        async def shows(c: ui.Component, text: str) -> bool:
            return await drive(s, "st_text", id=c.id) == text

        await until(lambda: shows(st, "after finish\nmore after finish\n"), timeout=10)
        assert (await info(s, st))["status"] == "streaming"
        st.finish()
        await wait_status(s, st, "finished")

        # the same for StreamingMarkdown: the final form is ui.Markdown's again
        first = "# First answer\n\n- one\n- two\n"
        second = "## Second answer\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\nDone *now*.\n"
        sm.append(first)
        sm.finish()
        await wait_status(s, sm, "finished")
        sm.reset(second[:10])
        await until(lambda: shows(sm, "Second\n"), timeout=10)  # "## Second " streaming
        sm.append(second[10:])
        sm.finish()
        await wait_status(s, sm, "finished")
        md = holder["md"]
        md.update(markdown=second)
        assert await drive(s, "st_html", id=sm.id) == await markdown_html(s, md)

        # fail(): the error line under the content
        st.reset("partial answer before the failure\n")
        st.fail("the model went away (HTTP 503)")
        await wait_status(s, st, "failed")
        got = await info(s, st)
        assert got["error"] == "the model went away (HTTP 503)"
        assert await drive(s, "st_text", id=st.id) == "partial answer before the failure\n"
        assert st.status == "failed" and st.error == "the model went away (HTTP 503)"
        await no_page_errors(s)
        await screenshot(s, sandbox, out_dir(tmp_path) / "03-failed.png")


async def _reload(s: WindowSession) -> None:
    gen = s.generation
    await drive(s, "reload")
    await until(lambda: s.generation == gen + 1, timeout=20)
    await wait_driver(s)
    await s.drain()


async def test_reload_mid_stream_shows_the_whole_text_once(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream reload"
    built: list[Any] = []
    text = "".join(f"L{i:05d} é中😀 {'.' * 30}\n" for i in range(6000))  # about 270 kB
    md_text = mixed_markdown(30_000, seed=9)

    def build() -> None:
        built.append(ui.StreamingText(height=200))
        built.append(ui.StreamingMarkdown(height=200))
        built.append(ui.Markdown(""))

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s = w.session
        st, sm, md = built[0], built[1], built[2]
        await mounted(s, st, sm)

        def produce() -> None:
            # paced (about 3 s) so the reload falls in the middle
            md_deltas = token_deltas(md_text, seed=2)
            lines = text.splitlines(keepends=True)
            per = len(md_deltas) // len(lines) + 1
            for i, line in enumerate(lines):
                st.append(line)
                for d in md_deltas[i * per : (i + 1) * per]:
                    sm.append(d)
                if i % 20 == 19:
                    time.sleep(0.01)
            st.finish()
            sm.finish()

        producer = asyncio.create_task(asyncio.to_thread(produce))
        try:

            async def page_has(n: int) -> bool:
                return (await info(s, st))["textLength"] > n

            await until(lambda: page_has(50_000), timeout=20)
            assert not producer.done(), "the reload must happen mid-stream"
            before = len(st.text)
            await _reload(s)
            await asyncio.wait_for(producer, timeout=60)
        finally:
            producer.cancel()
        assert built[:2] == [st, sm]  # the reloaded page shows the same components
        assert before < len(text)
        await mounted(s, st, sm)
        await wait_status(s, st, "finished")
        await wait_status(s, sm, "finished")
        page = await drive(s, "st_digest", id=st.id, _timeout=30)
        assert page == {"codePoints": len(text), "bytes": len(text.encode()), "sha256": sha(text)}
        tap = await drive(s, "st_tap", id=st.id)
        # the new page read the whole text once, from 0, in one stream
        assert [x["from"] for x in tap["streams"]] == [0] and tap["chars"] == len(text)
        md.update(markdown=md_text)
        assert await drive(s, "st_html", id=sm.id, _timeout=30) == await markdown_html(s, md)
        await no_page_errors(s)
        record(
            tmp_path,
            "reload_mid_stream",
            {
                "characters": len(text),
                "python_length_at_reload": before,
                "streams_after_reload": tap["streams"],
                "page_sha256_matches": True,
            },
        )


# ========================================================== 6. scroll intent
async def test_scroll_intent_follows_only_at_the_bottom(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "stream scroll"
    holder: dict[str, ui.StreamingText] = {}

    def build() -> None:
        holder["t"] = ui.StreamingText(height=220, monospace=True)

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, st = w.session, holder["t"]
        await mounted(s, st)
        stop = threading.Event()

        def lines() -> None:
            i = 0
            while not stop.is_set():
                st.append(f"line {i:05d}\n")
                i += 1
                time.sleep(0.05)  # about 20 lines/s: a wheel can catch up with it

        producer = asyncio.create_task(asyncio.to_thread(lines))

        async def scroll() -> dict[str, float]:
            return (await info(s, st))["scroll"]

        def gap(sc: dict[str, float]) -> float:
            return sc["height"] - (sc["top"] + sc["client"])

        try:
            # at the bottom the box follows the new text
            await until(lambda: _taller(scroll, 3 * 220), timeout=20)
            for _ in range(5):
                h = (await scroll())["height"]
                await until(lambda h=h: _taller(scroll, h + 40), timeout=10)
                sc = await scroll()
                assert gap(sc) <= 24, sc
                assert sc["top"] > 0
            r = await drive(s, "sel_rect", selector=f'[data-ui-id="{st.id}"] [data-stream-scroll]')
            cx, cy = r["x"] + r["w"] / 2, r["y"] + r["h"] / 2

            # the user scrolls up (real wheel): new text does not move the view
            wheel(sandbox, title, cx, cy, "4", 5)

            async def settled_up() -> dict[str, float] | None:
                a = (await scroll())["top"]
                await drive(s, "st_frames", n=6)  # a smooth-scroll animation has ended
                b = await scroll()
                return b if a == b["top"] and gap(b) > 24 else None

            top = (await until(settled_up, timeout=10))["top"]
            h = (await scroll())["height"]
            await until(lambda: _taller(scroll, h + 300), timeout=20)  # many lines later
            sc = await scroll()
            assert sc["top"] == top, (sc, top)
            assert gap(sc) > 300

            # back to the bottom (real wheel): following resumes
            for _ in range(20):
                wheel(sandbox, title, cx, cy, "5", 40)
                await drive(s, "st_frames", n=4)
                if gap(await scroll()) <= 24:
                    break
            assert gap(await scroll()) <= 24, await scroll()
            for _ in range(3):
                h = (await scroll())["height"]
                await until(lambda h=h: _taller(scroll, h + 40), timeout=10)
                sc = await scroll()
                assert gap(sc) <= 24, sc
        finally:
            stop.set()
            await producer
        st.finish()
        await wait_status(s, st, "finished")
        await no_page_errors(s)


async def _taller(scroll: Callable[[], Any], h: float) -> bool:
    return (await scroll())["height"] > h


# ================================================ 7. streaming_chat example
def load_example(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"f02c_pattern_{name}", PATTERNS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


async def test_streaming_chat_example_answer_and_stop(
    sandbox: native.Sandbox,
    runtime_bin: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ex = load_example("streaming_chat")
    monkeypatch.delenv("CHAT_URL", raising=False)
    monkeypatch.delenv("CHAT_TOKEN", raising=False)
    # observe the example's own fake server: when each connection ends
    conns: list[dict[str, float]] = []
    serve = ex.fake_api

    async def tracked(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        c = {"opened": time.monotonic()}
        conns.append(c)
        try:
            await serve(reader, writer)
        finally:
            c["closed"] = time.monotonic()

    monkeypatch.setattr(ex, "fake_api", tracked)
    title = "Streaming chat"
    app = ui.AsyncApplication(
        title=title, width=760, height=760, runtime=runtime_bin, env=sandbox.env()
    )
    app.add_js_module(DRIVER)
    app.add_js_module(PROBES)
    chat = ex.build(app)
    async with started(app) as w:
        s = w.session
        await mounted(s, chat.answer)

        async def enabled(b: ui.Button) -> bool:
            return await drive(s, "attr", id=b.id, name="disabled") is None

        # 1. Ask: the whole answer, rendered as ui.Markdown renders it
        t0 = time.monotonic()
        await click(s, sandbox, title, chat.ask_btn)
        await until(lambda: chat.answer.status == "finished", timeout=30)
        await wait_status(s, chat.answer, "finished")
        answer_s = time.monotonic() - t0
        assert chat.answer.markdown == ex.ANSWER
        parent = chat.answer.parent
        assert parent is not None
        md = parent.add(ui.Markdown(ex.ANSWER))
        want = await markdown_html(s, md)
        assert await drive(s, "st_html", id=chat.answer.id) == want
        assert "<script" not in want and "<b>HTML</b>" in want
        assert await drive(s, "forbidden", id=chat.answer.id) == []
        md.remove()

        async def log_messages() -> list[str]:
            return [r["message"] for r in await drive(s, "lv_visible", id=chat.events.id)]

        async def logged(prefix: str) -> bool:
            return any(m.startswith(prefix) for m in await log_messages())

        await until(lambda: logged("done in "), timeout=10)
        done = [m for m in await log_messages() if m.startswith("done in ")]
        assert done[0].endswith(f", {len(ex.ANSWER)} characters"), done
        assert len(conns) == 1 and "closed" in conns[0]
        await until(lambda: enabled(chat.ask_btn), timeout=10)
        await screenshot(s, sandbox, out_dir(tmp_path) / "05-chat-answer.png")

        # 2. Ask again and Stop after a few tokens: the answer fails with "stopped"
        # and the server's connection ends long before the answer would
        await click(s, sandbox, title, chat.ask_btn)
        await until(lambda: len(conns) == 2, timeout=10)
        await until(lambda: enabled(chat.stop_btn), timeout=10)
        await until(lambda: len(chat.answer.markdown) >= 20, timeout=10)
        stop_at = time.monotonic()
        await click(s, sandbox, title, chat.stop_btn)
        await until(lambda: chat.answer.status == "failed", timeout=10)
        await until(lambda: "closed" in conns[1], timeout=5)
        closed_after = conns[1]["closed"] - stop_at
        length = len(chat.answer.markdown)
        assert 20 <= length < len(ex.ANSWER)
        assert chat.answer.error == "stopped"
        await wait_status(s, chat.answer, "failed")
        got = await info(s, chat.answer)
        assert got["error"] == "stopped"
        await until(lambda: logged("stopped by the user"), timeout=10)
        # the server wrote nothing more: the answer is the same after the page settled
        await drive(s, "flush")
        await s.drain()
        assert len(chat.answer.markdown) == length
        assert await drive(s, "st_text", id=chat.answer.id) != ""
        await no_page_errors(s)
        await screenshot(s, sandbox, out_dir(tmp_path) / "06-chat-stopped.png")
        record(
            tmp_path,
            "streaming_chat",
            {
                "answer_characters": len(ex.ANSWER),
                "answer_s": round(answer_s, 3),
                "stopped_after_characters": length,
                "server_closed_after_stop_s": round(closed_after, 3),
            },
        )


# =============================================================== 8. LogViewer
async def test_logviewer_100k_records_dropped_bounded_rows_filters_follow(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    title = "log viewer 100k"
    holder: dict[str, ui.LogViewer] = {}
    levels = ("debug", "info", "warning", "error")

    def build() -> None:
        holder["lv"] = ui.LogViewer(height=400, max_records=50_000)

    def rec(i: int) -> dict[str, Any]:
        needle = " needle" if i % 997 == 0 else ""
        return {
            "message": f"record {i:06d}{needle} é中😀",
            "level": levels[i % 4],
            "source": f"src-{i % 3}",
        }

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, lv = w.session, holder["lv"]
        await drive(s, "waitExists", id=lv.id, timeout=20000)

        async def lvi() -> dict[str, Any]:
            return await drive(s, "lv_info", id=lv.id)

        t0 = time.monotonic()
        lv.extend([rec(i) for i in range(100_000)])
        extend_s = time.monotonic() - t0
        assert lv.total == 50_000 and lv.dropped == 50_000

        async def shown_total(n: int, dropped: int) -> bool:
            got = await lvi()
            return got["total"] == n and got["dropped"] == dropped and got["loading"] == 0

        await until(lambda: shown_total(50_000, 50_000), timeout=20)
        page_s = time.monotonic() - t0
        page = await lvi()
        assert page["droppedText"] is not None
        assert re.fullmatch(r"50\D?000 older records dropped", page["droppedText"]), page
        dropped_text = page["droppedText"]  # toLocaleString(): "50,000" in this locale
        kept = lv.records()
        by_seq = {r["seq"]: r for r in kept}
        newest = kept[-1]["seq"]

        def check_rows(rows: list[dict[str, Any]]) -> None:
            assert rows and all(r["seq"] is not None for r in rows), rows
            seqs = [r["seq"] for r in rows]
            assert seqs == list(range(seqs[0], seqs[0] + len(seqs))), seqs
            for r in rows:
                assert r["message"] == by_seq[r["seq"]]["message"]
                assert r["level"] == by_seq[r["seq"]]["level"]

        async def loaded_rows() -> list[dict[str, Any]]:
            """The visible rows once no query is in flight and all of them hold a record."""
            await until(lambda: drive(s, "lv_idle"), timeout=10)

            async def all_loaded() -> list[dict[str, Any]] | None:
                rows = await drive(s, "lv_visible", id=lv.id)
                return rows if rows and all(r["seq"] is not None for r in rows) else None

            return await until(all_loaded, timeout=10)

        # following at the end: the newest record is the last visible row
        rows = await loaded_rows()
        page = await lvi()
        check_rows(rows)
        assert rows[-1]["seq"] == newest and page["following"]
        assert page["domRows"] < 100, page
        dom_rows = [page["domRows"]]

        # jump to the middle and to the end: bounded rows, the right records
        jumps: dict[str, float] = {}
        for name, frac in (("middle", 0.5), ("quarter", 0.25), ("end", 1.0)):
            await until(lambda: drive(s, "lv_idle"), timeout=10)
            got = await drive(s, "lv_jump", id=lv.id, frac=frac, _timeout=20)
            # the view stays where it was put (no query answer raced the jump: idle
            # first; the race itself is test_logviewer_scroll_while_an_answer_arrives)
            assert not got["moved"], (name, got)
            jumps[name] = round(got["ms"], 1)
            rows = await drive(s, "lv_visible", id=lv.id)
            check_rows(rows)
            index = kept.index(by_seq[rows[0]["seq"]])
            assert abs(index - frac * (len(kept) - len(rows))) <= len(rows), (name, index)
            page = await lvi()
            assert page["domRows"] < 100, page
            dom_rows.append(page["domRows"])
        assert (await lvi())["following"]

        # follow: more records arrive, the newest is shown at the bottom
        for k in range(10):
            lv.log(f"late record {k}", level="warning", source="late")

        async def last_is(msg: str) -> bool:
            rows = await drive(s, "lv_visible", id=lv.id)
            return bool(rows) and rows[-1]["message"] == msg

        await until(lambda: last_is("late record 9"), timeout=10)
        await until(lambda: shown_total(50_000, 50_010), timeout=10)
        page = await lvi()
        assert re.fullmatch(r"50\D?010 older records dropped", page["droppedText"]), page

        # level filter by real clicks on the chips: errors only
        for level in ("debug", "info", "warning"):
            r = await drive(s, "lv_chipRect", id=lv.id, level=level)
            assert r is not None and r["checked"], (level, r)
            x_click_at(sandbox, title, r["x"] + r["w"] / 2, r["y"] + r["h"] / 2)

            async def unchecked(level: str = level) -> bool:
                got = await drive(s, "lv_chipRect", id=lv.id, level=level)
                return not got["checked"]

            await until(unchecked, timeout=10)
        errors = lv.records(levels=["error"])
        await until(lambda: shown_total(len(errors), 50_010), timeout=10)
        rows = await loaded_rows()
        assert all(r["level"] == "error" for r in rows), rows
        assert [r["seq"] for r in rows] == [r["seq"] for r in errors[-len(rows) :]]

        # search typed with real keys into the search box (errors and "needle")
        await click_selector(s, sandbox, title, f'[data-ui-id="{lv.id}"] [data-log-search]')
        xdo(sandbox, "type", "--delay", "30", "NEEDLE")
        matches = lv.records(levels=["error"], search="needle")
        assert 0 < len(matches) < 18
        t1 = time.monotonic()
        await until(lambda: shown_total(len(matches), 50_010), timeout=10)
        search_s = time.monotonic() - t1

        async def rows_are(want: list[int]) -> bool:
            return [r["seq"] for r in await drive(s, "lv_visible", id=lv.id)] == want

        await until(lambda: rows_are([r["seq"] for r in matches]), timeout=10)
        rows = await drive(s, "lv_visible", id=lv.id)
        assert all("needle" in r["message"] and r["level"] == "error" for r in rows)
        await no_page_errors(s)
        await screenshot(s, sandbox, out_dir(tmp_path) / "04-logviewer-filters.png")
        record(
            tmp_path,
            "logviewer_100k",
            {
                "records_added": 100_000,
                "max_records": 50_000,
                "dropped_text": dropped_text,
                "dropped_text_after_10_more": page["droppedText"],
                "extend_s": round(extend_s, 3),
                "extend_to_page_shown_s": round(page_s, 3),
                "dom_rows": dom_rows,
                "scroll_jump_to_rows_loaded_ms": jumps,
                "error_filter_matches": len(errors),
                "search_matches": len(matches),
                "search_after_typing_s": round(search_s, 3),
            },
        )


async def test_logviewer_scroll_while_an_answer_arrives_stays_where_the_user_put_it(
    sandbox: native.Sandbox, runtime_bin: Path, tmp_path: Path
) -> None:
    """Following the tail, the user scrolls up just as the answer of a query
    (sent because a record arrived) reaches the page, before the scroll event of
    that frame. The view must stay where the user put it (DESIGN: "scrolling up
    stops following"). The probe moves scrollTop in the answer's promise
    callback, which runs before the viewer's own, so the timing is the same
    every run."""
    title = "log viewer race"
    holder: dict[str, ui.LogViewer] = {}

    def build() -> None:
        holder["lv"] = ui.LogViewer(height=400, max_records=50_000)

    async with stream_app(sandbox, runtime_bin, title, build) as (_, w):
        s, lv = w.session, holder["lv"]
        await drive(s, "waitExists", id=lv.id, timeout=20000)
        lv.extend({"message": f"record {i:06d}"} for i in range(20_000))

        async def ready() -> bool:
            got = await drive(s, "lv_info", id=lv.id)
            return got["total"] == 20_000 and got["following"] and got["loading"] == 0

        await until(ready, timeout=20)
        await until(lambda: drive(s, "lv_idle"), timeout=10)
        await drive(s, "lv_armScroll", id=lv.id, frac=0.5)
        lv.log("one more record")  # logState patch -> the page queries the tail
        done = await until(lambda: _armed_settled(s), timeout=10)
        # the scroll happened at the target, and two frames later it is still there
        assert done["at"] == done["target"], done
        assert done["after"] == done["target"], f"the view was pulled back to the tail: {done!r}"
        got = await drive(s, "lv_info", id=lv.id)
        assert not got["following"], got


async def _armed_settled(s: WindowSession) -> dict[str, Any] | None:
    done = await drive(s, "lv_armed")
    return done if done and done["after"] is not None else None

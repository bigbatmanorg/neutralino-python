"""ui.StreamingText / ui.StreamingMarkdown: Python API and the text_stream RPC (F02C wire v1)."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from neutralino import ui
from neutralino.errors import RpcError, StreamLimitError, ValidationError
from neutralino.ui._session import WindowSession  # pyright: ignore[reportPrivateUsage]
from neutralino.ui.components._streaming import StreamingTextRuntime

ENDPOINT = object()


def test_components_are_the_runtime_with_the_generated_contract() -> None:
    for cls in (ui.StreamingText, ui.StreamingMarkdown):
        assert issubclass(cls, StreamingTextRuntime)
        assert "max_chars" in cls.PROPS and cls.__doc__


def test_append_finish_fail_reset_and_limits() -> None:
    t = ui.StreamingText(max_chars=8)
    t.append("abc")
    t.append("")
    t.append("def")
    assert t.text == "abcdef" and t.status == "streaming" and t.error == ""
    with pytest.raises(StreamLimitError, match="limit of 8 characters"):
        t.append("xyz")
    assert t.text == "abcdef" and t.status == "failed" and "limit" in t.error
    with pytest.raises(ValidationError, match="reset"):
        t.append("x")
    t.reset("new")
    assert t.text == "new" and t.status == "streaming"
    t.finish()
    assert t.status == "finished"
    md = ui.StreamingMarkdown()
    md.append("# Title\n")
    md.fail("model error")
    assert md.markdown == "# Title\n" and md.status == "failed" and md.error == "model error"


def test_the_text_is_not_in_the_tree_node() -> None:
    t = ui.StreamingText()
    t.append("secret-ish model output")
    assert "secret-ish" not in repr(t.to_node())


def test_a_later_max_chars_applies_to_later_appends() -> None:
    t = ui.StreamingText(max_chars=100)
    t.append("x" * 50)
    t.max_chars = 60
    with pytest.raises(StreamLimitError):
        t.append("y" * 20)


class Mounted:
    def __init__(self, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = ui.AsyncApplication(title="t")
        self.core = self.app._core
        self.session: WindowSession = self.core.main
        with self.app.page("/"):
            self.text = ui.StreamingText()
            self.md = ui.StreamingMarkdown(max_chars=10)
            self.plain = ui.Text("not streaming")
        monkeypatch.setattr(self.session, "_kick", lambda: None)
        self.session.mount(ENDPOINT, "p1", loop)  # type: ignore[arg-type]
        self.ctx: Any = type("Ctx", (), {"_endpoint": ENDPOINT, "peer": "p1"})()
        self.gen = self.session.generation

    def stream(self, comp: ui.Component, epoch: int = 0, start: Any = 0) -> Any:
        return self.core._text_stream(self.ctx, self.gen, comp.id, epoch, **{"from": start})


@pytest.fixture
def loop() -> Iterator[asyncio.AbstractEventLoop]:
    lp = asyncio.new_event_loop()
    yield lp
    lp.close()


@pytest.fixture
def m(loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch) -> Mounted:
    return Mounted(loop, monkeypatch)


def test_stream_resumes_coalesces_resets_and_finishes(
    m: Mounted, loop: asyncio.AbstractEventLoop
) -> None:
    async def run() -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        m.text.append("Hello")
        stream = m.stream(m.text, start=2)  # a reloaded page that had 2 characters
        items.append(await anext(stream))
        for part in (", ", "wor", "ld"):  # arrive while the stream pauses: one item
            m.text.append(part)
        items.append(await anext(stream))
        m.text.reset("Bye")
        items.append(await anext(stream))
        items.append(await anext(stream))
        m.text.finish()
        items.append(await anext(stream))
        with pytest.raises(StopAsyncIteration):
            await anext(stream)
        return items

    assert loop.run_until_complete(run()) == [
        {"o": 2, "n": 3, "t": "llo"},
        {"o": 5, "n": 7, "t": ", world"},
        {"reset": True, "epoch": 1},
        {"o": 0, "n": 3, "t": "Bye"},
        {"finish": {"status": "finished", "message": ""}},
    ]


def test_reset_is_announced_so_an_ended_page_stream_reopens(m: Mounted) -> None:
    m.text.append("first answer")
    m.text.finish()  # the page's stream has ended here
    assert m.text.id not in m.session._sets  # pyright: ignore[reportPrivateUsage]
    m.text.reset()
    assert m.session._sets[m.text.id] == {"textEpoch": 1}  # pyright: ignore[reportPrivateUsage]
    assert "textEpoch" not in m.text.to_node()["props"]  # patch only


def test_stream_cadence_is_bounded(m: Mounted, loop: asyncio.AbstractEventLoop) -> None:
    # A writer appending every millisecond for 0.5 s: the page gets at most
    # about 30 items per second, and every character arrives in order.
    async def run() -> tuple[list[dict[str, Any]], float]:
        stream = m.stream(m.text)
        got: list[dict[str, Any]] = []

        async def write() -> None:
            for i in range(500):
                m.text.append(f"{i % 10}")
                await asyncio.sleep(0.001)
            m.text.finish()

        t0 = time.monotonic()
        writer = asyncio.create_task(write())
        async for item in stream:
            got.append(item)
        await writer
        return got, time.monotonic() - t0

    items, seconds = loop.run_until_complete(run())
    text = "".join(i["t"] for i in items if "t" in i)
    assert text == "".join(f"{i % 10}" for i in range(500))
    rate = (len(items) - 1) / seconds
    assert rate <= 40, (len(items), seconds)


def test_failure_reaches_the_page(m: Mounted, loop: asyncio.AbstractEventLoop) -> None:
    async def run() -> list[dict[str, Any]]:
        stream = m.stream(m.md)
        m.md.append("0123456789")
        with pytest.raises(StreamLimitError):
            m.md.append("!")
        return [item async for item in stream]

    assert loop.run_until_complete(run()) == [
        {"o": 0, "n": 10, "t": "0123456789"},
        {"finish": {"status": "failed", "message": "limit of 10 characters reached"}},
    ]


def test_two_pages_read_one_component(m: Mounted, loop: asyncio.AbstractEventLoop) -> None:
    async def run() -> tuple[list[Any], list[Any]]:
        a, b = m.stream(m.text), m.stream(m.text)
        m.text.append("shared")
        m.text.finish()
        return [i async for i in a], [i async for i in b]

    first, second = loop.run_until_complete(run())
    assert first == second and first[0]["t"] == "shared"


def test_stream_heartbeat_and_end_on_dispose(
    m: Mounted, loop: asyncio.AbstractEventLoop, monkeypatch: pytest.MonkeyPatch
) -> None:
    import neutralino.ui._app as app_mod

    monkeypatch.setattr(app_mod, "TERMINAL_HEARTBEAT", 0.05)

    async def run() -> list[dict[str, Any]]:
        stream = m.stream(m.text)
        items = [await anext(stream)]
        m.text._log.close()  # what disposing the component does
        items += [i async for i in stream]
        return items

    assert loop.run_until_complete(run()) == [{"hb": True}]


def test_stream_refuses_bad_offsets_ids_and_stale_sessions(
    m: Mounted, loop: asyncio.AbstractEventLoop
) -> None:
    m.text.append("abc")

    async def first(gen: Any, nid: str, start: Any) -> Any:
        stream = m.core._text_stream(m.ctx, gen, nid, 0, **{"from": start})
        return await anext(stream)

    for gen, nid, start, code in (
        (m.gen, m.text.id, -1, "INVALID_PARAMS"),
        (m.gen, m.text.id, True, "INVALID_PARAMS"),
        (m.gen, m.text.id, 4, "INVALID_PARAMS"),
        (m.gen, m.plain.id, 0, "INVALID_PARAMS"),
        (m.gen, "nope", 0, "INVALID_PARAMS"),
        (m.gen + 1, m.text.id, 0, "UNSUPPORTED"),
    ):
        with pytest.raises(RpcError) as err:
            loop.run_until_complete(first(gen, nid, start))
        assert err.value.code == code, (nid, start)


def test_importing_the_ui_loads_no_http_code() -> None:
    import subprocess
    import sys

    code = (
        "import sys, neutralino.ui as ui\n"
        "ui.StreamingMarkdown(); ui.StreamingText()\n"
        "bad = [m for m in ('httpx2', 'neutralino.streaming') if m in sys.modules]\n"
        "assert not bad, bad\n"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)
    assert out.returncode == 0, out.stderr

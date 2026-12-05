"""examples/patterns/streaming_chat.py: the client against its local fake API, and the page."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
from types import ModuleType

from neutralino import ui

PATH = Path(__file__).resolve().parents[2] / "examples" / "patterns" / "streaming_chat.py"


def load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("streaming_chat_example", PATH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_answer_arrives_whole_and_in_order() -> None:
    ex = load()

    async def run() -> str:
        server = await asyncio.start_server(ex.fake_api, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        got: list[str] = []
        try:
            await ex.ask(f"http://127.0.0.1:{port}/v1/chat/completions", "hi", got.append, delay=0)
        finally:
            server.close()
            await server.wait_closed()
        return "".join(got)

    assert asyncio.run(run()) == ex.ANSWER


def test_stop_closes_the_response() -> None:
    ex = load()

    async def run() -> int:
        server = await asyncio.start_server(ex.fake_api, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        got: list[str] = []
        task = asyncio.create_task(
            ex.ask(f"http://127.0.0.1:{port}/v1/chat/completions", "hi", got.append, delay=0.05)
        )
        while len(got) < 3:
            await asyncio.sleep(0.01)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        n = len(got)
        await asyncio.sleep(0.3)  # nothing more arrives after the cancel
        assert len(got) == n
        server.close()
        await server.wait_closed()
        return n

    assert asyncio.run(run()) < len(ex.tokens(ex.ANSWER))


def test_the_page_builds() -> None:
    ex = load()
    chat = ex.build(ui.AsyncApplication(title="t"))
    assert isinstance(chat.answer, ui.StreamingMarkdown)
    assert isinstance(chat.events, ui.LogViewer)
    assert chat.stop_btn.get_prop("disabled") is True

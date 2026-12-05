"""Streaming chat: an SSE answer from an OpenAI-compatible API into StreamingMarkdown.

Run: uv run --extra streaming python examples/patterns/streaming_chat.py

``SSEClient`` (``pip install "neutralino-python[streaming]"``) POSTs the prompt
and reads ``data:`` events; each delta goes to ``StreamingMarkdown.append``.
The page receives only new text, at most about 30 updates per second, and shows
the final answer exactly as ``ui.Markdown`` would. "Stop" cancels the task:
leaving the ``async with`` closes the HTTP response. A ``LogViewer`` records
what happened (requests, errors, timings). POSTs are never retried.

To stay offline this example starts a tiny local server that answers like an
OpenAI-compatible ``/v1/chat/completions`` endpoint with a canned answer. Set
``CHAT_URL`` (and ``CHAT_TOKEN``) to talk to a real one instead.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from collections.abc import Awaitable, Callable

from neutralino import ui
from neutralino.streaming import SSEClient, StreamError

ANSWER = """## Streaming in three steps

1. **Read** the response with `SSEClient`: every limit and timeout is on by default.
2. **Append** each delta to `ui.StreamingMarkdown`.
3. **Finish**: the page renders the final Markdown once.

| Step | Where |
|---|---|
| HTTP and SSE | Python |
| Rendering | the page |

```python
async with SSEClient() as client, client.connect(method="POST", url=URL, json=body) as events:
    async for event in events:
        answer.append(delta(event))
```

Links such as [the docs](https://example.org/docs) open in the system browser; raw
<b>HTML</b> and <script>alert(1)</script> scripts are filtered. Unicode works: é, 中文, 😀.
"""


def tokens(text: str, size: int = 4) -> list[str]:
    """Split ``text`` into token-sized pieces, as a model would send it."""
    return [text[i : i + size] for i in range(0, len(text), size)]


# --------------------------------------------------- local fake API server
async def fake_api(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """Answer one POST /v1/chat/completions with SSE chunks, OpenAI style."""
    try:
        head = await reader.readuntil(b"\r\n\r\n")
        length = 0
        for line in head.decode("latin-1").split("\r\n"):
            if line.lower().startswith("content-length:"):
                length = int(line.split(":", 1)[1])
        body = json.loads(await reader.readexactly(length) or b"{}")
        delay = float(body.get("delay", 0.01))
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n"
            b"Cache-Control: no-cache\r\nConnection: close\r\n\r\n"
        )
        for piece in tokens(ANSWER):
            chunk = {"choices": [{"delta": {"content": piece}}]}
            writer.write(f"data: {json.dumps(chunk)}\n\n".encode())
            await writer.drain()
            await asyncio.sleep(delay)
        writer.write(b"data: [DONE]\n\n")
        await writer.drain()
    except (ConnectionError, asyncio.IncompleteReadError):
        pass  # the client stopped reading
    finally:
        writer.close()


# ------------------------------------------------------------- the client
async def ask(
    url: str,
    prompt: str,
    on_delta: Callable[[str], None],
    *,
    token: str = "",
    delay: float = 0.01,
) -> None:
    """Stream one answer; ``on_delta`` gets each piece of text in order."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {
        "model": "demo",
        "stream": True,
        "delay": delay,  # read by the local fake API only
        "messages": [{"role": "user", "content": prompt}],
    }
    async with (
        SSEClient() as client,
        client.connect(method="POST", url=url, headers=headers, json=body) as events,
    ):
        async for event in events:
            if event.data == "[DONE]":
                return
            content = event.json()["choices"][0]["delta"].get("content")
            if content:
                on_delta(content)


# ------------------------------------------------------------------ the app
class Chat:
    """The page's parts, kept for tests. ``url`` is resolved on the first question."""

    def __init__(self, url: Callable[[], Awaitable[str]]) -> None:
        self.url = url
        self.task: asyncio.Task[None] | None = None
        self.prompt = ui.TextInput(value="Explain streaming", aria_label="Prompt")
        with ui.Group():
            self.ask_btn = ui.Button("Ask", on_click=self.start)
            self.stop_btn = ui.Button("Stop", on_click=self.stop, variant="light", disabled=True)
        self.answer = ui.StreamingMarkdown(height=320)
        self.events = ui.LogViewer(height=160, max_records=1000, show_source=False)

    async def start(self, ev: ui.Event) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.ensure_future(self.run())

    async def stop(self, ev: ui.Event) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def run(self) -> None:
        t0 = time.monotonic()
        self.answer.reset()
        self.ask_btn.update(disabled=True)
        self.stop_btn.update(disabled=False)
        self.events.log(f"asking: {self.prompt.value!r}")
        try:
            token = os.environ.get("CHAT_TOKEN", "")
            await ask(await self.url(), str(self.prompt.value), self.answer.append, token=token)
            self.answer.finish()
            took = time.monotonic() - t0
            self.events.log(f"done in {took:.2f} s, {len(self.answer.markdown)} characters")
        except asyncio.CancelledError:
            self.answer.fail("stopped")
            self.events.log("stopped by the user", level="warning")
            raise
        except StreamError as err:
            self.answer.fail(str(err))
            self.events.log(f"failed: {err}", level="error")
        finally:
            self.ask_btn.update(disabled=False)
            self.stop_btn.update(disabled=True)


def build(app: ui.Application | ui.AsyncApplication) -> Chat:
    server: list[asyncio.Server] = []

    async def url() -> str:
        if os.environ.get("CHAT_URL"):
            return os.environ["CHAT_URL"]
        if not server:  # started on the app's loop at the first question
            server.append(await asyncio.start_server(fake_api, "127.0.0.1", 0))
        port = server[0].sockets[0].getsockname()[1]
        return f"http://127.0.0.1:{port}/v1/chat/completions"

    with app.page("/"), ui.Stack(gap="sm"):
        ui.Title("Streaming chat", order=3)
        return Chat(url)


def main() -> None:
    app = ui.Application(title="Streaming chat", width=760, height=720)
    build(app)
    app.run()


if __name__ == "__main__":
    main()

"""F10 user change for an ai-chat app: the endpoint is read with the SDK's
SSEClient (neutralino-python[streaming]) and a Stop button cancels the answer."""

from pathlib import Path

p = Path("chat_app/chat.py")
s = p.read_text(encoding="utf-8")
s = (
    s.rstrip("\n")
    + '''


def delta_of(data: str) -> str | None:
    """User change (F10): the text of one SSE ``data`` field; None at [DONE]."""
    if data.strip() == "[DONE]":
        return None
    try:
        content = json.loads(data)["choices"][0]["delta"].get("content")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return ""
    return content if isinstance(content, str) else ""
'''
)
p.write_text(s, encoding="utf-8")

p = Path("chat_app/app.py")
s = p.read_text(encoding="utf-8")
start = s.index("    url, token = target\n")
end = s.index("@app.page")
s = (
    s[:start]
    + """    url, token = target
    # User change (F10): the SDK's SSE client instead of urllib in a thread.
    from neutralino.streaming import SSEClient

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    body = {"model": "gpt-4o-mini", "stream": True,
            "messages": [{"role": "user", "content": prompt}]}  # fmt: skip
    async with (
        SSEClient() as client,
        client.connect(method="POST", url=url, headers=headers, json=body) as events,
    ):
        async for event in events:
            delta = chat.delta_of(event.data)
            if delta is None:
                return
            if delta:
                yield delta


"""
    + s[end:]
)
old = """        async def send() -> None:
            answer.reset()"""
assert old in s
s = s.replace(
    old,
    """        running: dict[str, asyncio.Task[None] | None] = {"task": None}

        async def send() -> None:
            task = running["task"]
            if task is None or task.done():
                running["task"] = asyncio.ensure_future(answer_prompt())

        async def stop() -> None:
            task = running["task"]
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                answer.fail("Stopped by the user.")
                status.text = "Stopped."

        async def answer_prompt() -> None:
            answer.reset()""",
)
s = s.replace(
    """                async for delta in deltas(prompt.value):""",
    """                async for delta in deltas(str(prompt.value)):""",
)
old = """        ui.Button("Send", on_click=send)"""
assert old in s
s = s.replace(
    old,
    """        with ui.Group():
            ui.Button("Send", on_click=send)
            ui.Button("Stop", variant="light", color="red", on_click=stop)""",
)
p.write_text(s, encoding="utf-8")

Path("tests/test_user_change.py").write_text(
    '''"""Tests of the F10 user change: delta parsing and the SSE path against a
loopback server (no network)."""

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from chat_app import app as main_module
from chat_app.chat import delta_of


def test_delta_of() -> None:
    assert delta_of('{"choices": [{"delta": {"content": "hi"}}]}') == "hi"
    assert delta_of("[DONE]") is None
    assert delta_of("not json") == ""


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for w in ("Hello", ", ", "world"):
            chunk = {"choices": [{"delta": {"content": w}}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\\n\\n".encode())
        self.wfile.write(b"data: [DONE]\\n\\n")

    def log_message(self, *args: object) -> None:
        pass


def test_sse_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("CHAT_URL", f"http://127.0.0.1:{server.server_address[1]}/v1")

        async def collect() -> str:
            return "".join([d async for d in main_module.deltas("hi")])

        assert asyncio.run(collect()) == "Hello, world"
    finally:
        server.shutdown()
''',
    encoding="utf-8",
)

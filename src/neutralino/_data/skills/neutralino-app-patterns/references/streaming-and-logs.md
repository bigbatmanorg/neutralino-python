# Streaming HTTP, growing text and logs

`neutralino.streaming` reads server-sent events, NDJSON, text or raw bytes over HTTP
with a limit on every buffer and a timeout on every wait. The clients need the extra
`neutralino-python[streaming]` (httpx2); the decoders need nothing.

| Source or display | Use |
|---|---|
| An SSE API (an LLM, a feed) | `SSEClient().connect(method=..., url=...)`; `SyncSSEClient` without asyncio |
| NDJSON / text / bytes | `client.ndjson(...)`, `client.text(...)`, `client.raw(...)` |
| A feed that must survive drops | GET with `reconnect=ReconnectPolicy()`; delivery is at least once, deduplicate by `event.id` |
| A growing answer in the window | `ui.StreamingMarkdown` / `ui.StreamingText`: `append(delta)`, `finish()`, `fail(msg)`, `reset()` |
| A stream for your own frontend | `relay_events` through an exposed RPC stream (the page's credit is the backpressure) |
| A rolling log | `ui.LogViewer`: `log()`, `attach(ProcessSession)`, `redact(pattern)`; lossy, shows the dropped count |

```python
import asyncio

from neutralino.streaming import SSEClient, StreamError


async def ask(url: str) -> str:
    text = ""
    try:
        async with SSEClient() as client, client.connect(method="GET", url=url) as events:
            async for event in events:
                if event.event == "done":
                    break
                text += event.data
    except StreamError as err:
        return f"failed: {err}"
    return text


if __name__ == "__main__":
    print(asyncio.run(ask("https://api.example.test/v1/stream")))
```

Rules:

- Status and content type are checked before anything is parsed: a non-200 raises
  `StreamStatusError` with a bounded body; the wrong type `StreamContentTypeError`.
- POST streams are never retried; only GET reconnects.
- Leaving `async with`, `break` or cancelling the task closes the socket.
- `StreamingMarkdown.finish()` shows exactly what `ui.Markdown` shows, sanitised: model
  output cannot run scripts. An `append` past `max_chars` fails the stream visibly.
- Tokens: read them from the environment or settings, never hard-code them; LogViewer's
  `redact()` and the job logs mask token-like values.
- Test against a local deterministic server or a stub (the `ai-chat` and `api-client`
  templates ship one), not a live API.

Limits, reconnection, errors, proxies and TLS: `docs/streaming.md`
(`neutralino://docs/streaming.md` over MCP); a complete app with a local stub:
`neutralino init chat --template ai-chat`.

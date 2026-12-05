# HTTP streaming (SSE, NDJSON, text)

`neutralino.streaming` reads a streamed HTTP response in Python: server-sent events
(an LLM API, a log feed), NDJSON, text or raw bytes. Every buffer has a limit, every
wait has a timeout, and closing a stream closes its socket. `relay_events` passes a
stream on to the page through the existing RPC stream, with the page's credit as
backpressure.

```sh
pip install "neutralino-python[streaming]"   # adds httpx2 (the HTTP client)
```

The decoders (`SSEDecoder`, `NDJSONDecoder`, `TextDecoder`, `BytesChunker`) need only
the standard library. Creating a client without the extra raises `UnsupportedError`
naming it.

## Server-sent events

```python
import asyncio

from neutralino.streaming import SSEClient


async def main() -> None:
    async with (
        SSEClient() as client,
        client.connect(
            method="POST",
            url="https://api.example.test/v1/chat",
            headers={"Authorization": "Bearer <token>"},
            json={"prompt": "Hello"},
        ) as events,
    ):
        async for event in events:
            if event.event == "done":
                break
            print(event.json()["text"], end="", flush=True)


asyncio.run(main())
```

`SSEEvent` has `event` (default `"message"`), `data` (lines joined by `"\n"`), `id`,
`retry` and `json()`. Leaving the `async with` block, `break`, or cancelling the task
closes the response.

Before anything is parsed the client checks:

1. the status: anything but 200 raises `StreamStatusError` with `status` and up to
   `max_error_body` bytes of `body`; 204 is an empty stream;
2. the content type: `text/event-stream` for `connect`, otherwise
   `StreamContentTypeError`.

`Accept-Encoding: identity` is sent unless you set it. If the server compresses anyway,
the limits apply to the decoded bytes.

## NDJSON, text and raw bytes

```python
async with SSEClient() as client:
    async with client.ndjson(method="GET", url=URL) as values:
        async for value in values:  # one JSON value per line
            handle(value)
    async with client.text(method="GET", url=LOG_URL) as chunks:
        async for chunk in chunks:  # str; UTF-8 split across reads is joined
            log.write(chunk)
```

- `ndjson(..., on_malformed="raise" | "skip", final_line="parse" | "error")` accepts
  `application/x-ndjson`, `application/jsonl` and `application/json-seq`.
- `text(..., errors="replace" | "strict")` accepts any `text/*`.
- `raw(...)` yields `bytes` of at most `limits.max_chunk_bytes`, any content type.

## Without asyncio

```python
from neutralino.streaming import SyncSSEClient

with SyncSSEClient() as client, client.connect(method="GET", url=URL) as events:
    for event in events:
        print(event.data)
```

Each `SyncSSEClient` runs one private event-loop thread; each `next()` pulls one item,
so nothing is read ahead. `stream.close()` may be called from another thread (a Stop
button): a waiting `next()` then raises `StreamCancelledError`. Python cannot kill a
thread, so a client stops only when it is closed; clients still open at interpreter exit
are closed by an `atexit` hook.

## Limits and timeouts

`SSEClient(timeout=None, limits=None, proxy=None, verify=True, follow_redirects=False,
deadline=None)`:

| Option | Default | Meaning |
|---|---|---|
| `timeout` | connect 10 s, read 60 s, write 10 s, pool 10 s | `read` is the longest silence between two reads |
| `deadline` | None | seconds for a whole stream, reconnects included |
| `limits=StreamLimits(...)` | | below |

| `StreamLimits` field | Default |
|---|---|
| `max_line_bytes` | 1 MiB |
| `max_event_bytes` | 4 MiB |
| `max_event_lines` | 100 000 (a count) |
| `max_error_body` | 64 KiB |
| `max_chunk_bytes` | 64 KiB (`raw`) |
| `max_total_bytes` | None |

Going over a limit raises `StreamFrameTooLarge` before more data is buffered. A server
that sends only comments (`: heartbeat`) keeps the read timeout from firing, as it should.

You can pass your own `httpx2.AsyncClient` as `SSEClient(http=...)`: it is used with its
own settings and never closed by us; passing `proxy`, `verify` or `timeout` as well is a
`ValidationError`.

## Reconnecting

```python
from neutralino.streaming import ReconnectPolicy

async with client.connect(method="GET", url=FEED, reconnect=ReconnectPolicy()) as events:
    async for event in events:
        if seen(event.id):  # delivery is at least once: deduplicate by id
            continue
        handle(event)
```

Only GET streams reconnect (`reconnect=True` or a `ReconnectPolicy`; any other method
raises `ValidationError`). On end of stream or a connection error the client waits and
reconnects, sending `Last-Event-ID` with the id of the last event it delivered.

- `ReconnectPolicy(max_attempts=5, initial_delay=1.0, max_delay=30.0, jitter=0.1,
  max_duration=300.0, honor_retry=True)`. `max_attempts` counts failures in a row; a
  delivered event resets it. A server `retry:` is used, clamped to
  `[initial_delay, max_delay]`.
- 204 ends the stream normally. 5xx, 408 and 429 are retried; other 4xx (401 and 403
  included) are raised at once.
- When the budget is spent the stream raises `ReconnectExhausted(attempts, last_error)`.
- Cancelling the task or closing the client stops a wait at once.
- `last_event_id="..."` resumes a stream saved earlier.

## Errors

All are `StreamError` (a `NeutralinoError`):

| Error | When |
|---|---|
| `StreamStatusError` | status other than 200 (`status`, `body`, `truncated`) |
| `StreamContentTypeError` | wrong content type, raised before parsing |
| `StreamProtocolError` | bad UTF-8, bad JSON line; `StreamFrameTooLarge` is one |
| `StreamTimeoutError` | connect, read, write, pool or deadline; also a `TimeoutError` |
| `StreamTransportError` | connection reset, DNS, TLS |
| `StreamCancelledError` | a sync stream was closed while `next()` waited |
| `ReconnectExhausted` | reconnect budget spent |

Messages never contain header values, so tokens do not reach logs.

## Passing a stream to the page

```python
from neutralino import Application
from neutralino.streaming import SSEClient, relay_events

app = Application(resources="frontend/dist")


@app.expose(stream=True, timeout=120)
async def chat(prompt: str):
    async with (
        SSEClient() as client,
        client.connect(method="POST", url=URL, json={"prompt": prompt}) as events,
    ):
        async for batch in relay_events(events):
            yield batch
```

```js
for await (const batch of backend.stream('chat', { prompt })) {
  for (const { event, data } of batch) output.textContent += data;
}
```

- `relay_events(events, *, batch=64, max_wait=0.05, max_batch_bytes=None,
  convert=...)` yields lists. A list is sent when it has `batch` items, when `max_wait`
  seconds passed since its first item, or before it would pass `max_batch_bytes`
  (default: the 256 KiB RPC chunk limit less 1 KiB). One item larger than that raises
  `StreamFrameTooLarge`; items are never split.
- `SSEEvent` becomes `{"event", "data", "id"}`; pass `convert=` to send something else.
  NDJSON values and text chunks are sent as they are.
- The page's credit decides how fast the HTTP stream is read: when the page stops giving
  credit, at most about two batches more are read. Leaving the `for await` loop (or an `AbortSignal`)
  cancels the call, which closes the HTTP response.
- RPC waits at most 30 s (`RpcLimits.stream_idle_timeout`) or the method's `timeout` for
  each item: set `expose(timeout=...)` for slow sources.

## Showing a stream in `neutralino.ui`

`ui.StreamingMarkdown` and `ui.StreamingText` show text while it is produced. Python
calls `append(delta)`; the page gets only the new text, at most about 30 updates a
second, and catches up after a reload.

```python
from neutralino import ui
from neutralino.streaming import SSEClient, StreamError

app = ui.Application(title="Chat")

with app.page("/"):
    answer = ui.StreamingMarkdown(height=320)

    async def ask(ev: ui.Event) -> None:
        answer.reset()
        try:
            async with (
                SSEClient() as client,
                client.connect(method="POST", url=URL, json={"prompt": "Hi"}) as events,
            ):
                async for event in events:
                    answer.append(event.data)
            answer.finish()
        except StreamError as err:
            answer.fail(str(err))

    ui.Button("Ask", on_click=ask)
```

The whole example, with a Stop button and an offline fake API, is
`examples/patterns/streaming_chat.py`.

- **Nothing is lost.** The text is kept in Python up to `max_chars` (default 1,000,000
  characters). An `append` past it adds nothing, shows the stream as failed and raises
  `StreamLimitError`.
- **End.** `finish()` shows the final form: for `StreamingMarkdown` exactly what
  `ui.Markdown` shows for the same text, with the same sanitising (model output cannot run
  scripts or add forms). `fail(message)` shows an error under the text. `append` after
  either raises `ValidationError` until `reset()`.
- **Reading.** The page follows new text only while the user is at the bottom; scrolling
  up stops following. A copy button copies the raw text or Markdown source.
- `text` / `markdown` and `status` (`"streaming"`, `"finished"`, `"failed"`) read the state
  back. All methods are thread-safe and never block.

### Logs

`ui.LogViewer` is a rolling log: lossy on purpose, and it says so.

```python
import re

from neutralino import ui
from neutralino.process import ProcessSession

with app.page("/build"):
    log = ui.LogViewer(height=300, max_records=50_000)
    log.redact(re.compile(r"Bearer \S+"))
    log.log("build started", source="ci")

    async def build(ev: ui.Event) -> None:
        session = ProcessSession(["make", "all"], cwd=PROJECT)
        session.start()
        log.attach(session)  # stdout lines at info, stderr at error

    ui.Button("Build", on_click=build)
```

- Records are `{seq, time, level, source, message}`; levels `debug`, `info`, `warning`,
  `error`; messages over 16 KiB are cut with a visible "…(cut N bytes)".
- Past `max_records` (default 10,000) or `max_bytes` (default 16 MiB) the oldest records
  are dropped; the toolbar shows how many (`dropped`). `clear_records()` starts over.
- The page holds only the visible rows and fetches them as the user scrolls, filters by
  level and source, or searches.
- `redact(pattern, ...)` replaces matches before a record is stored. `records(...)`
  returns the matching records; `export(path, levels=..., search=...)` writes them as text.
- For output that must not lose anything use `ui.Terminal` or `ui.StreamingText`.

## Redirects, TLS and proxies

- Redirects are not followed by default; a 3xx is a `StreamStatusError`. With
  `follow_redirects=True` GET requests follow at most 5 hops, and on any change of
  scheme, host or port `Authorization`, `Proxy-Authorization` and `Cookie` are dropped.
- TLS is verified. On Windows and macOS httpx2 uses the operating system's certificate
  store; on Linux, OpenSSL's default paths. `SSL_CERT_FILE` and `SSL_CERT_DIR` override,
  and `verify=` takes an `ssl.SSLContext` (for example one that trusts your company CA).
- `proxy="http://proxy.example.test:3128"` sends requests through an HTTP proxy.

The streaming tests run on Linux and Windows; macOS is not verified
(`docs/platforms.md`).

# F02B — HTTP/SSE streaming: design (frozen before implementation)

Spec: `final-cycle/specs/08-streaming.md` (first three sections; "Streaming UI" is F02C).
F00 evidence: `../F00/DECISION.md` (F00-05), `../F00/streaming.md`, prototypes in
`../F00/prototypes/streaming/` (ported into `src/` with tests, never imported).

## Dependency

- HTTP: `httpx2==2.18.0` (owner decision Q1; import name `httpx2`, httpx-style API,
  verified 2026-12-05). Its `httpcore2` verifies TLS with the OS trust store
  (`truststore`) on Windows and macOS and with OpenSSL's paths on Linux;
  `SSL_CERT_FILE`/`SSL_CERT_DIR` override.
- New extra `[streaming]` = `httpx2==2.18.0`; httpx2 also in the dev group.
- `neutralino.streaming` imports without httpx2: the decoders are stdlib only. Creating a
  client without httpx2 raises `UnsupportedError` naming
  `pip install "neutralino-python[streaming]"`.

## Layout

| File | Content |
|---|---|
| `src/neutralino/streaming/__init__.py` | public names (below), lazy client import |
| `_errors.py` | error classes |
| `_decoders.py` | `SSEDecoder`, `SSEEvent`, `NDJSONDecoder`, `TextDecoder`, `BytesChunker` (stdlib only) |
| `_client.py` | `SSEClient` (async), `ReconnectPolicy`, `StreamLimits`, response checks |
| `_sync.py` | `SyncSSEClient`, `SyncEventStream` (one private event-loop thread per client) |
| `_relay.py` | `relay_events()` for `Application.expose(stream=True)` |
| `tests/support/stream_server.py` | deterministic asyncio HTTP/1.1 fixture server (port 0, own thread) |

## Public API

```python
from neutralino.streaming import (
    SSEClient,
    SyncSSEClient,
    ReconnectPolicy,
    StreamLimits,
    SSEEvent,
    SSEDecoder,
    NDJSONDecoder,
    TextDecoder,
    BytesChunker,
    relay_events,
    StreamError,
    StreamStatusError,
    StreamContentTypeError,
    StreamProtocolError,
    StreamFrameTooLarge,
    StreamTimeoutError,
    StreamTransportError,
    StreamCancelledError,
    ReconnectExhausted,
)
```

`SSEClient(http=None, *, timeout=None, limits=None, proxy=None, verify=True,
follow_redirects=False, deadline=None)`. `http` is an injected `httpx2.AsyncClient`, which
is never closed by us and is used with its own settings: passing `proxy`, `verify` or
`timeout` as well is a `ValidationError`. Our own client: `httpx2.Timeout(connect=10,
read=60, write=10, pool=10)`; `read` is the read-idle timeout; `deadline` (seconds) bounds a
whole stream, reconnects included. `async with`, `aclose()`.

- `client.connect(*, method, url, headers=None, params=None, json=None, content=None,
  reconnect=False, last_event_id=None)`: an async context manager that yields an async
  iterator of `SSEEvent`. `reconnect`: `False`/`None` (default), `True` (default
  `ReconnectPolicy()`), or a `ReconnectPolicy`. Reconnect with a method other than GET
  raises `ValidationError`.
- `client.ndjson(...)`, `client.text(...)` and `client.raw(...)` take the same request
  arguments, without reconnect.
  - `ndjson` yields JSON values (`on_malformed="raise"|"skip"`, `final_line="parse"|"error"`).
  - `text` yields `str` chunks (incremental UTF-8, `errors="replace"|"strict"`).
  - `raw` yields `bytes` of at most `limits.max_chunk_bytes`.
- `SSEEvent(event: str, data: str, id: str, retry: int | None)`, plus `event.json()`,
  which raises `StreamProtocolError` on invalid JSON.

Checks, in this order:
1. **Status.** Any status other than 200 raises `StreamStatusError(status, body, truncated)`;
   the body is read up to `max_error_body`.
2. **Content type.** The media type is compared case-insensitively, without parameters:
   `text/event-stream`; `application/x-ndjson`, `application/jsonl` or
   `application/json-seq`; `text/*` for `text`; anything for `raw`. A mismatch raises
   `StreamContentTypeError` before any parsing.
3. **Encoding.** `Accept-Encoding: identity` is sent by default. A compressed body is
   decoded by httpx2, and the limits apply to the decoded bytes, so a deflate bomb stops
   at `max_line_bytes` / `max_total_bytes`.

Redirects are off by default; a 3xx is then a `StreamStatusError`.
- **Who follows.** With `follow_redirects=True`, the client follows redirects itself, at
  most 5 hops, and only for GET. A redirect of any other method is a `StreamStatusError`.
- **Headers dropped.** On any change of origin (scheme, host or port), `Authorization`,
  `Proxy-Authorization` and `Cookie` are dropped.
- **Why our own loop.** httpx2's own redirect handling keeps `Authorization` on an
  http→https upgrade to another origin, and the spec forbids sending it to another
  origin (checked in httpx2 2.18.0 `_redirect_headers`).

`StreamLimits` (bytes):

| Limit | Default |
|---|---|
| `max_line_bytes` | 1 MiB |
| `max_event_bytes` | 4 MiB |
| `max_event_lines` | 100 000 |
| `max_error_body` | 64 KiB |
| `max_chunk_bytes` | 64 KiB |
| `max_total_bytes` | None |

Limits are checked before buffering; going over raises `StreamFrameTooLarge(what, limit,
offset)`.

Errors (all `StreamError`, a `NeutralinoError`):
- `StreamStatusError`
- `StreamContentTypeError`
- `StreamProtocolError` (decode or encoding)
- `StreamFrameTooLarge` (a `StreamProtocolError`)
- `StreamTimeoutError` (also a `TimeoutError`): connect, read-idle, write, pool, deadline
- `StreamTransportError`: connection reset, DNS, TLS
- `StreamCancelledError`: the stream was closed while a sync `next()` waited
- `ReconnectExhausted(attempts, last_error)`

The names do not shadow httpx2's own. Messages and errors never carry header values, so
no tokens appear in logs.

## Reconnect (`ReconnectPolicy`)

`max_attempts=5` (consecutive failures; a delivered event resets the count),
`initial_delay=1.0`, `max_delay=30.0`, `jitter=0.1`, `max_duration=300.0` (total time
spent reconnecting), `honor_retry=True`.

- **Retry interval.** A valid server `retry:` is used, clamped to
  `[initial_delay, max_delay]`. Otherwise the delay grows exponentially, with jitter.
- **When it reconnects:** on EOF and on transport errors.
- **What ends the stream:**
  - HTTP 204 (normal end);
  - HTTP 4xx, except 408 and 429 (raised as-is, never retried; 401/403 included);
  - 5xx, 408 and 429 are retried within the budget;
  - a content-type error.
- **Last-Event-ID** is sent on reconnect when an id was seen, or initially when
  `last_event_id` is given. A server id containing NUL is ignored (WHATWG).
- **Cancellation** (task cancel, `aclose()`, sync `close()`) stops a backoff sleep at once.
- No exactly-once delivery; dedupe by `event.id` is the application's job.

## Sync client

`SyncSSEClient(**same options)`, `with`, `close()`; `connect(...)` returns
`SyncEventStream`.
- **Pulling.** Each `next()` pulls one event through a private loop thread, so the queue
  is bounded by design.
- **`close()`.** Closes the response and the socket, and waits up to 10 s for the loop
  task. The thread is never killed: Python cannot kill a thread, and the docs say so.
- **The thread** is not a daemon. It is joined on `close()` and at interpreter exit,
  through `atexit`.

## RPC integration

`relay_events(events, *, batch=64, max_batch_bytes=None)` is an async generator for an
`Application.expose(stream=True)` handler. It yields lists of `{event, data, id}` dicts,
batched (F00: 64 per chunk gave 47.6k events/s against 15.5k at one per chunk).
- **Limits.** A batch stays under `RpcLimits.max_chunk_bytes` (default 256 KiB): one
  event larger than that raises `StreamFrameTooLarge` with a message naming the RPC chunk
  limit. Events are never split.
- **Credits and cancel.** These are the existing ones (`rpc.py` `_run_stream`, waiting
  for credit, `aclose()` on cancel): the stream is pulled only when the page gives
  credit, and cancel closes the HTTP response.
- **Idle.** RPC's per-item `stream_idle_timeout` (30 s) applies. Slow sources set
  `expose(timeout=...)`; documented, no heartbeat items.

## Tests (acceptance)

- **A-F02B-01:**
  - 34 WHATWG cases (oracle `sse_reference`) run whole, fragmented and byte by byte;
  - a 10k-event corpus, SHA-256 equal;
  - 3000 seeded fuzz streams against the oracle, including small limits;
  - exact limits, and memory under `tracemalloc` for a 64 MiB line;
  - NDJSON policies; text with split UTF-8.
- **A-F02B-02** (fixture server):
  - GET and POST with body and auth (401 without a token);
  - status with a bounded body; wrong type refused before parsing;
  - cancel by task, by break and by sync `close()` (the server sees the close);
  - three concurrent isolated streams;
  - read-idle timeout and deadline;
  - TLS with a local self-signed certificate (refused by default, accepted with a CA
    context);
  - an HTTP proxy (a CONNECT-less forward proxy in the fixture);
  - redirect auth stripping; gzip with limits;
  - no thread or socket left over.
- **A-F02B-03:**
  - reconnect resume (Last-Event-ID sequence, then 204); `retry` honoured and clamped;
    an invalid retry ignored;
  - attempts and duration caps; cancel during backoff; 401 not retried; POST refused;
  - `relay_events` with the RPC test endpoint (backpressure: with no credit only one
    window is pulled; cancel closes the socket);
  - **native end-to-end:** a page consumes the relay stream through the real runtime,
    checks the hash, then cancels.

## Changes made during implementation (2026-12-05)

Each was found by a test; the public names above stay, except the first.

| Change | Why | Evidence |
|---|---|---|
| The sync stream class is `SyncStream`, not `SyncEventStream`; `ndjson`, `text` and `raw` return it too | one class serves all four kinds | `tests/unit/streaming/test_sync.py` |
| The sync loop thread is a **daemon**, closed by an `atexit` hook | Python joins non-daemon threads *before* atexit hooks run, so an unclosed client would hang interpreter exit | `test_an_unclosed_client_does_not_hang_interpreter_exit` (hangs with `daemon=False`, checked) |
| Reconnect sends the id of the last **dispatched** event (`SSEDecoder.dispatched_id`), not the last `id:` line | WHATWG keeps the "last event ID buffer" and the dispatched "last event ID string" apart; an `id:` of a block cut off by the break would skip that event | `test_resume_uses_the_id_of_the_last_dispatched_event`, `test_dispatched_id_follows_dispatch_not_the_id_line` |
| `relay_events` gains `max_wait=0.05` and `convert=` | without a time cut a slow source would hold a batch until 64 items came; `convert` lets an app send other fields | `test_relay.py` |
| 204 is an empty stream for every kind, with or without reconnect | the server says there is no content; an error would force every caller to catch it | `test_client.py` |
| `StreamFrameTooLarge(..., unit=)` | the `max_event_lines` message said "bytes" | `test_sse_event_lines_limit_exact` |

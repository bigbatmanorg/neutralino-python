# F02B — HTTP/SSE streaming: evidence

Date: 2026-12-05. Frozen design and the changes made during implementation:
`DESIGN.md`. User documentation: `docs/streaming.md`.
Linux: Debian 13 x86_64, CPython 3.13, WebKitGTK on a private Xvfb (X11). Windows and
macOS: the GitHub CI unit jobs (results in `../PROGRESS.md`); no Windows desktop run was
needed, because streaming has no GUI part and no Windows-specific code.

## Commits

| Commit | Content |
|---|---|
| `94db303` | Frozen API, limits, own redirect loop and test plan (`DESIGN.md`) |
| `da031df` | Bounded decoders: SSE (WHATWG), NDJSON, text, raw; corpus, oracle, 34 conformance cases |
| `a1c40c5` | `SSEClient`, `SyncSSEClient`, `ReconnectPolicy`, `StreamLimits` over httpx2 2.18.0 (`[streaming]` extra); fixture server and test certificates |
| `1cca790` | `relay_events` tests: batching, the RPC stream path with credit and cancel |
| `1917a57` | Native end-to-end: a page consumes an SSE relay through the real runtime |
| `26d54b0` | `neutralino.streaming` imports without httpx2; clients name the extra |
| `eea5c3c` | `docs/streaming.md`, skill rows, regenerated packaged docs |
| `67c082b` | `StreamFrameTooLarge` says "lines" for `max_event_lines` |
| `dfaa879` | Interpreter exit with an unclosed sync client; design changes recorded |
| `63af117` | Every way a stream ends leaves no connection or thread |

## Acceptance

| ID | Evidence |
|---|---|
| A-F02B-01 | `tests/unit/streaming/test_decoders.py` (78): 34 WHATWG cases (`sse_cases.py`, checked against the oracle `sse_reference.py`) whole, fragmented and byte by byte; a 10,000-event corpus with mixed line ends, comments, ids, retry and non-ASCII data gives the same events for any fragmentation; 3000 seeded fuzz streams equal to the oracle, small limits included; exact limits for line, event bytes, event lines and total, raised before buffering, with the byte offset; a 64 MiB line refused with peak memory under `tracemalloc` bounded; BOM, CR/LF/CRLF split across reads, NUL in id ignored, retry ASCII digits only, unfinished event discarded at EOF; NDJSON line ends, malformed `raise`/`skip`, final-line policy, strict UTF-8 offset, deep nesting; text with UTF-8 split at every position; byte chunker sizes and total limit; sticky errors and closed decoders |
| A-F02B-02 | `tests/unit/streaming/test_client.py` (26) against `tests/support/stream_server.py` (asyncio HTTP/1.1, port 0): GET and POST with a JSON body, `Accept-Encoding: identity`; bearer token, 401 without it; error status body bounded at `max_error_body`; wrong content type refused before parsing; 204 empty; cancel by `break` and by task cancel seen by the server as a closed connection; three concurrent streams isolated; read-idle timeout, heartbeats keep a stream alive, overall deadline; TLS with a local self-signed certificate refused by default and accepted with a CA context; requests through an HTTP forward proxy; redirects off by default, same-origin redirect keeps credentials, cross-origin drops `Authorization`/`Cookie`, POST not redirected, loop stopped after 5 hops; gzip body bounded after decompression; NDJSON, text and raw; an injected `httpx2.AsyncClient` used and not closed; every way a stream ends (end, break, status, content type, timeout, broken chunk, cancel) leaves no open connection on the server and no new thread. `test_sync.py` (7): iteration, errors, break, `close()` from another thread cancels a waiting `next()` (`StreamCancelledError`) and the server sees the close, client close closes streams and the thread, an unclosed client does not hang interpreter exit (fails with a non-daemon thread, checked), a bad option leaves no thread. `test_without_httpx2.py`: decoders work and both clients raise `UnsupportedError` naming `neutralino-python[streaming]` |
| A-F02B-03 | `tests/unit/streaming/test_reconnect.py` (12): resume sends `Last-Event-ID` 2, 5, 8 and ends at 204; the id sent is that of the last dispatched event, also when a block was cut off (found by the test, fixed with `dispatched_id`); without reconnect a broken stream raises; initial `last_event_id`; server `retry` honoured and clamped; 503/429 retried, 401 never; attempt and duration caps (`ReconnectExhausted`); deadline ends reconnecting; cancel during a 30 s backoff returns in under 1 s; policy validation. POST with reconnect refused (`test_client.py::test_bad_requests_are_refused`). `test_relay.py` (9): batching by count, time and bytes, an item over the RPC chunk limit refused, errors after the items before them; 3000 corpus events through the RPC endpoint with credit, SHA-256 equal; with no credit given back the HTTP stream is not read ahead (bounded pull count); cancel from the page closes the HTTP connection. Native: `tests/e2e/test_rpc_page.py::test_sse_relay_reaches_the_page_whole_and_cancel_closes_it`: a WebKitGTK page in the real runtime receives 3000 relayed events, its SHA-256 equals the corpus (a wrong seed fails it, checked), then it leaves a second relay after the first batch and the server sees the HTTP connection closed |

## Defects found by tests (fixed)

- Reconnect sent the `id:` of an event that was cut off by the break, so that event would
  have been skipped on resume (`dispatched_id`, `a1c40c5`).
- A sync client nobody closed hung interpreter exit: Python joins non-daemon threads
  before `atexit` runs (daemon thread plus `atexit`, `a1c40c5`; test in `dfaa879`).
- The `max_event_lines` error said "bytes" (`67c082b`).

## Not verified

- macOS beyond the CI unit job; ARM beyond the CI `native-other` job.
- A real remote API: all HTTP tests use the local fixture server; no network access is
  part of the tests.
- Windows TLS against the operating system store with a real public site (the CI tests
  use a local CA context). Related: `WIN-TLS-001` (owner decision pending).

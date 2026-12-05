# F00-05 streaming feasibility (HTTP SSE, NDJSON, RPC relay, streaming Markdown)

Date 2026-12-05, repo HEAD `c6ae4bd` (0.3.0 + uncommitted final-cycle files). Machine: Linux
x86_64, Intel i7-10875H (16 threads), Python 3.13.5 (uv project interpreter), also 3.11.18 and
3.14.10 for some runs. Node v22.23.5. All runs under `nice -n 10`. Prototype code only; nothing
under `src/`, `tests/`, `tools/`, `renderer/` or the manifests was changed; nothing was committed.

Status words: Verified, Failed, Not run, Blocked.

## Verdict

**Feasible.** Every A-F00-05 item ran on Linux and passed. The one thing that differs from the
plan: **do not use httpx-sse**. Use a small bounded WHATWG decoder of our own (~200 lines of
stdlib code) over the HTTP library's byte stream. httpx-sse has no limits, and its parser breaks
the spec in 11 of 34 hand-written cases (see 1). Spec 08 allows a second parser only when the
library cannot enforce limits. The evidence below shows it cannot, and wrapping it would not
fix the semantic errors.

## 1. Dependency facts (log `logs/streaming-pypi-facts.log`, PyPI queried 2026-12-05)

| package | latest | licence | Python | runtime deps |
|---|---|---|---|---|
| httpx | **0.29.0** (2026-11-26) | BSD-3-Clause | >=3.10 (classifiers 3.10-3.14) | anyio, certifi, httpcore==1.*, idna |
| httpx-sse | **0.4.3** (2025-10-10) | MIT | >=3.9 | none |
| httpcore | 1.0.9 | BSD-3-Clause | >=3.8 | certifi, h11>=0.16 |
| anyio | 4.16.0 | MIT | >=3.10 | idna, typing_extensions (py<3.15) |
| h11 | 0.16.0 | MIT | >=3.8 | - |
| certifi | 2026.11.20 | **MPL-2.0** | >=3.7 | - |
| idna | 3.21 | BSD-3-Clause | >=3.10 | - |
| httpx2 | 2.18.0 (2026-12-04) | BSD-3-Clause | >=3.11 | anyio>=4.10, httpcore2==2.18.0, idna>=3.18, truststore>=0.10, typing-extensions (py<3.13) |

Installed set for `httpx==0.29.0 httpx-sse==0.4.3` in a throwaway venv: anyio 4.16.0, certifi
2026.11.20, h11 0.16.0, httpcore 1.0.9, httpx 0.29.0, httpx-sse 0.4.3, idna 3.21,
typing-extensions 4.16.0. All are pure Python. certifi is MPL-2.0 (file-level copyleft on the
CA bundle). The licence register needs to list it.

**Coordination flag:** `mcp` 2.3.0 (spec 09) depends on `httpx2>=2.10.0`, **not** on httpx. If
the MCP SDK ships in the same distribution, adding httpx as well would mean two HTTP stacks.
The prototype client passes its full suite unchanged on httpx2 2.18.0 when only the import is
aliased (`logs/streaming-client-tests-httpx2.log`, 16/16, Python 3.14.10). The decoder takes
bytes and does not depend on any HTTP library.

### httpx-sse 0.4.3 against WHATWG (script `prototypes/streaming/httpx_sse_probe.py`, log `logs/streaming-httpx-sse-probe.log`)

I checked the WHATWG rules against the primary source (html.spec.whatwg.org, "Parsing/
Interpreting an event stream", fetched 2026-12-05). They cover: UTF-8 decode that strips one
BOM, CRLF/LF/CR, no dispatch when the data buffer is empty, retry only if ASCII digits, an id
containing NUL is ignored, pending data is discarded at EOF, and the stream is always UTF-8.

| rule | httpx-sse 0.4.3 | WHATWG |
|---|---|---|
| line/event size bound | **none**: 64 MiB line without newline gives no error, tracemalloc peak **192.1 MiB**; 64 MiB of data lines in one unfinished event gives peak **66.9 MiB** | (implementation must bound) |
| CR-only, CRLF split across chunks | correct | - |
| leading BOM | **not stripped** (first field is lost: `leading_bom_stripped`, `bom_split` fail) | strip one |
| `retry:` non-digits | **accepted** via `int()`: `+5` gives 5, ` 5` gives 5, `-5` gives -5, Arabic-Indic five gives 5, `1_000` gives 1000, `5 ` gives 5 | ignore |
| `id` with NUL | ignored (correct) | ignore |
| empty `data:` | event with data "" (correct) | event |
| event without data / retry-only block | **dispatches an event with empty data** | no dispatch |
| heartbeat after an `id` was set | **spurious empty events** (the persistent last id makes every blank line dispatch) | no dispatch |
| unfinished event at EOF | not dispatched (correct) | discard |
| charset | uses the response charset: UTF-8 é with `charset=iso-8859-1` becomes `'Ã©'` | always UTF-8 |
| content-type check | substring match: accepts `text/event-streaming`, rejects `TEXT/EVENT-STREAM` and `Text/Event-Stream; charset=utf-8` | media type, case-insensitive |

Summary: 11 of 34 conformance cases differ, and 133 of 3000 random streams differ from a literal
WHATWG oracle. The API exposes no limit options. `SSELineDecoder.buffer` is an unbounded
`list[str]` built after text decoding. A wrapper would have to re-implement line splitting
(limits), dispatch (semantics) and decoding (charset/BOM), which means the whole parser.
**Conclusion: write our own bounded decoder over the HTTP library's byte stream**
(`aiter_bytes`). Status: **Verified** (measured).

## 2. Bounded incremental decoders (`prototypes/streaming/decoders.py`, stdlib only)

- `SSEDecoder`: bytes in, WHATWG events out. It checks `max_line_bytes` (default 1 MiB),
  `max_event_bytes` (data, default 4 MiB) and an optional `max_total_bytes` **before** copying
  into a buffer, and raises the typed `FrameTooLarge(what, limit, offset)`. After an error the
  decoder stays failed. Lines are split on bytes and then decoded per line with replacement.
  This is equivalent to decoding the whole stream, because line terminators are ASCII. It
  tracks persistent `last_event_id` and `retry`, and counts comments (heartbeat activity, never
  an event).
- `NDJSONDecoder`: LF or CRLF, bounded line. Malformed lines: `on_malformed="raise"` (default,
  `DecodeError` with line number) or `"skip"` (exact `malformed_count`, first 100 recorded, so
  no silent loss). Final line without a terminator: `"parse"` (default) or `"error"`. UTF-8 is
  strict.
- `TextDecoder` (incremental UTF-8, replace/strict, holds at most 3 bytes) and `BytesChunker`.

Tests (`run_decoder_tests.py`, log `logs/streaming-decoder-tests.log`): **9/9 passed**.
- 34 hand-written WHATWG cases (`sse_cases.py`). Each runs as given, byte-by-byte, and through a
  literal whole-input oracle (`sse_reference.py`).
- 10,000 events (576,453 bytes, mixed LF/CRLF/CR, Unicode, comments, ids, retry), seeded. Whole,
  random 1-97-byte fragments, byte-by-byte and the oracle give identical output, sha256
  `434c8bb2bf737fbb...`. Times: whole 45 ms, fragmented 63 ms, byte-by-byte 446 ms.
- Limits: a 1024-byte line is accepted at exactly the limit; 1100 bytes is refused with at most
  1024 bytes held. Event limit is exact (250 bytes). The total quota works. A 64 MiB line in
  64 KiB chunks is refused after 0.94 MiB, with tracemalloc peak **1.06 MiB** (httpx-sse: 192.1
  MiB).
- Differential fuzz: 3000 random streams (SSE-significant atoms plus raw random bytes). Oracle,
  whole, fragmented and byte-by-byte agree on all of them. With small limits (48/96 bytes), 1157
  raised `FrameTooLarge` and the rest matched. Run time 0.97 s.
- NDJSON: all rules listed above. 10,000 records (562,170 bytes) give identical output whole,
  fragmented and byte-by-byte.
- `mutation_check.py` (log `logs/streaming-mutation-check.log`): **6 of 6** spec mutations are
  caught (retry non-digits, dispatch without data, split CRLF, BOM kept, NUL id, line limit).

Same results with `python -I` from `cwd=/` (`logs/streaming-isolated-mode.log`) and on Python
3.11.18 (`logs/streaming-py311.log`). Status: **Verified** (Linux).

## 3. HTTP fixture and client (`fixture_server.py`, `sse_client.py`, `run_client_tests.py`)

The fixture is stdlib asyncio HTTP/1.1 on 127.0.0.1, port 0, chunked responses, running in its
own thread. It records request counts, Last-Event-ID values and when each connection closed.
Routes: GET/POST SSE, idle, abrupt abort, 4xx/5xx with a 1 MiB body, text/html, bearer auth,
NDJSON, reconnect (retry plus abort, then 204), 64 MiB line, and the 10k corpus in random
fragments.

The client is httpx `AsyncClient.stream` + `aiter_bytes` + `SSEDecoder`, with
`follow_redirects=False` and typed errors: `HTTPStatusError(status, body<=limit, truncated)`,
`ContentTypeError`, `TransportError`/`StreamTimeout`, `ReconnectExhausted`, `FrameTooLarge`.
`ReconnectPolicy` is GET-only. The sync facade uses one private loop thread with pull-based
`next()`, so there is no queue. `close()` works from any thread.

Log `logs/streaming-client-tests.log` (httpx 0.29.0, Python 3.13.5): **16/16 passed**, 0 threads
leaked.

| check | measured |
|---|---|
| cancel idle stream, `task.cancel()` | task done median **1.82 ms**, max 3.35 ms; server saw socket close median **0.99 ms**, max 2.39 ms (n=20) |
| cancel by `break` + context exit | server saw close median 0.18 ms, max 0.66 ms (n=10) |
| sync facade `close()` from another thread | returns median 2.58 ms, max 2.95 ms; server close median 1.64 ms; the blocked `next()` raises `StreamError('cancelled')` (n=10) |
| POST never retried | abrupt POST gives 2 events then `TransportError(RemoteProtocolError)`; server saw **1** POST after 0.5 s; reconnect policy on POST is refused (`ValueError`) |
| GET reconnect | 9 events exactly once over 4 connections; Last-Event-ID sent `[None, '2', '5', '8']`; 204 ends it; gaps 53/60/60 ms for `retry: 50` |
| retry cap | `retry: 600000` with `max_delay` 100 ms gives gaps 110/104 ms |
| invalid retry | `retry: abc` is ignored; own backoff gap 209 ms (initial 200 ms) |
| attempt cap | `ReconnectExhausted` after 3; server saw 4 connections and none after |
| cancel during backoff | 20 s backoff cancelled in **0.12 ms**; no further connection |
| 3 concurrent streams | A and C each get 200 ordered events; B stopped at 50 without affecting them |
| status/type before parsing | 500 with 1 MiB body: 65,536 bytes kept, `truncated=True`; 404: 100 bytes; text/html refused before any parsing; 401 without auth, event with auth |
| oversized line over HTTP | `FrameTooLarge` at 1 MiB; response closed; server stopped after 3.2 MiB of 64 MiB (socket buffers) |
| 10k fragmented events over HTTP | sha256 matches; 1,048 ms (9,539 events/s, bounded by the in-process fixture writing ~12k tiny chunks) |

Also passes on Python 3.11.18, on httpx2 2.18.0 / Python 3.14.10, and with `python -I`.
Status: **Verified** (Linux). Windows: **Not run** (the scripts use no POSIX-only calls; the
coordinator plans a lab run).

## 4. Existing RPC integration (`rpc_relay.py`, log `logs/streaming-rpc-relay.log`)

An async generator `relay(url, batch, ctx)` is registered with `Registry.register(...,
stream=True)`, which is what `Application.expose(stream=True)` does. It is driven by the
protocol-correct in-memory peer from `tests/unit/test_rpc.py` (FakeHost/FakePage), which is
imported, not copied. The consumer behaves like `python-bridge.mjs`: initial credit 16, credit
returned in batches of 8. This is **not** the native WebSocket transport.

| run | result |
|---|---|
| 10k events, 1 event per RPC chunk, fixture fragments 1..97 B | 1,979 ms (5,053 ev/s), sha256 matches the decoder corpus |
| 10k events, 64 per chunk (157 chunks), 1..97 B | 1,166 ms (8,580 ev/s), fixture-bound |
| 10k events, 1 per chunk, 1..4096 B | 643 ms (15,553 ev/s) |
| 10k events, 64 per chunk, 1..4096 B | **210 ms (47,649 ev/s)** |
| no credit for 500 ms | 16 chunks sent, **17** events pulled from HTTP (credit + 1 in hand): backpressure reaches the socket, no unbounded queue |
| consumer `cancel` while HTTP is idle | `CANCELLED` terminal; server saw the HTTP socket close median **0.65 ms**, max 1.25 ms (n=10) |

Credits, cancellation and the existing RPC code work unchanged. Batching structured events per
chunk matters: it gave 3x the throughput here. Status: **Verified** (in-memory peer). A real
runtime window through `xdisplay.py`: **Not run** (bonus, skipped for time).

## 5. Streaming Markdown (build-time Node probe, `markdown/stream_md.mjs`, log `logs/streaming-markdown.log`)

The probe uses the repo's marked 18.4.0 and DOMPurify 3.5.1, the same `Marked({gfm:true,
breaks:false})` options as `renderer/src/editors/markdown.tsx`, and the sanitizer configuration
and hooks copied from `renderer/src/editors/sanitize.ts`. jsdom 31.0.1 came from a scratch
directory (`JSDOM_DIR`); nothing was installed into the repo.

Design: append deltas. On each update, re-lex only the unsettled tail. Every top-level token
before the last non-space token becomes settled and is rendered once. Link definitions seen so
far are carried into later lexes. If token raws do not tile the tail, nothing settles that time
(the "fallbacks" counter). `finish()` sanitizes the joined raw HTML once (no re-parse). Only
when a link definition was seen does it do one full `marked.parse`.

Corpus: about 100k characters per run, in token-size deltas of 1-8 code points (~22.2k deltas).
It contains fences split at random points (``` and ~~~), tables, nested and ordered lists,
quotes, setext headings, indented code, autolinks, Unicode (CJK, Arabic, emoji with skin tone),
637 injection attempts (script, `onerror`, `javascript:` links, iframe, svg `onload`,
`onclick`), unbalanced `<div>` blocks, and reference links defined after use. There are 3
corpus variants x 3 seeds x (30 Hz updates, update after every delta) = 18 runs. **All 18:
final HTML == sanitize(marked.parse(full))**. Status: **Verified**.

Findings:
- Without link definitions, the incremental raw HTML is **byte-identical** to
  `marked.parse(full)` in all 12 such runs.
- **Sanitizing per block and joining is not identical** when raw HTML is left open across blocks
  (unbalanced `<div>`). In that case join != reference in 6/6 runs. Without unbalanced HTML it
  is identical in 6/6 runs. Hence the finish rule: one sanitize of the joined raw HTML. It is
  safe during streaming, because each block is sanitized on its own.
- **A reference definition after its use** changes an already settled block (raw != reference
  in 6/6 runs). The rule of one full re-render at `finish()` when a definition was seen fixes
  it.
- Security: after rendering every intermediate state and the final state, there are 0 script,
  0 iframe, 0 svg, 0 `on*` attributes, 0 unsafe hrefs and 0 remote images; 160 links are
  marked blocked.
- Cost (Node + jsdom, not the webview): incremental update p50 0.24-0.66 ms, p95 0.62-1.70 ms,
  max 15-28 ms. `finish()` takes 145-359 ms for 100k characters. Naive full parse+sanitize per
  update (sampled n=63): p50 **91 ms**, p95 164 ms, 210 ms at 100k characters. Extrapolated,
  that is **300 s of CPU for one 100k response** at 30 Hz, far too slow.
- RPC bytes at 30 Hz coalescing (envelope estimated at 174 bytes per message, text 102,134
  bytes):

| model rate | UI updates | resend whole text | seq + delta | ratio | uncoalesced per-delta |
|---|---|---|---|---|---|
| 50 deltas/s | 13,373 (30.0/s) | 694.4 MiB | 2,862 KiB | 248x | 22,288 msgs, 4,622 KiB |
| 200 deltas/s | 3,344 (30.0/s) | 173.7 MiB | 793 KiB | 224x | same |
| 2000 deltas/s | 335 (30.1/s) | 17.5 MiB | 174 KiB | 103x | same |

Probe artefact: jsdom 31.0.1 retains about 7.2 KB per `DOMParser.parseFromString`, even across
fresh windows. DOMPurify parses with it, so ~11.6 KB is retained per sanitize. The first
single-process run hit the 4 GB V8 heap limit. `markdown/jsdom_leak_probe.mjs`
(`logs/streaming-jsdom-leak.log`) separates the parts: `marked` and `template.innerHTML` stay
flat at 32 MiB; DOMPurify and DOMParser grow. The probe therefore runs each part in a child
process; per-part RSS is 296-593 MiB. This is about Node/jsdom only, not the webview, but it
means a jsdom-based renderer test must not sanitize 10^5 times in one process.

## Recommended decisions

**Spec 13 row "HTTP SSE":** HTTPX (pinned `httpx==0.29.0`, or `httpx2==2.18.0` if the MCP SDK
brings httpx2 into the same distribution; the coordinator decides; one stack only) +
**own bounded WHATWG decoder** (`neutralino.streaming`, stdlib, as prototyped). Do not use
httpx-sse (evidence in section 1). Optional extra `[streaming]` with lazy import; the base
dependencies today are only websockets/tzdata. Defaults: line 1 MiB, event data 4 MiB, error
body 64 KiB, total quota off, reconnect off, POST never reconnected, redirects off.

**Streaming UI:** Python coalesces deltas into a bounded buffer and flushes at ~30 Hz. It sends
`{seq, offset, text}` chunks (several events per chunk) over the existing RPC stream with
credits. Never resend the whole text: measured 100-250x more bytes. The renderer's
`StreamingMarkdown` keeps settled top-level blocks, re-lexes only the tail, and sanitizes per
block while streaming. `finish()` does one sanitize of the joined raw HTML, plus one full
re-parse only if link definitions appeared. Defer expensive highlighting until a block settles.

## Not verified / open

- **Windows:** Not run. The decoder, fixture and client scripts are written for `python -I`
  (no POSIX calls) but untested there. Timing thresholds in `run_client_tests.py` (for example
  backoff cancel < 0.5 s, gaps >= 50 ms) may need slack on a loaded machine.
- **Real runtime window / native WebSocket throughput:** Not run (in-memory RPC peer only).
- **Webview rendering cost:** Not run. The Markdown numbers are Node + jsdom.
- **Compressed responses:** Not run. httpx `aiter_bytes` decompresses a whole received chunk
  before our limits see it (a deflate bomb could expand ~1000x per chunk). Recommendation:
  send `Accept-Encoding: identity` for streams, or decompress incrementally with a bounded
  `max_length`. Needs a test.
- **Redirect auth stripping, proxy, TLS verification, read-idle timeout and overall deadline:**
  Not run (only `follow_redirects=False` was exercised).
- **Python-side RSS** during the relay: Not run. Decoder memory was measured with tracemalloc
  only.
- **Exactly-once:** not claimed. The reconnect test shows resume with no duplicates only
  because the fixture honours Last-Event-ID.

## Files written

`reports/final-cycle/F00/prototypes/streaming/`: `decoders.py`, `sse_reference.py`,
`sse_cases.py`, `corpus.py`, `run_decoder_tests.py`, `mutation_check.py`, `httpx_sse_probe.py`,
`fixture_server.py`, `sse_client.py`, `run_client_tests.py`, `rpc_relay.py`,
`markdown/stream_md.mjs`, `markdown/jsdom_leak_probe.mjs`. Logs in
`reports/final-cycle/F00/logs/streaming-*.log` (decoder-tests, mutation-check,
httpx-sse-probe, client-tests, client-tests-httpx2, isolated-mode, py311, rpc-relay, markdown,
jsdom-leak, pypi-facts). `ruff check` and `ruff format --check` on the prototype directory:
clean (four scripts carry a file-level `# ruff: noqa: E501` for long result lines).

## Rerun commands

From `reports/final-cycle/F00/prototypes/streaming/` (Linux):

```sh
uv run --no-project python run_decoder_tests.py
uv run --no-project python mutation_check.py
uv run --no-project --with httpx==0.29.0 --with httpx-sse==0.4.3 python httpx_sse_probe.py
uv run --no-project --with httpx==0.29.0 python run_client_tests.py
# from the repo root (needs the neutralino package and tests/unit/test_rpc.py):
uv run --with httpx==0.29.0 python reports/final-cycle/F00/prototypes/streaming/rpc_relay.py
# Markdown (jsdom in a throwaway dir, e.g. `npm install jsdom` in an empty scratch dir):
JSDOM_DIR=<scratch dir> node markdown/stream_md.mjs
```

On Windows, with httpx (and httpx-sse for the probe) installed: `python -I run_decoder_tests.py`,
`python -I mutation_check.py`, `python -I run_client_tests.py`, `python -I httpx_sse_probe.py`.

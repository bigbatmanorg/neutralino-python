# F02C — Streaming presentation: design (frozen before implementation)

Spec: `final-cycle/specs/08-streaming.md` section "Streaming UI components"; targets in
`specs/11-security-testing.md` (StreamingMarkdown 100k characters at 20–60 Hz, LogViewer
≥ 100k records, explicit dropped count). F00 numbers: `../F00/streaming.md`
("Streaming UI"). Wiring follows `ui.Terminal` (`../F02A/DESIGN.md`).

## Components

Three new components, each with a hand-written contract in
`contracts/ui/components/streaming.json`, generated wrappers (`tools/generate_ui.py`),
a runtime class and a lazy renderer adapter.

### `ui.StreamingText(text="", *, max_chars=1_000_000, height=None, wrap=True, monospace=False, follow=True)`
### `ui.StreamingMarkdown(markdown="", *, max_chars=1_000_000, height=None, typography=True, follow=True)`

Lossless: every character appended is shown, in order, or the stream fails visibly.

| Method | Effect |
|---|---|
| `append(delta: str)` | thread-safe, never blocks; empty string is a no-op |
| `reset(text="")` | new epoch: replaces the content; updates of the old epoch are dropped by the page |
| `finish()` | marks the end; the page flushes everything pending and renders the final form |
| `fail(message)` | marks the end with an error shown under the content |
| `text` / `markdown` (read) | the whole content so far |
| `status` (read) | `"streaming"`, `"finished"`, `"failed"` |

- **Limit.** `append` that would pass `max_chars` (code points) appends nothing, puts the
  component in `"failed"` with the message `"limit of N characters reached"` and raises
  `StreamLimitError` (new, a `ValidationError`). No silent loss, no truncation.
- **After the end.** `append` after `finish`/`fail` raises
  `ValidationError("the stream is finished; call reset() first")`.
- **Bound.** The content itself is the only buffer (≤ `max_chars`); no per-page queue.
- `follow`: the page scrolls with new text only while the user is at the bottom (within
  24 px); scrolling up stops following until the user returns to the bottom.
- Selectable, with a copy button (copies the raw text / Markdown source).

### `ui.LogViewer(*, max_records=10_000, max_bytes=16 MiB, height=400, levels=..., follow=True)`

Lossy by design and labelled so: a rolling log of structured records.

| Method | Effect |
|---|---|
| `log(message, *, level="info", source="", time=None)` | thread-safe; `time` defaults to now (UTC) |
| `extend(records)` | many at once (`dict`s with the same keys) |
| `clear_records()` | drops all records, resets `dropped` to 0 (`clear()` is `Component.clear(slot)`) |
| `records(...)` / `dropped` / `total` (read) | the retained records; how many were dropped |

- Record: `{seq, time (ISO 8601 UTC ms), level ("debug"|"info"|"warning"|"error"), source, message}`;
  `message` is cut at 16 KiB with a visible "…(cut N bytes)" suffix (bounded records).
- Retention: oldest records dropped when `max_records` or `max_bytes` is passed; the
  dropped count is shown in the toolbar ("1 234 older records dropped").
- Page: virtual rows (fixed row height, only visible rows in the DOM), filter by level and
  source, text search (case-insensitive substring), follow tail.
- Export is explicit and done by Python: `export(path, *, levels, sources, search)` writes
  the matching records as text, atomically (an app wires it to a button and a save dialog).
  Changed before implementation: no page export button (it would need a new page→Python
  file path; the Python call covers the need).
- Redaction: `redact(*patterns)` replaces matches with `"[redacted]"` in message and source
  before a record is stored (default: none; docs show a token pattern). A method, not a
  constructor argument: patterns are not JSON props.

ProcessOutput stays a read-only Terminal (F02A); stdout/stderr separation is: stderr is
marked (red) there, and `LogViewer.attach(session)` reads a `ProcessSession` line by line
into records with `source="stdout"|"stderr"`, which the source filter separates.

## Wire (page ↔ Python), version 1

Two new internal methods, page → Python, addressed like the terminal ones
(`generation`, `id`; the component must be of the right class, else `INVALID_PARAMS`).

**`ui_internal.text_stream {generation, id, epoch, from}`** (stream, credit as RPC):
- items: `{"o": offset, "n": count, "t": text}` (offset and count in code points, at most
  32 KiB of UTF-8 per item, several appends coalesced); `{"reset": true, "epoch": e}` (the
  page clears and reads the new epoch from offset 0); `{"finish": {"status": "finished"|"failed", "message": m}}`;
  `{"hb": true}` every 10 s.
- Cadence: Python waits for new text, then at most every 33 ms (≈30 Hz) sends what came;
  the page applies items in one `requestAnimationFrame` per frame.
- Reload / reconnect: the page reopens with `from` = its last end offset (0 on a fresh
  page) and the epoch it knows; a stale epoch gets `reset`. Text is never in the tree
  snapshot or in the lossy `append` op.
- Several pages (windows) may read one component at once; each reader keeps its own offset.

**`ui_internal.log_query {generation, id, start, count, levels, sources, search}`**
→ `{"total": matching, "dropped": d, "first_seq": s, "rows": [records]}` with
`count ≤ 500`; `start` is an index into the matching records, oldest first; `levels` and
`sources` are lists (empty: all), `search` a string (empty: all). New records are
announced through the normal prop patch: the internal prop `logState` =
`{"rev": n, "count": c, "dropped": d}` (`queue_set`, merged, so at most one per flush;
only in patches, not in the tree snapshot, which holds contract props only: the page
queries on mount and after a resync); the result also has `"sources"`, the sorted
sources of the kept records, for the source filter; the page
re-queries the visible window (and the tail when following), at most every 100 ms.

`docs/ui.md` (protocol section) records both methods; `contracts` carry them as adapters.

## Renderer

- `streaming_text`: a `<pre>`-like element; appended text goes into a text node per
  frame (no React re-render of the whole string).
- `streaming_markdown`: keeps **settled** top-level blocks and re-lexes only the tail with
  `marked` (`Lexer` on the unsettled source); all tokens except the last two non-space
  tokens settle; each settled block is parsed and sanitized once (`sanitize.ts`, the same
  DOMPurify config as `ui.Markdown`). On `finish` the whole source is rendered once with
  `renderMarkdown` (exactly `ui.Markdown`'s function), so the final DOM equals
  `ui.Markdown` for the same text. Code blocks are not highlighted (`ui.Markdown` does
  not highlight either; no new highlighter).
- `log_viewer`: hand-written virtual list (the `datatable.tsx` pattern): fixed row height,
  window of rows fetched by `log_query`, toolbar with level chips, source select, search
  input, follow toggle, dropped count, export.

## Inventory (F02C-03)

- Contracts and generators: the three components (`streaming.json`), `--check` clean.
- Explorer: entries in `contracts/ui/blocks-added.json` ("additions" group) with previews
  in `explorer_previews.py`; `freeze_coverage.py` phase `F02C`.
- Designer metadata: the Designer (F03) does not exist yet; its palette reads the
  contracts, so the contracts' `family`, `examples` and prop kinds are the metadata. The
  emitter is contract-driven; a test checks that a design with the three components
  generates code that imports no HTTP or process module.
- Docs: `docs/streaming.md` (UI section), `docs/ui.md`; skills row; one example
  `examples/patterns/streaming_chat.py` (a local fake SSE source, no network).

## Tests (acceptance)

- **A-F02C-01:** unit (`TextLog`: offsets, epochs, limit, finish, several readers,
  threads); RPC (`text_stream` from offset, reset, finish, heartbeat, bad params);
  renderer (`node --test`: settled-block parity with `renderMarkdown` for split fences,
  links, tables, Unicode, code; sanitizer: script/`onerror`/`javascript:` in model text has
  no effect; child processes for sanitizer-heavy cases); native: 100k characters in
  token-sized deltas (and a local OpenAI-compatible fake SSE POST relayed into
  `StreamingMarkdown`), final page text hash equal to the source, update rate within
  20–60 Hz, other UI answers clicks during the stream; three concurrent responses; cancel
  at an arbitrary fragment; reset mid-stream; reload mid-stream; scroll intent (no
  auto-scroll while the user reads history); screenshots.
- **A-F02C-02:** unit (retention by count and bytes, dropped count, cut messages,
  redaction, query filters/search/paging, 100k records query time); native: 100k records,
  DOM row count bounded, filter/search, follow, dropped count shown, measurements.
- **A-F02C-03:** generators `--check`, catalogue/explorer tests, emitter test, docs and
  skills generated.

# F02C — streaming presentation: evidence

Date: 2026-12-06. Frozen design and changes: `DESIGN.md`. User documentation:
`docs/streaming.md`. Linux: Debian 13 x86_64, CPython 3.13, WebKitGTK on a private Xvfb.
Windows: one WebView2 run before the owner deferred Windows (2026-12-06), recorded in
`reports/windows-desktop/README.md`; macOS not run.

## Commits

| Commit | Content |
|---|---|
| `707ddb0` | Frozen design (wire v1, limits, API) |
| `5386e15` | `TextLog`, `StreamLimitError` |
| `46f99d9` | Contracts for StreamingText, StreamingMarkdown, LogViewer; runtime and `text_stream` RPC |
| `832e878`, `608d7f3` | `LogStore`; `LogViewer` runtime, `log_query`, `attach(ProcessSession)`, `export` |
| `e53e8c8`, `dbda469` | Streaming chat pattern; docs and skill rows |
| `70ded75`, `970ceb4` | Renderer adapters: streaming text/Markdown client, LogViewer window |
| `45853d6` | Windows unit run (187 passed) and WebView2 check (6/6) |
| `6100bf6` | Native Linux tests; LogViewer scroll fix |

## Acceptance

| ID | Evidence |
|---|---|
| A-F02C-01 | `tests/unit/test_textlog.py` (8), `tests/unit/ui/test_ui_streaming.py` (12: resume, coalescing, reset, cadence ≤ 40 items/s mutation-checked, failure, heartbeat, refusals), `tests/frontend/{streaming_client,streaming_markdown}.test.ts`. Native `tests/ui/test_streaming_native.py`: 100k Markdown in 22,203 deltas at 19.1 page updates/s, clicks reach Python in 0.14–0.20 s during the stream, final HTML equal to `ui.Markdown`; 1 MB multi-byte text SHA-256 equal; three concurrent streams equal; sanitizer across 32 partial states (no script, handler, `javascript:` or iframe at any point); reset mid-stream and after finish; `fail()`; reload mid-stream reads once from 0; scroll intent with real wheel input; the streaming chat example with Stop closing the HTTP connection in 0.16 s. Numbers: `evidence/linux/measurements.json`; screenshots `evidence/linux/01–06` |
| A-F02C-02 | `tests/unit/test_logstore.py` (12), `tests/unit/ui/test_ui_logviewer.py` (8), `tests/frontend/log_window.test.ts`. Native: 100k records with `max_records=50000`: "50,000 older records dropped", 29–40 rows in the DOM, rows loaded 81–92 ms after a scroll jump, error filter 12,498 rows, search 13 rows, follow; a scroll during an arriving answer stays (defect found and fixed, `6100bf6`) |
| A-F02C-03 | `contracts/ui/components/streaming.json`; generated `_generated.py`, `contracts.ts`, `_data/ui/contracts.json` (generators `--check`); catalogue/coverage (`tools/freeze_coverage.py` SEED_ONLY), Explorer additions 12; `tests/unit/test_catalogue.py`, `test_emitter.py::test_streaming_components_in_a_design_open_no_connection`; docs and skill rows. Designer palette: the three components insert (`tests/unit/designer/test_service.py::test_every_palette_entry_inserts_with_its_insert_props`) |

## Defects found by tests (fixed)

- A finished page stream did not reopen after `reset()` (`textEpoch` patch, `70ded75`; the
  test was written with the fix, not before: recorded slip).
- LogViewer pulled a user's scroll back to the tail when a query answer landed before the
  scroll event (`6100bf6`).

## Limitations and not verified

- LogViewer rows shift while the user reads mid-log and old records are dropped (no
  `first_seq` compensation). Follow needs `height`. After a resync an `UNSUPPORTED`
  stream error is final (as Terminal).
- Mid-stream Markdown equals the final rendering except for a link definition after its
  use, unclosed raw HTML and CRLF; at finish it is exact.
- One unexplained single failure of the reload test in an early run (passed in about 30
  runs since, 12 under load): not reproduced.
- Not tested: copy button, LogViewer source filter, the Follow switch itself. Windows
  native tests and macOS: deferred by the owner (2026-12-06).
- The jsdom page test was removed (it always skipped in CI and needed another project's
  `node_modules`); the native tests cover its cases.

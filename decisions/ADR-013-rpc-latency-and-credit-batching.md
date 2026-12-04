# ADR-013 RPC latency over the page socket; batched stream credit

Status: accepted (2026-12-03)

## Evidence (linux-x86_64, private Xvfb, WebKitGTK 4.1)
Measured with the e2e harness (`tests/e2e/test_rpc_page.py`) and a scratch timing script that was not committed, so the latency rows cannot be reproduced from the repository and no recorded artifact holds them (only the 10,000-item stream time is in the recorded test results). Memory was not measured:
| Path | Cost |
|---|---|
| Python -> runtime native call (sequential) | 0.22 ms |
| Python `app.broadcast` (200 concurrent x 10) | 0.32 ms each |
| Python -> page -> Python RPC call | ~44 ms |
| page -> Python call while a stream runs | max 52-90 ms |
| 10,000-item stream, credit 16, one credit per item | 59.7 s |
| same, credit granted in batches of half the window | 30.2 s |

The pinned core never sets `TCP_NODELAY` (no occurrence in `server/` or websocketpp transport config). When the runtime writes to the page socket again before the page has sent anything, Nagle waits for the page's delayed ACK (~40 ms). Every RPC hop that ends with a runtime->page write after a runtime->page response pays it. The Python side is not affected because it strictly alternates request/response.

## Decision
- The page and Python consumers grant stream credit in batches of half the window (still never more than the window in flight). Behaviour is otherwise unchanged and specs/05 allows any credit count.
- Defaults stay as specified (initial credit 16, max 64). Bulk streams may pass `credit: 64` (JS) to quadruple items per round trip; applications should send coarse items (pages of rows) rather than one row per chunk.
- No socket-level workaround: the SDK must not patch or fork the runtime.

## Consequences
Interactive calls between page and Python cost tens of milliseconds on Linux; native calls from Python are sub-millisecond. Documented in docs/performance.md with the numbers above. Re-measure if upstream enables TCP_NODELAY.

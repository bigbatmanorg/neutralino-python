# Performance (measured baseline, Linux x86_64)

Measured once on one machine: Debian 13 x86_64, WebKitGTK 4.1, private Xvfb, pinned runtime v6.11.0 (ADR-013). No universal guarantee is implied.

Provenance: the latency figures below come from an uncommitted scratch timing script run on that machine, plus the e2e harness. They are not reproducible from this repository and no recorded artifact holds them. Only the 10,000-item stream time is backed by a recorded test (`tests/e2e/test_rpc_page.py`, about 30.8 s in `reports/test-results/pytest-results.json`); that test asserts only that a page call during the stream answers within 2 s. **No memory baseline was measured** (specs/09 asks for one); memory use is unverified.

| Path | Cost |
|---|---|
| Python -> native call (sequential) | 0.22 ms |
| Python `app.broadcast` (concurrent) | 0.32 ms each |
| Python -> page -> Python RPC call | ~44 ms |
| page -> Python call during a 10k stream | <= 90 ms |
| 10,000-item stream, default credit | 30 s (batched credit), 60 s without batching |

The page round trip is dominated by the runtime's missing `TCP_NODELAY` on its WebSocket server: a second runtime->page write waits for the page's delayed ACK. Native calls from Python are unaffected. For bulk data send fewer, larger items (up to 256 KiB each), or raise the stream credit (`{credit: 64}` in JS).

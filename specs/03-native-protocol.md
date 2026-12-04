# Native transport contract

## Documented bootstrap and request examples
These are upstream extension protocol shapes, not SDK-specific RPC. Verify against pinned core and client implementation before freezing fixtures. Official guide: https://neutralino.js.org/docs/how-to/extensions-overview/.
```json
{"nlPort":49152,"nlToken":"REDACTED","nlConnectToken":"REDACTED","nlExtensionId":"org.example.backend"}
```
External process auth file has port/token/connect token; extension id comes from verified launch configuration. Accept numeric port or numeric string as documented; require 1..65535, nonempty tokens and identifier. Reject malformed, oversized or trailing invalid JSON, missing fields, nonloopback destination. Construct URL with properly encoded query values:
```
ws://localhost:{port}?extensionId={id}&connectToken={connectToken}
```
Do not log URL. Verify actual host/bind/origin requirements on all target platforms; avoid permissive TLS or origin bypasses. Native call example:
```json
{"id":"b71c98f1-d7be-4c0c-9a9d-b7ad37ec9a52","method":"window.setTitle","accessToken":"REDACTED","data":{"title":"Hello"}}
```
Event shape documented: `{"event":"eventName","data":{}}`. Phase 0 MUST record exact native success/error envelope, omitted fields, event shapes, close codes, response ordering and method naming from sources and real capture. Do not use an assumed JSON-RPC `result` envelope. Redact captured secrets and sensitive file paths. Store golden fixtures for success with value, void, null, error, permission denied, unknown method, event interleaving, binary, connection failures and disconnect.

## Transport behavior (R03, R04, R06)
- Exactly one receive loop per socket. Handle fragmented UTF-8 messages correctly; reject invalid JSON/UTF-8, enforce max decoded bytes before unbounded accumulation, close with explicit error on fatal framing. Support upstream text messages; no invented native binary frames. Maintain send lock or dedicated bounded writer queue. Never call user functions inline.
- Register pending request before send, unique UUID, bounded registry, resolve by id exactly once; event routing must not resolve pending call. Unknown/late/duplicate response ignored with sanitized diagnostic. Preserve false/0/empty/null/omitted semantics. Cancel/timeout removes pending entry; native side may already have executed, report outcome unknown, never claim rollback. Fail all pending on disconnect. Never resend mutation automatically. Connection generation protects stale completions.
- Default proposed limits: startup 15 s, native request 30 s, shutdown grace 5 s; allow per-call overrides incl user dialogs; max 256 outstanding, 8 MiB message, 512 event queue, configurable. Large payloads use verified upstream file/stream APIs or explicit raised limit; reject oversized payload before send. Ping/keepalive only if verified supported. Queue overflow explicit error/failure, no silent data drops. Use monotonic time, not wall time. Close drains or fails all requests, subscriptions and workers; shutdown returns diagnostic on uncooperative work.
- Errors: SDK-defined Connection/Protocol/Timeout/Cancelled/NotReady/Unsupported/QueueFull/Validation/RuntimeIntegrity errors; native error retains upstream code/message/details, method, correlation id (no token). Never infer success from transport send. Process-exit/restart calls may close socket before response; define verified exit completion semantics, separate from general success.
- Serialize JSON with explicit UTF-8, bounded depth, reject nonfinite numbers and unsafe implicit object serialization; handle JS safe integer limits (reject or explicitly string-tag SDK RPC values, never mutate native numeric contract), preserve arrays and property casing; distinguish absence/null; base64 binary only per official transforms. Test empty, unicode, zero bytes, invalid base64, large payload, nested values, timestamp and path.
- Authentication tokens live in memory only outside required upstream auth export; redact structured logs, exceptions, URL, process arguments and crash diagnostics. Do not add tokens to frontend companion messages. Never expose raw native invocation through frontend RPC by default.

## API calls vs browser helpers
Native wrapper must reproduce official JS argument transformations rather than using JS names blindly. Verify exact parameter object including defaults and omission, base64 conversion, option forwarding, error behavior, return types; use native code for native calls. Browser helpers such as DOM drag region registration belong in frontend; updater client-dependent operations must reproduce pinned semantics or use official JS with explicit delegation, not fake native endpoints. Separate native events, client-local events and SDK lifecycle events. Upstream app.broadcast is documented for sending extension events back to app; exact broadcast recipient semantics and native extension dispatch implementation must be tested.

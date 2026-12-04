# SDK RPC protocol v1 (R07, R08, R11)
This is a new application-level contract carried in existing Neutralino events, not an upstream native API. No extra service. Each repo implements it independently. Frontend uses official extensions.dispatch and events.on; backend sends via verified native app.broadcast or targeted mechanism if upstream supports it. Broadcast is not confidential or sender-authenticated. Treat all connected app clients as same trust domain; peer IDs route messages, not authenticate them. Never put secrets in broadcast payloads. Privileged frontend features require trusted local content and least-privilege native permissions. Do not claim isolation between mutually untrusted clients on same runtime.

## Envelope
Event name `neutralino.sdk.rpc.v1` (single reserved name). Data object with `v:1`, `kind`, `session` (runtime session identifier negotiated in welcome), `from` (peer id), `to` (peer id or intended extension id during hello), `id` (UUID correlation for requests; handshake has its own id), optional kind-specific fields. `hello` uses session null; welcome supplies session and backend generation. All other messages require matching session, target, peer and generation binding. Fresh random frontend id per page load; fresh backend session per connection. Never interpret an unknown event as RPC. The companion discards broadcast events not addressed to it. Reject incompatible major version, invalid kind, unexpected field types, oversized IDs, duplicate registrations. No arbitrary function lookup. Method identifiers are case-sensitive stable names; PowerShell registration checks case collisions. Preserve original names in discovery. Parameters are JSON object (named args) or null/omitted; no arbitrary positional binding. Null result distinct from absent result; explicit JSON null for no value.

| Kind | Required payload | Semantics |
|---|---|---|
| hello | capabilities array, protocol version | frontend announces after subscribing and official JS ready |
| welcome | capabilities, session, generation | backend accepts known peer; no work before handshake |
| request | method, params, stream (bool), credit if stream | correlated call in either direction |
| notify | method, params | fire-and-forget registered handler, errors logged safely |
| result | value | exactly one terminal success, even null |
| error | error {code,message,details?} | exactly one terminal failure; no stack or credentials by default |
| chunk | seq (0-based), value | ordered streaming data |
| progress | seq (separate counter), value | optional progress/status, not terminal |
| credit | count | consumer replenishes stream credit after consuming chunks |
| cancel | reason optional | cooperative request; terminal result/error race resolved once |
| bye | reason optional | invalidate peer and outstanding work |
| discover | no extra payload | returns explicitly exposed metadata only in result |

`generation` required after handshake; backend validates sender/session/target/id; frontend verifies expected backend id. Session/window id never a secret. IDs must be unique within active peer+generation. Bounded replay cache of terminal IDs (e.g. 1024, 60s) rejects duplicates; never replay work. No guaranteed exactly-once delivery across disconnects. No automatic replay. On page reload, new handshake and invalidate old peer work if owner can determine disconnect; otherwise deadline cleans. Handshake is retryable within bounded readiness timeout, idempotent, no work replay; use getStats/extensionReady to avoid JS client indefinite queue, but still enforce local timeouts. Do not send RPC request until welcome. On disconnect invalidate peers and fail calls. If JS dispatch promises queued and cannot cancel upstream, reject late request by generation and deadline policy; document limitations.

## Execution semantics
Explicit registered function name, named parameter schema, handler, optional stream/progress flag, optional discovery description. Validate unknown names/args and types; no module function scan, shell script text, dynamic import or eval. Only local trusted registration can expose. Invoke receives normal result or throws normalized error. Notification no response. Reverse calls require frontend register(name, fn), target peer explicit when multiple clients; default only if exactly one ready peer. Frontend receives `AbortSignal` context; backend receives cancellation/progress context. Discovery returns only allowed name, parameter schema and supported modes; no paths, source, environment or signatures with secrets. No global `eval`, unrestricted DOM execution, or transparent native-call endpoint. Backend errors: METHOD_NOT_FOUND, INVALID_PARAMS, BUSY, TIMEOUT, CANCELLED, PROTOCOL_ERROR, INTERNAL_ERROR, DISCONNECTED, UNSUPPORTED, STREAM_OVERFLOW; map language details safely. Terminal transition atomic; ignore late chunks/progress.

## Streaming and progress
Initial credit default 16; max 64 outstanding, max chunk default 256 KiB serialized, max 32 active operations per peer (language worker concurrency default 4), bounded incoming and outgoing queues. Stream sender consumes one credit per chunk, stops reading generator until credit replenished; consumer sends credits after dequeue; strictly increasing seq; gap/duplicate is protocol error. A terminal result can contain final metadata or null; no chunk after terminal. Progress has separate sequence and bounded rate (default 10/s); coalesce only progress, never data chunks/results. When producer cannot pause (e.g. PowerShell output stream), bounded buffer then fail operation with STREAM_OVERFLOW and request cancellation; document no loss. Cancel can race result, receiver accepts first terminal; local deadline settles pending and sends best-effort cancel. Never claim hard cancellation of blocking threads or native request. Shutdown cancels active tasks, bounded wait, report remaining uncooperative operations. No arbitrary forced thread abort. Timeout default 30 s, stream idle default 30 s, long operation override; per peer caps and monotonic deadline. For progress use object fields message/current/total/unit optional; PowerShell stream events preserve record type. JSON values only (optional documented tagged binary for SDK RPC; prefer no binary extension v1, use resource/file reference or explicit base64).

## Example messages
```json
{"v":1,"kind":"request","session":"s-1","generation":"g-1","from":"ui-1","to":"org.example.backend","id":"b71c98f1-d7be-4c0c-9a9d-b7ad37ec9a52","method":"get_users","params":{"department":"IT"},"stream":false}
```
```json
{"v":1,"kind":"result","session":"s-1","generation":"g-1","from":"org.example.backend","to":"ui-1","id":"b71c98f1-d7be-4c0c-9a9d-b7ad37ec9a52","value":[{"name":"Alice"}]}
```
Examples use readable peer/session IDs; production generates unpredictable session/generation identifiers. Test JSON Schema or equivalent strict validator; avoid runtime schema framework dependency unless justified. Maintain a versioned contract and fixtures for every kind, wrong recipient/session, malformed payload, duplicates, timeout, cancellation, stream backpressure, stale welcome and hostile names.

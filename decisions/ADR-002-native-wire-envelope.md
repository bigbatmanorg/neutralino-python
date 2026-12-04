# ADR-002 Native wire envelope (captured, not assumed)

Status: accepted (2026-12-03)

## Evidence
- Source: `server/neuserver.cpp` `handleMessage` and `server/router.cpp` `executeNativeMethod` at core `6bb1ec04`.
- Capture: `tools/probe/probe_native.py` against `neutralino-linux_x64` v6.11.0 under private Xvfb; redacted fixtures in `contracts/fixtures/native/` (`captures.json`, `events_*.json`); summary in `reports/p00-probe-results.json`.

## Observed contract
| Case | Wire |
|---|---|
| Request | `{"id": str, "method": str, "accessToken": str, "data": any}`; `data` may be omitted or `null` |
| Success with value | `{"id","method","data":{"success":true,"returnValue":<v>}}` |
| Success, void | `{"id","method","data":{"success":true}}`, sometimes plus `"message"` |
| Success, null value | `{"data":{"success":true,"returnValue":null}}` (`clipboard.readImage` with empty clipboard) |
| Error | `{"data":{"error":{"code":"NE_..","message":".."}}}`; may also carry `returnValue` (`filesystem.readDirectory` scope error) - error wins |
| Unknown method | error `NE_RT_NATNTIM` |
| Bad token | error `NE_RT_INVTOKN` |
| Permission | `NE_RT_NATPRME` (list), `NE_RT_APIPRME` (`enableNativeAPI` false) |
| Missing/mistyped arg | `NE_RT_NATRTER` "Required parameter is missing: <name>" (empty name on type errors) |
| Window route outside window mode | `{"success":true,"message":"Discarded. ..."}` |
| Malformed JSON, missing/non-string `id`, missing `accessToken`, invalid UTF-8 | **no response**; connection stays open; runtime logs `NE_SR_UNBPARS` |
| `app.exit`, `app.killProcess` | **no response**; process ends; no WebSocket close frame |
| Event | `{"event": str, "data": any}` (no `id`) |

- Field `null` is treated as absent by every controller (`helpers::hasField`).
- Responses on one connection arrived in request order for 100 concurrent requests (single server thread). The SDK still correlates strictly by id and never relies on order.
- A binary-frame request is answered with a text frame. The SDK sends text frames only.
- 20 MiB text payloads round-trip; no server-side frame limit was hit.

## Decision
The SDK decodes: `error` present -> `NativeError(code, message, method, request_id)`; else `success` true -> `returnValue` if the key exists, otherwise `None`; anything else -> `ProtocolError` carrying the redacted raw payload. No JSON-RPC envelope is assumed. The SDK never emits frames the runtime silently drops (it validates locally first), and every call has a deadline because a dropped frame produces no error.

## Consequences
`app.exit`/`app.killProcess` are completed by connection loss, not by a response (ADR-005).

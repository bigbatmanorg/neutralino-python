# SDK RPC protocol v1 contract

Event name: `neutralino.sdk.rpc.v1`. Normative description: `specs/05-rpc-contract.md`. Executable validators: `src/neutralino/rpc.py::validate_message` (Python) and `src/neutralino/frontend/python-bridge.mjs::validateMessage` (JS). `fixtures.json` holds the shared valid/invalid messages; both test suites assert identical verdicts (`tests/unit/test_rpc.py`, `tests/frontend/bridge.test.mjs`).

| Field | Rule |
|---|---|
| `v` | integer `1` (booleans rejected) |
| `kind` type | a string; any other type is a validation error |
| `kind` | hello, welcome, request, notify, result, error, chunk, progress, credit, cancel, bye, discover |
| `session` | `null` on hello, else `^[A-Za-z0-9_.:-]{1,128}$`, assigned by the backend in welcome |
| `generation` | absent/null on hello, else same pattern; one per peer handshake |
| `from`, `to`, `id` | same pattern; ids unique per peer and generation |
| hello/welcome | `capabilities`: <= 32 strings of <= 64 chars |
| request | `method` `^[A-Za-z_][A-Za-z0-9_.-]{0,127}$`, `params` object or null/absent, `stream` boolean, `credit` 1..64 only when streaming |
| notify | `method`, `params` |
| result | `value` required (null allowed) |
| error | `error: {code ^[A-Z][A-Z0-9_]{0,63}$, message <= 4096 chars, details?}` |
| chunk / progress | `seq` integer >= 0 (separate counters), `value` |
| credit | `count` 1..64 |
| cancel / bye | optional `reason` <= 256 chars |
| all | no other fields; plain JSON only; integers within +-(2^53-1); depth <= 64; <= 4 MiB serialised; no lone UTF-16 surrogate in any string or key (the runtime cannot parse it and drops the frame without an answer) |
| integers | JSON has no int/float distinction in JavaScript: an integral number (`1.0`, `-0.0`) is an integer for `v`, `seq`, `count` and `credit` in both validators (Python normalises it to `int`); `1.5`, `true` and non-finite numbers are not |

Routing: page -> backend with `Neutralino.extensions.dispatch(backendId, EVENT, msg)`; backend -> pages with native `app.broadcast(EVENT, msg)` (app connections only; pages filter on `to`). Broadcasts are not confidential; peer ids are not credentials.

# Errors and limits

## Codes the page sees (`RpcError.code`)

`METHOD_NOT_FOUND`, `INVALID_PARAMS`, `BUSY`, `TIMEOUT`, `CANCELLED`, `PROTOCOL_ERROR`,
`INTERNAL_ERROR`, `DISCONNECTED`, `UNSUPPORTED`, `STREAM_OVERFLOW`.

- Your own errors: `raise RpcError("MY_CODE", "message", details)`; `details` must be JSON.
- Any other exception: `INTERNAL_ERROR` with no details (logged on the Python side).
- `TimeoutError` raised by your code is `INTERNAL_ERROR`; a handler deadline gives `TIMEOUT`.
- A call with no mounted page raises `RpcError("DISCONNECTED", ...)` on the Python side.

## Limits (`neutralino.RpcLimits`, `neutralino.Limits`)

| Limit | Default |
|---|---|
| RPC message | 4 MiB (`RpcLimits.max_message_bytes`) |
| Stream item | 256 KiB (`max_chunk_bytes`) |
| Stream credit | 16 initial, 64 max |
| Active calls per peer | 32 (`max_active_per_peer`), then `BUSY` |
| Call timeout | 30 s (`call_timeout`) |
| Stream idle timeout | 30 s |
| Handshake | 15 s |
| Progress | 10 per second |
| Native message | 8 MiB (`Limits.max_message_bytes`) |
| Native request timeout | 30 s (`Limits.request_timeout`) |
| Shutdown grace | 5 s (`Limits.shutdown_grace`) |
| JSON depth | 64 |
| Workers | 4 (`workers=`) |

Pass a custom `neutralino.RpcLimits(...)` as `rpc_limits=` to an application; raise limits explicitly and
only with a reason.

## Page-side behaviour

Calls settle at their `timeoutMs`, on abort and on `dispose()`. `emit()` rejects `TIMEOUT` when the notification
is not handed to the runtime in time and `DISCONNECTED` on dispose. A handshake that timed out is retried by
the next call.

## Security notes

Peer ids route messages; they do not authenticate anyone. The runtime, every page it serves and the Python
backend are one trust domain. The page can call only exposed functions, but it can call all of them:
validate inputs, bound sizes, and never build shell commands or file paths from page input without checks.

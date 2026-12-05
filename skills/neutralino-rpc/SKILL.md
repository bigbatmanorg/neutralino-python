---
name: neutralino-rpc
description: Expose Python functions to a page or to another process with app.expose, read the RpcContext (progress, cancellation, native client), stream results with credit, raise RpcError, and run Python as a runtime-started Extension. Use it for any page-to-Python call, long task, stream, or Python-to-page call.
---

# neutralino-rpc

The RPC layer connects pages and Python over the runtime's extension channel. Only functions you
register are callable; names are case-sensitive; there is no module scanning and no eval.

## Decision rules

| Need | Use |
|---|---|
| Page asks, Python answers | `@app.expose()` (plain function runs on a worker thread; `async def` runs on the loop) |
| Many results over time | `@app.expose(stream=True)` with a (async) generator |
| Report progress, support cancel | a parameter named `ctx` (`RpcContext`) |
| Call a native API for the calling window | `ctx.client.<namespace>` |
| Python asks the page | `await app.frontend.invoke(name, params)` (page registered it with `backend.register`) |
| Runtime starts your Python program | `neutralino.Extension.from_stdin()` (config `extensions[].command`) |

## Minimal working example

```python
from neutralino import Application, RpcContext, RpcError

app = Application(resources="frontend", title="Tasks", native_allow_list=["computer.getMemoryInfo"])


@app.expose()
async def memory(ctx: RpcContext) -> dict:
    return await ctx.client.computer.get_memory_info()


@app.expose("job.run", schema={"type": "object", "properties": {"steps": {"type": "integer"}}})
def run_job(steps: int, ctx: RpcContext) -> int:
    for i in range(steps):
        if ctx.cancelled:  # cooperative: threads are never killed
            raise RpcError("CANCELLED", f"stopped after {i} of {steps}")
        ctx.progress(current=i + 1, total=steps, message="working")
    return steps


@app.expose(stream=True)
async def ticks(n: int, ctx: RpcContext):
    for i in range(n):
        if ctx.cancelled:
            return
        yield {"i": i}


if __name__ == "__main__":
    app.run()
```

Sources: `examples/monitor/app.py` (`ctx.client`, stream), `examples/patterns/long_tasks.py`
(progress and cancel), `examples/patterns/streaming.py` (stream with `ctx`). Page side: neutralino-frontend.

Extension mode (the runtime starts Python; source `examples/extension_mode/backend/main.py`):

```python
from neutralino import Extension

ext = Extension.from_stdin()


@ext.expose()
def calculate(a: int, b: int):
    return a + b


ext.run()
```

## Rules

- **Parameters** arrive as a JSON object: unknown or missing ones, and values that do not match simple
  annotations (`str`, `int`, `float`, `bool`, `list`, `dict`, unions) or the optional JSON-schema subset,
  fail with `INVALID_PARAMS`. Discovery (`backend.discover()`) lists names, parameters, schema and stream
  mode, and `description` only when you pass `description=`; docstrings are never published.
- **Return values** must be JSON with integers within +-(2**53-1). Integral floats (`1.0`) count as
  integers in RPC messages. Application errors: `raise RpcError(code, message, details)`. Any other
  exception becomes `INTERNAL_ERROR` without details.
- **`RpcContext`**: `ctx.cancelled`, `await ctx.wait_cancelled()`, `ctx.progress(current=, total=,
  message=)` (thread-safe, coalesced to 10/s, latest delivered before the final message), `ctx.client`,
  `ctx.window`, `ctx.peer`, `ctx.run(coro)` (async SDK code from a plain function), `ctx.set_result(v)`.
- **Cancellation is cooperative.** Async handlers are cancelled; plain functions see `ctx.cancelled` and
  their late result is discarded. A handler deadline gives `TIMEOUT` (`expose(timeout=...)`, default 30 s).
- **Streams** use credit (default window 16, max 64); each item is bounded by the method timeout or
  `RpcLimits.stream_idle_timeout` (30 s). Items at most 256 KiB. The terminal value comes from a sync
  generator's `return value` or `ctx.set_result(v)` (async generators cannot return a value).
  To pass an HTTP event stream on, yield from `neutralino.streaming.relay_events(events)`: it batches
  under the chunk limit, and the page's credit and cancel reach the HTTP response (docs `streaming.md`).
- **Concurrency.** Plain handlers run on a bounded pool (default 4, `workers=`); at most 32 active calls per
  page, further ones get `BUSY`. Handlers may use the blocking API; async handlers may not block the loop.
- **Python calls the page:** `async with app.frontend.stream(name, params) as s:` cancels on early exit.

## Pitfalls

- A generator without `stream=True` is not a stream.
- Blocking in an `async def` handler stalls the loop: use a plain function or `await asyncio.to_thread`.
- Calling a blocking SDK method from the loop thread raises `RuntimeError` (it would deadlock).
- A hung handler is reported at shutdown (`Limits.shutdown_grace`), never killed; handler threads are
  daemon threads.
- `TimeoutError` raised by your own code is `INTERNAL_ERROR`, not `TIMEOUT`.
- RPC peer ids route messages; they do not authenticate. Any page the runtime serves can call every
  exposed function: validate inputs, and keep privileged work behind explicit functions.

## References

Paths written `examples/...` in this skill are in the framework's source repository only; the wheel ships the
apps that `neutralino examples list` shows (`neutralino examples export NAME DIR`).

- [references/expose-and-context.md](references/expose-and-context.md): registering, schemas, discovery, threading model, Extension mode.
- [references/streams-and-cancellation.md](references/streams-and-cancellation.md): credit, progress, results, early exit, shutdown behaviour.
- [references/errors-and-limits.md](references/errors-and-limits.md): codes, limits, size rules, what the page sees.

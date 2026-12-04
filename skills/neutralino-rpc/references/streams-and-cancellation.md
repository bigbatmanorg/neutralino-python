# Streams, progress and cancellation

## Producing a stream

```python
@app.expose(stream=True)
async def watch(interval_ms: int, ctx: RpcContext):
    interval = max(0.2, interval_ms / 1000)
    while not ctx.cancelled:
        yield {"free": await read_free()}
        await asyncio.sleep(interval)
```

(`examples/monitor/app.py` has the complete function.) A sync generator may `return value`; any
generator may call `ctx.set_result(value)`; async generators cannot `return value`. The page reads
the terminal value from `await stream.result` after consuming to the end.

## Credit and bounds

- Flow control by credit: the producer pauses when the consumer has not granted credit (initial 16,
  max 64; JS `stream(name, params, {credit: 64})`).
- Producing each item is bounded by the method's `timeout` or `RpcLimits.stream_idle_timeout` (30 s);
  waiting for credit by `stream_idle_timeout`.
- Item size at most 256 KiB (`RpcLimits.max_chunk_bytes`); for bulk data send fewer, larger items. A
  10,000-item stream took about 30 s with batched credit on the measured machine.

## Cancellation

- The page cancels by leaving its `for await` loop (or aborting its `AbortSignal`); Python-side
  consumers use `async with app.frontend.stream(...) as s:` or `await s.aclose()`.
- Async handlers are cancelled (`CancelledError`): clean up in `finally`. Plain functions poll
  `ctx.cancelled`; their late result is discarded. Threads are never killed.
- The CANCELLED/TIMEOUT reply is sent immediately and never waits for a free worker.
- Leaving a stream early rejects `result` with `CANCELLED`.

## Progress

`ctx.progress(current=3, total=10, message="step")`; JS `onProgress`. Rate-limited to 10 per second, only the
latest value kept, delivered before the terminal message. Advisory: consumers tolerate gaps and drop
stale or duplicate updates. Do not use progress as the only record of work done.

## Shutdown

`shutdown()` waits `Limits.shutdown_grace` (5 s), then logs handlers still running and leaves them (daemon
threads). `EventBus.aclose()` returns the names of event subscriptions whose handlers did not stop.
When the runtime connection ends on its own, event streams raise `ConnectionLostError`; when you close
the session, they end.

## A UI-side progress pattern

For a Python UI use `ui.Progress`, a Start/Cancel button pair and `Window.notify` at the end
(`examples/patterns/long_tasks.py`); a background `asyncio` task is created from an async handler so
it has the running loop (`examples/patterns/python_push.py`).

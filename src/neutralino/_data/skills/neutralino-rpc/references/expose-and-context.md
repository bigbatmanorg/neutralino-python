# Exposing functions

```python
@app.expose()  # name = function name
def get_users(department: str): ...


@app.expose("users.count", schema={"type": "object", "properties": {"min": {"type": "integer"}}})
async def count_users(ctx: RpcContext, min: int = 0) -> int: ...


@app.expose(stream=True)  # generators and async generators stream
def lines(path: str, ctx: RpcContext):
    with open(path, encoding="utf-8") as f:
        for line in f:
            if ctx.cancelled:
                return
            yield line
```

`expose(name=None, *, stream=False, schema=None, description=None, timeout=None)`; the bare form
`@app.expose` registers under the function name. The same decorator exists on `neutralino.Application`,
`AsyncApplication`, `Extension`, `AsyncExtension`, and on `ui.Application` (forwarded to the core).
`register(name, fn, ...)` is the non-decorator form.

## Validation

- Parameters are a JSON object by name. Unknown or missing parameters, wrong simple annotations
  (`str`, `int`, `float`, `bool`, `list`, `dict`, unions) and violations of the optional JSON-schema subset
  fail with `INVALID_PARAMS` before your function runs.
- Always re-validate what matters (paths, sizes, ids) inside the function. Confine file access to a root
  as the packaged `file-manager` example (`app.py`) does (`inside_root`, then `RpcError("INVALID_PARAMS", ...)`).
- Return JSON only; integers within +-(2**53-1).

## Discovery

`backend.discover()` on the page returns names, parameters, schema and stream mode. `description` appears
only when passed to `expose`.

## Threading model

- `AsyncApplication`, `AsyncClient`, `AsyncExtension` run on your asyncio loop; nothing user-defined
  runs on the socket reader.
- Plain functions run on a bounded pool (default 4, `Application(workers=)`); coroutines on the loop.
  Sync generators advance one item at a time on the pool; an abandoned one is closed on that worker as
  soon as `next()` returns, so `finally`/`with` blocks run.
- The blocking `Application` and `Client` run a private loop thread. Calling a blocking method from that
  thread, or from a thread running another loop, raises `RuntimeError`.
- At most 32 active calls per page; more get `BUSY`.

## `RpcContext`

| Member | Meaning |
|---|---|
| `cancelled`, `await wait_cancelled()` | cooperative cancellation |
| `progress(current=, total=, message=)` | to the page's `onProgress`; thread-safe, 10/s, latest wins |
| `client` | native API of the calling window (needs the allow-list routes) |
| `window`, `peer` | the calling window / peer id |
| `run(coro)` | run async SDK code from a plain function |
| `set_result(value)` | terminal value of a stream |

## Extension mode

The runtime starts your program (`extensions: [{"id": ..., "command": "python3 \"${NL_PATH}/backend/main.py\""}]`
in `neutralino.config.json`), writes the bootstrap JSON to stdin and closes it. `Extension.from_stdin()`
adopts it, serves exposed functions, and `run()` returns when the runtime closes the connection. It never
kills the runtime. `from_auth_file` refuses symlinks, non-regular files, files of another user and
writable-by-others files (`CredentialsError`). The extension keeps the umask it was started with.
Source: `examples/extension_mode/`; `config` in that folder lists `nativeAllowList` and the extension id.

## Calling the page from Python

`app.frontend.invoke(name, params)` and `app.frontend.stream(...)` call functions pages registered with
`backend.register(name, fn)`. In a Python UI use `ui.CustomComponent.request(...)`.

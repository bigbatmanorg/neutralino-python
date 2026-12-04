# Python-specific design (R16)
Distribution `neutralino-python` (verify PyPI name availability before publication); import `neutralino` (verify collisions). Python 3.11+; uv; pyproject.toml; websockets as the only mandatory third-party runtime dependency unless an ADR justifies another. Use asyncio, dataclasses/TypedDict/enums, pathlib, subprocess/asyncio subprocess and stdlib logging. Dev: pytest, pytest-asyncio, Ruff, Pyright or mypy; Node/TypeScript optional development only. Build wheel and sdist; include py.typed, JS companion, templates and licenses. No runtime dependency on PowerShell, NativeHTMLKit, neu or npm.

## Public API and consistent execution model
- `AsyncClient.connect(credentials, *, limits=None)`, `AsyncClient.from_stdin()`, async context manager, `await client.close()`, `await client.invoke_native(method, data=None, *, timeout=None)`, `client.events`, namespace attributes. `Client` synchronous facade shares same underlying async implementation via dedicated loop thread; never run_until_complete in an already running loop. `Client.connect`, context manager, blocking methods; calling blocking facade from its own loop/handler thread must raise actionable error or dispatch safely without deadlock. No API that sometimes returns coroutine and sometimes a value.
- `Application` synchronous facade, `AsyncApplication` async counterpart; construct with resources, config/path override, title/width/height and optional runtime/limits; `run()` blocks until shutdown; `start()` returns ready application; `shutdown()` explicit; context manager closes. Async counterpart `await start()/shutdown()` and `await run()`. Registration before start allowed; dynamic registration documented and synchronized. `Extension` and `AsyncExtension` adopt stdin credentials; `run()` until disconnect; no implicit runtime ownership. `app.client` exposes native client, namespace aliases convenient; `app.windows.create(...)` returns managed window session handle, raw native `app.window.create(...)` retains upstream semantics. `app.frontend.invoke(method, params=None, *, peer=None, timeout=None)`; `app.expose(name=None, stream=False, schema=None)` decorator or explicit register. `app.events.on(name, handler)` and decorator form with unsubscribe handle; once/off; async iterator with bounded queue. Document exact signatures and types in public API reference.
- Name conversion deterministic snake_case; preserve full upstream parameter set and semantics; generated typed options with TypedDict or dataclass; support nested option objects, use explicit UNSET sentinel for optional omitted vs None. Return primitive / typed model per manifest; binary returns bytes, accepts bytes-like; path inputs PathLike conversion via os.fspath where safe; no implicit path normalization or native replacement. `NativeError` with code/message/details/method/request_id; separate SDK exception classes. Never swallow exceptions. Type-check public API, no blanket Any except explicit raw/dynamic JSON or upstream unspecified shapes.
- Coroutine handlers and async generators run on bounded async workers; blocking def handlers run via bounded ThreadPoolExecutor, not socket loop; sync generator advancement in executor with controlled one-at-a-time pull; avoid blocking on shared loop; provide `RpcContext` with cancellation signal, progress, peer/window info and async/native access; define sync context helpers using safe bridge. Cancel async tasks cooperatively; for sync work report cancellation requested and inability to force kill, ignore late results and wait/cleanup boundedly; no unsafe thread termination. Default 4 workers/32 active per peer; bounded queue/semaphore, no unbounded executor submissions. Contextvars for tracing optional, not magic global session. Use explicit cancellation propagation; avoid leaking tasks, executor threads and subscriptions.
- Sync native/event callbacks must be safe while outstanding calls exist; do not invoke blocking callback inline on loop; dispatch to executor. Test reentrancy, close from callback, multiple clients, event loop already running, shutdown and cancellation races. Ensure synchronous facade raises clear error if invoked from unsupported loop context. Keep loop ownership and thread join logic explicit.

## Target interface examples (must run after implementation)
```python
from neutralino import Application

app = Application(resources="./frontend/dist", title="Hello", width=1000, height=700)

@app.expose()
def get_users(department: str):
    return [{"department": department, "name": "Alice"}]

@app.expose(stream=True)
async def count(n: int):
    for i in range(n):
        yield i

if __name__ == "__main__":
    app.run()
```
```python
from neutralino import AsyncApplication

async def main():
    async with AsyncApplication(resources="./frontend/dist") as app:
        await app.window.set_title("Async app")
        memory = await app.computer.get_memory_info()
        print(memory)
        secondary = await app.windows.create(url="/settings.html", title="Settings")
        await secondary.focus()
        await secondary.close()
```
```python
from neutralino import Extension
ext = Extension.from_stdin()
@ext.expose()
def calculate(a: int, b: int):
    return a + b
ext.run()
```
Companion `python-bridge.mjs` exports `PythonBackend`; `python-bridge.d.ts` matching declarations. Examples use `new PythonBackend("org.example.backend")` and invoke named JSON arguments.

## CLI and layout
`uv run neutralino init [path]`, `runtime install --version ... [--offline]`, `doctor [--json]`, `run [--watch]`, `build [--offline]`, `frontend export`. Use argparse or simple stdlib CLI, no extra runtime CLI library needed. Explicit application entrypoint, no implicit arbitrary module imports from untrusted config. CLI exit codes documented (0 success, nonzero failure, separate validation and environment errors). `uv sync --locked`, `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run pyright` (or chosen checker), `uv build` and fresh venv wheel install. Freeze actual commands in README. Do not require installing globally.

```text
pyproject.toml
uv.lock
src/neutralino/
  __init__.py  py.typed  protocol.py  transport.py  errors.py  types.py
  client.py  sync_client.py  events.py  rpc.py  execution.py
  application.py  extension.py  windows.py  config.py  runtime.py  cli.py
  api/  frontend/  templates/
contracts/  tools/  examples/  docs/  tests/{unit,protocol,integration,e2e}/
.github/workflows/  reports/  decisions/  specs/
```
Add modules only when responsibility warrants; generated API files per namespace. Tests include property/fixture mapping for all wrappers, async cancellation, sync loop deadlock avoidance, wheel static assets, CLI and subprocess ownership. Use subprocess sandbox temp directories; no OS-specific dependency for core transport. Package examples: Hello World, native API Explorer, monitor, file manager, long task, multi-window, React, extension mode, portable. Document cancellation and interpreter distribution limits.

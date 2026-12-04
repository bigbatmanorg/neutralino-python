"""P05.03: a framework-agnostic custom frontend (the shape a Vue or Svelte app
compiles to: a reactive store, a render function, ES modules) that uses only
the canonical exported bridge ``src/neutralino/frontend/python-bridge.mjs``
and the official ``neutralino.js``, served by the unchanged SDK
(``neutralino.AsyncApplication``) on the real runtime under private Xvfb.

Real RPC both ways: invoke, a stream, a Python error, and a page-registered
method that Python calls back. The page reports through a runtime event.
No framework is installed (docs/custom-frontends.md shows the Vue and Svelte
wiring of the same calls).
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from neutralino import AsyncApplication
from neutralino.errors import RpcError
from tests.support import native

pytestmark = [pytest.mark.native, pytest.mark.e2e]

REPO = Path(__file__).resolve().parents[2]
BRIDGE = REPO / "src" / "neutralino" / "frontend" / "python-bridge.mjs"
CLIENT = REPO / "src" / "neutralino" / "templates" / "default" / "frontend" / "neutralino.js"

INDEX = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self' ws://127.0.0.1:* ws://localhost:*">
  <title>Custom frontend</title>
  <script src="neutralino.js"></script>
</head>
<body><div id="app"></div><script type="module" src="main.mjs"></script></body>
</html>
"""

# A minimal "framework": reactive state + render on change, like a Vue
# reactive()/Svelte store driving a template.
MAIN = """
import { PythonBackend, RpcError } from './python-bridge.mjs';

function reactive(initial, render) {
  return new Proxy(initial, { set(t, k, v) { t[k] = v; render(t); return true; } });
}
const view = (s) => { document.getElementById('app').textContent = JSON.stringify(s); };
const state = reactive({ greeting: '', items: [], error: null, called: 0 }, view);

Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID);
backend.register('page.add', ({ a, b }) => { state.called += 1; return a + b; });
try {
  state.greeting = await backend.invoke('greet', { name: 'Vue-or-Svelte' });
  const items = [];
  for await (const n of backend.stream('count', { n: 25 })) items.push(n);
  state.items = items;
  try {
    await backend.invoke('fail', {});
  } catch (e) {
    state.error = e instanceof RpcError ? e.code : String(e);
  }
  const echoed = await backend.invoke('call_page', {});
  await Neutralino.events.broadcast('customResult', { ...state, echoed, dom: document.getElementById('app').textContent.length });
} catch (err) {
  await Neutralino.events.broadcast('customResult', { fatal: String(err) });
}
"""


async def test_framework_agnostic_frontend_uses_the_canonical_bridge(
    tmp_path: Path, sandbox: native.Sandbox, runtime_bin: Path
) -> None:
    web = tmp_path / "custom frontend ✓"
    web.mkdir()
    (web / "index.html").write_text(INDEX)
    (web / "main.mjs").write_text(MAIN)
    shutil.copyfile(BRIDGE, web / "python-bridge.mjs")
    shutil.copyfile(CLIENT, web / "neutralino.js")

    app = AsyncApplication(
        web,
        title="Custom frontend",
        runtime=runtime_bin,
        env=sandbox.env(),
        width=600,
        height=400,
        native_allow_list=["events.broadcast"],  # the page's result report
    )

    @app.expose()
    def greet(name: str) -> str:
        return f"Hello, {name}!"

    @app.expose(stream=True)
    async def count(n: int):  # type: ignore[no-untyped-def]
        for i in range(n):
            yield i

    @app.expose()
    def fail() -> None:
        raise RpcError("INVALID_PARAMS", "nope")

    @app.expose()
    async def call_page() -> int:
        return await app.frontend.invoke("page.add", {"a": 2, "b": 40})  # type: ignore[return-value]

    async with app:
        ev = await app.events.wait_for("customResult", timeout=30)
    r = ev.data
    assert "fatal" not in r, r
    assert r["greeting"] == "Hello, Vue-or-Svelte!"
    assert r["items"] == list(range(25))
    assert r["error"] == "INVALID_PARAMS"
    assert r["echoed"] == 42 and r["called"] == 1
    assert r["dom"] > 0

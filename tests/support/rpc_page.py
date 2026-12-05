"""A test page that runs the JS companion inside the real runtime webview.

Python drives it by calling the page function ``page.run`` (reverse RPC);
each scenario uses the companion against the Python backend and returns a
JSON report.
"""

from __future__ import annotations

from pathlib import Path

COMPANION = (
    Path(__file__).resolve().parents[2] / "src" / "neutralino" / "frontend" / "python-bridge.mjs"
)

PAGE = r"""<!doctype html><html><head><meta charset="utf-8"><title>rpc e2e</title>
<script src="/neutralino.js"></script></head><body><h1>rpc e2e</h1>
<script type="module">
import { PythonBackend, RpcError } from '/python-bridge.mjs';
Neutralino.init();
const report = (name, data) => Neutralino.events.broadcast(name, data);
window.addEventListener('error', (e) => report('pageError', String(e.message)));
window.addEventListener('unhandledrejection', (e) => report('pageError', String(e.reason && (e.reason.code || e.reason.message || e.reason))));
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID, { timeoutMs: 15000 });
window.__backend = backend;
backend.register('page.add', ({ a, b }) => a + b);
backend.register('page.echo', async (params, ctx) => { ctx.progress({ message: 'echoing' }); return params; });
backend.register('page.items', async function* ({ n }) { for (let i = 0; i < n; i++) yield { i }; }, { stream: true });
backend.register('page.slow', (params, ctx) => new Promise((resolve, reject) => {
  const t = setTimeout(() => resolve('late'), 10000);
  ctx.signal.addEventListener('abort', () => { clearTimeout(t); report('pageSawAbort', true); reject(new RpcError('CANCELLED')); });
}));
backend.register('page.reload', () => { setTimeout(() => location.reload(), 50); return true; });
const scenarios = {
  async basics() {
    const users = await backend.invoke('get_users', { department: 'IT' });
    let unknown = null;
    try { await backend.invoke('does_not_exist'); } catch (e) { unknown = e.code; }
    let invalid = null;
    try { await backend.invoke('get_users', { nope: 1 }); } catch (e) { invalid = e.code; }
    const methods = (await backend.discover()).map((m) => m.name).sort();
    await backend.emit('log_click', { x: 3 });
    const nullResult = await backend.invoke('returns_none');
    return { users, unknown, invalid, methods, nullResult };
  },
  async stream10k() {
    const t0 = performance.now();
    let count = 0, inOrder = true, last = -1;
    const pings = [];
    const pinger = (async () => {
      for (let i = 0; i < 5; i++) {
        const s = performance.now();
        await backend.invoke('ping');
        pings.push(performance.now() - s);
        await new Promise((r) => setTimeout(r, 50));
      }
    })();
    const s = backend.stream('count', { n: 10000 });
    for await (const v of s) { if (v !== last + 1) inOrder = false; last = v; count++; }
    await pinger;
    return { count, inOrder, last, result: await s.result, ms: performance.now() - t0, maxPingMs: Math.max(...pings) };
  },
  async cancelMidstream() {
    const got = [];
    for await (const v of backend.stream('forever')) { got.push(v); if (got.length === 50) break; }
    const ctrl = new AbortController();
    const p = backend.invoke('sleepy', { seconds: 10 }, { signal: ctrl.signal });
    setTimeout(() => ctrl.abort(), 100);
    let aborted = null;
    try { await p; } catch (e) { aborted = e.code; }
    let timedOut = null;
    try { await backend.invoke('sleepy', { seconds: 10 }, { timeoutMs: 200 }); } catch (e) { timedOut = e.code; }
    return { got: got.length, aborted, timedOut };
  },
  async progress() {
    const seen = [];
    const value = await backend.invoke('work', { steps: 30 }, { onProgress: (p) => seen.push(p) });
    return { value, progressCount: seen.length, last: seen[seen.length - 1] ?? null };
  },
  async peer() { return { peerId: backend.peerId, session: backend.session }; },
  async relay({ url, idleUrl }) {
    // An SSE stream relayed by Python (relay_events): hash what arrived, then
    // leave a second relay after its first batch (cancel).
    const events = [];
    let chunks = 0;
    const s = backend.stream('relay', { url });
    for await (const batch of s) { chunks++; for (const e of batch) events.push([e.event, e.data, e.id]); }
    const bytes = new TextEncoder().encode(JSON.stringify(events));
    const hash = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes));
    const digest = Array.from(hash, (b) => b.toString(16).padStart(2, '0')).join('');
    let first = null;
    for await (const batch of backend.stream('relay', { url: idleUrl })) { first = batch; break; }
    return { count: events.length, chunks, digest, first };
  },
};
backend.register('page.run', async ({ scenario, ...args }) => scenarios[scenario](args));
backend.ready().then(() => report('pageReady', { peer: backend.peerId }), (e) => report('pageError', 'ready failed: ' + (e.code || e)));
</script></body></html>
"""

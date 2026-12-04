// Node tests for python-bridge.mjs with a fake Neutralino client and a fake
// backend written against the same protocol. Not native evidence: the real
// page <-> Python path is tested in tests/e2e.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { PythonBackend, RpcError, validateMessage, checkJson, RPC_EVENT } from '../../src/neutralino/frontend/python-bridge.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const FIX = JSON.parse(readFileSync(path.join(here, '../../contracts/rpc/fixtures.json'), 'utf8'));
const BACKEND = 'org.example.backend';
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));

class FakeNeutralino {
  constructor() {
    this.listeners = new Map();
    this.connected = [BACKEND];
    this.backend = null;
    this.sent = [];
    this.hang = null;
    this.hung = [];
  }
  events = {
    on: async (name, fn) => { if (!this.listeners.has(name)) this.listeners.set(name, new Set()); this.listeners.get(name).add(fn); },
    off: async (name, fn) => { this.listeners.get(name)?.delete(fn); },
  };
  extensions = {
    getStats: async () => ({ loaded: [BACKEND], connected: [...this.connected] }),
    dispatch: async (id, event, data) => {
      assert.equal(id, BACKEND);
      assert.equal(event, RPC_EVENT);
      // hang(m): emulate an official dispatch that never settles (queued while the
      // extension is not connected, or a frame the runtime cannot parse).
      if (this.hang?.(data)) { this.hung.push(data); return new Promise(() => {}); }
      this.sent.push(JSON.parse(JSON.stringify(data)));
      queueMicrotask(() => this.backend?.receive(JSON.parse(JSON.stringify(data))));
    },
  };
  emit(name, detail) {
    for (const fn of this.listeners.get(name) ?? []) fn({ detail });
  }
}

// Minimal protocol-correct backend used only to drive the companion.
class FakeBackend {
  constructor(n, methods = {}) {
    this.n = n; n.backend = this; this.methods = methods; this.session = 's-1'; this.peers = new Map();
    this.ignoreHello = 0; this.streams = new Map();
  }
  send(peer, kind, id, fields = {}) {
    const m = { v: 1, kind, session: this.session, generation: this.peers.get(peer) ?? 'g-x', from: BACKEND, to: peer, id, ...fields };
    validateMessage(m);
    queueMicrotask(() => this.n.emit(RPC_EVENT, JSON.parse(JSON.stringify(m))));
  }
  async receive(m) {
    validateMessage(m);
    if (m.kind === 'hello') {
      if (this.ignoreHello > 0) { this.ignoreHello--; return; }
      if (!this.peers.has(m.from)) this.peers.set(m.from, 'g-' + this.peers.size);
      this.send(m.from, 'welcome', m.id, { capabilities: ['rpc'] });
      return;
    }
    if (m.session !== this.session) return;
    if (m.kind === 'credit') { const s = this.streams.get(m.id); if (s) { s.credit += m.count; s.wake?.(); } return; }
    if (m.kind === 'cancel') { const s = this.streams.get(m.id); if (s) s.cancelled = true; this.cancelled = m.id; return; }
    if (m.kind === 'discover') { this.send(m.from, 'result', m.id, { value: [{ name: 'echo', stream: false, params: ['x'], required: [], schema: null, description: null }] }); return; }
    if (m.kind === 'result' || m.kind === 'error' || m.kind === 'chunk' || m.kind === 'progress') { this.onReply?.(m); return; }
    const fn = this.methods[m.method];
    if (m.kind === 'notify') { fn?.(m.params); return; }
    if (!fn) { this.send(m.from, 'error', m.id, { error: { code: 'METHOD_NOT_FOUND', message: 'no' } }); return; }
    if (m.stream) {
      const s = { credit: m.credit, cancelled: false, wake: null };
      this.streams.set(m.id, s);
      let seq = 0;
      for (const item of fn(m.params)) {
        while (s.credit <= 0 && !s.cancelled) await new Promise((r) => { s.wake = r; });
        if (s.cancelled) return;
        s.credit--; this.send(m.from, 'chunk', m.id, { seq: seq++, value: item });
        await tick();
      }
      this.send(m.from, 'result', m.id, { value: { count: seq } });
      return;
    }
    const out = await fn(m.params, (p) => this.send(m.from, 'progress', m.id, p));
    if (out !== undefined) this.send(m.from, 'result', m.id, { value: out });
  }
}

function setup(methods, { timeoutMs = 2000, limits = {} } = {}) {
  const n = new FakeNeutralino();
  const b = new FakeBackend(n, methods);
  const api = new PythonBackend(BACKEND, { neutralino: n, timeoutMs, limits: { handshakeRetryMs: 20, ...limits } });
  return { n, b, api };
}

// Fails the test instead of hanging it when a promise never settles.
function within(promise, ms) {
  let timer;
  const late = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(`still pending after ${ms} ms`)), ms); });
  return Promise.race([promise, late]).finally(() => clearTimeout(timer));
}
const code = (c) => (e) => { assert.equal(e.code, c, String(e)); return true; };

test('shared fixtures: same verdicts as the Python validator', () => {
  for (const [name, m] of Object.entries(FIX.valid)) assert.doesNotThrow(() => validateMessage(m), name);
  for (const [name, m] of Object.entries(FIX.invalid)) assert.throws(() => validateMessage(m), RpcError, name);
  let deep = 1; for (let i = 0; i < 70; i++) deep = [deep];
  assert.throws(() => checkJson(deep));
  assert.throws(() => checkJson({ a: NaN }));
  assert.throws(() => checkJson(new Map()));
});

test('handshake, invoke, errors and unknown method', async () => {
  const { api } = setup({ get_users: (p) => [{ name: 'Alice', department: p.department }] });
  await api.ready();
  assert.deepEqual(await api.invoke('get_users', { department: 'IT' }), [{ name: 'Alice', department: 'IT' }]);
  await assert.rejects(api.invoke('missing'), (e) => e.code === 'METHOD_NOT_FOUND');
  await assert.rejects(api.invoke('bad name!'), (e) => e.code === 'INVALID_PARAMS');
  await assert.rejects(api.invoke('get_users', [1]), (e) => e.code === 'INVALID_PARAMS');
  api.dispose();
});

test('handshake retries until the backend answers', async () => {
  const { b, api } = setup({ ping: () => 'pong' });
  b.ignoreHello = 3;
  await api.ready();
  assert.equal(await api.invoke('ping'), 'pong');
  api.dispose();
});

test('timeout, abort signal and progress', async () => {
  const { b, api } = setup({ never: () => undefined, slow: async (_p, progress) => { progress({ seq: 0, value: { message: 'half' } }); await tick(20); return 'ok'; } });
  await api.ready();
  await assert.rejects(api.invoke('never', null, { timeoutMs: 50 }), (e) => e.code === 'TIMEOUT');
  await tick(5);
  assert.ok(b.cancelled, 'timeout sends cancel');
  const ctrl = new AbortController();
  const p = api.invoke('never', null, { signal: ctrl.signal });
  ctrl.abort();
  await assert.rejects(p, (e) => e.code === 'CANCELLED');
  const progress = [];
  assert.equal(await api.invoke('slow', null, { onProgress: (v) => progress.push(v) }), 'ok');
  assert.deepEqual(progress, [{ message: 'half' }]);
  api.dispose();
});

test('stream respects credit, keeps order and exposes terminal metadata', async () => {
  const { n, api } = setup({ *count(p) { for (let i = 0; i < p.n; i++) yield i; } });
  n.methods = null;
  await api.ready();
  const s = api.stream('count', { n: 200 }, { credit: 4 });
  const got = [];
  for await (const v of s) got.push(v);
  assert.deepEqual(got, [...Array(200).keys()]);
  assert.deepEqual(await s.result, { count: 200 });
  const credits = n.sent.filter((m) => m.kind === 'credit');
  assert.ok(credits.every((m) => m.count === 2), 'credit granted in batches of half the window');
  assert.ok(credits.length >= 95);
  api.dispose();
});

test('breaking out of a stream cancels it', async () => {
  const { b, api } = setup({ *forever() { let i = 0; while (true) yield i++; } });
  await api.ready();
  const got = [];
  for await (const v of api.stream('forever')) { got.push(v); if (v === 5) break; }
  await tick(5);
  assert.deepEqual(got, [0, 1, 2, 3, 4, 5]);
  assert.ok(b.cancelled);
  api.dispose();
});

test('reverse calls: registered page handler, stream handler, unknown method', async () => {
  const { b, api } = setup({});
  await api.ready();
  api.register('page.add', ({ a, b: bb }) => a + bb);
  api.register('page.items', async function* () { yield 'x'; yield 'y'; }, { stream: true });
  const peer = api.peerId;
  const replies = [];
  b.onReply = (m) => replies.push(m);
  b.send(peer, 'request', 'r1', { method: 'page.add', params: { a: 2, b: 3 }, stream: false });
  b.send(peer, 'request', 'r2', { method: 'page.nope', params: null, stream: false });
  b.send(peer, 'request', 'r3', { method: 'page.items', params: null, stream: true, credit: 8 });
  b.send(peer, 'discover', 'r4');
  await tick(30);
  const byId = (id) => replies.filter((m) => m.id === id);
  assert.equal(byId('r1')[0].value, 5);
  assert.equal(byId('r2')[0].error.code, 'METHOD_NOT_FOUND');
  assert.deepEqual(byId('r3').map((m) => m.kind), ['chunk', 'chunk', 'result']);
  assert.deepEqual(byId('r4')[0].value.map((x) => x.name).sort(), ['page.add', 'page.items']);
  assert.throws(() => api.register('page.add', () => 1));
  api.dispose();
});

test('messages for other peers, sessions or generations are ignored', async () => {
  const { n, b, api } = setup({ never: () => undefined });
  await api.ready();
  const p = api.invoke('never', null, { timeoutMs: 100 });
  await tick(5);
  const req = n.sent.find((m) => m.kind === 'request');
  b.send('someone-else', 'result', req.id, { value: 'stolen' });
  b.session = 's-other'; b.send(api.peerId, 'result', req.id, { value: 'stale' }); b.session = 's-1';
  await assert.rejects(p, (e) => e.code === 'TIMEOUT');
  api.dispose();
});

test('backend disconnect fails pending and re-handshakes on reconnect', async () => {
  const { n, b, api } = setup({ never: () => undefined, ping: () => 'pong' });
  await api.ready();
  const p = api.invoke('never');
  await tick(5);
  n.connected = [];
  n.emit('extClientDisconnect', BACKEND);
  await assert.rejects(p, (e) => e.code === 'DISCONNECTED');
  b.session = 's-2';
  n.connected = [BACKEND];
  n.emit('extClientConnect', BACKEND);
  await api.ready();
  assert.equal(api.session, 's-2');
  assert.equal(await api.invoke('ping'), 'pong');
  api.dispose();
});

test('dispose rejects pending calls, unsubscribes and says bye', async () => {
  const { n, api } = setup({ never: () => undefined });
  await api.ready();
  const p = api.invoke('never');
  await tick(5);
  api.dispose();
  api.dispose();
  await assert.rejects(p, (e) => e.code === 'DISCONNECTED');
  await tick(5);
  assert.equal(n.listeners.get(RPC_EVENT).size, 0);
  assert.ok(n.sent.some((m) => m.kind === 'bye'));
  await assert.rejects(api.invoke('never'), (e) => e.code === 'DISCONNECTED');
});

test('constructor validation', () => {
  assert.throws(() => new PythonBackend('bad id', { neutralino: new FakeNeutralino() }), RpcError);
  assert.throws(() => new PythonBackend(BACKEND, { neutralino: undefined }), RpcError);
  assert.throws(() => new PythonBackend(BACKEND, { neutralino: new FakeNeutralino(), timeoutMs: -1 }), RangeError);
});

// ------------------------------------------- independent audit A11 (limits)
// Same rule set as the Python RpcLimits: finite positive durations, positive
// bounded integer capacities (no booleans), initialCredit <= maxCredit <= 64,
// maxChunkBytes < maxMessageBytes, no unknown keys.
test('constructor rejects invalid limits and options with TypeError/RangeError', () => {
  const make = (options) => {
    const api = new PythonBackend(BACKEND, { neutralino: new FakeNeutralino(), ...options });
    api.dispose();
    return api;
  };
  const bad = [
    [{ limits: { maxCredits: 8 } }, TypeError, /unknown limit maxCredits/],
    [{ limits: null }, TypeError, /limits must be a plain object/],
    [{ limits: [] }, TypeError, /limits must be a plain object/],
    [{ timeoutMS: 10 }, TypeError, /unknown option timeoutMS/],
    [{ limits: { maxActive: true } }, TypeError, /maxActive must be a number/],
    [{ limits: { maxActive: '4' } }, TypeError, /maxActive must be a number/],
    [{ limits: { maxActive: null } }, TypeError, /maxActive must be a number/],
    [{ limits: { maxActive: 0 } }, RangeError, /maxActive/],
    [{ limits: { maxPending: -1 } }, RangeError, /maxPending/],
    [{ limits: { maxPending: 1.5 } }, RangeError, /maxPending must be an integer/],
    [{ limits: { maxDepth: NaN } }, RangeError, /maxDepth must be finite/],
    [{ limits: { maxMessageBytes: Infinity } }, RangeError, /maxMessageBytes must be finite/],
    [{ limits: { streamIdleMs: 0 } }, RangeError, /streamIdleMs/],
    [{ limits: { handshakeRetryMs: -5 } }, RangeError, /handshakeRetryMs/],
    [{ limits: { handshakeRetryMs: 2 ** 31 } }, RangeError, /handshakeRetryMs/], // setTimeout overflows
    [{ limits: { progressPerSecond: 0 } }, RangeError, /progressPerSecond/],
    [{ limits: { progressPerSecond: Infinity } }, RangeError, /progressPerSecond/],
    [{ limits: { maxCredit: 65 } }, RangeError, /maxCredit/],
    [{ limits: { initialCredit: 0 } }, RangeError, /initialCredit/],
    [{ limits: { initialCredit: 32, maxCredit: 16 } }, RangeError, /initialCredit must be <= limits.maxCredit/],
    [{ limits: { maxChunkBytes: 1024, maxMessageBytes: 1024 } }, RangeError, /maxChunkBytes must be < limits.maxMessageBytes/],
    [{ timeoutMs: 0 }, RangeError, /timeoutMs/],
    [{ timeoutMs: NaN }, RangeError, /timeoutMs/],
    [{ timeoutMs: Infinity }, RangeError, /timeoutMs/],
    [{ timeoutMs: true }, TypeError, /timeoutMs must be a number/],
  ];
  for (const [options, type, message] of bad) {
    assert.throws(() => make(options), (e) => e instanceof type && message.test(e.message), JSON.stringify(options));
  }
  assert.throws(() => new PythonBackend(BACKEND, 'x'), TypeError);
  // valid boundaries
  const edge = make({ timeoutMs: 2 ** 31 - 1, limits: {
    initialCredit: 64, maxCredit: 64, maxChunkBytes: 1, maxMessageBytes: 2, maxActive: 1, maxPending: 1,
    maxDepth: 1, handshakeRetryMs: 1, streamIdleMs: 2 ** 31 - 1, progressPerSecond: 0.5,
  } });
  assert.equal(edge.limits.maxMessageBytes, 2);
  assert.ok(Object.isFrozen(edge.limits));
  const defaults = make({ timeoutMs: undefined, limits: { maxActive: undefined } });
  assert.equal(defaults.limits.maxActive, 32);
  assert.equal(defaults.timeoutMs, 30000);
  assert.equal(make({ limits: { initialCredit: 1, maxCredit: 1 } }).limits.maxCredit, 1);
});

test('per-call timeoutMs and stream credit are validated', async () => {
  const { api } = setup({ ping: () => 'pong', *count() { yield 1; } });
  await api.ready();
  for (const timeoutMs of [0, -1, NaN, Infinity, 2 ** 31]) {
    await assert.rejects(api.invoke('ping', null, { timeoutMs }), RangeError, String(timeoutMs));
    await assert.rejects(api.discover({ timeoutMs }), RangeError, String(timeoutMs));
    assert.throws(() => api.stream('count', null, { timeoutMs }), RangeError, String(timeoutMs));
  }
  await assert.rejects(api.invoke('ping', null, { timeoutMs: '5' }), TypeError);
  for (const credit of [0, 65, 1.5, NaN]) assert.throws(() => api.stream('count', null, { credit }), RangeError, String(credit));
  assert.throws(() => api.stream('count', null, { credit: true }), TypeError);
  assert.equal(await api.invoke('ping', null, { timeoutMs: undefined }), 'pong');
  assert.equal(await api.invoke('ping', null, { timeoutMs: 2 ** 31 - 1 }), 'pong');
  const got = [];
  for await (const v of api.stream('count', null, { credit: 64, timeoutMs: 1000 })) got.push(v);
  assert.deepEqual(got, [1]);
  api.dispose();
});

test('a backend that comes up after the handshake timeout still works', async () => {
  const n = new FakeNeutralino();
  const b = new FakeBackend(n, { ping: () => 'pong' });
  n.connected = [];
  const api = new PythonBackend(BACKEND, { neutralino: n, timeoutMs: 100, limits: { handshakeRetryMs: 20 } });
  await assert.rejects(api.ready(), (e) => e.code === 'TIMEOUT');
  n.connected = [BACKEND];
  n.emit('extClientConnect', BACKEND);
  await api.ready();
  assert.equal(await api.invoke('ping'), 'pong');
  api.dispose();
  void b;
});

test('a stale unknown-session bye does not reset a fresh session', async () => {
  const { b, api } = setup({ ping: () => 'pong' });
  await api.ready();
  const before = api.session;
  b.send(api.peerId, 'bye', 'x1', { reason: 'unknown session' });  // generation of this peer
  await tick(30);
  await api.ready();
  const s2 = api.session;
  // the matching-generation bye resets (and re-handshakes); a different-generation one does not
  b.peers.set(api.peerId, 'g-old');
  b.send(api.peerId, 'bye', 'x2', { reason: 'unknown session' });
  await tick(30);
  assert.equal(api.session, s2);
  assert.ok(before);
  api.dispose();
});

// ---------------------------------------------------- audit batch 2 regressions
test('per-call timeoutMs and AbortSignal apply before the handshake completes', async () => {
  const n = new FakeNeutralino();
  n.connected = []; // backend not up: the handshake cannot finish
  const api = new PythonBackend(BACKEND, { neutralino: n, timeoutMs: 5000, limits: { handshakeRetryMs: 20 } });
  let started = Date.now();
  await assert.rejects(api.invoke('x', null, { timeoutMs: 150 }), (e) => e.code === 'TIMEOUT');
  assert.ok(Date.now() - started < 1000, 'timeoutMs ignored until the handshake');
  const ctl = new AbortController();
  started = Date.now();
  setTimeout(() => ctl.abort(), 50);
  await assert.rejects(api.invoke('x', null, { signal: ctl.signal }), (e) => e.code === 'CANCELLED');
  assert.ok(Date.now() - started < 1000, 'AbortSignal ignored until the handshake');
  api.dispose();
});

test('a timed-out handshake is retried by the next call', async () => {
  const n = new FakeNeutralino();
  n.connected = [];
  const api = new PythonBackend(BACKEND, { neutralino: n, timeoutMs: 100, limits: { handshakeRetryMs: 10 } });
  await assert.rejects(api.ready(), (e) => e.code === 'TIMEOUT');
  new FakeBackend(n, { ping: () => 'pong' });
  n.connected = [BACKEND];
  assert.equal(await api.invoke('ping', null, { timeoutMs: 1000 }), 'pong');
  api.dispose();
});

test('stream.result settles when the loop is left early or the call fails', async () => {
  const { api } = setup({ *forever() { let i = 0; while (true) yield i++; } });
  await api.ready();
  const s = api.stream('forever');
  for await (const v of s) if (v === 2) break;
  await assert.rejects(s.result, (e) => e.code === 'CANCELLED');
  const ctl = new AbortController();
  ctl.abort();
  const s2 = api.stream('forever', null, { signal: ctl.signal });
  await assert.rejects((async () => { for await (const _ of s2) { /* nothing */ } })(), (e) => e.code === 'CANCELLED');
  await assert.rejects(s2.result, (e) => e.code === 'CANCELLED');
  api.dispose();
});

test('page progress is validated, rate-limited, coalesced and flushed before the result', async () => {
  const { b, api } = setup({});
  await api.ready();
  api.register('page.work', async (_p, ctx) => {
    ctx.progress({ bad: undefined, fn: () => 1 }); // invalid: dropped without using a seq
    for (let i = 0; i < 50; i++) ctx.progress({ current: i });
    await tick(20);
    return 'done';
  });
  const replies = [];
  b.onReply = (m) => replies.push(m);
  b.send(api.peerId, 'request', 'w1', { method: 'page.work', params: null, stream: false });
  await tick(80);
  const progress = replies.filter((m) => m.kind === 'progress');
  assert.ok(progress.length <= 3, `not rate-limited: ${progress.length}`);
  assert.deepEqual(progress.map((m) => m.seq), progress.map((_, i) => i));
  assert.equal(progress.at(-1).value.current, 49);
  assert.equal(replies.at(-1).kind, 'result');
  api.dispose();
});

test('dispose removes subscriptions made with on()', async () => {
  const { n, api } = setup({});
  const seen = [];
  api.on('windowFocus', () => seen.push(1));
  await tick();
  n.emit('windowFocus', null);
  api.dispose();
  await tick();
  n.emit('windowFocus', null);
  assert.equal(seen.length, 1);
  assert.equal(n.listeners.get('windowFocus')?.size ?? 0, 0);
});

test('error messages are cut without splitting a surrogate pair', async () => {
  const { b, api } = setup({});
  await api.ready();
  api.register('page.fail', () => { throw new RpcError('APP_FAIL', 'x'.repeat(4095) + '😀'); });
  const replies = [];
  b.onReply = (m) => replies.push(m);
  b.send(api.peerId, 'request', 'e1', { method: 'page.fail', params: null, stream: false });
  await tick(20);
  const msg = replies.find((m) => m.id === 'e1').error.message;
  assert.equal(msg.length, 4095);
  api.dispose();
});

// ------------------------------------------------- audit (rpc) regressions
// RPC-1: the official dispatch() can stay pending forever (queued while the
// extension is not connected; a frame the runtime cannot parse is never
// answered). No call may wait on it beyond its own deadline, signal or dispose.
test('invoke and discover settle on timeout, abort and dispose when dispatch never settles', async () => {
  const { n, api } = setup({ ping: () => 'pong' });
  await api.ready();
  n.hang = (m) => m.kind === 'request' || m.kind === 'discover';
  const started = Date.now();
  await assert.rejects(within(api.invoke('ping', null, { timeoutMs: 80 }), 1000), code('TIMEOUT'));
  await assert.rejects(within(api.discover({ timeoutMs: 80 }), 1000), code('TIMEOUT'));
  assert.ok(Date.now() - started < 1000);
  const ctl = new AbortController();
  setTimeout(() => ctl.abort(), 30);
  await assert.rejects(within(api.invoke('ping', null, { signal: ctl.signal }), 1000), code('CANCELLED'));
  const p = api.invoke('ping');
  const d = api.discover();
  await tick(20);
  api.dispose();
  await assert.rejects(within(p, 500), code('DISCONNECTED'));
  await assert.rejects(within(d, 500), code('DISCONNECTED'));
});

test('a lone surrogate is rejected locally instead of reaching the runtime', async () => {
  const { n, api } = setup({ echo: (p) => p.text });
  await api.ready();
  // The runtime's JSON parser drops such a frame without any answer.
  n.hang = (m) => typeof m.params?.text === 'string' && !m.params.text.isWellFormed();
  await assert.rejects(within(api.invoke('echo', { text: '😀'.slice(0, 1) }, { timeoutMs: 5000 }), 500), code('PROTOCOL_ERROR'));
  assert.equal(n.hung.length, 0);
  assert.equal(await api.invoke('echo', { text: '😀' }), '😀');
  api.dispose();
});

test('stream honours streamIdleMs when the request or a credit send never settles', async () => {
  const { n, api } = setup({ *count() { for (let i = 0; i < 100; i++) yield i; } }, { limits: { streamIdleMs: 150 } });
  await api.ready();
  n.hang = (m) => m.kind === 'request';
  const s1 = api.stream('count');
  await assert.rejects(within((async () => { for await (const _ of s1) { /* nothing */ } })(), 1500), code('TIMEOUT'));
  n.hang = (m) => m.kind === 'credit';
  const got = [];
  const s2 = api.stream('count', null, { credit: 4 });
  await assert.rejects(within((async () => { for await (const v of s2) got.push(v); })(), 1500), code('TIMEOUT'));
  assert.deepEqual(got, [0, 1, 2, 3]);
  n.hang = (m) => m.kind === 'credit';
  const s3 = api.stream('count', null, { credit: 4 });
  const run = (async () => { for await (const _ of s3) { /* nothing */ } })();
  await tick(30);
  api.dispose();
  await assert.rejects(within(run, 500), code('DISCONNECTED'));
});

test('emit settles on its deadline and on dispose when dispatch never settles', async () => {
  const { n, api } = setup({}, { timeoutMs: 120 });
  await api.ready();
  n.hang = (m) => m.kind === 'notify';
  await assert.rejects(within(api.emit('x'), 1000), code('TIMEOUT'));
  const e = api.emit('x');
  await tick(10);
  api.dispose();
  await assert.rejects(within(e, 500), code('DISCONNECTED'));
});

test('a hello dispatch that never settles does not stall the handshake', async () => {
  const { n, api } = setup({ ping: () => 'pong' });
  let hung = 0;
  n.hang = (m) => m.kind === 'hello' && hung++ < 1;
  await within(api.ready(), 1500);
  assert.equal(await api.invoke('ping'), 'pong');
  api.dispose();
});

test('a served call whose reply dispatch never settles is released by cancel', async () => {
  const { n, b, api } = setup({});
  await api.ready();
  api.register('page.value', () => 42);
  api.register('page.items', async function* () { yield 1; yield 2; }, { stream: true });
  n.hang = (m) => m.kind === 'result' || m.kind === 'chunk';
  b.send(api.peerId, 'request', 'v1', { method: 'page.value', params: null, stream: false });
  b.send(api.peerId, 'request', 'v2', { method: 'page.items', params: null, stream: true, credit: 4 });
  await tick(20);
  assert.equal(api._active.size, 2);
  b.send(api.peerId, 'cancel', 'v1', { reason: 'timeout' });
  b.send(api.peerId, 'cancel', 'v2', { reason: 'timeout' });
  await tick(20);
  assert.equal(api._active.size, 0, 'served calls stay active while dispatch hangs');
  assert.ok(!n.sent.some((m) => m.id === 'v1' && m.kind === 'error'), 'a terminal already handed over was followed by an error');
  api.dispose();
});

// RPC-2
test('dispose right after construction leaves no listener behind', async () => {
  const n = new FakeNeutralino();
  new FakeBackend(n, {});
  let pagehide = 0;
  const hadAdd = 'addEventListener' in globalThis;
  const add = globalThis.addEventListener;
  const remove = globalThis.removeEventListener;
  globalThis.addEventListener = (t) => { if (t === 'pagehide') pagehide += 1; };
  globalThis.removeEventListener = (t) => { if (t === 'pagehide') pagehide -= 1; };
  try {
    const api = new PythonBackend(BACKEND, { neutralino: n, limits: { handshakeRetryMs: 10 } });
    api.dispose();
    await tick(50);
    const left = [...n.listeners].filter(([, set]) => set.size).map(([name]) => name);
    assert.deepEqual(left, []);
    assert.ok(pagehide <= 0, 'pagehide listener added after dispose');
    assert.ok(!n.sent.some((m) => m.kind === 'hello'), 'disposed backend still said hello');
  } finally {
    if (hadAdd) { globalThis.addEventListener = add; globalThis.removeEventListener = remove; }
    else { delete globalThis.addEventListener; delete globalThis.removeEventListener; }
  }
});

// RPC-5
test('progress tolerates gaps like the Python consumer and drops stale updates', async () => {
  const { api } = setup({
    work: async (_p, progress) => {
      for (const seq of [0, 2, 2, 1, 3]) progress({ seq, value: seq });
      await tick(5);
      return 'ok';
    },
  });
  await api.ready();
  const seen = [];
  assert.equal(await api.invoke('work', null, { onProgress: (v) => seen.push(v) }), 'ok');
  assert.deepEqual(seen, [0, 2, 3]);
  api.dispose();
});

// RPC-6
test('checkJson rejects lone surrogates in values and keys', () => {
  assert.throws(() => checkJson('\ud83d'), code('PROTOCOL_ERROR'));
  assert.throws(() => checkJson('x\ude00'), code('PROTOCOL_ERROR'));
  assert.throws(() => checkJson({ '\ud800': 1 }), code('PROTOCOL_ERROR'));
  assert.throws(() => checkJson([{ a: ['\udfff'] }]), code('PROTOCOL_ERROR'));
  checkJson({ '😀': '😀 ok' });
});

// RPC-4: each test below fails if the named protocol rule is removed.
test('a message for an older generation is ignored', async () => {
  const { n, b, api } = setup({ never: () => undefined });
  await api.ready();
  const p = api.invoke('never', null, { timeoutMs: 120 });
  await tick(5);
  const req = n.sent.find((m) => m.kind === 'request');
  const gen = b.peers.get(api.peerId);
  b.peers.set(api.peerId, 'g-stale');
  b.send(api.peerId, 'result', req.id, { value: 'stale generation' });
  b.peers.set(api.peerId, gen);
  await assert.rejects(p, code('TIMEOUT'));
  api.dispose();
});

test('a chunk sequence gap fails the stream with PROTOCOL_ERROR and cancels it', async () => {
  const { n, b, api } = setup({});
  await api.ready();
  const receive = b.receive.bind(b);
  b.receive = async (m) => {
    if (m.kind !== 'request') return receive(m);
    b.send(m.from, 'chunk', m.id, { seq: 0, value: 'a' });
    b.send(m.from, 'chunk', m.id, { seq: 2, value: 'c' });
  };
  const got = [];
  await assert.rejects(within((async () => { for await (const v of api.stream('gap')) got.push(v); })(), 1000), code('PROTOCOL_ERROR'));
  assert.deepEqual(got, ['a']);
  await tick(5);
  assert.ok(n.sent.some((m) => m.kind === 'cancel' && m.reason === 'protocol error'));
  api.dispose();
});

test('a terminal error on a stream makes for-await throw, before or after chunks', async () => {
  const { b, api } = setup({});
  await api.ready();
  const receive = b.receive.bind(b);
  b.receive = async (m) => {
    if (m.kind !== 'request') return receive(m);
    if (m.method === 'late') b.send(m.from, 'chunk', m.id, { seq: 0, value: 'a' });
    b.send(m.from, 'error', m.id, { error: { code: 'INVALID_PARAMS', message: 'bad', details: { f: 1 } } });
  };
  for (const [method, want] of [['early', []], ['late', ['a']]]) {
    const got = [];
    const run = (async () => { for await (const v of api.stream(method)) got.push(v); })();
    await assert.rejects(within(run, 1000), (e) => e.code === 'INVALID_PARAMS' && e.details?.f === 1);
    assert.deepEqual(got, want);
  }
  api.dispose();
});

test('a chunk after the terminal result is ignored', async () => {
  const { b, api } = setup({});
  await api.ready();
  const receive = b.receive.bind(b);
  b.receive = async (m) => {
    if (m.kind !== 'request') return receive(m);
    b.send(m.from, 'chunk', m.id, { seq: 0, value: 0 });
    b.send(m.from, 'result', m.id, { value: 'end' });
    b.send(m.from, 'chunk', m.id, { seq: 1, value: 'late' });
  };
  const s = api.stream('late');
  const got = [];
  for await (const v of s) got.push(v);
  assert.deepEqual(got, [0]);
  assert.equal(await s.result, 'end');
  api.dispose();
});

test('a backend that ignores credit gets STREAM_OVERFLOW and a cancel', async () => {
  const { n, b, api } = setup({}, { limits: { streamIdleMs: 300 } });
  await api.ready();
  const receive = b.receive.bind(b);
  b.receive = async (m) => {
    if (m.kind !== 'request') return receive(m);
    for (let i = 0; i < 80; i++) b.send(m.from, 'chunk', m.id, { seq: i, value: i });
  };
  const it = api.stream('flood', null, { credit: 4 })[Symbol.asyncIterator]();
  assert.equal((await it.next()).value, 0);
  await tick(20); // the backend floods while the page is not reading
  const err = await within((async () => { while (!(await it.next()).done) { /* drain */ } })(), 1500).catch((e) => e);
  assert.equal(err.code, 'STREAM_OVERFLOW');
  assert.ok(n.sent.some((m) => m.kind === 'cancel' && m.reason === 'overflow'));
  api.dispose();
});

test('a welcome that does not answer this page\'s hello is ignored', async () => {
  const n = new FakeNeutralino();
  const b = new FakeBackend(n, {});
  const receive = b.receive.bind(b);
  b.receive = async (m) => {
    if (m.kind !== 'hello') return receive(m);
    b.peers.set(m.from, 'g-0');
    b.send(m.from, 'welcome', 'h-forged', { capabilities: ['rpc'] });
  };
  const api = new PythonBackend(BACKEND, { neutralino: n, timeoutMs: 150, limits: { handshakeRetryMs: 20 } });
  await assert.rejects(within(api.ready(), 1000), code('TIMEOUT'));
  assert.equal(api.session, null);
  api.dispose();
});

test('page stream producer waits for credit before sending more chunks', async () => {
  const { n, b, api } = setup({});
  await api.ready();
  api.register('page.many', async function* () { for (let i = 0; i < 20; i++) yield i; }, { stream: true });
  const replies = [];
  b.onReply = (m) => replies.push(m);
  b.send(api.peerId, 'request', 'pc1', { method: 'page.many', params: null, stream: true, credit: 2 });
  await tick(30);
  assert.equal(replies.filter((m) => m.kind === 'chunk').length, 2);
  b.send(api.peerId, 'credit', 'pc1', { count: 3 });
  await tick(30);
  assert.deepEqual(replies.filter((m) => m.kind === 'chunk').map((m) => m.seq), [0, 1, 2, 3, 4]);
  assert.ok(!replies.some((m) => m.kind === 'result'));
  b.send(api.peerId, 'cancel', 'pc1', { reason: 'done' });
  await tick(10);
  void n;
  api.dispose();
});

test('a duplicate request id is served once', async () => {
  const { b, api } = setup({});
  await api.ready();
  let calls = 0;
  api.register('page.once', async () => { calls += 1; await tick(10); return calls; });
  const replies = [];
  b.onReply = (m) => replies.push(m);
  b.send(api.peerId, 'request', 'dup1', { method: 'page.once', params: null, stream: false });
  b.send(api.peerId, 'request', 'dup1', { method: 'page.once', params: null, stream: false }); // while active
  await tick(40);
  b.send(api.peerId, 'request', 'dup1', { method: 'page.once', params: null, stream: false }); // after the terminal
  await tick(40);
  assert.equal(calls, 1);
  assert.equal(replies.filter((m) => m.id === 'dup1').length, 1);
  api.dispose();
});

test('a page stream item larger than maxChunkBytes fails with STREAM_OVERFLOW', async () => {
  const { b, api } = setup({}, { limits: { maxChunkBytes: 1024 } });
  await api.ready();
  api.register('page.big', async function* () { yield 'x'.repeat(2000); }, { stream: true });
  const replies = [];
  b.onReply = (m) => replies.push(m);
  b.send(api.peerId, 'request', 'big1', { method: 'page.big', params: null, stream: true, credit: 4 });
  await tick(30);
  assert.deepEqual(replies.map((m) => m.kind), ['error']);
  assert.equal(replies[0].error.code, 'STREAM_OVERFLOW');
  api.dispose();
});

test('dispose aborts the page handlers Python is running', async () => {
  const { b, api } = setup({});
  await api.ready();
  let aborted = false;
  api.register('page.wait', (_p, ctx) => new Promise((resolve) => {
    ctx.signal.addEventListener('abort', () => { aborted = true; resolve(null); });
  }));
  b.send(api.peerId, 'request', 'w1', { method: 'page.wait', params: null, stream: false });
  await tick(20);
  api.dispose();
  await tick(5);
  assert.ok(aborted);
});

// ------------------------------------------- independent audit A31 (types)
// tests/frontend/test_types.py compiles a usage file with tsc --strict; this
// checks the names the declarations promise against the module itself.
test('python-bridge.d.ts declares exactly the runtime exports and methods', async () => {
  const dts = readFileSync(path.join(here, '../../src/neutralino/frontend/python-bridge.d.ts'), 'utf8');
  const mod = await import('../../src/neutralino/frontend/python-bridge.mjs');
  const declared = [...dts.matchAll(/^export declare (?:const|class|function) (\w+)/gm)].map((m) => m[1]);
  assert.deepEqual(declared.sort(), Object.keys(mod).sort());
  const body = dts.slice(dts.indexOf('export declare class PythonBackend'));
  const methods = new Set([...body.matchAll(/^ {2}(\w+)(?:<[^>]*>)?\(/gm)].map((m) => m[1]));
  methods.delete('constructor');
  const proto = mod.PythonBackend.prototype;
  const runtime = Object.getOwnPropertyNames(proto).filter((k) => k !== 'constructor' && !k.startsWith('_') &&
    typeof Object.getOwnPropertyDescriptor(proto, k).value === 'function');
  assert.deepEqual([...methods].sort(), runtime.sort());
  const api = new PythonBackend(BACKEND, { neutralino: new FakeNeutralino() });
  for (const [, prop] of body.matchAll(/^ {2}readonly (\w+)/gm)) assert.ok(prop in api, prop);
  api.dispose();
});

// ------------------------------ independent audit A15 (stale generations)
// A page handler that ignores its AbortSignal can settle after the backend
// reconnected (new session/generation), when Python may reuse the request id.
// Nothing the old handler does may reach or retire state of the new generation.
async function reconnect(n, b, api) {
  b.session = 's-2';
  b.peers.set(api.peerId, 'g-new');
  n.emit('extClientDisconnect', BACKEND);
  await within(api.ready(), 1000);
  assert.equal(api.session, 's-2');
}
// Deferred handler results, one per call, settled by the test.
function deferredCalls() {
  const calls = [];
  const next = () => { let d; const promise = new Promise((resolve, reject) => { d = { resolve, reject }; }); calls.push(d); return promise; };
  return { calls, next };
}
const repliesFor = (n, id) => n.sent.filter((m) => m.id === id && ['result', 'error', 'chunk', 'progress'].includes(m.kind));

for (const outcome of ['resolves', 'rejects']) {
  test(`an old handler that ${outcome} after a reconnect does not answer or retire the new same-id call`, async () => {
    const { n, b, api } = setup({});
    await api.ready();
    const { calls, next } = deferredCalls();
    api.register('page.slow', () => next()); // ignores ctx.signal
    b.send(api.peerId, 'request', 'r1', { method: 'page.slow', params: null, stream: false });
    await tick(10);
    await reconnect(n, b, api);
    b.send(api.peerId, 'request', 'r1', { method: 'page.slow', params: null, stream: false });
    await tick(10);
    assert.equal(calls.length, 2, 'the same id in the new generation was not served');
    const fresh = api._active.get('r1');
    assert.ok(fresh);
    if (outcome === 'resolves') calls[0].resolve('old'); else calls[0].reject(new RpcError('APP_OLD', 'old'));
    await tick(10);
    assert.deepEqual(repliesFor(n, 'r1').filter((m) => m.session === 's-2'), [], 'stale settlement answered the new call');
    assert.equal(api._active.get('r1'), fresh, 'stale settlement retired the new call');
    calls[1].resolve('new');
    await tick(10);
    assert.deepEqual(repliesFor(n, 'r1').filter((m) => m.session === 's-2').map((m) => [m.kind, m.value]), [['result', 'new']]);
    api.dispose();
  });
}

test('an old stream handler and its progress stay out of the new generation', async () => {
  const { n, b, api } = setup({}, { limits: { progressPerSecond: 1 } });
  await api.ready();
  const { calls, next } = deferredCalls();
  api.register('page.items', (_p, ctx) => (async function* () {
    ctx.progress({ current: 0 });
    ctx.progress({ current: 1 }); // rate-limited: flushed by a timer later
    yield await next();
    ctx.progress({ current: 2 });
    yield 'after';
  })(), { stream: true });
  b.send(api.peerId, 'request', 'r2', { method: 'page.items', params: null, stream: true, credit: 4 });
  await tick(10);
  await reconnect(n, b, api);
  b.send(api.peerId, 'request', 'r2', { method: 'page.items', params: null, stream: true, credit: 4 });
  await tick(10);
  assert.equal(calls.length, 2);
  const fresh = api._active.get('r2');
  calls[0].resolve('old');
  await tick(20);
  assert.equal(api._active.get('r2'), fresh, 'stale stream retired the new call');
  calls[1].resolve('new');
  await tick(30);
  const mine = repliesFor(n, 'r2').filter((m) => m.session === 's-2');
  assert.deepEqual(mine.filter((m) => m.kind !== 'progress').map((m) => [m.kind, m.value]),
    [['chunk', 'new'], ['chunk', 'after'], ['result', null]]);
  assert.ok(!mine.some((m) => m.kind === 'error'));
  assert.deepEqual(mine.filter((m) => m.kind === 'progress').map((m) => m.seq), mine.filter((m) => m.kind === 'progress').map((_, i) => i));
  api.dispose();
});

test('a cancel in the new generation still reaches the call after the old one settles', async () => {
  const { n, b, api } = setup({});
  await api.ready();
  const { calls, next } = deferredCalls();
  const signals = [];
  api.register('page.slow', (_p, ctx) => { signals.push(ctx.signal); return next(); });
  b.send(api.peerId, 'request', 'r3', { method: 'page.slow', params: null, stream: false });
  await tick(10);
  await reconnect(n, b, api);
  b.send(api.peerId, 'request', 'r3', { method: 'page.slow', params: null, stream: false });
  await tick(10);
  calls[0].resolve('old');
  await tick(10);
  b.send(api.peerId, 'cancel', 'r3', { reason: 'timeout' });
  await tick(10);
  assert.ok(signals[1].aborted, 'cancel of the new call was lost');
  assert.equal(api._active.size, 0);
  api.dispose();
});

test('the replay cache is per generation: a new generation may reuse a finished id', async () => {
  const { n, b, api } = setup({});
  await api.ready();
  let calls = 0;
  api.register('page.count', () => ++calls);
  b.send(api.peerId, 'request', 'r4', { method: 'page.count', params: null, stream: false });
  await tick(10);
  b.send(api.peerId, 'request', 'r4', { method: 'page.count', params: null, stream: false }); // replay: ignored
  await tick(10);
  assert.equal(calls, 1);
  await reconnect(n, b, api);
  b.send(api.peerId, 'request', 'r4', { method: 'page.count', params: null, stream: false });
  await tick(10);
  assert.equal(calls, 2);
  assert.deepEqual(repliesFor(n, 'r4').filter((m) => m.session === 's-2').map((m) => m.value), [2]);
  api.dispose();
});

test('a handler that ignores its AbortSignal is released by cancel; its late result is dropped', async () => {
  const { n, b, api } = setup({});
  await api.ready();
  const { calls, next } = deferredCalls();
  api.register('page.slow', () => next());
  api.register('page.stuck', () => ({ [Symbol.asyncIterator]: () => ({ next: () => new Promise(() => {}) }) }), { stream: true });
  b.send(api.peerId, 'request', 'r5', { method: 'page.slow', params: null, stream: false });
  b.send(api.peerId, 'request', 'r6', { method: 'page.stuck', params: null, stream: true, credit: 2 });
  await tick(10);
  b.send(api.peerId, 'cancel', 'r5', { reason: 'timeout' });
  b.send(api.peerId, 'cancel', 'r6', { reason: 'timeout' });
  await tick(10);
  assert.equal(api._active.size, 0, 'an uncooperative handler keeps its slot after cancel');
  assert.deepEqual(repliesFor(n, 'r5').map((m) => m.error?.code), ['CANCELLED']);
  calls[0].resolve('late');
  await tick(10);
  assert.deepEqual(repliesFor(n, 'r5').map((m) => m.kind), ['error'], 'late settlement was sent');
  api.dispose();
});

test('handlers still running after cancel or reconnect count toward maxActive', async () => {
  const { n, b, api } = setup({}, { limits: { maxActive: 2 } });
  await api.ready();
  const { calls, next } = deferredCalls();
  api.register('page.slow', () => next());
  api.register('page.fast', () => 'ok');
  b.send(api.peerId, 'request', 'a1', { method: 'page.slow', params: null, stream: false });
  b.send(api.peerId, 'request', 'a2', { method: 'page.slow', params: null, stream: false });
  await tick(10);
  b.send(api.peerId, 'cancel', 'a1', {});
  await tick(10);
  await reconnect(n, b, api); // a2 is aborted by the reset but keeps running
  b.send(api.peerId, 'request', 'a3', { method: 'page.fast', params: null, stream: false });
  await tick(10);
  assert.deepEqual(repliesFor(n, 'a3').map((m) => m.error?.code), ['BUSY']);
  calls[0].resolve(1);
  await tick(10);
  b.send(api.peerId, 'request', 'a4', { method: 'page.fast', params: null, stream: false });
  await tick(10);
  assert.deepEqual(repliesFor(n, 'a4').map((m) => m.value), ['ok']);
  calls[1].reject(new Error('late'));
  api.dispose();
});

// An adapter whose events.on() registers asynchronously (resolves later).
class SlowAdapterNeutralino extends FakeNeutralino {
  constructor(delay = 15) {
    super();
    this.events = {
      on: async (name, fn) => {
        await tick(delay);
        if (!this.listeners.has(name)) this.listeners.set(name, new Set());
        this.listeners.get(name).add(fn);
      },
      off: async (name, fn) => { this.listeners.get(name)?.delete(fn); },
    };
  }
}

test('on/off/dispose with an adapter that registers asynchronously leave no listener', async () => {
  const n = new SlowAdapterNeutralino();
  new FakeBackend(n, {});
  const api = new PythonBackend(BACKEND, { neutralino: n, limits: { handshakeRetryMs: 10 } });
  const h1 = () => {};
  const unsubscribe = api.on('windowFocus', h1);
  unsubscribe(); // before the registration completed
  api.on('windowBlur', () => {});
  api.dispose(); // likewise
  await tick(60);
  const left = [...n.listeners].filter(([, set]) => set.size).map(([name]) => name);
  assert.deepEqual(left, []);
});

test('ready() and calls settle on their deadlines when the official client never answers', async () => {
  for (const hang of ['on', 'getStats', 'dispatch']) {
    const n = new FakeNeutralino();
    new FakeBackend(n, { ping: () => 'pong' });
    if (hang === 'on') n.events.on = () => new Promise(() => {});
    if (hang === 'getStats') n.extensions.getStats = () => new Promise(() => {});
    if (hang === 'dispatch') n.hang = () => true;
    const api = new PythonBackend(BACKEND, { neutralino: n, timeoutMs: 150, limits: { handshakeRetryMs: 20 } });
    await assert.rejects(within(api.ready(), 1500), code('TIMEOUT'), hang);
    await assert.rejects(within(api.invoke('ping', null, { timeoutMs: 100 }), 1500), code('TIMEOUT'), hang);
    await assert.rejects(within(api.emit('ping'), 1500), code('TIMEOUT'), hang);
    api.dispose();
  }
});

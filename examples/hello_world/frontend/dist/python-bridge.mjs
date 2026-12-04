// neutralino-python frontend companion: SDK RPC protocol v1.
// Dependency-free ES module. Works with the official Neutralino JS client
// (window.Neutralino or an injected client object). It never opens its own
// WebSocket: page -> backend uses Neutralino.extensions.dispatch, backend ->
// page arrives as the event "neutralino.sdk.rpc.v1" (sent with app.broadcast).
// Peer ids route messages; they are not credentials (see the SDK security doc).

export const RPC_EVENT = 'neutralino.sdk.rpc.v1';
export const PROTOCOL_VERSION = 1;

const KINDS = new Set(['hello', 'welcome', 'request', 'notify', 'result', 'error', 'chunk',
  'progress', 'credit', 'cancel', 'bye', 'discover']);
const ENVELOPE = new Set(['v', 'kind', 'session', 'generation', 'from', 'to', 'id']);
const PAYLOAD = {
  hello: ['capabilities'], welcome: ['capabilities'],
  request: ['method', 'params', 'stream', 'credit'], notify: ['method', 'params'],
  result: ['value'], error: ['error'], chunk: ['seq', 'value'], progress: ['seq', 'value'],
  credit: ['count'], cancel: ['reason'], bye: ['reason'], discover: [],
};
const NAME_RE = /^[A-Za-z_][A-Za-z0-9_.\-]{0,127}$/;
const ID_RE = /^[A-Za-z0-9_.:\-]{1,128}$/;
const CODE_RE = /^[A-Z][A-Z0-9_]{0,63}$/;
const CAPABILITIES = ['rpc', 'stream', 'progress', 'cancel', 'discover', 'reverse'];

const DEFAULT_LIMITS = Object.freeze({
  initialCredit: 16, maxCredit: 64, maxChunkBytes: 256 * 1024,
  maxMessageBytes: 4 * 1024 * 1024, maxActive: 32, maxPending: 64,
  handshakeRetryMs: 500, streamIdleMs: 30000, maxDepth: 64, progressPerSecond: 10,
});

// Bounds for limits and timeouts (same rules as the Python RpcLimits): positive
// finite durations below the setTimeout maximum (a larger delay fires at once),
// positive bounded integer capacities, initialCredit <= maxCredit <= 64 and
// maxChunkBytes < maxMessageBytes. [kind, maximum]
const MAX_TIMER_MS = 2 ** 31 - 1;
const LIMIT_RULES = Object.freeze({
  initialCredit: ['int', 64], maxCredit: ['int', 64],
  maxChunkBytes: ['int', 64 * 1024 * 1024], maxMessageBytes: ['int', 64 * 1024 * 1024],
  maxActive: ['int', 4096], maxPending: ['int', 4096], maxDepth: ['int', 1000],
  handshakeRetryMs: ['number', MAX_TIMER_MS], streamIdleMs: ['number', MAX_TIMER_MS],
  progressPerSecond: ['number', 1000],
});
const OPTION_KEYS = new Set(['neutralino', 'timeoutMs', 'limits']);

/** TypeError unless a number; RangeError unless finite, in (0, max] and (for 'int') integral. */
function checkNumber(name, v, kind, max) {
  if (typeof v !== 'number') throw new TypeError(`${name} must be a number, got ${v === null ? 'null' : typeof v}`);
  if (!Number.isFinite(v)) throw new RangeError(`${name} must be finite, got ${v}`);
  if (kind === 'int' && !Number.isInteger(v)) throw new RangeError(`${name} must be an integer, got ${v}`);
  if (v <= 0 || v > max) throw new RangeError(`${name} must be > 0 and <= ${max}, got ${v}`);
  return v;
}

function resolveLimits(limits) {
  if (limits === undefined) return DEFAULT_LIMITS;
  if (!isPlainObject(limits)) throw new TypeError('limits must be a plain object');
  const out = { ...DEFAULT_LIMITS };
  for (const [k, v] of Object.entries(limits)) {
    if (!Object.hasOwn(LIMIT_RULES, k)) throw new TypeError(`unknown limit ${k}`);
    if (v !== undefined) out[k] = checkNumber(`limits.${k}`, v, ...LIMIT_RULES[k]);
  }
  if (out.initialCredit > out.maxCredit) throw new RangeError('limits.initialCredit must be <= limits.maxCredit');
  if (out.maxChunkBytes >= out.maxMessageBytes) throw new RangeError('limits.maxChunkBytes must be < limits.maxMessageBytes');
  return Object.freeze(out);
}

const encoder = new TextEncoder();
// In a /u regex a well-formed pair is one code point: this matches lone surrogates only.
const LONE_SURROGATE = /\p{Cs}/u;

/** Error carrying an RPC v1 code (METHOD_NOT_FOUND, TIMEOUT, CANCELLED, ...). */
export class RpcError extends Error {
  constructor(code, message = code, details = undefined) {
    super(message);
    this.name = 'RpcError';
    this.code = code;
    if (details !== undefined) this.details = details;
  }
}

function isPlainObject(v) {
  if (v === null || typeof v !== 'object' || Array.isArray(v)) return false;
  const proto = Object.getPrototypeOf(v);
  return proto === Object.prototype || proto === null;
}

/**
 * Throws RpcError(PROTOCOL_ERROR) unless v is plain, finite, safe-integer JSON
 * whose strings (values and keys) are well-formed UTF-16: the runtime cannot
 * parse a lone surrogate and would drop the frame without any answer.
 */
export function checkJson(v, maxDepth = DEFAULT_LIMITS.maxDepth) {
  const stack = [[v, 0]];
  while (stack.length) {
    const [x, depth] = stack.pop();
    if (depth > maxDepth) throw new RpcError('PROTOCOL_ERROR', 'JSON nesting too deep');
    if (typeof x === 'string') {
      if (LONE_SURROGATE.test(x)) throw new RpcError('PROTOCOL_ERROR', 'string contains a lone UTF-16 surrogate');
      continue;
    }
    if (x === null || typeof x === 'boolean') continue;
    if (typeof x === 'number') {
      if (!Number.isFinite(x) || (Number.isInteger(x) && !Number.isSafeInteger(x))) {
        throw new RpcError('PROTOCOL_ERROR', 'number not representable');
      }
      continue;
    }
    if (Array.isArray(x)) { for (const y of x) stack.push([y, depth + 1]); continue; }
    if (isPlainObject(x)) {
      for (const [k, y] of Object.entries(x)) {
        if (LONE_SURROGATE.test(k)) throw new RpcError('PROTOCOL_ERROR', 'key contains a lone UTF-16 surrogate');
        stack.push([y, depth + 1]);
      }
      continue;
    }
    throw new RpcError('PROTOCOL_ERROR', `value of type ${typeof x} is not JSON`);
  }
}

const isInt = (x) => typeof x === 'number' && Number.isSafeInteger(x);

/** Strict validation of one RPC v1 message. Returns the message or throws. */
export function validateMessage(m, limits = DEFAULT_LIMITS) {
  const bad = (why) => { throw new RpcError('PROTOCOL_ERROR', why); };
  if (!isPlainObject(m)) bad('not an object');
  if (m.v !== 1) bad('unsupported version');
  if (!KINDS.has(m.kind)) bad('unknown kind');
  const allowed = new Set([...ENVELOPE, ...PAYLOAD[m.kind]]);
  for (const k of Object.keys(m)) if (!allowed.has(k)) bad(`unexpected field ${k}`);
  for (const k of ['from', 'to', 'id']) if (typeof m[k] !== 'string' || !ID_RE.test(m[k])) bad(`invalid ${k}`);
  if (m.kind === 'hello') {
    if (m.session !== null && m.session !== undefined) bad('hello must not carry a session');
    if (m.generation !== null && m.generation !== undefined) bad('hello must not carry a generation');
  } else {
    for (const k of ['session', 'generation']) if (typeof m[k] !== 'string' || !ID_RE.test(m[k])) bad(`invalid ${k}`);
  }
  if (m.kind === 'hello' || m.kind === 'welcome') {
    if (!Array.isArray(m.capabilities) || m.capabilities.length > 32 ||
        !m.capabilities.every((c) => typeof c === 'string' && c.length <= 64)) bad('invalid capabilities');
  }
  if (m.kind === 'request' || m.kind === 'notify') {
    if (typeof m.method !== 'string' || !NAME_RE.test(m.method)) bad('invalid method');
    if (m.params !== null && m.params !== undefined && !isPlainObject(m.params)) bad('params must be an object');
  }
  if (m.kind === 'request') {
    if (typeof m.stream !== 'boolean') bad('stream must be boolean');
    if (m.stream) { if (!isInt(m.credit) || m.credit < 1 || m.credit > limits.maxCredit) bad('invalid credit'); }
    else if ('credit' in m) bad('credit only for streams');
  }
  if ((m.kind === 'chunk' || m.kind === 'progress') && (!isInt(m.seq) || m.seq < 0 || !('value' in m))) bad(`invalid ${m.kind}`);
  if (m.kind === 'result' && !('value' in m)) bad('result needs value');
  if (m.kind === 'error') {
    const e = m.error;
    if (!isPlainObject(e)) bad('invalid error');
    for (const k of Object.keys(e)) if (!['code', 'message', 'details'].includes(k)) bad('unexpected error field');
    if (typeof e.code !== 'string' || !CODE_RE.test(e.code)) bad('invalid error code');
    if (typeof e.message !== 'string' || e.message.length > 4096) bad('invalid error message');
  }
  if (m.kind === 'credit' && (!isInt(m.count) || m.count < 1 || m.count > limits.maxCredit)) bad('invalid credit count');
  if ((m.kind === 'cancel' || m.kind === 'bye') && m.reason !== undefined && m.reason !== null &&
      (typeof m.reason !== 'string' || m.reason.length > 256)) bad('invalid reason');
  checkJson(m, limits.maxDepth);
  if (encoder.encode(JSON.stringify(m)).length > limits.maxMessageBytes) bad('message too large');
  return m;
}

function randomId(prefix) {
  const bytes = new Uint8Array(12);
  globalThis.crypto.getRandomValues(bytes);
  return prefix + Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
}

/** Resolves when promise settles or after ms, whichever comes first (never rejects). */
function settledWithin(promise, ms) {
  let timer;
  const late = new Promise((resolve) => { timer = setTimeout(resolve, ms); });
  return Promise.race([Promise.resolve(promise).catch(() => {}), late]).finally(() => clearTimeout(timer));
}

function deferred() {
  const d = { settled: false };
  d.promise = new Promise((a, b) => {
    d.resolve = (v) => { d.settled = true; a(v); };
    d.reject = (e) => { d.settled = true; b(e); };
  });
  d.promise.catch(() => {});
  return d;
}

/** Cut to at most n UTF-16 units without leaving a lone high surrogate. */
function truncateU16(text, n) {
  if (text.length <= n) return text;
  const code = text.charCodeAt(n - 1);
  return text.slice(0, code >= 0xd800 && code <= 0xdbff ? n - 1 : n);
}

function errorPayload(err) {
  if (err instanceof RpcError && CODE_RE.test(err.code)) {
    const out = { code: err.code, message: truncateU16(String(err.message), 4096) };
    if (err.details !== undefined) {
      try { checkJson(err.details, 16); out.details = err.details; } catch { /* drop */ }
    }
    return out;
  }
  if (err && err.name === 'AbortError') return { code: 'CANCELLED', message: 'cancelled' };
  return { code: 'INTERNAL_ERROR', message: 'internal error' };
}

/**
 * Talks to a Python backend extension over the official Neutralino client.
 *
 * const backend = new PythonBackend('org.example.backend');
 * await backend.ready();
 * const users = await backend.invoke('get_users', { department: 'IT' });
 */
export class PythonBackend {
  constructor(extensionId, options = {}) {
    if (!isPlainObject(options)) throw new TypeError('options must be a plain object');
    for (const k of Object.keys(options)) if (!OPTION_KEYS.has(k)) throw new TypeError(`unknown option ${k}`);
    const { neutralino = globalThis.Neutralino, timeoutMs = 30000, limits } = options;
    if (typeof extensionId !== 'string' || !ID_RE.test(extensionId)) throw new RpcError('INVALID_PARAMS', 'invalid extension id');
    if (!neutralino || !neutralino.events || !neutralino.extensions) throw new RpcError('INVALID_PARAMS', 'Neutralino client not available');
    this.backendId = extensionId;
    this.peerId = randomId('p-');
    this.timeoutMs = checkNumber('timeoutMs', timeoutMs, 'number', MAX_TIMER_MS);
    this.limits = resolveLimits(limits);
    this._n = neutralino;
    // One accepted handshake: { session, generation, recent }. Everything done for
    // a served or outgoing call captures it and is dropped once it is replaced.
    this._conn = null;
    this._helloId = null;
    this._subscribed = false;
    this._pending = new Map();
    this._handlers = new Map();
    this._active = new Map();
    // Page handlers still running (current calls and ones released by cancel,
    // reset or dispose that ignore their signal): admission counts them all.
    this._running = new Set();
    this._disposed = false;
    this._readyWaiter = deferred();
    this._disposedWaiter = deferred();
    this._listeners = [];
    this._userListeners = [];
    this._onMessage = (e) => { this._receive(e && e.detail); };
    this._onExtConnect = (e) => { if (e && e.detail === this.backendId && !this._session) this._handshake(); };
    this._onExtDisconnect = (e) => { if (e && e.detail === this.backendId) this._reset('DISCONNECTED'); };
    this._onOffline = () => this.dispose();
    this._onPageHide = () => this.dispose();
    this._started = this._start();
    this._started.catch(() => {});
  }

  async _start() {
    // dispose() may run while this is suspended (e.g. React StrictMode mounts and
    // unmounts at once): check after every await and undo what was added.
    const subscribe = (async () => {
      for (const [name, fn] of [[RPC_EVENT, this._onMessage], ['extClientConnect', this._onExtConnect],
        ['extClientDisconnect', this._onExtDisconnect], ['serverOffline', this._onOffline]]) {
        if (this._disposed) return;
        await this._listen(name, fn);
      }
    })();
    // An events.on() that never settles must not leave ready() pending forever:
    // it rejects at the handshake deadline; a late registration still connects.
    let outcome = null;
    await settledWithin(subscribe.then(() => { outcome = 'ok'; }, () => { outcome = 'failed'; }), this.timeoutMs);
    if (outcome !== 'ok' && !this._disposed && !this._readyWaiter.settled) {
      this._readyWaiter.reject(outcome === 'failed'
        ? new RpcError('INTERNAL_ERROR', 'could not subscribe to Neutralino events')
        : new RpcError('TIMEOUT', 'Neutralino events.on() did not complete'));
    }
    await subscribe;
    if (this._disposed) return;
    this._subscribed = true;
    globalThis.addEventListener?.('pagehide', this._onPageHide);
    this._handshake();
  }

  async _listen(name, fn) {
    await this._n.events.on(name, fn);
    if (this._disposed) Promise.resolve(this._n.events.off(name, fn)).catch(() => {});
    else this._listeners.push([name, fn]);
  }

  async _handshake() {
    if (this._disposed || this._handshaking || !this._subscribed) return;
    this._handshaking = true;
    // A previous handshake may have timed out (rejected waiter): start fresh so a
    // backend that comes up later still makes ready() and calls work.
    if (this._readyWaiter.settled && !this._session) this._readyWaiter = deferred();
    const helloId = randomId('h-');
    this._helloId = helloId;
    const deadline = Date.now() + this.timeoutMs;
    try {
      while (!this._disposed && !this._session && this._helloId === helloId) {
        // Neither getStats() nor dispatch() is awaited past the retry interval:
        // either can stay pending (a queued dispatch, an unanswered native call).
        let connected = false;
        const stats = Promise.resolve().then(() => this._n.extensions.getStats());
        await settledWithin(stats.then((st) => {
          connected = Array.isArray(st?.connected) && st.connected.includes(this.backendId);
        }), this.limits.handshakeRetryMs);
        if (connected && !this._disposed && !this._session && this._helloId === helloId) {
          const hello = { v: 1, kind: 'hello', session: null, from: this.peerId, to: this.backendId,
            id: helloId, capabilities: CAPABILITIES };
          let sent;
          try { sent = this._n.extensions.dispatch(this.backendId, RPC_EVENT, hello); } catch { /* retry */ }
          await settledWithin(sent, this.limits.handshakeRetryMs);
        }
        if (Date.now() > deadline) {
          this._readyWaiter.reject(new RpcError('TIMEOUT', 'backend did not answer the handshake'));
          return;
        }
        await new Promise((r) => setTimeout(r, this.limits.handshakeRetryMs));
      }
    } finally {
      this._handshaking = false;
    }
  }

  /** Resolves once the backend accepted this page (welcome received). */
  ready() {
    return this._readyWaiter.promise;
  }

  get session() { return this._session; }

  get _session() { return this._conn ? this._conn.session : null; }

  get _generation() { return this._conn ? this._conn.generation : null; }

  _reset(code) {
    for (const p of this._pending.values()) this._fail(p, new RpcError(code, 'backend disconnected'));
    this._pending.clear();
    const active = this._active;
    this._active = new Map();
    this._conn = null;
    for (const c of active.values()) c.abort();
    if (!this._disposed) {
      if (this._readyWaiter.settled) this._readyWaiter = deferred();
      this._handshake();
    }
  }

  /**
   * Validate and dispatch one message. The returned promise follows the
   * official dispatch(), which may never settle: callers race it against their
   * own settlement (deadline, signal, dispose, terminal) or do not await it.
   */
  async _send(kind, id, fields = {}, conn = this._conn) {
    if (this._disposed) throw new RpcError('DISCONNECTED', 'disposed');
    if (!conn) throw new RpcError('DISCONNECTED', 'not connected to the backend');
    // Work of an earlier handshake never reaches the current one (its ids may be reused).
    if (conn !== this._conn) throw new RpcError('DISCONNECTED', 'session replaced');
    const m = { v: 1, kind, session: conn.session, generation: conn.generation,
      from: this.peerId, to: this.backendId, id, ...fields };
    validateMessage(m, this.limits);
    await this._n.extensions.dispatch(this.backendId, RPC_EVENT, m);
  }

  _receive(m) {
    if (this._disposed) return;
    try { validateMessage(m, this.limits); } catch { return; }
    if (m.to !== this.peerId || m.from !== this.backendId) return;
    if (m.kind === 'welcome') {
      if (m.id === this._helloId && !this._session) {
        // The replay cache of served ids is per generation.
        this._conn = { session: m.session, generation: m.generation, recent: new Map() };
        if (this._readyWaiter.settled) this._readyWaiter = deferred();
        this._readyWaiter.resolve();
      }
      return;
    }
    if (m.kind === 'bye') {
      // A stale "unknown session" bye (about an old generation) must not tear down
      // a fresh session.
      const current = m.session === this._session && m.generation === this._generation;
      const stale = m.reason === 'unknown session' && (!this._session || m.generation === this._generation);
      if (current || stale) this._reset('DISCONNECTED');
      return;
    }
    if (!this._session || m.session !== this._session || m.generation !== this._generation) return;
    const p = this._pending.get(m.id);
    switch (m.kind) {
      case 'result': case 'error': return this._terminal(p, m);
      case 'chunk': return this._chunk(p, m);
      case 'progress':
        // Advisory and coalesced (like the Python consumer): a gap is tolerated,
        // stale or duplicate sequence numbers are dropped.
        if (p && !p.terminal && m.seq >= p.progressSeq) {
          p.progressSeq = m.seq + 1;
          try { p.onProgress?.(m.value); } catch { /* user callback */ }
        }
        return;
      case 'credit': {
        const a = this._active.get(m.id);
        if (a && a.stream) { a.credit = Math.min(this.limits.maxCredit, a.credit + m.count); a.wake?.(); }
        return;
      }
      case 'cancel': this._active.get(m.id)?.abort(); return;
      case 'request': case 'notify': case 'discover': this._serve(m); return;
      default: return;
    }
  }

  _terminal(p, m) {
    if (!p || p.terminal) return;
    p.terminal = true;
    if (m.kind === 'result') { p.result = m.value; p.done.resolve(m.value); }
    else {
      // A stream iterator reads p.error; a plain call only awaits p.done.
      p.error = new RpcError(m.error.code, m.error.message, m.error.details);
      p.done.reject(p.error);
    }
    p.wake?.();
  }

  _chunk(p, m) {
    if (!p || p.terminal) return;
    if (!p.stream || m.seq !== p.seq) {
      this._fail(p, new RpcError('PROTOCOL_ERROR', 'chunk sequence violated'));
      this._send('cancel', p.id, { reason: 'protocol error' }, p.conn).catch(() => {});
      return;
    }
    if (p.queue.length >= this.limits.maxCredit) {
      this._fail(p, new RpcError('STREAM_OVERFLOW', 'backend ignored credit'));
      this._send('cancel', p.id, { reason: 'overflow' }, p.conn).catch(() => {});
      return;
    }
    p.seq += 1;
    p.queue.push(m.value);
    p.wake?.();
  }

  _fail(p, err) {
    if (!p || p.terminal) return;
    p.terminal = true;
    p.error = err;
    p.done.reject(err);
    p.wake?.();
  }

  /**
   * Wait for the handshake within this call's own budget: its timeoutMs and
   * AbortSignal apply from the start, not only after the backend answered. A
   * handshake that timed out earlier is retried.
   */
  async _awaitReady(options, ms) {
    if (this._disposed) throw new RpcError('DISCONNECTED', 'disposed');
    if (options.signal?.aborted) throw new RpcError('CANCELLED', 'aborted');
    if (this._session) return;
    if (this._readyWaiter.settled && !this._handshaking) this._handshake();
    await new Promise((resolve, reject) => {
      const done = (fn, v) => {
        clearTimeout(timer);
        options.signal?.removeEventListener('abort', onAbort);
        fn(v);
      };
      const onAbort = () => done(reject, new RpcError('CANCELLED', 'aborted'));
      const timer = setTimeout(() => done(reject, new RpcError('TIMEOUT', 'backend not ready in time')), ms);
      options.signal?.addEventListener('abort', onAbort, { once: true });
      this.ready().then(() => done(resolve), (e) => done(reject, e));
    });
  }

  async _newPending(stream, options = {}, readyMs = this.timeoutMs) {
    await this._awaitReady(options, readyMs);
    if (this._pending.size >= this.limits.maxPending) throw new RpcError('BUSY', 'too many pending calls');
    if (options.signal?.aborted) throw new RpcError('CANCELLED', 'aborted');
    const p = { id: randomId('c-'), stream, done: deferred(), queue: [], seq: 0, progressSeq: 0,
      terminal: false, error: null, result: undefined, onProgress: options.onProgress, wake: null };
    p.conn = this._conn;
    p.abort = () => { this._fail(p, new RpcError('CANCELLED', 'aborted')); this._cancel(p.id, p.conn); };
    options.signal?.addEventListener('abort', p.abort, { once: true });
    p.signal = options.signal;
    this._pending.set(p.id, p);
    return p;
  }

  _cleanup(p) {
    p.signal?.removeEventListener('abort', p.abort);
    this._pending.delete(p.id);
  }

  _deadline(p, ms) {
    return setTimeout(() => {
      if (!p.terminal) { this._fail(p, new RpcError('TIMEOUT', 'call timed out')); this._cancel(p.id, p.conn); }
    }, ms);
  }

  /** Per-call timeoutMs (validated like the constructor's) or the default. */
  _callMs(options) {
    return options.timeoutMs === undefined ? this.timeoutMs
      : checkNumber('timeoutMs', options.timeoutMs, 'number', MAX_TIMER_MS);
  }

  /** Call a Python function registered with app.expose / ext.expose. */
  async invoke(name, params = null, options = {}) {
    if (typeof name !== 'string' || !NAME_RE.test(name)) throw new RpcError('INVALID_PARAMS', 'invalid method name');
    if (params !== null && params !== undefined && !isPlainObject(params)) throw new RpcError('INVALID_PARAMS', 'params must be an object');
    const ms = this._callMs(options);
    const started = Date.now();
    const p = await this._newPending(false, options, ms);
    const timer = this._deadline(p, Math.max(0, ms - (Date.now() - started)));
    try {
      await this._sendFor(p, 'request', { method: name, params: params ?? null, stream: false });
      return await p.done.promise;
    } finally { clearTimeout(timer); this._cleanup(p); }
  }

  /**
   * Send for pending call p without waiting on dispatch() past p's own
   * settlement (result, error, deadline, abort, disconnect, dispose). A
   * validation or dispatch failure still rejects.
   */
  async _sendFor(p, kind, fields) {
    const sent = this._send(kind, p.id, fields, p.conn);
    sent.catch(() => {});
    await Promise.race([sent, p.done.promise]);
  }

  /**
   * Consume a Python stream. Returns an AsyncIterable; after iteration ends,
   * `await iterable.result` gives the terminal metadata (or null).
   */
  stream(name, params = null, options = {}) {
    if (typeof name !== 'string' || !NAME_RE.test(name)) throw new RpcError('INVALID_PARAMS', 'invalid method name');
    const self = this;
    const timeoutMs = options.timeoutMs === undefined ? undefined : this._callMs(options);
    const window = options.credit === undefined ? this.limits.initialCredit
      : checkNumber('credit', options.credit, 'int', this.limits.maxCredit);
    const resultWaiter = deferred();
    const iterable = {
      id: null,
      result: resultWaiter.promise,
      async *[Symbol.asyncIterator]() {
        const idle = timeoutMs ?? self.limits.streamIdleMs;
        let p = null;
        try {
          p = await self._newPending(true, options, timeoutMs ?? self.timeoutMs);
          iterable.id = p.id;
          // Credits are granted in batches of half the window: fewer messages,
          // same bound on items in flight.
          const batch = Math.max(1, Math.floor(window / 2));
          let consumed = 0;
          // Not awaited: the idle timer below bounds the wait for the first item
          // even if dispatch() never settles; a failed send fails the stream.
          const failOnError = (e) => { if (!p.terminal) { self._fail(p, e); self._cancel(p.id, p.conn); } };
          self._send('request', p.id, { method: name, params: params ?? null, stream: true,
            credit: window }, p.conn).catch(failOnError);
          while (true) {
            if (p.queue.length) {
              const value = p.queue.shift();
              yield value;
              consumed += 1;
              if (!p.terminal && consumed >= batch) {
                const count = consumed;
                consumed = 0;
                self._send('credit', p.id, { count }, p.conn).catch(failOnError);
              }
              continue;
            }
            if (p.error) throw p.error;
            if (p.terminal) { resultWaiter.resolve(p.result ?? null); return; }
            await new Promise((resolve, reject) => {
              const t = setTimeout(() => reject(new RpcError('TIMEOUT', 'stream idle timeout')), idle);
              p.wake = () => { clearTimeout(t); p.wake = null; resolve(); };
            }).catch((e) => { self._fail(p, e); self._cancel(p.id, p.conn); });
          }
        } catch (e) {
          resultWaiter.reject(e);
          throw e;
        } finally {
          if (p) {
            if (!p.terminal) { p.terminal = true; self._cancel(p.id, p.conn); }
            self._cleanup(p);
          }
          // Left early (break/return): the terminal metadata will never come.
          if (!resultWaiter.settled) resultWaiter.reject(new RpcError('CANCELLED', 'stream not consumed to the end'));
        }
      },
    };
    return iterable;
  }

  /**
   * Fire-and-forget notification of a registered Python function. Resolves
   * once handed to the runtime; rejects TIMEOUT if that takes longer than
   * timeoutMs (handshake included) and DISCONNECTED on dispose().
   */
  async emit(name, params = null) {
    if (typeof name !== 'string' || !NAME_RE.test(name)) throw new RpcError('INVALID_PARAMS', 'invalid method name');
    const started = Date.now();
    await this._awaitReady({}, this.timeoutMs);
    const sent = this._send('notify', randomId('n-'), { method: name, params: params ?? null });
    sent.catch(() => {});
    let timer;
    const late = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new RpcError('TIMEOUT', 'notification not delivered in time')),
        Math.max(0, this.timeoutMs - (Date.now() - started)));
    });
    try { await Promise.race([sent, late, this._disposedWaiter.promise]); } finally { clearTimeout(timer); }
  }

  /** Metadata of the Python functions the backend exposes. */
  async discover(options = {}) {
    const ms = this._callMs(options);
    const started = Date.now();
    const p = await this._newPending(false, options, ms);
    const timer = this._deadline(p, Math.max(0, ms - (Date.now() - started)));
    try {
      await this._sendFor(p, 'discover', {});
      return await p.done.promise;
    } finally { clearTimeout(timer); this._cleanup(p); }
  }

  /** Best-effort cancel of an outgoing call or stream by id. */
  cancel(requestId) {
    this._cancel(requestId, this._conn);
  }

  _cancel(requestId, conn) {
    if (conn && conn === this._conn && !this._disposed) {
      this._send('cancel', requestId, { reason: 'cancelled' }, conn).catch(() => {});
    }
  }

  /**
   * Expose a page function to Python (reverse RPC). handler(params, ctx) gets
   * ctx = { signal, progress(value), peer }. With { stream: true } the handler
   * returns an async iterable. Returns an unregister function.
   */
  register(name, handler, { stream = false } = {}) {
    if (typeof name !== 'string' || !NAME_RE.test(name)) throw new RpcError('INVALID_PARAMS', 'invalid method name');
    if (typeof handler !== 'function') throw new RpcError('INVALID_PARAMS', 'handler must be a function');
    if (this._handlers.has(name)) throw new RpcError('INVALID_PARAMS', `${name} is already registered`);
    const entry = { handler, stream: Boolean(stream) };
    this._handlers.set(name, entry);
    return () => { if (this._handlers.get(name) === entry) this._handlers.delete(name); };
  }

  async _serve(m) {
    // Identity of this call: the handshake and the active-call table it was
    // admitted under. A reset or dispose replaces both; whatever this call does
    // afterwards (send, retire its id, record it as served) is then dropped.
    const conn = this._conn;
    const active = this._active;
    const reply = m.kind !== 'notify';
    if (active.has(m.id) || conn.recent.has(m.id)) return;
    if (this._running.size >= this.limits.maxActive) {
      if (reply) this._send('error', m.id, { error: { code: 'BUSY', message: 'too many active calls' } }, conn).catch(() => {});
      return;
    }
    const control = new AbortController();
    const state = { stream: m.kind === 'request' && m.stream, credit: m.credit ?? 0, wake: null,
      terminal: false, flushProgress: () => {}, abort: () => control.abort(), outstanding: 0, finished: false };
    active.set(m.id, state);
    this._running.add(state);
    const settle = () => {
      if (state.finished && state.outstanding === 0) this._running.delete(state);
    };
    // Settles with the handler's promise or rejects CANCELLED on abort, whichever
    // comes first: a handler that ignores its signal releases the call at once,
    // and its late settlement is discarded. Until that promise settles the
    // handler still counts toward limits.maxActive (JS cannot stop it).
    const cancelled = new Promise((_, reject) => {
      const onAbort = () => reject(new RpcError('CANCELLED', 'cancelled'));
      if (control.signal.aborted) onAbort();
      else control.signal.addEventListener('abort', onAbort, { once: true });
    });
    cancelled.catch(() => {});
    const untilAborted = (value) => {
      const work = Promise.resolve(value);
      state.outstanding += 1;
      work.then(() => {}, () => {}).then(() => { state.outstanding -= 1; settle(); });
      return Promise.race([work, cancelled]);
    };
    let iterator = null;
    try {
      if (m.kind === 'discover') {
        const value = [...this._handlers].map(([name, e]) => ({ name, stream: e.stream, params: [],
          required: [], schema: null, description: null }));
        await this._sendUntil(control.signal, 'result', m.id, { value }, conn);
        return;
      }
      const entry = this._handlers.get(m.method);
      if (!entry) throw new RpcError('METHOD_NOT_FOUND', `no method ${m.method}`);
      if (m.kind === 'request' && entry.stream !== m.stream) throw new RpcError('UNSUPPORTED', 'stream mode mismatch');
      // Progress: validated before it takes a sequence number, rate-limited to
      // limits.progressPerSecond with only the latest value kept (coalesced),
      // and the pending latest value is flushed before the terminal message.
      let progressSeq = 0;
      let lastSent = 0;
      let pendingValue;
      let hasPending = false;
      let timer = null;
      const interval = 1000 / this.limits.progressPerSecond;
      const flushProgress = () => {
        timer = null;
        if (!hasPending || control.signal.aborted || state.terminal) return;
        hasPending = false;
        lastSent = Date.now();
        this._send('progress', m.id, { seq: progressSeq++, value: pendingValue }, conn).catch(() => {});
      };
      state.flushProgress = () => { if (timer) clearTimeout(timer); flushProgress(); };
      const ctx = {
        signal: control.signal,
        peer: this.backendId,
        progress: (value) => {
          if (control.signal.aborted || !reply || state.terminal) return;
          const v = value ?? null;
          try {
            checkJson(v, 8);
            if (encoder.encode(JSON.stringify(v)).length > this.limits.maxChunkBytes) return;
          } catch { return; }
          pendingValue = v;
          hasPending = true;
          const wait = interval - (Date.now() - lastSent);
          if (wait <= 0) flushProgress();
          else if (!timer) timer = setTimeout(flushProgress, wait);
        },
      };
      const out = await untilAborted(entry.handler(m.params ?? {}, ctx));
      if (!reply) return;
      if (state.stream) {
        // Iterated by hand: every next() is raced against abort (for await would
        // wait for a next() or return() that ignores the signal).
        const isAsync = typeof out?.[Symbol.asyncIterator] === 'function';
        if (!isAsync && typeof out?.[Symbol.iterator] !== 'function') throw new TypeError('stream handler did not return an iterable');
        iterator = isAsync ? out[Symbol.asyncIterator]() : out[Symbol.iterator]();
        let seq = 0;
        while (true) {
          const step = await untilAborted(iterator.next());
          if (step.done) { iterator = null; break; }
          const item = isAsync ? step.value : await untilAborted(step.value);
          if (control.signal.aborted) throw new RpcError('CANCELLED', 'cancelled');
          checkJson(item, this.limits.maxDepth);
          if (encoder.encode(JSON.stringify(item)).length > this.limits.maxChunkBytes) throw new RpcError('STREAM_OVERFLOW', 'chunk too large');
          while (state.credit <= 0) {
            await new Promise((resolve, reject) => {
              const onAbort = () => { clearTimeout(t); reject(new RpcError('CANCELLED', 'cancelled')); };
              const t = setTimeout(() => {
                control.signal.removeEventListener('abort', onAbort);
                reject(new RpcError('TIMEOUT', 'no credit'));
              }, this.limits.streamIdleMs);
              state.wake = () => {
                clearTimeout(t);
                control.signal.removeEventListener('abort', onAbort);
                state.wake = null;
                resolve();
              };
              control.signal.addEventListener('abort', onAbort, { once: true });
            });
          }
          state.credit -= 1;
          await this._sendUntil(control.signal, 'chunk', m.id, { seq: seq++, value: item }, conn);
        }
        state.flushProgress();
        state.terminal = true;
        await this._sendUntil(control.signal, 'result', m.id, { value: null }, conn);
      } else {
        if (control.signal.aborted) throw new RpcError('CANCELLED', 'cancelled');
        const value = out === undefined ? null : out;
        checkJson(value, this.limits.maxDepth);
        state.flushProgress();
        state.terminal = true;
        await this._sendUntil(control.signal, 'result', m.id, { value }, conn);
      }
    } catch (err) {
      state.flushProgress?.();
      state.terminal = true;
      if (reply) this._send('error', m.id, { error: errorPayload(err) }, conn).catch(() => {});
    } finally {
      // Left early: ask the producer to finish, without waiting for it.
      if (iterator) { try { Promise.resolve(iterator.return?.()).catch(() => {}); } catch { /* producer */ } }
      if (active.get(m.id) === state) active.delete(m.id);
      conn.recent.set(m.id, Date.now());
      while (conn.recent.size > 1024) conn.recent.delete(conn.recent.keys().next().value);
      state.finished = true;
      settle();
    }
  }

  /**
   * _send for a served call: stop waiting on dispatch() once the call is
   * aborted (the caller's own abort checks then apply; a terminal that was
   * already handed over is not followed by a second one). Validation and
   * dispatch failures still reject.
   */
  async _sendUntil(signal, kind, id, fields, conn) {
    const sent = this._send(kind, id, fields, conn);
    sent.catch(() => {});
    let onAbort;
    const aborted = new Promise((resolve) => {
      onAbort = resolve;
      if (signal.aborted) resolve();
      else signal.addEventListener('abort', onAbort, { once: true });
    });
    try { await Promise.race([sent, aborted]); } finally { signal.removeEventListener('abort', onAbort); }
  }

  /**
   * Subscribe to any Neutralino event; returns an unsubscribe function.
   * dispose() removes every subscription made here.
   */
  on(name, handler) {
    if (this._disposed) throw new RpcError('DISCONNECTED', 'disposed');
    let registered;
    try { registered = Promise.resolve(this._n.events.on(name, handler)); } catch (e) { registered = Promise.reject(e); }
    this._userListeners.push([name, handler, registered.catch(() => {})]);
    return () => this.off(name, handler);
  }

  off(name, handler) {
    const i = this._userListeners.findIndex(([n, h]) => n === name && h === handler);
    const registered = i >= 0 ? this._userListeners.splice(i, 1)[0][2] : undefined;
    this._unlisten(name, handler, registered);
  }

  /**
   * events.off() now, and again once a still-pending events.on() settled: an
   * adapter may register asynchronously, after an immediate off() found nothing.
   */
  _unlisten(name, fn, registered) {
    const off = () => { try { Promise.resolve(this._n.events.off(name, fn)).catch(() => {}); } catch { /* adapter */ } };
    off();
    registered?.then(off);
  }

  /** Stop listening, fail pending calls, abort served calls. Idempotent. */
  dispose() {
    if (this._disposed) return;
    if (this._session) {
      const bye = { v: 1, kind: 'bye', session: this._session, generation: this._generation,
        from: this.peerId, to: this.backendId, id: randomId('b-'), reason: 'page closed' };
      Promise.resolve(this._n.extensions.dispatch(this.backendId, RPC_EVENT, bye)).catch(() => {});
    }
    this._disposed = true;
    globalThis.removeEventListener?.('pagehide', this._onPageHide);
    for (const [name, fn, registered] of [...this._listeners, ...this._userListeners]) {
      this._unlisten(name, fn, registered);
    }
    this._listeners = [];
    this._userListeners = [];
    for (const p of this._pending.values()) this._fail(p, new RpcError('DISCONNECTED', 'disposed'));
    this._pending.clear();
    const active = this._active;
    this._active = new Map();
    for (const a of active.values()) a.abort();
    this._handlers.clear();
    this._readyWaiter.reject(new RpcError('DISCONNECTED', 'disposed'));
    this._disposedWaiter.reject(new RpcError('DISCONNECTED', 'disposed'));
  }
}

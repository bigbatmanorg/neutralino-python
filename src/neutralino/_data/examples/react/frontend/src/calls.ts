// Framework-free call helpers: a bounded, redacted call log and query / mutation / stream
// controllers. hooks.ts wraps them for React; calls.test.ts tests them with `node --test`.

export type Params = Record<string, unknown>;

/** The part of PythonBackend the helpers need (the real class satisfies it). */
export interface Transport {
  invoke<T>(method: string, params?: Params, opts?: { signal?: AbortSignal }): Promise<T>;
  stream<T>(method: string, params?: Params, opts?: { signal?: AbortSignal }): AsyncIterable<T>;
}

// ---- call log -----------------------------------------------------------------------------
export type CallStatus = 'pending' | 'ok' | 'error' | 'cancelled';

export interface CallRecord {
  id: number;
  method: string;
  kind: 'call' | 'stream';
  status: CallStatus;
  params: string;
  result?: string;
  error?: string;
  code?: string;
  items?: number;
  ms?: number;
}

const SECRET_KEY = /pass(word|wd)?|token|secret|authorization|api[-_]?key|cookie/i;
const MAX_TEXT = 500;

/** JSON text of `value` with secret-looking keys masked, cut to `max` characters. */
export function redact(value: unknown, max = MAX_TEXT): string {
  let text: string | undefined;
  try {
    text = JSON.stringify(value, (key, v: unknown) => (key && SECRET_KEY.test(key) ? '***' : v));
  } catch {
    text = '[unserializable]';
  }
  text ??= String(value);
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

function errorInfo(e: unknown): { code: string; message: string } {
  const err = e as { code?: unknown; message?: unknown } | null;
  const code = typeof err?.code === 'string' ? err.code : 'ERROR';
  return { code, message: typeof err?.message === 'string' ? err.message : String(e) };
}

export class CallLog {
  private records: CallRecord[] = [];
  private seq = 0;
  private readonly listeners = new Set<() => void>();
  private readonly started = new Map<number, number>();

  readonly maxEntries: number;
  private readonly now: () => number;

  constructor(maxEntries = 200, now: () => number = () => performance.now()) {
    this.maxEntries = maxEntries;
    this.now = now;
  }

  /** Arrow functions: usable directly as useSyncExternalStore arguments. */
  readonly subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };
  readonly getSnapshot = (): readonly CallRecord[] => this.records;

  begin(method: string, params: unknown, kind: CallRecord['kind']): number {
    const id = ++this.seq;
    this.started.set(id, this.now());
    this.records = [...this.records, { id, method, kind, status: 'pending' as const, params: redact(params) }].slice(-this.maxEntries);
    this.emit();
    return id;
  }

  finish(id: number, status: Exclude<CallStatus, 'pending'>, patch: { result?: unknown; error?: unknown; items?: number } = {}): void {
    const t0 = this.started.get(id);
    this.started.delete(id);
    const next: Partial<CallRecord> = { status };
    if (t0 !== undefined) next.ms = Math.round(this.now() - t0);
    if ('result' in patch) next.result = redact(patch.result);
    if (patch.items !== undefined) next.items = patch.items;
    if (patch.error !== undefined) {
      const { code, message } = errorInfo(patch.error);
      next.code = code;
      next.error = redact(`${code}: ${message}`);
    }
    this.records = this.records.map((r) => (r.id === id ? { ...r, ...next } : r));
    this.emit();
  }

  progress(id: number, items: number): void {
    this.records = this.records.map((r) => (r.id === id ? { ...r, items } : r));
    this.emit();
  }

  clear(): void {
    this.records = [];
    this.started.clear();
    this.emit();
  }

  private emit(): void {
    this.listeners.forEach((l) => l());
  }
}

// ---- logged calls -------------------------------------------------------------------------
function isCancel(e: unknown, signal?: AbortSignal): boolean {
  return (e as { code?: unknown } | null)?.code === 'CANCELLED' || signal?.aborted === true;
}

export function createCalls(transport: Transport, log: CallLog) {
  async function call<T>(method: string, params: Params = {}, opts: { signal?: AbortSignal } = {}): Promise<T> {
    const id = log.begin(method, params, 'call');
    try {
      const result = await transport.invoke<T>(method, params, opts);
      log.finish(id, 'ok', { result });
      return result;
    } catch (e) {
      log.finish(id, isCancel(e, opts.signal) ? 'cancelled' : 'error', { error: e });
      throw e;
    }
  }

  /** Every exit path records the final status: ok, error (with its code) or cancelled. */
  async function* stream<T>(method: string, params: Params = {}, opts: { signal?: AbortSignal } = {}): AsyncGenerator<T> {
    const id = log.begin(method, params, 'stream');
    let items = 0;
    let status: CallStatus = 'pending';
    let error: unknown;
    try {
      for await (const item of transport.stream<T>(method, params, opts)) {
        items++;
        if (items % 10 === 1) log.progress(id, items);
        yield item;
        if (opts.signal?.aborted) break; // the consumer aborted: stop pulling from the transport
      }
      status = opts.signal?.aborted ? 'cancelled' : 'ok';
    } catch (e) {
      status = isCancel(e, opts.signal) ? 'cancelled' : 'error';
      error = e;
      if (status === 'error') throw e;
    } finally {
      // Also reached when the consumer stops early (return()): that is a cancel.
      log.finish(id, status === 'pending' ? 'cancelled' : status, { items, error });
    }
  }

  return { call, stream };
}

// ---- controllers --------------------------------------------------------------------------
class Store<S> {
  private listeners = new Set<() => void>();
  protected state: S;
  constructor(state: S) {
    this.state = state;
  }
  readonly subscribe = (l: () => void): (() => void) => {
    this.listeners.add(l);
    return () => void this.listeners.delete(l);
  };
  readonly getSnapshot = (): S => this.state;
  protected set(patch: Partial<S>): void {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((l) => l());
  }
}

export interface QueryState<T> {
  data: T | undefined;
  error: unknown;
  loading: boolean;
}

/** Loads data; a refetch or dispose aborts the previous request, and a stale answer is dropped. */
export class QueryController<T> extends Store<QueryState<T>> {
  private token = 0;
  private abort: AbortController | null = null;

  private fetcher: (signal: AbortSignal) => Promise<T>;

  constructor(fetcher: (signal: AbortSignal) => Promise<T>) {
    super({ data: undefined, error: null, loading: false });
    this.fetcher = fetcher;
  }

  setFetcher(fetcher: (signal: AbortSignal) => Promise<T>): void {
    this.fetcher = fetcher;
  }

  setData(data: T | undefined): void {
    this.set({ data });
  }

  async refetch(): Promise<T | undefined> {
    this.abort?.abort();
    const mine = ++this.token;
    const ctrl = (this.abort = new AbortController());
    this.set({ loading: true });
    try {
      const value = await this.fetcher(ctrl.signal);
      if (mine === this.token) this.set({ data: value, error: null, loading: false });
      return value;
    } catch (e) {
      if (mine === this.token) this.set({ error: e, loading: false });
      return undefined;
    }
  }

  dispose(): void {
    this.token++; // anything still in flight is stale now
    this.abort?.abort();
    this.abort = null;
  }
}

export interface MutationState {
  loading: boolean;
  error: unknown;
}

/** Wraps an action. Overlapping runs: `loading` ends with the last one; each run's error is its own. */
export class MutationController<A extends unknown[], T> extends Store<MutationState> {
  private active = 0;
  private latest = 0;

  private action: (...args: A) => Promise<T>;

  constructor(action: (...args: A) => Promise<T>) {
    super({ loading: false, error: null });
    this.action = action;
  }

  setAction(action: (...args: A) => Promise<T>): void {
    this.action = action;
  }

  readonly run = async (...args: A): Promise<T> => {
    const mine = ++this.latest;
    this.active++;
    this.set({ loading: true, error: null });
    try {
      return await this.action(...args);
    } catch (e) {
      // The caller always gets its own error; the shared state shows only the newest run's.
      if (mine === this.latest) this.set({ error: e });
      throw e;
    } finally {
      this.active--;
      this.set({ loading: this.active > 0 });
    }
  };
}

export interface StreamState<T> {
  items: T[];
  running: boolean;
  error: unknown;
}

/** Consumes an async iterable; `start()` restarts (aborting the old run), `stop()` cancels. */
export class StreamController<T> extends Store<StreamState<T>> {
  private abort: AbortController | null = null;

  private open: (signal: AbortSignal) => AsyncIterable<T>;
  private readonly keep: number;

  constructor(open: (signal: AbortSignal) => AsyncIterable<T>, keep = 200) {
    super({ items: [], running: false, error: null });
    this.open = open;
    this.keep = keep;
  }

  setOpen(open: (signal: AbortSignal) => AsyncIterable<T>): void {
    this.open = open;
  }

  async start(): Promise<void> {
    this.abort?.abort();
    const ctrl = (this.abort = new AbortController());
    this.set({ items: [], error: null, running: true });
    try {
      for await (const item of this.open(ctrl.signal)) {
        if (ctrl.signal.aborted) break;
        this.set({ items: [...this.state.items, item].slice(-this.keep) });
      }
    } catch (e) {
      if (!ctrl.signal.aborted) this.set({ error: e });
    } finally {
      if (this.abort === ctrl) {
        this.abort = null;
        this.set({ running: false });
      }
    }
  }

  stop(): void {
    this.abort?.abort();
    this.abort = null;
    this.set({ running: false });
  }
}

// Compiled (never run) by tests/frontend/test_types.py with `tsc --noEmit --strict`
// against python-bridge.d.ts, copied next to this file as python-bridge.d.mts the
// way examples/react does. @ts-expect-error lines pin what the types must reject.
import {
  PythonBackend, RpcError, checkJson, validateMessage, RPC_EVENT, PROTOCOL_VERSION,
} from './python-bridge.mjs';
import type {
  JSONValue, JSONObject, Limits, Progress, MethodInfo, RpcStream, HandlerContext,
  NeutralinoLike, CallOptions, StreamOptions, PythonBackendOptions, RpcErrorCode,
} from './python-bridge.mjs';

const event: 'neutralino.sdk.rpc.v1' = RPC_EVENT;
const version: 1 = PROTOCOL_VERSION;

const fake: NeutralinoLike = {
  events: { on: async () => undefined, off: async () => undefined },
  extensions: {
    dispatch: async () => undefined,
    getStats: async () => ({ loaded: [], connected: [] }),
  },
};
const limits: Partial<Limits> = { initialCredit: 8, maxCredit: 32, streamIdleMs: 1000 };
const options: PythonBackendOptions = { neutralino: fake, timeoutMs: 5000, limits };
const api = new PythonBackend('org.example.backend', options);
const ids: string[] = [api.backendId, api.peerId];
const timeout: number = api.timeoutMs;
const frozen: Readonly<Limits> = api.limits;
const session: string | null = api.session;
// The runtime treats an option set to undefined as absent (checked with
// --exactOptionalPropertyTypes, which would otherwise reject these).
const maybe: number | undefined = undefined;
new PythonBackend('x', { neutralino: undefined, timeoutMs: maybe, limits: undefined });
void api.invoke('ping', undefined, { timeoutMs: maybe, signal: undefined, onProgress: undefined });
void api.stream('count', undefined, { credit: maybe, timeoutMs: maybe });
api.register('page.opt', () => null, { stream: undefined });
// @ts-expect-error limits are read-only
api.limits.maxCredit = 1;
// @ts-expect-error unknown limit key
new PythonBackend('x', { limits: { maxCredits: 1 } });

async function main(): Promise<void> {
  await api.ready();
  const call: CallOptions = {
    timeoutMs: 100,
    signal: new AbortController().signal,
    onProgress: (p: Progress | JSONValue) => { void p; },
  };
  const users = await api.invoke<{ name: string }[]>('get_users', { department: 'IT' }, call);
  const first: string | undefined = users[0]?.name;
  const any: JSONValue = await api.invoke('ping');
  await api.invoke('ping', null);
  // @ts-expect-error params must be an object
  await api.invoke('ping', [1]);

  const sopts: StreamOptions = { credit: 4, timeoutMs: 1000 };
  const s: RpcStream<number> = api.stream<number>('count', { n: 3 }, sopts);
  for await (const n of s) { const x: number = n; void x; }
  const meta: JSONValue = await s.result;
  const sid: string | null = s.id;

  await api.emit('log', { line: 'x' });
  const methods: MethodInfo[] = await api.discover({ timeoutMs: 100 });
  const schema: JSONObject | null = methods[0]?.schema ?? null;
  api.cancel('c-1');

  const unregister: () => void = api.register('page.add', (params: JSONObject, ctx: HandlerContext) => {
    ctx.progress({ message: 'half', current: 1, total: 2 });
    const aborted: boolean = ctx.signal.aborted;
    const peer: string = ctx.peer;
    void aborted; void peer;
    return (params.a as number) + 1;
  });
  api.register('page.async', async () => ({ ok: true }));
  api.register('page.void', () => {});
  api.register('page.items', async function* () { yield 1; yield 'two'; }, { stream: true });
  // @ts-expect-error a stream handler must return an async iterable
  api.register('page.bad', () => 1, { stream: true });
  unregister();

  const off = api.on('windowFocus', (ev: CustomEvent) => { void ev.detail; });
  off();
  api.off('windowFocus', () => {});
  api.dispose();

  try { checkJson({ a: 1 }); checkJson([1], 8); } catch (e) {
    if (e instanceof RpcError) {
      const c: RpcErrorCode = e.code;
      const n: 'RpcError' = e.name;
      const d: JSONValue | undefined = e.details;
      void c; void n; void d;
    }
  }
  const err = new RpcError('TIMEOUT', 'late', { after: 1 });
  const custom = new RpcError('APP_SPECIFIC');
  const m: JSONObject = validateMessage({}, api.limits);
  void [event, version, ids, timeout, frozen, session, first, any, meta, sid, schema, err, custom, m];
}
void main;

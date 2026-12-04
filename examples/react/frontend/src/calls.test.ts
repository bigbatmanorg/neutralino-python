// Run with: node --test src/calls.test.ts   (Node >= 22.18 strips the types itself)
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { CallLog, MutationController, QueryController, createCalls, redact } from './calls.ts';
import type { Params, Transport } from './calls.ts';

class Rpc extends Error {
  code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void;
  let reject!: (e: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function transportWith(streamFn: (signal?: AbortSignal) => AsyncIterable<unknown>): Transport {
  return {
    invoke: () => Promise.resolve(undefined as never),
    stream: <T>(_m: string, _p?: Params, o?: { signal?: AbortSignal }) => streamFn(o?.signal) as AsyncIterable<T>,
  };
}

async function drain(it: AsyncIterable<unknown>, take = Infinity): Promise<void> {
  let n = 0;
  try {
    for await (const _ of it) if (++n >= take) break;
  } catch {
    /* the log is what is under test */
  }
}

// ---- 1. stream log status -----------------------------------------------------------------
test('stream log: a finished stream is recorded ok, not left running or cancelled', async () => {
  const log = new CallLog();
  const t = transportWith(async function* () {
    yield 1;
    yield 2;
  });
  await drain(createCalls(t, log).stream('s'));
  const rec = log.getSnapshot()[0]!;
  assert.equal(rec.status, 'ok');
  assert.equal(rec.items, 2);
  assert.equal(typeof rec.ms, 'number');
});

test('stream log: a failing stream is recorded as error with its code', async () => {
  const log = new CallLog();
  const t = transportWith(async function* () {
    yield 1;
    throw new Rpc('INTERNAL_ERROR', 'boom');
  });
  await drain(createCalls(t, log).stream('s'));
  const rec = log.getSnapshot()[0]!;
  assert.equal(rec.status, 'error');
  assert.equal(rec.code, 'INTERNAL_ERROR');
  assert.match(rec.error ?? '', /boom/);
});

test('stream log: a consumer that stops early, or an abort, is recorded cancelled', async () => {
  const log = new CallLog();
  const t = transportWith(async function* () {
    for (let i = 0; ; i++) yield i;
  });
  const calls = createCalls(t, log);
  await drain(calls.stream('early'), 3);
  const ctrl = new AbortController();
  const it = calls.stream('aborted', {}, { signal: ctrl.signal });
  for await (const _ of it) {
    ctrl.abort();
  }
  const [early, aborted] = log.getSnapshot();
  assert.equal(early!.status, 'cancelled');
  assert.equal(early!.items, 3);
  assert.equal(aborted!.status, 'cancelled');
  assert.ok(log.getSnapshot().every((r) => r.status !== 'pending'));
});

// ---- 2. concurrent mutations --------------------------------------------------------------
test('mutation: loading stays true until the last overlapping run settles', async () => {
  const a = deferred<string>();
  const b = deferred<string>();
  const pending = [a, b];
  const m = new MutationController<[], string>(() => pending.shift()!.promise);
  const runA = m.run();
  const runB = m.run();
  assert.equal(m.getSnapshot().loading, true);
  b.resolve('b');
  await runB;
  assert.equal(m.getSnapshot().loading, true, 'run A is still going');
  a.resolve('a');
  await runA;
  assert.equal(m.getSnapshot().loading, false);
});

test('mutation: each run rejects with its own error and an old failure does not mask a newer success', async () => {
  const a = deferred<string>();
  const b = deferred<string>();
  const pending = [a, b];
  const m = new MutationController<[], string>(() => pending.shift()!.promise);
  const runA = m.run();
  const runB = m.run();
  const errA = assert.rejects(runA, /from a/);
  b.resolve('ok');
  assert.equal(await runB, 'ok');
  a.reject(new Error('from a'));
  await errA;
  assert.equal(m.getSnapshot().error, null, 'the older failure must not replace the newest run\'s clean state');
  assert.equal(m.getSnapshot().loading, false);
});

test('mutation: the newest run failing shows its error; the next run clears it', async () => {
  let fail = true;
  const m = new MutationController<[], void>(() => (fail ? Promise.reject(new Error('nope')) : Promise.resolve()));
  await assert.rejects(m.run(), /nope/);
  assert.match(String((m.getSnapshot().error as Error).message), /nope/);
  fail = false;
  await m.run();
  assert.equal(m.getSnapshot().error, null);
});

// ---- 3. query cancellation and stale responses --------------------------------------------
test('query: a refetch aborts the previous request and a stale response never overwrites newer data', async () => {
  const requests: { signal: AbortSignal; d: ReturnType<typeof deferred<string>> }[] = [];
  const q = new QueryController<string>((signal) => {
    const d = deferred<string>();
    requests.push({ signal, d });
    return d.promise;
  });
  const first = q.refetch();
  const second = q.refetch();
  assert.equal(requests[0]!.signal.aborted, true, 'the first request got aborted');
  assert.equal(requests[1]!.signal.aborted, false);
  requests[1]!.d.resolve('new');
  await second;
  requests[0]!.d.resolve('old'); // arrives late
  await first;
  assert.equal(q.getSnapshot().data, 'new');
  assert.equal(q.getSnapshot().loading, false);
});

test('query: a stale failure does not set the error, and dispose aborts and discards', async () => {
  const requests: { signal: AbortSignal; d: ReturnType<typeof deferred<string>> }[] = [];
  const q = new QueryController<string>((signal) => {
    const d = deferred<string>();
    requests.push({ signal, d });
    return d.promise;
  });
  const first = q.refetch();
  const second = q.refetch();
  requests[0]!.d.reject(new Rpc('CANCELLED', 'aborted'));
  await first;
  assert.equal(q.getSnapshot().error, null);
  q.dispose();
  assert.equal(requests[1]!.signal.aborted, true, 'unmount aborts the in-flight request');
  requests[1]!.d.resolve('late');
  await second;
  assert.equal(q.getSnapshot().data, undefined, 'nothing is stored after dispose');
});

// ---- 4. bounded and redacted log ----------------------------------------------------------
test('call log: keeps at most maxEntries, newest last', () => {
  const log = new CallLog(5);
  for (let i = 0; i < 12; i++) log.finish(log.begin(`m${i}`, {}, 'call'), 'ok');
  const methods = log.getSnapshot().map((r) => r.method);
  assert.deepEqual(methods, ['m7', 'm8', 'm9', 'm10', 'm11']);
});

test('call log: params, results and errors are truncated', async () => {
  const log = new CallLog();
  const big = 'x'.repeat(5000);
  const t: Transport = {
    invoke: () => Promise.resolve(big as never),
    stream: () => (async function* () {})(),
  };
  const calls = createCalls(t, log);
  await calls.call('big', { blob: big });
  const failing = createCalls({ ...t, invoke: () => Promise.reject(new Rpc('E', big)) }, log);
  await failing.call('bad').catch(() => undefined);
  const [ok, bad] = log.getSnapshot();
  for (const text of [ok!.params, ok!.result!, bad!.error!]) assert.ok(text.length <= 520, `${text.length} chars`);
  assert.ok(ok!.result!.endsWith('…'));
});

test('call log: secret-looking keys are masked at any depth', async () => {
  const log = new CallLog();
  const t: Transport = {
    invoke: () => Promise.resolve({ token: 'tok-123', user: 'ada', nested: { Authorization: 'Bearer abc' } } as never),
    stream: () => (async function* () {})(),
  };
  await createCalls(t, log).call('login', { password: 'hunter2', api_key: 'k', name: 'ada', deep: [{ secret: 's' }] });
  const rec = log.getSnapshot()[0]!;
  const all = `${rec.params} ${rec.result}`;
  for (const leaked of ['hunter2', 'tok-123', 'Bearer abc', '"k"', '"s"']) assert.ok(!all.includes(leaked), `leaked ${leaked}`);
  assert.match(rec.params, /"name":"ada"/);
  assert.match(rec.result!, /"user":"ada"/);
  assert.equal(redact({ a: 1 }), '{"a":1}');
});

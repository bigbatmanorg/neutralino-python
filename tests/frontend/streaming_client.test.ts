// Page side of the streaming text wire v1 (renderer/src/editors/streaming/client.ts)
// against a mocked PythonBackend and a manual animation frame.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  TextStreamClient,
  codePoints,
  dropCodePoints,
  type Frame,
  type TextStreamOptions,
} from '../../renderer/src/editors/streaming/client.ts';

const tick = () => new Promise((r) => setImmediate(r));
async function until(cond: () => boolean, what: string, ms = 2000) {
  const end = Date.now() + ms;
  while (!cond()) {
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await tick();
  }
}

type Params = Record<string, string | number>;

/** Mocked backend: stream `idx` yields items[idx], then ends or throws endWith[idx]. */
class Backend {
  streams: { name: string; params: Params; options: unknown }[] = [];
  items: unknown[][] = [];
  endWith: (unknown | null)[] = [];
  stream(name: string, params: Params, options: unknown) {
    const idx = this.streams.length;
    this.streams.push({ name, params, options });
    const items = this.items[idx] ?? [];
    const end = this.endWith[idx] ?? null;
    return {
      async *[Symbol.asyncIterator]() {
        for (const it of items) yield it;
        if (end) throw end;
      },
    };
  }
}

const rpcError = (code: string) => Object.assign(new Error(code), { code });

/** A client whose frames run only when the test calls `frames.run()`. */
function make(be: Backend, extra: Partial<TextStreamOptions> = {}) {
  const applied: Frame[] = [];
  const states: string[] = [];
  const frames = {
    queued: [] as (() => void)[],
    run() {
      const q = this.queued;
      this.queued = [];
      for (const f of q) f();
    },
  };
  const timers: { fn: () => void; ms: number }[] = [];
  const client = new TextStreamClient({
    id: 'n5',
    backend: be,
    generation: () => 4,
    apply: (f) => applied.push(structuredClone(f)),
    onState: (s) => states.push(s),
    requestFrame: (fn) => {
      frames.queued.push(fn);
      return fn;
    },
    cancelFrame: (h) => {
      frames.queued = frames.queued.filter((f) => f !== h);
    },
    setTimer: (fn, ms) => {
      const t = { fn, ms };
      timers.push(t);
      return t;
    },
    clearTimer: (t) => {
      const i = timers.indexOf(t as never);
      if (i >= 0) timers.splice(i, 1);
    },
    ...extra,
  });
  return { client, applied, states, frames, timers };
}

/** What the view shows after applying the frames in order. */
function shown(frames: Frame[]) {
  let text = '';
  let finish = null;
  for (const f of frames) {
    if (f.reset) {
      text = '';
      finish = null;
    }
    text += f.text;
    if (f.finish) finish = f.finish;
  }
  return { text, finish };
}

test('code point helpers count and drop like Python str', () => {
  assert.equal(codePoints('a😀b'), 3);
  assert.equal(codePoints('👍🏽'), 2);
  assert.equal(codePoints(''), 0);
  assert.equal(dropCodePoints('a😀b', 2), 'b');
  assert.equal(dropCodePoints('😀😀x', 1), '😀x');
  assert.equal(dropCodePoints('ab', 5), '');
});

test('a fresh page reads epoch 0 from 0; items of one frame are applied once, in order', async () => {
  const be = new Backend();
  be.items[0] = [{ o: 0, n: 6, t: 'hello ' }, { hb: true }, { o: 6, n: 6, t: 'world😀' }];
  const { client, applied, frames, states } = make(be);
  client.start();
  await until(() => client.state === 'closed' && states.includes('open'), 'stream end');
  assert.equal(be.streams[0].name, 'ui_internal.text_stream');
  assert.deepEqual(be.streams[0].params, { generation: 4, id: 'n5', epoch: 0, from: 0 });
  assert.equal(applied.length, 0, 'nothing is applied before the animation frame');
  assert.equal(frames.queued.length, 1, 'one frame requested for several items');
  frames.run();
  assert.deepEqual(applied, [{ reset: false, text: 'hello world😀', finish: null }]);
  assert.equal(client.end, 12, 'end offset counts code points');
  assert.deepEqual(states, ['connecting', 'open', 'closed']);
});

test('reset drops pending text of the old epoch and reads the new epoch from 0', async () => {
  const be = new Backend();
  be.items[0] = [{ o: 0, n: 3, t: 'old' }, { reset: true, epoch: 2 }, { o: 0, n: 3, t: 'new' }];
  const { client, applied, frames } = make(be);
  client.start();
  await until(() => client.state === 'closed', 'stream end');
  frames.run();
  assert.deepEqual(applied, [{ reset: true, text: 'new', finish: null }]);
  assert.equal(client.epoch, 2);
  assert.equal(client.end, 3);
});

test('a reset after a shown frame clears the view; the new text follows', async () => {
  const be = new Backend();
  be.items[0] = [{ o: 0, n: 5, t: 'first' }];
  be.endWith[0] = rpcError('DISCONNECTED');
  be.items[1] = [{ reset: true, epoch: 1 }, { o: 0, n: 6, t: 'second' }];
  const { client, applied, frames, timers } = make(be);
  client.start();
  await until(() => timers.length === 1, 'retry timer');
  frames.run();
  timers.shift()!.fn();
  await until(() => be.streams.length === 2 && client.state === 'closed', 'second stream');
  frames.run();
  assert.deepEqual(be.streams[1].params, { generation: 4, id: 'n5', epoch: 0, from: 5 });
  assert.deepEqual(shown(applied), { text: 'second', finish: null });
  assert.equal(client.epoch, 1);
});

test('reconnect resumes at the last end offset with the known epoch; overlap is not shown twice', async () => {
  const be = new Backend();
  be.items[0] = [{ reset: true, epoch: 3 }, { o: 0, n: 4, t: 'ab😀c' }];
  be.endWith[0] = rpcError('DISCONNECTED');
  // Python resends from an earlier offset: only the part after `end` is new
  be.items[1] = [{ o: 2, n: 4, t: '😀cde' }, { o: 6, n: 1, t: 'f' }];
  be.endWith[1] = rpcError('TIMEOUT');
  be.items[2] = [{ finish: { status: 'finished', message: '' } }];
  const { client, applied, frames, timers, states } = make(be);
  client.start();
  await until(() => timers.length === 1, 'first retry');
  assert.equal(timers[0].ms, 250, 'a lost connection waits the first back-off step');
  timers.shift()!.fn();
  await until(() => timers.length === 1, 'second retry');
  assert.equal(timers[0].ms, 0, 'an idle timeout reopens at once');
  timers.shift()!.fn();
  await until(() => client.state === 'ended', 'finish');
  frames.run();
  assert.deepEqual(be.streams.map((s) => s.params), [
    { generation: 4, id: 'n5', epoch: 0, from: 0 },
    { generation: 4, id: 'n5', epoch: 3, from: 4 },
    { generation: 4, id: 'n5', epoch: 3, from: 7 },
  ]);
  assert.deepEqual(shown(applied), { text: 'ab😀cdef', finish: { status: 'finished', message: '' } });
  assert.ok(states.includes('retrying'));
  client.start();
  assert.equal(be.streams.length, 3, 'a finished stream is not reopened');
});

test('finish flushes the pending text in the same frame before the final state', async () => {
  const be = new Backend();
  be.items[0] = [{ o: 0, n: 2, t: 'ab' }, { o: 2, n: 1, t: 'c' }, { finish: { status: 'failed', message: 'limit of 3 characters reached' } }];
  const { client, applied, frames } = make(be);
  client.start();
  await until(() => client.state === 'ended', 'finish');
  frames.run();
  assert.deepEqual(applied, [{ reset: false, text: 'abc', finish: { status: 'failed', message: 'limit of 3 characters reached' } }]);
  assert.deepEqual(client.finish, { status: 'failed', message: 'limit of 3 characters reached' });
});

test('refusals and malformed items fail without retry', async () => {
  for (const [items, end] of [
    [[], rpcError('INVALID_PARAMS')],
    [[{ o: 5, n: 1, t: 'x' }], null], // an offset after the end: a gap would lose text
    [[{ what: 1 }], null],
    [[{ o: 0, n: 1 }], null],
    [[{ reset: true }], null],
  ] as [unknown[], unknown][]) {
    const be = new Backend();
    be.items[0] = items;
    be.endWith[0] = end;
    const { client, timers } = make(be);
    const err = console.error;
    console.error = () => {};
    try {
      client.start();
      await until(() => client.state === 'failed', `failed for ${JSON.stringify(items)}`);
    } finally {
      console.error = err;
    }
    assert.equal(timers.length, 0, 'no retry');
  }
});

test('dispose stops the stream and drops the pending frame', async () => {
  const be = new Backend();
  be.items[0] = [{ o: 0, n: 1, t: 'x' }];
  be.endWith[0] = rpcError('DISCONNECTED');
  const { client, applied, frames, timers } = make(be);
  client.start();
  await until(() => timers.length === 1, 'retry timer');
  client.dispose();
  assert.equal(timers.length, 0, 'retry timer cleared');
  assert.equal(frames.queued.length, 0, 'frame cancelled');
  frames.run();
  assert.deepEqual(applied, []);
  assert.equal(client.state, 'closed');
});

// Page side of the terminal wire format v1 (renderer/src/editors/terminal/link.ts)
// against a fake xterm and a mocked PythonBackend.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { TerminalLink, blockClipboardOsc, gapMarker, type TermLike } from '../../renderer/src/editors/terminal/link.ts';
import { runCommand, type CommandTarget } from '../../renderer/src/editors/terminal/commands.ts';

const b64 = (s: string) => Buffer.from(s, 'utf8').toString('base64');
const text = (d: Uint8Array | string) => (typeof d === 'string' ? d : Buffer.from(d).toString('utf8'));
const tick = () => new Promise((r) => setImmediate(r));
async function until(cond: () => boolean, what: string, ms = 2000) {
  const end = Date.now() + ms;
  while (!cond()) {
    if (Date.now() > end) throw new Error(`timed out waiting for ${what}`);
    await tick();
  }
}

/** xterm stand-in: the write callback fires only when the test releases it. */
class SlowTerm implements TermLike {
  out: string[] = [];
  pending: (() => void)[] = [];
  resets = 0;
  write(data: Uint8Array | string, cb?: () => void) {
    this.out.push(text(data));
    this.pending.push(() => cb?.());
  }
  release() {
    const p = this.pending.shift();
    assert.ok(p, 'no write pending');
    p();
  }
  reset() {
    this.resets++;
  }
}

class FastTerm extends SlowTerm {
  override write(data: Uint8Array | string, cb?: () => void) {
    this.out.push(text(data));
    queueMicrotask(() => cb?.());
  }
}

interface Call { name: string; params: Record<string, string | number> }

/** A stream the test feeds item by item while the link is consuming it. */
class Channel {
  queue: unknown[] = [];
  ended = false;
  wake: (() => void) | null = null;
  push(...items: unknown[]) {
    this.queue.push(...items);
    this.wake?.();
  }
  end() {
    this.ended = true;
    this.wake?.();
  }
  iterable(rec: { pulls: number }) {
    const ch = this;
    return {
      async *[Symbol.asyncIterator]() {
        while (true) {
          rec.pulls++;
          while (!ch.queue.length && !ch.ended) await new Promise<void>((r) => (ch.wake = r));
          if (!ch.queue.length) return;
          yield ch.queue.shift();
        }
      },
    };
  }
}

/** Mocked backend: a stream whose items are handed out on demand and a log of invokes. */
class Backend {
  calls: Call[] = [];
  streams: { params: Record<string, string | number>; pulls: number; options: unknown }[] = [];
  items: unknown[][] = [];
  endWith: (unknown | null)[] = [];
  channels: (Channel | undefined)[] = [];
  invokeDelay = 0;
  failInvoke = new Set<string>();
  stream(name: string, params: Record<string, string | number>, options: unknown) {
    assert.equal(name, 'ui_internal.terminal_stream');
    const idx = this.streams.length;
    const rec = { params, pulls: 0, options };
    this.streams.push(rec);
    const ch = this.channels[idx];
    if (ch) return ch.iterable(rec);
    const items = this.items[idx] ?? [];
    const end = this.endWith[idx] ?? null;
    return {
      async *[Symbol.asyncIterator]() {
        for (const it of items) {
          rec.pulls++;
          yield it;
        }
        rec.pulls++;
        if (end) throw end;
      },
    };
  }
  async invoke(name: string, params: Record<string, string | number>) {
    this.calls.push({ name, params });
    if (this.invokeDelay) await new Promise((r) => setTimeout(r, this.invokeDelay));
    if (this.failInvoke.has(name)) throw Object.assign(new Error('lost'), { code: 'DISCONNECTED' });
    return null;
  }
  of(name: string) {
    return this.calls.filter((c) => c.name === `ui_internal.${name}`).map((c) => c.params);
  }
}

function make(term: TermLike, backend: Backend, extra: Partial<ConstructorParameters<typeof TerminalLink>[0]> = {}) {
  return new TerminalLink({ id: 'n7', term, backend, generation: () => 3, ackIdleMs: 5, resizeMs: 20, ...extra });
}

test('the next item is pulled only after the write callback; acks follow it', async () => {
  const term = new SlowTerm();
  const be = new Backend();
  be.items[0] = [{ o: 0, b: b64('hello ') }, { o: 6, b: b64('world') }];
  const link = make(term, be, { ackBytes: 1 });
  link.start();
  await until(() => term.pending.length === 1, 'first write');
  for (let i = 0; i < 20; i++) await tick();
  assert.equal(be.streams[0].pulls, 1, 'second item requested before the write callback');
  assert.deepEqual(be.of('terminal_ack'), [], 'ack before the write callback');
  assert.deepEqual(be.streams[0].params, { generation: 3, id: 'n7', epoch: 0, from: 0 });
  term.release();
  await until(() => term.pending.length === 1, 'second write');
  assert.equal(be.streams[0].pulls, 2);
  assert.deepEqual(be.of('terminal_ack'), [{ generation: 3, id: 'n7', epoch: 0, offset: 6 }]);
  term.release();
  await until(() => link.state === 'closed', 'stream end');
  assert.deepEqual(be.of('terminal_ack').map((a) => a.offset), [6, 11]);
  assert.equal(term.out.join(''), 'hello world');
  link.dispose();
});

test('acks are batched to 64 KiB and flushed when the stream goes idle', async () => {
  const term = new FastTerm();
  const be = new Backend();
  const chunk = 'x'.repeat(16 * 1024);
  be.items[0] = Array.from({ length: 6 }, (_, i) => ({ o: i * chunk.length, b: b64(chunk) }));
  const link = make(term, be, { ackIdleMs: 50 });
  link.start();
  await until(() => be.of('terminal_ack').length === 2, 'idle ack');
  assert.deepEqual(be.of('terminal_ack').map((a) => a.offset), [65536, 98304]);
  link.dispose();
});

test('a gap item writes a visible marker and moves the offset', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ gap: { from: 0, to: 5000 } }, { o: 5000, b: b64('tail') }];
  const link = make(term, be, { ackBytes: 1 });
  link.start();
  await until(() => link.state === 'closed', 'stream end');
  assert.equal(term.out[0], gapMarker(0, 5000));
  assert.match(term.out[0], /\[… 5000 bytes not available …\]/);
  assert.equal(term.out[1], 'tail');
  assert.equal(link.consumed, 5004);
  link.dispose();
});

test('reset items reset xterm once per epoch; heartbeats are pulled past without effect', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ hb: true }, { o: 0, b: b64('a') }, { reset: true, epoch: 1 }, { hb: true }, { o: 1, b: b64('b') }];
  const link = make(term, be, { ackBytes: 1 });
  link.start();
  await until(() => link.state === 'closed', 'stream end');
  assert.equal(term.resets, 1);
  assert.equal(link.epoch, 1);
  link.resetTo(1); // the reset command for the same epoch is a no-op
  assert.equal(term.resets, 1);
  assert.deepEqual(term.out, ['a', 'b']);
  assert.deepEqual(be.of('terminal_ack').map((a) => [a.epoch, a.offset]), [[0, 1], [1, 2]]);
  link.dispose();
});

test('exit stops the stream; a reset to a newer epoch clears the exit and reopens', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ o: 0, b: b64('bye') }, { exit: { reason: 'exited', returncode: 2 } }, { o: 3, b: b64('never') }];
  be.items[1] = [{ reset: true, epoch: 1 }, { o: 3, b: b64('again') }];
  const exits: unknown[] = [];
  const link = make(term, be, { onExit: (x) => exits.push(x) });
  link.start();
  await until(() => link.state === 'exited', 'exit');
  assert.deepEqual(exits, [{ reason: 'exited', returncode: 2 }]);
  assert.deepEqual(term.out, ['bye']);
  link.start(); // no reopen after exit
  assert.equal(be.streams.length, 1);
  link.resetTo(0); // not newer: still exited
  assert.equal(link.exit !== null && be.streams.length === 1, true);
  link.resetTo(1); // Python's reset(): no stream is running, so reset now and reopen
  assert.equal(term.resets, 1);
  assert.equal(link.exit, null);
  assert.deepEqual(exits.at(-1), null, 'the exit mark is cleared');
  await until(() => be.streams.length === 2 && link.state === 'closed', 'reopen after reset');
  assert.deepEqual(be.streams[1].params, { generation: 3, id: 'n7', epoch: 1, from: 3 });
  assert.equal(term.resets, 1, 'the stream reset item for the same epoch is not applied twice');
  assert.deepEqual(term.out, ['bye', 'again']);
  link.dispose();
});

test('a reset command during a stream drops queued pre-reset items until the stream reset item', async () => {
  const term = new SlowTerm();
  const be = new Backend();
  const ch = new Channel();
  be.channels[0] = ch;
  const link = make(term, be, { ackBytes: 1 });
  link.start();
  ch.push({ o: 0, b: b64('A') }, { o: 1, b: b64('B') }, { gap: { from: 2, to: 10 } }, { exit: { reason: 'exited', returncode: 0 } });
  await until(() => term.pending.length === 1, 'first write');
  link.resetTo(1); // the custom reset command arrives while A is being written
  assert.equal(term.resets, 0, 'xterm is reset by the stream item, not the command, while a stream runs');
  term.release();
  ch.push({ reset: true, epoch: 1 }, { o: 10, b: b64('C') });
  await until(() => term.pending.length === 1 && term.out.length === 2, 'post-reset write');
  assert.equal(term.resets, 1);
  assert.deepEqual(term.out, ['A', 'C'], 'stale B, the gap marker and the stale exit were dropped');
  assert.equal(link.exit, null);
  term.release();
  ch.end();
  await until(() => link.state === 'closed', 'stream end');
  assert.equal(link.consumed, 11);
  assert.equal(link.epoch, 1);
  link.dispose();
});

test('a reset command whose stream ends before its reset item is applied locally', async () => {
  const term = new FastTerm();
  const be = new Backend();
  const ch = new Channel();
  be.channels[0] = ch;
  const link = make(term, be);
  link.start();
  ch.push({ o: 0, b: b64('A') });
  await until(() => term.out.length === 1, 'first write');
  link.resetTo(1);
  ch.push({ o: 1, b: b64('B') });
  ch.end();
  await until(() => link.state === 'closed', 'stream end');
  assert.deepEqual(term.out, ['A']);
  assert.equal(term.resets, 1);
  assert.equal(link.epoch, 1);
  assert.equal(link.pendingEpoch, null);
  link.dispose();
});

test('the epoch never goes backwards', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ reset: true, epoch: 2 }, { reset: true, epoch: 1 }, { o: 0, b: b64('x') }];
  const link = make(term, be);
  link.start();
  await until(() => link.state === 'closed', 'stream end');
  assert.equal(link.epoch, 2);
  assert.equal(term.resets, 1);
  link.resetTo(1);
  link.resetTo(2);
  assert.equal(link.epoch, 2);
  assert.equal(term.resets, 1);
  assert.deepEqual(term.out, ['x']);
  link.dispose();
});

test('a gap before any byte of a reset epoch writes no marker; on a fresh page it does', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ o: 0, b: b64('old') }, { reset: true, epoch: 1 }, { gap: { from: 3, to: 900 } }, { o: 900, b: b64('new') }, { gap: { from: 903, to: 950 } }];
  const link = make(term, be, { ackBytes: 1 });
  link.start();
  await until(() => link.state === 'closed', 'stream end');
  assert.deepEqual(term.out, ['old', 'new', gapMarker(903, 950)]);
  assert.equal(link.consumed, 950);
  link.dispose();
});

test('reconnect after a gap resumes after the gap', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ gap: { from: 0, to: 100 } }];
  be.endWith[0] = Object.assign(new Error('stream idle timeout'), { code: 'TIMEOUT' });
  be.items[1] = [{ o: 100, b: b64('z') }];
  const link = make(term, be);
  link.start();
  await until(() => be.streams.length === 2 && link.state === 'closed', 'reopen');
  assert.deepEqual(be.streams[1].params, { generation: 3, id: 'n7', epoch: 0, from: 100 });
  assert.deepEqual(term.out, [gapMarker(0, 100), 'z']);
  link.dispose();
});

test('reconnect after a reset resumes in the new epoch', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ o: 0, b: b64('ab') }, { reset: true, epoch: 1 }, { o: 2, b: b64('c') }];
  be.endWith[0] = Object.assign(new Error('lost'), { code: 'DISCONNECTED' });
  be.items[1] = [{ o: 3, b: b64('d') }];
  const link = make(term, be, { retryMs: [1, 2] });
  link.start();
  await until(() => be.streams.length === 2 && link.state === 'closed', 'reopen');
  assert.deepEqual(be.streams[1].params, { generation: 3, id: 'n7', epoch: 1, from: 3 });
  assert.deepEqual(term.out, ['ab', 'c', 'd']);
  assert.equal(term.resets, 1);
  link.dispose();
});

test('a failed resize is sent again for the same size', async () => {
  const be = new Backend();
  be.failInvoke.add('ui_internal.terminal_resize');
  const errors: unknown[] = [];
  const orig = console.error;
  console.error = (...a: unknown[]) => errors.push(a);
  try {
    const link = make(new FastTerm(), be);
    link.resize(80, 24);
    await until(() => errors.length === 1, 'failed resize');
    be.failInvoke.clear();
    link.resize(80, 24);
    await until(() => be.of('terminal_resize').length === 2, 'retried resize');
    link.resize(80, 24);
    await new Promise((r) => setTimeout(r, 60));
    assert.equal(be.of('terminal_resize').length, 2, 'a delivered size is not sent again');
    link.dispose();
  } finally {
    console.error = orig;
  }
});

function target() {
  const log: unknown[] = [];
  const t: CommandTarget = {
    term: {
      clear: () => log.push('clear'),
      reset: () => log.push('reset'),
      focus: () => log.push('focus'),
      getSelection: () => 'sel text',
    },
    search: {
      findNext: (text, opts) => (log.push(['find', text, opts]), text === 'hit'),
      clearDecorations: () => log.push('clearDecorations'),
    },
    link: { resetTo: (n) => log.push(['resetTo', n]) },
    clipboard: { writeText: async (s) => void log.push(['clipboard', s]) },
  };
  return { t, log };
}

test('page commands dispatch to xterm, the search addon, the link and the clipboard', async () => {
  const { t, log } = target();
  assert.equal(await runCommand('clear', null, t), true);
  assert.equal(await runCommand('reset', { epoch: 4 }, t), true);
  assert.equal(await runCommand('reset', null, t), true);
  assert.equal(await runCommand('search', 'hit', t), true);
  assert.equal(await runCommand('search', { text: 'miss', case_sensitive: true, regex: false, whole_word: true }, t), false);
  assert.equal(await runCommand('search', '', t), false);
  assert.equal(await runCommand('focus', null, t), true);
  assert.equal(await runCommand('copy_selection', null, t), 'sel text');
  await assert.rejects(runCommand('paste', 'x', t), /Terminal has no command paste/);
  assert.deepEqual(log, [
    'clear',
    ['resetTo', 4],
    'reset',
    ['find', 'hit', { caseSensitive: false, regex: false, wholeWord: false }],
    ['find', 'miss', { caseSensitive: true, regex: false, wholeWord: true }],
    'clearDecorations',
    'focus',
    ['clipboard', 'sel text'],
  ]);
});

test('copy_selection returns the text even when the clipboard refuses, and nothing when empty', async () => {
  const { t } = target();
  const errors: unknown[] = [];
  const orig = console.error;
  console.error = (...a: unknown[]) => errors.push(a);
  try {
    t.clipboard = { writeText: async () => { throw new Error('denied'); } };
    assert.equal(await runCommand('copy_selection', null, t), 'sel text');
    t.term.getSelection = () => '';
    assert.equal(await runCommand('copy_selection', null, t), '');
  } finally {
    console.error = orig;
  }
  assert.equal(errors.length, 1);
});

test('a failed stream is reopened from the last acked offset', async () => {
  const term = new FastTerm();
  const be = new Backend();
  be.items[0] = [{ o: 0, b: b64('abc') }];
  be.endWith[0] = Object.assign(new Error('stream idle timeout'), { code: 'TIMEOUT' });
  be.items[1] = [{ o: 3, b: b64('def') }];
  const link = make(term, be);
  link.start();
  await until(() => be.streams.length === 2 && link.state === 'closed', 'reopen');
  assert.deepEqual(be.streams[1].params, { generation: 3, id: 'n7', epoch: 0, from: 3 });
  assert.equal(term.out.join(''), 'abcdef');
  link.dispose();
});

test('a refused stream is not retried', async () => {
  const be = new Backend();
  be.endWith[0] = Object.assign(new Error('no such method'), { code: 'METHOD_NOT_FOUND' });
  const errors: unknown[] = [];
  const orig = console.error;
  console.error = (...a: unknown[]) => errors.push(a);
  try {
    const link = make(new FastTerm(), be);
    link.start();
    await until(() => link.state === 'failed', 'failed');
    await new Promise((r) => setTimeout(r, 300));
    assert.equal(be.streams.length, 1);
    link.dispose();
  } finally {
    console.error = orig;
  }
  assert.equal(errors.length, 1);
});

test('input is sent in order, coalesced while a call is in flight, and blocked when read-only', async () => {
  const be = new Backend();
  be.invokeDelay = 20;
  const link = make(new FastTerm(), be);
  link.input('l');
  link.input('s');
  link.input('\r');
  await until(() => be.of('terminal_input').length === 2, 'inputs');
  await new Promise((r) => setTimeout(r, 40));
  assert.deepEqual(be.of('terminal_input'), [
    { generation: 3, id: 'n7', data: 'l' },
    { generation: 3, id: 'n7', data: 's\r' },
  ]);
  link.readOnly = true;
  link.input('rm -rf\r');
  await new Promise((r) => setTimeout(r, 40));
  assert.equal(be.of('terminal_input').length, 2);
  link.dispose();
});

test('resize is trailing-coalesced, clamped and sent only on change', async () => {
  const be = new Backend();
  const link = make(new FastTerm(), be);
  link.resize(80, 24);
  link.resize(100, 30);
  link.resize(120, 40);
  await until(() => be.of('terminal_resize').length === 1, 'resize');
  link.resize(120, 40);
  await new Promise((r) => setTimeout(r, 60));
  link.resize(5000, 0);
  await until(() => be.of('terminal_resize').length === 2, 'second resize');
  assert.deepEqual(be.of('terminal_resize'), [
    { generation: 3, id: 'n7', cols: 120, rows: 40 },
    { generation: 3, id: 'n7', cols: 1000, rows: 1 },
  ]);
  link.dispose();
});

test('OSC 52 is claimed by a handler that does nothing', () => {
  const handlers = new Map<number, (d: string) => boolean | Promise<boolean>>();
  const parser = {
    registerOscHandler(id: number, cb: (d: string) => boolean | Promise<boolean>) {
      handlers.set(id, cb);
      return { dispose: () => handlers.delete(id) };
    },
  };
  const d = blockClipboardOsc(parser);
  const h = handlers.get(52);
  assert.ok(h);
  // "c;?" asks to read the clipboard, "c;<b64>" to write it: both are swallowed
  assert.equal(h('c;?'), true);
  assert.equal(h(`c;${b64('secret')}`), true);
  d.dispose();
  assert.equal(handlers.size, 0);
});

// DesignerSession (designer/src/session.ts): a RenderHost with no backend.
// Design mode drops what adapters send; simulate mode logs deterministically.
// Also: no module of designer/src except rpc.ts imports the bridge.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Store, type WireNode } from '../../renderer/src/runtime/store.ts';
import { DesignerSession } from '../../designer/src/session.ts';
import { SimLog } from '../../designer/src/simlog.ts';

const wire: WireNode = {
  id: 'root',
  type: 'Page',
  props: {},
  slots: {
    children: [
      {
        id: 'form',
        type: 'Form',
        props: {},
        slots: { children: [{ id: 'name', type: 'TextInput', props: { name: 'name', value: 'x' }, events: ['change'] }] },
      },
      { id: 'save', type: 'Button', props: { label: 'Save' }, events: ['click'] },
    ],
  },
};

function make() {
  const store = new Store();
  store.load(wire, '/', {});
  const s = new DesignerSession(store, () => {
    throw new Error('no DOM in this test');
  });
  return { store, s };
}

async function scenario(): Promise<string[]> {
  const { s } = make();
  s.mode = 'simulate';
  s.emit('save', 'click');
  s.edit('name', 'Ada', 'debounce', 300);
  s.report('root', 'environment', { width: 800 });
  const r = await s.submit('form', s.formDrafts('form'));
  assert.deepEqual(r, { ok: true, errors: {}, error: null });
  const q = await s.query('save', { offset: 20, limit: 10 });
  assert.deepEqual(q, { rows: [], total: 0, offset: 20 });
  return s.log.lines();
}

test('simulate mode logs every outgoing message, deterministically', async () => {
  const a = await scenario();
  const b = await scenario();
  assert.deepEqual(a, b, 'two runs give the same log');
  assert.deepEqual(a, [
    '1 event save click {}',
    '2 edit name change {"value":"Ada"}',
    '3 report root environment {"width":800}',
    '4 submit form submit {"name":"Ada"}',
    '5 query save query {"offset":20,"limit":10}',
  ]);
});

test('simulate edits update the local store (the canvas sees the value)', () => {
  const { s, store } = make();
  s.mode = 'simulate';
  s.edit('name', 'Bob', 'change', 0);
  assert.equal(store.get('name')!.props.value, 'Bob');
});

test('design mode drops events, edits, reports and submits', async () => {
  const { s, store } = make();
  s.emit('save', 'click');
  s.edit('name', 'Ada', 'change', 0);
  s.report('root', 'environment', {});
  const r = await s.submit('form', {});
  assert.equal(r.ok, false);
  assert.equal(s.log.entries.length, 0);
  assert.equal(store.get('name')!.props.value, 'x', 'no value change');
  assert.equal(s.droppedCount, 4);
});

test('an outside-click close from another canvas or the workbench is dropped', () => {
  const { s } = make();
  s.mode = 'simulate';
  s.outsidePointer = true;
  s.emit('save', 'close');
  s.emit('save', 'click');
  s.outsidePointer = false;
  s.emit('save', 'close');
  assert.deepEqual(s.log.lines(), ['1 event save click {}', '2 event save close {}']);
});

test('the host has no backend and is always ready', () => {
  const { s } = make();
  assert.equal(s.backend, null);
  assert.equal(s.status, 'ready');
  assert.equal(s.generation, 0);
});

test('the log is bounded and counts what it dropped', () => {
  const log = new SimLog(3);
  for (let i = 0; i < 5; i++) log.add('event', `n${i}`, 'click', {});
  assert.deepEqual(log.entries.map((e) => e.seq), [3, 4, 5]);
  assert.equal(log.dropped, 2);
});

test('only designer/src/rpc.ts imports the bridge', () => {
  const dir = fileURLToPath(new URL('../../designer/src', import.meta.url));
  const files: string[] = [];
  const walk = (d: string) => {
    for (const f of readdirSync(d)) {
      const p = join(d, f);
      if (statSync(p).isDirectory()) walk(p);
      else if (/\.(ts|tsx|mts|js|mjs)$/.test(f)) files.push(p);
    }
  };
  walk(dir);
  assert.ok(files.length >= 8, `scanned ${files.length} files`);
  const bridge = /(from\s*|import\s*\(\s*|import\s+)['"](@bridge|[^'"]*python-bridge(\.mjs)?)['"]|\bPythonBackend\b|\bNeutralino\.init\b/;
  const offenders = files.filter((f) => !f.endsWith(`${'/'}rpc.ts`) && bridge.test(readFileSync(f, 'utf8')));
  assert.deepEqual(offenders, []);
  assert.ok(bridge.test(readFileSync(join(dir, 'rpc.ts'), 'utf8')), 'rpc.ts is the bridge module');
});

// Designer optimistic edit + reconcile + CONFLICT reload (designer/src/sync.ts)
// and the local command semantics it relies on (designer/src/doc.ts).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { EditSync, type SyncEvent, type SyncRpc } from '../../designer/src/sync.ts';
import { applyLocal, insertTarget, moveTarget, outlineRows, freshId, paletteNode } from '../../designer/src/doc.ts';
import { designPolicy, previewOps, withContractEvents } from '../../designer/src/optimistic.ts';
import type { WireNode } from '../../renderer/src/runtime/store.ts';
import type { CatalogueEntry, Command, DesignDoc, DesignerState, EditResult } from '../../designer/src/types.ts';

const doc0 = (): DesignDoc => ({
  pages: [
    {
      id: 'main',
      route: '/',
      root: {
        id: 'root',
        type: 'Stack',
        props: { gap: 'md' },
        children: [
          { id: 'a', type: 'Text', props: { text: 'A' } },
          { id: 'b', type: 'Button', props: { label: 'B' } },
          { id: 'g', type: 'Group', props: {} },
        ],
      },
    },
  ],
});

const state = (revision: number, doc: DesignDoc, saved = 0): DesignerState => ({
  project: { root: '/p', name: 'p', project_id: 'x' },
  revision,
  saved_revision: saved,
  dirty: revision !== saved,
  doc,
  wires: { main: { id: 'root', type: 'Stack', props: {}, slots: {} } },
});

/** A fake Python: applies batches at the matching base, answers on demand. */
class FakePython implements SyncRpc {
  revision = 0;
  doc = doc0();
  calls: { base: number; commands: Command[] }[] = [];
  stateCalls = 0;
  gate: (() => void)[] = [];
  hold = false;
  failNext: { code: string; message: string } | null = null;
  async state() {
    this.stateCalls++;
    return state(this.revision, structuredClone(this.doc));
  }
  async edit(base: number, commands: Command[]): Promise<EditResult> {
    this.calls.push({ base, commands });
    if (this.hold) await new Promise<void>((r) => this.gate.push(r));
    if (this.failNext) {
      const e = Object.assign(new Error(this.failNext.message), { code: this.failNext.code });
      this.failNext = null;
      throw e;
    }
    if (base !== this.revision) throw Object.assign(new Error('stale'), { code: 'CONFLICT' });
    this.doc = applyLocal(this.doc, commands);
    this.revision++;
    return { revision: this.revision, doc: structuredClone(this.doc), wires: { main: { id: 'root', type: 'Stack', props: { rev: this.revision }, slots: {} } } };
  }
  release() {
    for (const r of this.gate.splice(0)) r();
  }
}

const ids = (d: DesignDoc | null) => (d ? outlineRows(d.pages[0].root).map((r) => r.id).join(',') : '');
const upd = (node: string, props: Record<string, string>): Command => ({ op: 'update_props', page: 'main', node, props });
const tick = () => new Promise((r) => setImmediate(r));

test('optimistic: the view changes before Python answers, then the answer reconciles', async () => {
  const py = new FakePython();
  py.hold = true;
  const sync = new EditSync(py);
  const events: SyncEvent['kind'][] = [];
  sync.subscribe((e) => events.push(e.kind));
  sync.load(await py.state());
  const done = sync.edit([upd('a', { text: 'Hello' })]);
  assert.equal((sync.view!.pages[0].root.children![0].props.text), 'Hello', 'applied locally at once');
  assert.equal(sync.confirmed!.revision, 0);
  assert.equal(sync.dirty, true);
  await tick();
  assert.deepEqual(py.calls.map((c) => c.base), [0]);
  py.release();
  assert.equal(await done, 'ok');
  assert.equal(sync.confirmed!.revision, 1);
  assert.deepEqual(sync.confirmed!.wires.main, { id: 'root', type: 'Stack', props: { rev: 1 }, slots: {} });
  assert.deepEqual(events, ['reload', 'optimistic', 'reconcile']);
});

test('batches are sent in order, each on the previous answer; reconcile only when none is pending', async () => {
  const py = new FakePython();
  py.hold = true;
  const sync = new EditSync(py);
  const events: SyncEvent['kind'][] = [];
  sync.load(await py.state());
  sync.subscribe((e) => events.push(e.kind));
  const p1 = sync.edit([upd('a', { text: '1' })]);
  const p2 = sync.edit([upd('b', { label: '2' })]);
  await tick();
  assert.equal(py.calls.length, 1, 'second batch waits for the first answer');
  py.release();
  assert.equal(await p1, 'ok');
  // the view still shows the pending second batch on top of the first answer
  assert.equal(sync.view!.pages[0].root.children![1].props.label, '2');
  await tick();
  py.release();
  assert.equal(await p2, 'ok');
  assert.deepEqual(py.calls.map((c) => c.base), [0, 1]);
  assert.deepEqual(events, ['optimistic', 'optimistic', 'reconcile']);
  assert.equal(sync.confirmed!.revision, 2);
});

test('CONFLICT drops pending batches and reloads designer_state', async () => {
  const py = new FakePython();
  const sync = new EditSync(py);
  sync.load(await py.state());
  // Python moved on behind the page's back (another client, an MCP edit ...)
  py.doc = applyLocal(py.doc, [upd('a', { text: 'server' })]);
  py.revision = 5;
  const kinds: SyncEvent['kind'][] = [];
  sync.subscribe((e) => kinds.push(e.kind));
  const outcome = await sync.edit([upd('b', { label: 'mine' })]);
  assert.equal(outcome, 'conflict');
  assert.equal(py.stateCalls, 2, 'one load, one reload');
  assert.equal(sync.confirmed!.revision, 5);
  assert.equal(sync.view!.pages[0].root.children![0].props.text, 'server');
  assert.equal(sync.view!.pages[0].root.children![1].props.label, 'B', 'the optimistic change is gone');
  assert.equal(sync.pendingCount, 0);
  assert.deepEqual(kinds, ['optimistic', 'reload']);
});

test('another error rolls the batch back and keeps the confirmed revision', async () => {
  const py = new FakePython();
  const sync = new EditSync(py);
  sync.load(await py.state());
  const errors: string[] = [];
  sync.subscribe((e) => e.kind === 'error' && errors.push(e.error!));
  py.failNext = { code: 'INVALID_ARGUMENT', message: 'bad prop' };
  assert.equal(await sync.edit([upd('a', { text: 'x' })]), 'error');
  assert.equal(sync.view!.pages[0].root.children![0].props.text, 'A');
  assert.equal(sync.confirmed!.revision, 0);
  assert.deepEqual(errors, ['INVALID_ARGUMENT: bad prop']);
  assert.equal(py.stateCalls, 1);
});

test('a batch invalid locally is rejected without a Python call', async () => {
  const py = new FakePython();
  const sync = new EditSync(py);
  sync.load(await py.state());
  const outcome = await sync.edit([{ op: 'move_node', page: 'main', node: 'root', parent: 'g', slot: 'children', index: 0 }]);
  assert.equal(outcome, 'rejected');
  assert.equal(py.calls.length, 0);
});

test('save marks the state clean', async () => {
  const py = new FakePython();
  const sync = new EditSync(py);
  sync.load(await py.state());
  await sync.edit([upd('a', { text: 'x' })]);
  assert.equal(sync.dirty, true);
  sync.saved(1, 1);
  assert.equal(sync.dirty, false);
});

test('local ops mirror Python: move pops first, inserts refuse duplicate ids, root cannot move', () => {
  const d = doc0();
  const moved = applyLocal(d, [{ op: 'move_node', page: 'main', node: 'a', parent: 'root', slot: 'children', index: 2 }]);
  assert.equal(ids(moved), 'root,b,g,a');
  assert.equal(ids(d), 'root,a,b,g', 'input untouched');
  const into = applyLocal(d, [{ op: 'move_node', page: 'main', node: 'a', parent: 'g', slot: 'children', index: 0 }]);
  assert.equal(ids(into), 'root,b,g,a');
  assert.equal(outlineRows(into.pages[0].root).find((r) => r.id === 'a')!.parent, 'g');
  assert.throws(() => applyLocal(d, [{ op: 'insert_node', page: 'main', parent: 'root', slot: 'children', index: 0, node: { id: 'b', type: 'Text', props: {} } }]), /already used/);
  assert.throws(() => applyLocal(d, [{ op: 'move_node', page: 'main', node: 'root', parent: 'g', slot: 'children', index: 0 }]), /root/);
  const unset = applyLocal(d, [{ op: 'unset_props', page: 'main', node: 'root', properties: ['gap'] }]);
  assert.deepEqual(unset.pages[0].root.props, {});
  const removed = applyLocal(d, [{ op: 'remove_node', page: 'main', node: 'b' }]);
  assert.equal(ids(removed), 'root,a,g');
});

test('drop targets: insert into containers or after a leaf; moves reject self and descendants', () => {
  const root = doc0().pages[0].root;
  const takes = (t: string) => t === 'Stack' || t === 'Group';
  assert.deepEqual(insertTarget(root, null, takes), { parent: 'root', slot: 'children', index: 3 });
  assert.deepEqual(insertTarget(root, 'a', takes), { parent: 'root', slot: 'children', index: 1 });
  assert.deepEqual(insertTarget(root, 'g', takes), { parent: 'g', slot: 'children', index: 0 });
  assert.deepEqual(moveTarget(root, 'a', 'b', takes), { parent: 'root', slot: 'children', index: 1 });
  assert.deepEqual(moveTarget(root, 'b', 'g', takes), { parent: 'g', slot: 'children', index: 0 }, 'empty container takes the drop');
  assert.equal(moveTarget(root, 'a', 'a', takes), null);
  assert.equal(moveTarget(root, 'root', 'a', takes), null);
  assert.equal(freshId(root, 'Button'), 'button1');
});

test('canvas policies: overlays lose document-wide behaviour; simulate activates contract events', () => {
  const wire: WireNode = {
    id: 'root', type: 'Page', props: {}, slots: { children: [
      { id: 'm', type: 'Modal', props: { opened: true }, slots: {} },
      { id: 'b', type: 'Button', props: {}, events: ['focus'] },
    ] },
  };
  const d = designPolicy(wire);
  assert.deepEqual(d.slots!.children[0].props, { opened: true, lockScroll: false, trapFocus: false, returnFocus: false });
  assert.deepEqual(wire.slots!.children[0].props, { opened: true }, 'input untouched');
  const s = withContractEvents(wire, (t) => (t === 'Button' ? ['click'] : []));
  assert.deepEqual(s.slots!.children[1].events, ['click', 'focus']);
  assert.deepEqual(s.slots!.children[0].events, []);
});

test('preview ops map design prop names to wire names', () => {
  const cat = new Map<string, CatalogueEntry>([
    ['Button', { name: 'Button', props: [{ name: 'full_width', kind: 'boolean', wire: 'fullWidth' }, { name: 'label', kind: 'string', wire: 'label' }] }],
  ]);
  const ops = previewOps(cat, 'main', [
    { op: 'update_props', page: 'main', node: 'b', props: { full_width: true } },
    { op: 'unset_props', page: 'main', node: 'b', properties: ['full_width'] },
    { op: 'insert_node', page: 'main', parent: 'root', slot: 'children', index: 0, node: { id: 'n', type: 'Button', props: { label: 'x' } } },
    { op: 'update_props', page: 'other', node: 'b', props: { label: 'y' } },
  ], () => 'Button');
  assert.deepEqual(ops, [
    { op: 'set', id: 'b', props: { fullWidth: true } },
    { op: 'set', id: 'b', props: { __unset: ['fullWidth'] } },
    { op: 'insert', parent: 'root', slot: 'children', index: 0, node: { id: 'n', type: 'Button', props: { label: 'x' }, slots: {}, events: [] } },
  ]);
});

test('the palette inserts the props Python checked, not a raw example', () => {
  const entry = {
    name: 'Burger', props: [], examples: [{ props: { aria_label: 'x' } }], insert_props: {}, insertable: true,
  } as CatalogueEntry;
  assert.deepEqual(paletteNode(entry, 'b1'), { id: 'b1', type: 'Burger', props: {} });
  const old = { name: 'Button', props: [], examples: [{ props: { label: 'Save' } }] } as CatalogueEntry;
  assert.deepEqual(paletteNode(old, 'x').props, { label: 'Save' });
});

test('trusted code never renders on a canvas: trusted Html and CustomComponent become placeholders', () => {
  const raw = "<style>body{display:none}</style><a id=x href='https://example.test'>x</a>";
  const wire: WireNode = {
    id: 'root',
    type: 'Stack',
    props: {},
    events: [],
    slots: {
      children: [
        { id: 'h1', type: 'Html', props: { html: raw, trusted: true }, slots: {}, events: [] },
        { id: 'h2', type: 'Html', props: { html: '<b>safe</b>' }, slots: {}, events: [] },
        { id: 'c1', type: 'CustomComponent', props: { component: 'chart', props: {} }, slots: {}, events: ['event'] },
      ],
    },
  };
  const [h1, h2, c1] = designPolicy(wire).slots!.children!;
  assert.equal(h1.id, 'h1');
  assert.equal(h1.type, 'Alert');
  assert.ok(!JSON.stringify(h1).includes('display:none') && !JSON.stringify(h1).includes('example.test'));
  assert.match(String(h1.props!.title), /Html/);
  assert.deepEqual(h2, wire.slots!.children![1], 'untrusted Html keeps the renderer sanitizer');
  assert.equal(c1.type, 'Alert');
  assert.deepEqual(c1.events, []);
  assert.match(String(c1.props!.title), /CustomComponent chart/);
});

test('overlays the workbench opens show opened on the canvas only', () => {
  const wire: WireNode = {
    id: 'root',
    type: 'Stack',
    props: {},
    events: [],
    slots: { children: [{ id: 'm', type: 'Modal', props: { opened: false, title: 'T' }, slots: {}, events: [] }] },
  };
  assert.equal(designPolicy(wire).slots!.children![0].props!.opened, false);
  const shown = designPolicy(wire, new Set(['m'])).slots!.children![0];
  assert.equal(shown.props!.opened, true);
  assert.equal(shown.props!.trapFocus, false);
  assert.equal(wire.slots!.children![0].props!.opened, false, 'the wire tree is not changed');
});

test('remote gestures (undo) queue behind pending batches and use the revision they reach', async () => {
  const py = new FakePython();
  py.hold = true;
  const sync = new EditSync(py);
  sync.load(await py.state());
  const history: DesignDoc[] = [];
  const undo = (base: number): Promise<EditResult> => {
    assert.equal(base, py.revision, 'undo is sent at the current revision');
    py.doc = history.pop()!;
    py.revision++;
    return Promise.resolve({ revision: py.revision, doc: structuredClone(py.doc), wires: {}, can_undo: false, can_redo: true, dirty: true });
  };
  history.push(structuredClone(py.doc));
  const p1 = sync.edit([upd('a', { text: 'X' })]);
  const p2 = sync.remote(undo);
  await tick();
  assert.equal(py.calls.length, 1);
  py.release();
  assert.equal(await p1, 'ok');
  const done = await p2;
  assert.equal(done.outcome, 'ok');
  assert.equal(done.result!.revision, 2);
  assert.equal(sync.view!.pages[0].root.children![0].props.text, 'A', 'undone');
  assert.equal(sync.confirmed!.can_redo, true);
  assert.equal(sync.confirmed!.can_undo, false);
});

test('editFull resolves with the id maps of copying commands', async () => {
  const py = new FakePython();
  const sync = new EditSync(py);
  sync.load(await py.state());
  py.edit = async (base: number, commands: Command[]) => {
    py.calls.push({ base, commands });
    py.revision++;
    return { revision: py.revision, doc: structuredClone(py.doc), wires: {}, ids: [{ command: 0, ids: { a: 'a_2' } }] };
  };
  const done = await sync.editFull([{ op: 'paste_nodes', page: 'main', parent: 'root', slot: 'children', index: 0, nodes: [{ id: 'a', type: 'Text', props: {} }] }]);
  assert.equal(done.outcome, 'ok');
  assert.deepEqual(done.result!.ids, [{ command: 0, ids: { a: 'a_2' } }]);
  assert.equal((await sync.editFull([])).outcome, 'rejected');
});

test('asset references show a labelled placeholder image on the canvas', () => {
  const wire: WireNode = { id: 'img', type: 'Image', props: { src: 'asset:logo', alt: 'asset:not-really' }, slots: {}, events: [] };
  const shown = designPolicy(wire);
  assert.match(String(shown.props!.src), /^data:image\/svg\+xml,/);
  assert.match(decodeURIComponent(String(shown.props!.src)), /asset logo/);
  assert.equal(wire.props!.src, 'asset:logo');
});

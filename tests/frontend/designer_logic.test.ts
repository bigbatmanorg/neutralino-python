// Designer functions, bindings and state (F05): the binding editor's draft ->
// set_binding command conversion (designer/src/logic.ts) and the local
// application of set_function / set_binding / set_state / remove_* (doc.ts).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { applyLocal } from '../../designer/src/doc.ts';
import { EditSync, errorDiagnostics, type SyncEvent, type SyncRpc } from '../../designer/src/sync.ts';
import {
  bindableParams,
  bindingCommand,
  draftFromBinding,
  editParameter,
  emptyArg,
  emptyOutput,
  firstPlannedPage,
  freshBindingId,
  newDraft,
  nodeChoices,
  outputProps,
  parseConstraints,
  parseLiteral,
  parsePath,
  summarizeCommands,
  toBinding,
  type BindingDraft,
} from '../../designer/src/logic.ts';
import type { Binding, CatalogueEntry, Command, DesignDoc, FunctionDescriptor } from '../../designer/src/types.ts';

const greet: FunctionDescriptor = {
  id: 'greet',
  module: 'demo_app.logic',
  callable: 'greet',
  execution: 'sync',
  parameters: [
    { name: 'name', kind: 'positional_or_keyword', type: 'str', required: true },
    { name: 'times', kind: 'positional_or_keyword', type: 'int', required: false, default: 1, default_known: true },
    { name: 'loud', kind: 'keyword_only', type: 'bool | None', required: false, default: null, default_known: true },
    { name: 'ctx', kind: 'keyword_only', type: 'CallContext', required: false, default: null, default_known: true },
    { name: 'rest', kind: 'var_keyword', type: '', required: false },
  ],
  returns: 'str',
  origin: { path: 'demo_app/logic.py', line: 3 },
  discovery: 'static',
};

const doc0 = (): DesignDoc => ({
  pages: [
    {
      id: 'main',
      route: '/',
      root: {
        id: 'root',
        type: 'Stack',
        props: {},
        children: [
          { id: 'name1', type: 'TextInput', props: { label: 'Name' } },
          { id: 'button1', type: 'Button', props: { label: 'Go' } },
          { id: 'out1', type: 'Text', props: { text: '' } },
        ],
      },
    },
  ],
  functions: [greet],
  bindings: [],
  state: { count: 0 },
});

const draft = (): BindingDraft => {
  const d = newDraft(doc0(), 'main', greet, { node: 'button1', event: 'click' });
  d.args.name = { ...emptyArg('component'), node: 'name1', property: 'value' };
  d.outputs = [{ ...emptyOutput('component'), node: 'out1', property: 'text' }];
  return d;
};

test('a new draft lists the bindable parameters only (no ctx, no **kw), all unpassed', () => {
  const d = newDraft(doc0(), 'main', greet, { node: 'button1', event: 'click' });
  assert.deepEqual(Object.keys(d.args), ['name', 'times', 'loud']);
  assert.ok(Object.values(d.args).every((a) => a.kind === 'omit'));
  assert.deepEqual(bindableParams(greet).map((p) => p.name), ['name', 'times', 'loud']);
  assert.equal(d.id, 'greet_button1');
  assert.equal(d.loading, 'button1');
  assert.equal(d.error, 'notify');
  assert.equal(d.concurrency, 'single_flight');
});

test('draft -> set_binding: a Button click, a TextInput source, a Text output', () => {
  const r = bindingCommand(draft(), greet);
  assert.ok('command' in r, JSON.stringify(r));
  assert.deepEqual(r.command, {
    op: 'set_binding',
    binding: {
      id: 'greet_button1',
      page: 'main',
      trigger: { node: 'button1', event: 'click' },
      function: 'greet',
      arguments: { name: { kind: 'component', node: 'name1', property: 'value' } },
      outputs: [{ kind: 'component', node: 'out1', property: 'text' }],
      loading: { node: 'button1' },
      error: { kind: 'notify' },
    },
  });
});

test('omitted optional parameters are left out; null is an explicit None literal', () => {
  const d = draft();
  d.args.loud = emptyArg('null');
  const r = toBinding(d, greet);
  assert.ok('binding' in r);
  assert.deepEqual(Object.keys(r.binding.arguments), ['name', 'loud']);
  assert.deepEqual(r.binding.arguments.loud, { kind: 'literal', value: null });
});

test('literals are read by the annotation: str stays text, int must be whole, bool true/false', () => {
  const name = greet.parameters[0];
  const times = greet.parameters[1];
  const loud = greet.parameters[2];
  assert.deepEqual(parseLiteral('42', name), { value: '42' });
  assert.deepEqual(parseLiteral('42', times), { value: 42 });
  assert.ok('error' in parseLiteral('4.5', times));
  assert.deepEqual(parseLiteral('true', loud), { value: true });
  assert.ok('error' in parseLiteral('yes', loud));
  const any = { name: 'x', kind: 'positional_or_keyword' as const, type: 'dict', required: true };
  assert.deepEqual(parseLiteral('{"a": [1]}', any), { value: { a: [1] } });
  assert.deepEqual(parseLiteral('hello', any), { value: 'hello' });
  const d = draft();
  d.args.times = { ...emptyArg('literal'), text: 'two' };
  const r = toBinding(d, greet);
  assert.ok('errors' in r && r.errors.some((e) => e.startsWith('times:')), JSON.stringify(r));
});

test('transforms: a dotted path (digits are indexes) and a conversion', () => {
  assert.deepEqual(parsePath('items.0.name'), ['items', 0, 'name']);
  assert.deepEqual(parsePath(''), []);
  const d = draft();
  d.args.times = { ...emptyArg('component'), node: 'name1', property: 'value', convert: 'int' };
  d.args.name = { ...emptyArg('state'), name: 'count', tpath: 'a.1', convert: 'str' };
  const r = toBinding(d, greet);
  assert.ok('binding' in r, JSON.stringify(r));
  assert.deepEqual(r.binding.arguments.times, { kind: 'component', node: 'name1', property: 'value', transform: { convert: 'int' } });
  assert.deepEqual(r.binding.arguments.name, { kind: 'state', name: 'count', transform: { path: ['a', 1], convert: 'str' } });
});

test('event and selection sources take identifier paths', () => {
  const d = draft();
  d.args.name = { ...emptyArg('event'), path: 'value' };
  d.args.times = { ...emptyArg('selection'), node: 'table1', path: 'row.count' };
  const r = toBinding(d, greet);
  assert.ok('binding' in r);
  assert.deepEqual(r.binding.arguments.name, { kind: 'event', path: ['value'] });
  assert.deepEqual(r.binding.arguments.times, { kind: 'selection', node: 'table1', path: ['row', 'count'] });
  d.args.name = { ...emptyArg('event'), path: '0.x' };
  const bad = toBinding(d, greet);
  assert.ok('errors' in bad && bad.errors[0].startsWith('name:'));
});

test('page_build trigger, outputs of every kind, progress, error component, cancel, concurrency', () => {
  const d = draft();
  d.trigger = 'page_build';
  d.loading = '';
  d.concurrency = 'latest_wins';
  d.outputs = [
    { ...emptyOutput('component'), node: 'out1', property: 'text', path: 'greeting' },
    { ...emptyOutput('state'), key: 'count' },
    { ...emptyOutput('notify'), level: 'success' },
    { ...emptyOutput('navigate'), route: '/done' },
  ];
  d.progressNode = 'out1';
  d.progressProperty = 'text';
  d.error = 'component';
  d.errorNode = 'out1';
  d.errorProperty = 'text';
  d.cancelNode = 'button1';
  d.cancelEvent = 'click';
  const r = toBinding(d, greet);
  assert.ok('binding' in r, JSON.stringify(r));
  const b = r.binding;
  assert.deepEqual(b.trigger, { lifecycle: 'page_build' });
  assert.equal(b.loading, undefined);
  assert.equal(b.concurrency, 'latest_wins');
  assert.deepEqual(b.outputs, [
    { kind: 'component', node: 'out1', property: 'text', path: ['greeting'] },
    { kind: 'state', key: 'count' },
    { kind: 'notify', level: 'success' },
    { kind: 'navigate', route: '/done' },
  ]);
  assert.deepEqual(b.progress, { node: 'out1', property: 'text' });
  assert.deepEqual(b.error, { kind: 'component', node: 'out1', property: 'text' });
  assert.deepEqual(b.cancel, { node: 'button1', event: 'click' });
});

test('shape problems stop the command: id, trigger, half-filled sources and outputs', () => {
  const d = draft();
  d.id = '1bad';
  d.node = '';
  d.args.name = { ...emptyArg('component'), node: 'name1' };
  d.outputs = [emptyOutput('state'), { ...emptyOutput('navigate'), route: 'x' }];
  d.cancelNode = 'button1';
  const r = bindingCommand(d, greet);
  assert.ok('errors' in r);
  assert.equal(r.errors.length, 6, r.errors.join('\n'));
});

test('an existing binding round-trips through the draft; result becomes the first output', () => {
  const b: Binding = {
    id: 'b1',
    page: 'main',
    trigger: { node: 'button1', event: 'click' },
    function: 'greet',
    arguments: {
      name: { kind: 'component', node: 'name1', property: 'value', transform: { path: ['x', 0] } },
      times: { kind: 'literal', value: 3 },
      loud: { kind: 'literal', value: null },
    },
    result: { node: 'out1', property: 'text' },
    concurrency: 'parallel',
    error: { kind: 'notify' },
  };
  const d = draftFromBinding(b, greet);
  assert.equal(d.args.times.text, '3');
  assert.equal(d.args.loud.kind, 'null');
  assert.equal(d.args.name.tpath, 'x.0');
  const r = toBinding(d, greet);
  assert.ok('binding' in r);
  const { result, ...rest } = b;
  assert.deepEqual(r.binding, { ...rest, outputs: [{ kind: 'component', ...result! }] });
  const lit = draftFromBinding({ ...b, arguments: { name: { kind: 'literal', value: 'Ada' } } }, greet);
  assert.equal(lit.args.name.text, 'Ada');
  assert.deepEqual((toBinding(lit, greet) as { binding: Binding }).binding.arguments.name, { kind: 'literal', value: 'Ada' });
});

test('fresh binding ids: numbered when taken, build for page_build', () => {
  const doc = doc0();
  doc.bindings = [{ id: 'greet_button1' } as Binding, { id: 'greet_button12' } as Binding];
  assert.equal(freshBindingId(doc, 'greet', 'button1'), 'greet_button13');
  assert.equal(freshBindingId(doc, 'greet', null), 'greet_build');
});

test('parameter metadata edits set override and drop cleared keys', () => {
  let f = editParameter(greet, 'name', { intent: 'file', widget: 'FileInput', secret: true });
  assert.equal(f.override, true);
  assert.deepEqual(
    (({ intent, widget, secret }) => ({ intent, widget, secret }))(f.parameters[0]),
    { intent: 'file', widget: 'FileInput', secret: true },
  );
  assert.equal(greet.override, undefined); // the input is not changed
  f = editParameter(f, 'name', { intent: 'none', widget: null, secret: false });
  assert.deepEqual(f.parameters[0], greet.parameters[0]);
  const c = parseConstraints('1', '10', 'a\n2\n"b c"');
  assert.deepEqual(c, { constraints: { min: 1, max: 10, options: ['a', 2, 'b c'] } });
  assert.ok('error' in parseConstraints('x', '', ''));
  f = editParameter(greet, 'times', { constraints: { min: 1 } });
  assert.deepEqual(f.parameters[1].constraints, { min: 1 });
  f = editParameter(f, 'times', { constraints: null });
  assert.equal(f.parameters[1].constraints, undefined);
  assert.throws(() => editParameter(greet, 'nope', {}));
});

test('applyLocal: set_function replaces by id and moves it last; remove_function refuses while referenced', () => {
  const other = { ...greet, id: 'other', callable: 'other' };
  let d = applyLocal(doc0(), [{ op: 'set_function', function: other } as unknown as Command]);
  assert.deepEqual(d.functions!.map((f) => f.id), ['greet', 'other']);
  d = applyLocal(d, [{ op: 'set_function', function: { ...greet, description: 'x' } } as unknown as Command]);
  assert.deepEqual(d.functions!.map((f) => f.id), ['other', 'greet']);
  assert.equal(d.functions![1].description, 'x');
  const r = toBinding(draft(), greet) as { binding: Binding };
  d = applyLocal(d, [{ op: 'set_binding', binding: r.binding } as unknown as Command]);
  assert.throws(() => applyLocal(d, [{ op: 'remove_function', id: 'greet' }]), /greet_button1/);
  const gone = applyLocal(d, [{ op: 'remove_function', id: 'greet', remove_references: true }]);
  assert.deepEqual(gone.functions!.map((f) => f.id), ['other']);
  assert.deepEqual(gone.bindings, []);
  assert.equal(d.bindings!.length, 1); // input unchanged
});

test('applyLocal: set_binding replaces by id, remove_binding needs an existing id', () => {
  const r = toBinding(draft(), greet) as { binding: Binding };
  let d = applyLocal(doc0(), [{ op: 'set_binding', binding: r.binding } as unknown as Command]);
  d = applyLocal(d, [{ op: 'set_binding', binding: { ...r.binding, concurrency: 'parallel' } } as unknown as Command]);
  assert.equal(d.bindings!.length, 1);
  assert.equal(d.bindings![0].concurrency, 'parallel');
  assert.throws(() => applyLocal(d, [{ op: 'remove_binding', id: 'nope' }]), /no binding/);
  d = applyLocal(d, [{ op: 'remove_binding', id: r.binding.id }]);
  assert.deepEqual(d.bindings, []);
  assert.throws(() => applyLocal(d, [{ op: 'set_binding', binding: 'x' }]));
});

test('applyLocal: set_state sets, replaces and removes; value is required', () => {
  let d = applyLocal(doc0(), [{ op: 'set_state', name: 'items', value: [1, 2] }]);
  assert.deepEqual(d.state, { count: 0, items: [1, 2] });
  d = applyLocal(d, [{ op: 'set_state', name: 'count', value: 5 }]);
  assert.equal(d.state!.count, 5);
  d = applyLocal(d, [{ op: 'set_state', name: 'count', remove: true }]);
  assert.deepEqual(d.state, { items: [1, 2] });
  assert.throws(() => applyLocal(d, [{ op: 'set_state', name: 'x' }]));
  const fresh = applyLocal({ pages: doc0().pages }, [{ op: 'set_state', name: 'a', value: null }]);
  assert.deepEqual(fresh.state, { a: null });
});

test('a set_binding Python refuses is rolled back and its diagnostics reach the page', async () => {
  const diag = { code: 'MISSING', path: '$.bindings[0].arguments', message: "required parameter 'name' of greet is not bound", severity: 'error' };
  const events: SyncEvent[] = [];
  const rpc: SyncRpc = {
    state: async () => ({ project: null, revision: 1, saved_revision: 1, dirty: false, doc: doc0(), wires: {} }),
    edit: async () => {
      throw Object.assign(new Error('invalid design'), { code: 'INVALID_PARAMS', details: { diagnostics: [diag] } });
    },
  };
  const s = new EditSync(rpc);
  s.subscribe((e) => events.push(e));
  s.load(await rpc.state());
  const d = draft();
  d.args.name = emptyArg();
  const r = bindingCommand(d, greet);
  assert.ok('command' in r);
  const p = s.edit([r.command]);
  assert.equal(s.view!.bindings!.length, 1); // optimistic
  assert.equal(await p, 'error');
  assert.deepEqual(s.view!.bindings, []);
  const err = events.find((e) => e.kind === 'error')!;
  assert.deepEqual(err.diagnostics, [diag]);
  assert.match(err.error!, /^INVALID_PARAMS: invalid design/);
  assert.deepEqual(errorDiagnostics(new Error('x')), []);
});

test('node choices and output props for the pickers', () => {
  const root = doc0().pages[0].root;
  assert.deepEqual(nodeChoices(root).map((c) => c.value), ['root', 'name1', 'button1', 'out1']);
  assert.deepEqual(nodeChoices(root, (t) => t === 'Button').map((c) => c.label), ['button1 (Button)']);
  const log: CatalogueEntry = { name: 'LogViewer', props: [{ name: 'lines', kind: 'string_list' }] };
  assert.deepEqual(outputProps(log), ['log', 'lines']);
  assert.deepEqual(outputProps(undefined), []);
});

test('Quick GUI preview summary', () => {
  const s = summarizeCommands([
    { op: 'set_function', function: { id: 'convert' } },
    {
      op: 'add_page',
      page: { id: 'convert', route: '/convert', root: { id: 'root', type: 'Stack', props: {}, children: [{ id: 'a', type: 'Text', props: {} }] } },
      window: 'main',
    },
    { op: 'set_binding', binding: { id: 'convert_run' } },
    { op: 'set_window', window: { id: 'main' } },
  ]);
  assert.deepEqual(s, { pages: ['convert /convert'], functions: ['convert'], bindings: ['convert_run'], nodes: 2, other: ['set_window'] });
  // the first function fills the existing home page: update_page + insert_node
  const home: Command[] = [
    { op: 'set_function', function: { id: 'count' } },
    { op: 'update_page', page: 'main', title: 'Count' },
    { op: 'insert_node', page: 'main', parent: 'root', slot: 'children', index: 0, node: { id: 'x', type: 'Text', props: {} } },
    { op: 'add_page', page: { id: 'shout', route: '/shout', root: { id: 'root', type: 'Stack', props: {} } } },
  ];
  assert.deepEqual(summarizeCommands(home).pages, ['main (existing page)', 'shout /shout']);
  assert.equal(summarizeCommands(home).nodes, 2);
  assert.equal(firstPlannedPage(home), 'main');
  assert.equal(firstPlannedPage(home.slice(3)), 'shout');
  assert.equal(firstPlannedPage([]), null);
});

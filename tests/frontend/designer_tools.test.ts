// F06 Designer tools (designer/src/tools.ts) against mocked RPCs: jobs and logs,
// cancel, build artifacts, the New wizard checks, favourites, data previews,
// source references in logs and copyable source.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  Jobs,
  MAX_LINES,
  createParams,
  createdState,
  isState,
  loadFavourites,
  newWizard,
  planFiles,
  previewTable,
  pythonSource,
  recentAction,
  saveFavourites,
  settingsChanges,
  sourceRef,
  toggle,
  wizardErrors,
  type FeatureInfo,
  type Job,
  type LogChunk,
  type ToolsRpc,
} from '../../designer/src/tools.ts';

function mock(chunks: LogChunk[] = [], opts: { fail?: string } = {}) {
  const calls: string[] = [];
  let n = 0;
  const jobs: Job[] = [];
  const rpc: ToolsRpc = {
    jobs: async () => (calls.push('jobs'), { jobs: structuredClone(jobs) }),
    jobStart: async (kind) => {
      calls.push(`start ${kind}`);
      if (opts.fail) throw Object.assign(new Error(opts.fail), { code: 'NOT_ALLOWED' });
      const j = { id: `j${++n}`, kind, status: 'running', exit_code: null };
      jobs.push(j);
      return { ...j };
    },
    build: async () => {
      calls.push('build');
      const j = { id: `j${++n}`, kind: 'build', status: 'running', exit_code: null };
      jobs.push(j);
      return { ...j };
    },
    jobLog: async (id, since) => {
      calls.push(`log ${id} ${since}`);
      return chunks.shift() ?? { lines: [], next: since, status: 'running' };
    },
    jobCancel: async (id) => {
      calls.push(`cancel ${id}`);
      return { id, kind: 'test', status: 'cancelled', exit_code: -2 };
    },
  };
  return { rpc, calls, jobs };
}

test('start selects the job; poll appends lines from `next` and stops when it ends', async () => {
  const m = mock([
    { lines: [{ seq: 0, stream: 'stdout', text: 'collected 2' }], next: 1, status: 'running' },
    { lines: [{ seq: 1, stream: 'stderr', text: 'warn' }, { seq: 2, stream: 'stdout', text: '2 passed' }], next: 3, status: 'succeeded', exit_code: 0 },
    { lines: [], next: 3, status: 'succeeded', exit_code: 0 },
  ]);
  let changes = 0;
  const j = new Jobs(m.rpc, () => changes++);
  const job = await j.start('test');
  assert.equal(job?.id, 'j1');
  assert.equal(j.selected, 'j1');
  assert.equal(await j.poll(), true);
  assert.equal(await j.poll(), true);
  assert.equal(await j.poll(), false);
  assert.deepEqual(m.calls, ['start test', 'log j1 0', 'log j1 1', 'log j1 3']);
  assert.equal(j.text(), 'collected 2\n[stderr] warn\n2 passed');
  assert.equal(j.current?.status, 'succeeded');
  assert.equal(j.current?.exit_code, 0);
  assert.ok(changes >= 3);
});

test('repeated lines (same seq) are not appended twice; the page bounds its copy', async () => {
  const many = Array.from({ length: MAX_LINES + 10 }, (_, i) => ({ seq: i, stream: 'stdout', text: `l${i}` }));
  const m = mock([
    { lines: many, next: many.length, status: 'running' },
    { lines: many.slice(-2), next: many.length, status: 'running' },
  ]);
  const j = new Jobs(m.rpc);
  await j.start('run');
  await j.poll();
  await j.poll();
  assert.equal(j.lines.length, MAX_LINES);
  assert.equal(j.dropped, 10);
  assert.equal(j.lines[0].text, 'l10');
});

test('cancel merges the returned job; a refused start shows the error and selects nothing', async () => {
  const m = mock();
  const j = new Jobs(m.rpc);
  await j.start('test');
  await j.cancel('j1');
  assert.deepEqual(m.calls, ['start test', 'cancel j1']);
  assert.equal(j.current?.status, 'cancelled');

  const bad = new Jobs(mock([], { fail: 'needs approval' }).rpc);
  assert.equal(await bad.start('test'), null);
  assert.equal(bad.selected, null);
  assert.equal(bad.error, 'NOT_ALLOWED: needs approval');
});

test('build uses designer_build; artifacts come from the log or the finished job', async () => {
  const m = mock([{ lines: [], next: 0, status: 'succeeded', exit_code: 0 }]);
  const j = new Jobs(m.rpc);
  await j.start('build');
  m.jobs[0].status = 'succeeded';
  m.jobs[0].artifacts = [{ path: 'dist/app.zip', sha256: 'ab'.repeat(32) }];
  assert.equal(await j.poll(), false);
  assert.deepEqual(m.calls, ['build', 'log j1 0', 'jobs']);
  assert.deepEqual(j.artifacts, [{ path: 'dist/app.zip', sha256: 'ab'.repeat(32) }]);

  const m2 = mock([{ lines: [], next: 0, status: 'succeeded', exit_code: 0, artifacts: [{ path: 'x.tar.gz', sha256: '00' }] }]);
  const j2 = new Jobs(m2.rpc);
  await j2.start('build');
  await j2.poll();
  assert.deepEqual(m2.calls, ['build', 'log j1 0']);
  assert.equal(j2.artifacts[0].path, 'x.tar.gz');
});

test('a finished job keeps polling until its paged log is read; server drops are counted', async () => {
  const m = mock([
    { lines: [{ seq: 5, stream: 'stdout', text: 'a' }], next: 6, dropped: 5, status: 'succeeded', exit_code: 0 },
    { lines: [{ seq: 6, stream: 'stdout', text: 'b' }], next: 7, status: 'succeeded', exit_code: 0 },
    { lines: [], next: 7, status: 'succeeded', exit_code: 0 },
  ]);
  const j = new Jobs(m.rpc);
  await j.start('test');
  assert.equal(await j.poll(), true, 'lines came: read on');
  assert.equal(await j.poll(), true);
  assert.equal(await j.poll(), false, 'finished and nothing new');
  assert.equal(j.text(), 'a\nb');
  assert.equal(j.dropped, 5);
  assert.equal(j.current?.status, 'succeeded');
});

test('cancel targets the named job, not the selected one (the build wizard cancels its build)', async () => {
  const m = mock();
  const j = new Jobs(m.rpc);
  const build = await j.start('build');
  await j.start('test'); // the Jobs panel now shows another job
  assert.equal(j.selected, 'j2');
  await j.cancel(build!.id);
  assert.deepEqual(m.calls, ['build', 'start test', 'cancel j1']);
  assert.equal(j.jobs.find((x) => x.id === 'j1')?.status, 'cancelled');
  assert.equal(j.current?.status, 'running', 'the selected job is untouched');
});

test('following continues for a job selected while a log request is in flight', async () => {
  const m = mock();
  let release: (c: LogChunk) => void = () => {};
  const slow = m.rpc.jobLog;
  m.rpc.jobLog = (id, since) => {
    if (id !== 'j1') return slow(id, since);
    m.calls.push(`log ${id} ${since}`);
    return new Promise((res) => (release = res));
  };
  const queue: (() => unknown)[] = [];
  const j = new Jobs(m.rpc, () => {}, (fn) => void queue.push(fn));
  await j.start('run');
  j.follow();
  const inFlight = queue.shift()!(); // the first tick: j1's log request is pending
  await j.start('test'); // the user starts another job meanwhile
  j.follow(); // already following: no second loop
  assert.equal(queue.length, 0);
  release({ lines: [], next: 0, status: 'running' });
  await inFlight;
  assert.equal(queue.length, 1, 'the loop goes on for the newly selected job');
  await queue.shift()!();
  assert.deepEqual(m.calls.slice(-1), ['log j2 0']);
});

test('selecting another job resets the log cursor', async () => {
  const m = mock([{ lines: [{ seq: 0, stream: 'stdout', text: 'a' }], next: 1, status: 'running' }]);
  const j = new Jobs(m.rpc);
  await j.start('run');
  await j.poll();
  await j.start('test');
  assert.equal(j.selected, 'j2');
  assert.equal(j.next, 0);
  assert.deepEqual(j.lines, []);
});

test('sourceRef finds traceback and path:line locations', () => {
  assert.deepEqual(sourceRef('  File "/p/app.py", line 12, in main'), { path: '/p/app.py', line: 12 });
  assert.deepEqual(sourceRef('tests/test_app.py:7: AssertionError'), { path: 'tests/test_app.py', line: 7 });
  assert.deepEqual(sourceRef('E   src/demo/app.py:30:5 error'), { path: 'src/demo/app.py', line: 30 });
  assert.equal(sourceRef('2 passed in 0.1s'), null);
});

const FEATURES: FeatureInfo[] = [
  { name: 'tests' },
  { name: 'icons' },
  { name: 'tray', requires: ['icons'] },
  // the real designer_templates shape (Feature.as_dict): `updates` requires
  // nothing; its repository is checked by the feature's name
  { name: 'updates', description: 'Background update checks', requires: [], conflicts: [] },
  { name: 'theme', conflicts: ['settings'] },
  { name: 'settings' },
];

test('wizard checks identity, requirements and conflicts before planning', () => {
  const w = newWizard();
  assert.deepEqual(w.features, ['tests'], 'like neutralino init: starter tests by default');
  assert.deepEqual(wizardErrors(w, FEATURES), ['Choose a folder for the project.', 'The name starts with a letter: letters, digits, space, _ or -.']);
  w.path = '/tmp/demo';
  w.name = 'Demo';
  w.features = ['tray', 'updates', 'theme', 'settings', 'nope'];
  assert.deepEqual(wizardErrors(w, FEATURES), [
    'tray needs icons.',
    'updates needs an update repository.',
    'settings conflicts with theme.',
    'Unknown feature nope.',
  ]);
  w.features = toggle(toggle(toggle(w.features, 'nope'), 'settings'), 'icons');
  w.updates_repo = 'owner/repo';
  assert.deepEqual(wizardErrors(w, FEATURES), []);
  assert.deepEqual(createParams(w, true), {
    path: '/tmp/demo',
    name: 'Demo',
    template: 'blank',
    features: ['icons', 'theme', 'tray', 'updates'],
    dry_run: true,
    updates_repo: 'owner/repo',
  });
});

test('settingsChanges sends only edited fields; a cleared update repository is null', () => {
  const current = { name: 'Demo', id: 'org.example.demo', updates_repo: 'owner/repo' };
  assert.deepEqual(settingsChanges({ name: 'Demo', id: 'org.x' }, current), { id: 'org.x' });
  assert.deepEqual(settingsChanges({ updates_repo: '' }, current), { updates_repo: null });
  assert.deepEqual(settingsChanges({ updates_repo: '  ' }, current), { updates_repo: null });
  assert.deepEqual(settingsChanges({ updates_repo: 'a/b' }, current), { updates_repo: 'a/b' });
  assert.deepEqual(settingsChanges({ updates_repo: '' }, { ...current, updates_repo: '' }), {}, 'nothing to remove');
});

test('recentAction: designer projects open, code-managed ones are adopted, missing ones neither', () => {
  const p = { path: '/p', name: 'p', exists: true };
  assert.equal(recentAction(p), 'open', 'no designer field: as before');
  assert.equal(recentAction({ ...p, designer: true }), 'open');
  assert.equal(recentAction({ ...p, designer: false }), 'adopt');
  assert.equal(recentAction({ ...p, exists: false, designer: false }), 'missing');
});

test('create results: a plan lists files, the opened state is recognised', () => {
  assert.equal(isState({ project: { name: 'x' }, revision: 1 }), true);
  assert.equal(isState({ files: [] }), false);
  assert.deepEqual(planFiles({ files: [{ path: 'app.py', action: 'update', owner: 'base', expected_sha256: 'a', actual_sha256: null }] }), [
    { path: 'app.py', action: 'update', owner: 'base', expected_sha256: 'a', actual_sha256: null },
  ]);
  // designer_create: {plan: {path, spec, files: [{path, owner, sha256, bytes}]}, created, state}
  const plan = { path: '/p', files: [{ path: 'app.toml', owner: 'base', sha256: 'x', bytes: 9 }] };
  assert.deepEqual(planFiles({ plan, created: false }), [{ path: 'app.toml', action: 'create', owner: 'base' }]);
  assert.deepEqual(planFiles(null), []);
  const state = { project: { name: 'x' }, revision: 0 };
  assert.deepEqual(createdState({ plan, created: true, state }), state);
  assert.equal(createdState({ plan, created: true, state: null }), null, 'a code-managed project has no design state');
});

test('favourites load and save through a storage, tolerating bad content', () => {
  const data = new Map<string, string>();
  const store = { getItem: (k: string) => data.get(k) ?? null, setItem: (k: string, v: string) => void data.set(k, v) };
  assert.deepEqual(loadFavourites(store), []);
  saveFavourites(store, ['Button', 'Alert', 'Button']);
  assert.deepEqual(loadFavourites(store), ['Alert', 'Button']);
  data.set('neutralino-designer/favourites', '{bad');
  assert.deepEqual(loadFavourites(store), []);
  assert.deepEqual(loadFavourites(null), []);
});

test('previewTable: records, row arrays and plain JSON', () => {
  assert.deepEqual(previewTable({ kind: 'records', rows: [{ a: 1, b: 'x' }, { a: 2, c: true }] }), {
    columns: ['a', 'b', 'c'],
    rows: [[1, 'x', null], [2, null, true]],
  });
  assert.deepEqual(previewTable({ kind: 'table', columns: ['n'], rows: [[1], [2]] }), { columns: ['n'], rows: [[1], [2]] });
  assert.equal(previewTable({ kind: 'json', json: { a: 1 } }), null);
});

test('pythonSource renders a catalogue example as a ui call', () => {
  assert.equal(pythonSource('Button', { label: 'Press', disabled: false, size: null }), 'ui.Button(label="Press", disabled=False, size=None)');
  assert.equal(pythonSource('Select', { data: ['a', 'b'], value: { k: 1 } }), 'ui.Select(data=["a", "b"], value={"k": 1})');
  assert.equal(pythonSource('Divider'), 'ui.Divider()');
});

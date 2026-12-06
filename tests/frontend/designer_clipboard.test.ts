// Multi-select clipboard of the Designer (designer/src/clipboard.ts): what is
// copied, the clipboard format, paste/duplicate/delete commands.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { FORMAT, MAX_NODES, copiedIds, deleteCommands, duplicateCommands, parse, pasteCommand, pasteTarget, serialize, topLevel } from '../../designer/src/clipboard.ts';
import type { DesignNode } from '../../designer/src/types.ts';

const root = (): DesignNode => ({
  id: 'root',
  type: 'Stack',
  props: { gap: 'md' },
  children: [
    { id: 'a', type: 'Text', props: { text: 'A' } },
    { id: 'g', type: 'Group', props: {}, children: [{ id: 'b', type: 'Button', props: { label: 'B' } }, { id: 'c', type: 'Badge', props: {} }] },
    { id: 'shell', type: 'AppShell', props: {}, slots: { header: [{ id: 'h', type: 'Title', props: { text: 'H' } }] } },
  ],
});
const takes = (t: string) => ['Stack', 'Group', 'AppShell'].includes(t);

test('topLevel: document order, descendants of a selected node and the root dropped', () => {
  assert.deepEqual(topLevel(root(), ['h', 'b', 'a', 'g', 'root']), ['a', 'g', 'h']);
  assert.deepEqual(topLevel(root(), ['c', 'b']), ['b', 'c']);
  assert.deepEqual(topLevel(root(), ['zz']), []);
});

test('serialize -> parse round trip keeps subtrees, slots and props', () => {
  const text = serialize(root(), 'main', ['g', 'h', 'b'])!;
  const clip = JSON.parse(text);
  assert.equal(clip.format, FORMAT);
  assert.equal(clip.version, 1);
  assert.equal(clip.page, 'main');
  assert.deepEqual(clip.nodes.map((n: DesignNode) => n.id), ['g', 'h']);
  const got = parse(text);
  assert.ok('nodes' in got);
  assert.deepEqual(got.nodes[0], root().children![1]);
  assert.equal(serialize(root(), 'main', ['root']), null);
});

test('parse refuses foreign, newer, malformed and oversized clips', () => {
  assert.deepEqual(parse('hello'), { error: 'the clipboard holds no Designer components' });
  assert.deepEqual(parse('{"format":"x"}'), { error: 'the clipboard holds no Designer components' });
  assert.match((parse(JSON.stringify({ format: FORMAT, version: 2, nodes: [] })) as { error: string }).error, /version 2/);
  assert.match((parse(JSON.stringify({ format: FORMAT, version: 1, nodes: [{ id: 1, type: 'Text' }] })) as { error: string }).error, /malformed/);
  assert.match((parse(JSON.stringify({ format: FORMAT, version: 1, nodes: [{ id: 'a', type: 'Text', props: [] }] })) as { error: string }).error, /malformed/);
  const many = Array.from({ length: MAX_NODES + 1 }, (_, i) => ({ id: `n${i}`, type: 'Text', props: {} }));
  assert.match((parse(JSON.stringify({ format: FORMAT, version: 1, page: 'p', nodes: many })) as { error: string }).error, /more than 500/);
  const ok = parse(JSON.stringify({ format: FORMAT, version: 1, page: 'p', nodes: [{ id: 'a', type: 'Text' }] }));
  assert.deepEqual(ok, { nodes: [{ id: 'a', type: 'Text', props: {} }] });
});

test('paste target and commands: into a container, after a node, end of page', () => {
  const r = root();
  assert.deepEqual(pasteTarget(r, ['g'], takes), { parent: 'g', slot: 'children', index: 2 });
  assert.deepEqual(pasteTarget(r, ['b'], takes), { parent: 'g', slot: 'children', index: 1 });
  assert.deepEqual(pasteTarget(r, ['a', 'h'], takes), { parent: 'shell', slot: 'header', index: 1 });
  assert.deepEqual(pasteTarget(r, [], takes), { parent: 'root', slot: 'children', index: 3 });
  const nodes = (parse(serialize(r, 'main', ['a'])!) as { nodes: DesignNode[] }).nodes;
  assert.deepEqual(pasteCommand('main', { parent: 'g', slot: 'children', index: 0 }, nodes), {
    op: 'paste_nodes',
    page: 'main',
    parent: 'g',
    slot: 'children',
    index: 0,
    nodes: [{ id: 'a', type: 'Text', props: { text: 'A' } }],
  });
});

test('duplicate and delete: one command per top-level node, one batch', () => {
  assert.deepEqual(duplicateCommands(root(), 'main', ['b', 'g', 'a']), [
    { op: 'duplicate_node', page: 'main', node: 'a' },
    { op: 'duplicate_node', page: 'main', node: 'g' },
  ]);
  assert.deepEqual(deleteCommands(root(), 'main', ['h', 'root']), [{ op: 'remove_node', page: 'main', node: 'h' }]);
});

test('copiedIds reads the id maps Python reports', () => {
  const result: { ids: { command: number; ids: Record<string, string> }[] } = { ids: [{ command: 0, ids: { g: 'g_2', b: 'b_2', c: 'c_2' } }, { command: 1, ids: { a: 'a_2' } }] };
  assert.deepEqual(copiedIds(result, ['a', 'g']), ['g_2', 'a_2']);
  assert.deepEqual(copiedIds(undefined, ['a']), []);
});

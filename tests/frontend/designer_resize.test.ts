// Resize handle -> one update_props (designer/src/resize.ts): Grid span,
// SplitPane sizes, w/h in CSS px.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { resizeCommand, resizeKind } from '../../designer/src/resize.ts';
import type { Catalogue } from '../../designer/src/optimistic.ts';
import type { CatalogueEntry, DesignNode } from '../../designer/src/types.ts';

const size = (name: string) => ({ name, kind: 'size', nullable: false });
const CAT: Catalogue = new Map(
  [
    { name: 'Box', props: [size('w'), size('h')] },
    { name: 'Text', props: [{ name: 'text', kind: 'string' }] },
    { name: 'Grid', props: [] },
    { name: 'GridColumn', props: [{ name: 'span', kind: 'json' }] },
    { name: 'SplitPane', props: [{ name: 'sizes', kind: 'json' }, size('h'), size('w')] },
    { name: 'SplitterPane', props: [{ name: 'size', kind: 'json' }] },
  ].map((e) => [e.name, e as CatalogueEntry]),
);
const n = (id: string, type: string, props = {}, children?: DesignNode[]): DesignNode => ({ id, type, props, ...(children ? { children } : {}) });

test('which gesture a node gets', () => {
  const grid = n('g', 'Grid', {}, [n('c', 'GridColumn', { span: 6 })]);
  assert.equal(resizeKind(CAT, grid.children![0], grid), 'span');
  assert.equal(resizeKind(CAT, n('b', 'Box'), null), 'size');
  assert.equal(resizeKind(CAT, n('t', 'Text'), null), null);
  assert.equal(resizeKind(CAT, n('c', 'GridColumn'), n('x', 'Box')), null);
});

test('GridColumn: the span follows the new width in twelfths, clamped 1..12', () => {
  const col = n('c', 'GridColumn', { span: 6 });
  const grid = n('g', 'Grid', {}, [col]);
  const ctx = { node: col, parent: grid, box: { w: 600, h: 50 }, parentBox: { w: 1200, h: 50 } };
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, 200, 0), { op: 'update_props', page: 'main', node: 'c', props: { span: 8 } });
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, 5000, 0)!.props, { span: 12 });
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, -5000, 0)!.props, { span: 1 });
  assert.equal(resizeCommand(CAT, 'main', ctx, 20, 0), null, 'same span: no command');
});

test('SplitterPane: the SplitPane sizes change, the neighbour pane gives the room', () => {
  const a = n('a', 'SplitterPane', { size: 40 });
  const b = n('b', 'SplitterPane', { size: 60 });
  const sp = n('sp', 'SplitPane', { sizes: [40, 60] }, [a, b]);
  const ctx = { node: a, parent: sp, box: { w: 400, h: 80 }, parentBox: { w: 1000, h: 80 } };
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, 100, 0), { op: 'update_props', page: 'main', node: 'sp', props: { sizes: [50, 50] } });
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, 900, 0)!.props, { sizes: [95, 5] });
  // last pane: its neighbour is the one before; no sizes yet: measured boxes
  const sp2 = n('sp', 'SplitPane', {}, [a, b]);
  const ctx2 = { node: b, parent: sp2, box: { w: 750, h: 80 }, parentBox: { w: 1000, h: 80 }, paneBoxes: [{ w: 250, h: 80 }, { w: 750, h: 80 }] };
  assert.deepEqual(resizeCommand(CAT, 'main', ctx2, -250, 0)!.props, { sizes: [50, 50] });
  const vert = n('sp', 'SplitPane', { orientation: 'vertical', sizes: [50, 50] }, [a, b]);
  assert.deepEqual(resizeCommand(CAT, 'main', { ...ctx, parent: vert, parentBox: { w: 100, h: 200 } }, 0, 20)!.props, { sizes: [60, 40] });
});

test('w/h: pixel values for the axes that moved', () => {
  const box = n('b', 'Box', { w: 100 });
  const ctx = { node: box, parent: null, box: { w: 100, h: 40 }, parentBox: null };
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, 50.4, 0), { op: 'update_props', page: 'main', node: 'b', props: { w: 150 } });
  assert.deepEqual(resizeCommand(CAT, 'main', ctx, 10, 20)!.props, { w: 110, h: 60 });
  assert.equal(resizeCommand(CAT, 'main', ctx, 0.2, 0.4), null);
  assert.equal(resizeCommand(CAT, 'main', { ...ctx, node: n('t', 'Text') }, 10, 10), null);
});

// Slot-aware outline and drop rules of the Designer (designer/src/structure.ts):
// rows per named slot, parents / accepts / multiple from the catalogue.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { moveOnto, outline, placementError, slotKey } from '../../designer/src/structure.ts';
import type { Catalogue } from '../../designer/src/optimistic.ts';
import type { CatalogueEntry, DesignNode } from '../../designer/src/types.ts';

const entry = (name: string, extra: Partial<CatalogueEntry> = {}): CatalogueEntry => ({ name, props: [], parents: null, ...extra });
const any = { multiple: true, accepts: null };
// The shapes designer_catalogue sends (structure.slot_rules / allowed_parents).
const CAT: Catalogue = new Map(
  [
    entry('Stack', { children: true, slots_info: { children: any } }),
    entry('Text'),
    entry('AppShell', {
      children: true,
      slots: [{ name: 'header', multiple: true }, { name: 'navbar', multiple: true }],
      slots_info: { children: any, header: any, navbar: any },
    }),
    entry('Grid', { children: true, slots_info: { children: any } }),
    entry('GridColumn', { children: true, parents: ['Grid'], slots_info: { children: any } }),
    entry('Tabs', { children: true, slots_info: { children: { multiple: true, accepts: ['TabsList', 'TabsPanel'] } } }),
    entry('TabsList', { children: true, parents: ['Tabs'], slots_info: { children: any } }),
    entry('TabsPanel', { children: true, parents: ['Tabs'], slots_info: { children: any } }),
    entry('Card', { children: true, slots_info: { children: any, footer: { multiple: false, accepts: null } } }),
  ].map((e) => [e.name, e]),
);
const takes = (t: string) => CAT.get(t)?.children === true;

const page = (): DesignNode => ({
  id: 'root',
  type: 'Stack',
  props: {},
  children: [
    {
      id: 'shell',
      type: 'AppShell',
      props: {},
      children: [{ id: 'main1', type: 'Text', props: {} }],
      slots: { header: [{ id: 'h1', type: 'Text', props: {} }] },
    },
    { id: 'grid', type: 'Grid', props: {}, children: [{ id: 'col', type: 'GridColumn', props: {}, children: [{ id: 't', type: 'Text', props: {} }] }] },
    { id: 'tabs', type: 'Tabs', props: {}, children: [{ id: 'tl', type: 'TabsList', props: {}, children: [{ id: 'tt', type: 'Text', props: {} }] }] },
    { id: 'card', type: 'Card', props: {}, slots: { footer: [{ id: 'f1', type: 'Text', props: {} }] } },
    { id: 'loose', type: 'Text', props: {} },
  ],
});

test('outline: a row per named slot, empty slots included, slot nodes below it', () => {
  const rows = outline(page(), CAT).map((r) => (r.kind === 'slot' ? `${'  '.repeat(r.depth)}[${r.slot}:${r.count}]` : `${'  '.repeat(r.depth)}${r.id}`));
  assert.deepEqual(rows.slice(0, 7), ['root', '  shell', '    main1', '    [header:1]', '      h1', '    [navbar:0]', '  grid']);
  assert.ok(rows.includes('    [footer:1]'));
  assert.equal(slotKey('shell', 'navbar'), 's:shell:navbar');
});

test('placement: parents, accepts, single slots, unknown slots', () => {
  const root = page();
  const text = { id: 'n', type: 'Text', props: {} };
  assert.equal(placementError(CAT, root, text, 'shell', 'navbar'), null);
  assert.match(placementError(CAT, root, text, 'shell', 'aside')!, /has no slot aside/);
  assert.match(placementError(CAT, root, text, 'loose', 'children')!, /takes no children/);
  const col = { id: 'c2', type: 'GridColumn', props: {} };
  assert.equal(placementError(CAT, root, col, 'grid', 'children'), null);
  assert.match(placementError(CAT, root, col, 'root', 'children')!, /GridColumn must stand inside Grid/);
  assert.match(placementError(CAT, root, text, 'tabs', 'children')!, /Tabs takes only TabsList \/ TabsPanel in children, not Text/);
  assert.equal(placementError(CAT, root, { id: 'p', type: 'TabsPanel', props: {} }, 'tabs', 'children'), null);
  assert.match(placementError(CAT, root, text, 'card', 'footer')!, /footer of Card takes one component/);
  // a subtree is checked whole: a Grid with its column goes anywhere, a bare column does not
  const g = { id: 'g2', type: 'Grid', props: {}, children: [{ id: 'c3', type: 'GridColumn', props: {} }] };
  assert.equal(placementError(CAT, root, g, 'shell', 'header'), null);
});

test('moveOnto: into a named slot by its row, before a node, rejected with a reason', () => {
  const root = page();
  assert.deepEqual(moveOnto(root, CAT, 'loose', slotKey('shell', 'navbar'), takes), { parent: 'shell', slot: 'navbar', index: 0 });
  assert.deepEqual(moveOnto(root, CAT, 'loose', 'h1', takes), { parent: 'shell', slot: 'header', index: 0 });
  assert.deepEqual(moveOnto(root, CAT, 'h1', slotKey('shell', 'header'), takes), { parent: 'shell', slot: 'header', index: 0 });
  assert.deepEqual(moveOnto(root, CAT, 'col', 'loose', takes), { error: 'GridColumn must stand inside Grid' });
  assert.deepEqual(moveOnto(root, CAT, 'loose', 'tl', takes), { error: 'Tabs takes only TabsList / TabsPanel in children, not Text' });
  assert.deepEqual(moveOnto(root, CAT, 'shell', 'h1', takes), { error: 'a node cannot move into itself' });
  assert.equal(moveOnto(root, CAT, 'root', 'loose', takes), null);
  assert.deepEqual(moveOnto(root, CAT, 'loose', slotKey('card', 'footer'), takes), { error: 'footer of Card takes one component' });
  assert.deepEqual(moveOnto(root, CAT, 'f1', slotKey('card', 'footer'), takes), { parent: 'card', slot: 'footer', index: 0 });
});

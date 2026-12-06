// Resize handle gestures -> one update_props (F04 DESIGN "Page"): a GridColumn
// gets a `span` (1..12 of its Grid), a SplitterPane changes its SplitPane's
// `sizes` (percent, the neighbour pane gives or takes), anything with `w`/`h`
// size props gets pixel values. Sizes are CSS px of the canvas.
import type { Catalogue } from './optimistic.ts';
import type { Command, DesignNode, Json } from './types.ts';

export interface Box {
  w: number;
  h: number;
}

/** What the canvas measures for a gesture on node `id`. */
export interface ResizeContext {
  node: DesignNode;
  parent: DesignNode | null;
  /** The node's box when the drag started. */
  box: Box;
  /** The parent's box (Grid / SplitPane width or height). */
  parentBox: Box | null;
  /** SplitPane: the boxes of its panes, in order (when `sizes` is not set). */
  paneBoxes?: Box[];
}

export type ResizeKind = 'span' | 'ratio' | 'size';

export function resizeKind(cat: Catalogue, node: DesignNode, parent: DesignNode | null): ResizeKind | null {
  if (node.type === 'GridColumn' && parent?.type === 'Grid') return 'span';
  if (node.type === 'SplitterPane' && parent?.type === 'SplitPane') return 'ratio';
  const props = cat.get(node.type)?.props ?? [];
  return props.some((p) => (p.name === 'w' || p.name === 'h') && p.kind === 'size') ? 'size' : null;
}

const round1 = (x: number) => Math.round(x * 10) / 10;

/** The command for a drag of (dx, dy) px, or null when nothing changes. */
export function resizeCommand(cat: Catalogue, page: string, c: ResizeContext, dx: number, dy: number): Command | null {
  const kind = resizeKind(cat, c.node, c.parent);
  if (!kind) return null;
  if (kind === 'span') {
    if (!c.parentBox || c.parentBox.w <= 0) return null;
    const span = Math.max(1, Math.min(12, Math.round(((c.box.w + dx) / c.parentBox.w) * 12)));
    if (span === c.node.props.span) return null;
    return { op: 'update_props', page, node: c.node.id, props: { span } };
  }
  if (kind === 'ratio') {
    const sp = c.parent!;
    const vertical = sp.props.orientation === 'vertical';
    const panes = (sp.children ?? []).filter((n) => n.type === 'SplitterPane');
    const i = panes.findIndex((n) => n.id === c.node.id);
    if (i < 0 || panes.length < 2) return null;
    const total = c.parentBox ? (vertical ? c.parentBox.h : c.parentBox.w) : 0;
    if (total <= 0) return null;
    let sizes: number[];
    const given = sp.props.sizes;
    if (Array.isArray(given) && given.length === panes.length && given.every((x) => typeof x === 'number')) sizes = [...(given as number[])];
    else if (c.paneBoxes && c.paneBoxes.length === panes.length) {
      const sum = c.paneBoxes.reduce((a, b) => a + (vertical ? b.h : b.w), 0) || 1;
      sizes = c.paneBoxes.map((b) => round1(((vertical ? b.h : b.w) / sum) * 100));
    } else sizes = panes.map(() => round1(100 / panes.length));
    const j = i + 1 < panes.length ? i + 1 : i - 1;
    const pair = sizes[i] + sizes[j];
    const min = Math.min(5, pair / 2);
    const want = sizes[i] + ((vertical ? dy : dx) / total) * 100;
    const next = round1(Math.max(min, Math.min(pair - min, want)));
    if (next === sizes[i]) return null;
    sizes[i] = next;
    sizes[j] = round1(pair - next);
    return { op: 'update_props', page, node: sp.id, props: { sizes: sizes as Json } };
  }
  const props = cat.get(c.node.type)?.props ?? [];
  const has = (n: string) => props.some((p) => p.name === n);
  const out: Record<string, Json> = {};
  if (has('w') && Math.abs(dx) >= 1) out.w = Math.max(1, Math.round(c.box.w + dx));
  if (has('h') && Math.abs(dy) >= 1) out.h = Math.max(1, Math.round(c.box.h + dy));
  if (!Object.keys(out).length) return null;
  return { op: 'update_props', page, node: c.node.id, props: out };
}

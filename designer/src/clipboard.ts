// Multi-select copy, paste, duplicate and delete as design commands. The
// clipboard text is JSON in one versioned format; paste sends `paste_nodes`,
// so Python gives every pasted node a free id (remap_ids) and reports the map.
import { find, ids, insertTarget, outlineRows, type DropTarget } from './doc.ts';
import type { Command, DesignNode, Json } from './types.ts';

export const FORMAT = 'neutralino-designer/nodes';
export const VERSION = 1;
export const MAX_NODES = 500;
export const MAX_BYTES = 2_000_000;

export interface Clip {
  format: typeof FORMAT;
  version: typeof VERSION;
  page: string;
  nodes: DesignNode[];
}

/** The selected ids that are not inside another selected node, in document
 * order (the page root is never part of a selection that is copied). */
export function topLevel(root: DesignNode, selected: Iterable<string>): string[] {
  const want = new Set(selected);
  want.delete(root.id);
  const out: string[] = [];
  const covered = new Set<string>();
  for (const r of outlineRows(root)) {
    if (!want.has(r.id) || covered.has(r.id)) continue;
    const at = find(root, r.id);
    if (!at) continue;
    out.push(r.id);
    for (const d of ids(at.node)) covered.add(d);
  }
  return out;
}

export function serialize(root: DesignNode, page: string, selected: Iterable<string>): string | null {
  const top = topLevel(root, selected);
  if (!top.length) return null;
  const clip: Clip = { format: FORMAT, version: VERSION, page, nodes: top.map((id) => structuredClone(find(root, id)!.node)) };
  return JSON.stringify(clip);
}

const isNode = (n: unknown): n is DesignNode => {
  if (!n || typeof n !== 'object' || Array.isArray(n)) return false;
  const x = n as Record<string, unknown>;
  if (typeof x.id !== 'string' || typeof x.type !== 'string') return false;
  if (x.props !== undefined && (typeof x.props !== 'object' || x.props === null || Array.isArray(x.props))) return false;
  if (x.children !== undefined && (!Array.isArray(x.children) || !x.children.every(isNode))) return false;
  if (x.slots !== undefined) {
    if (!x.slots || typeof x.slots !== 'object' || Array.isArray(x.slots)) return false;
    for (const v of Object.values(x.slots)) if (!Array.isArray(v) || !v.every(isNode)) return false;
  }
  return true;
};

const count = (n: DesignNode): number => ids(n).size;

/** Clipboard text -> the nodes to paste, or why it is not a Designer clip. */
export function parse(text: string): { nodes: DesignNode[] } | { error: string } {
  if (text.length > MAX_BYTES) return { error: 'the clipboard is too large to paste' };
  let v: unknown;
  try {
    v = JSON.parse(text);
  } catch {
    return { error: 'the clipboard holds no Designer components' };
  }
  const c = v as Partial<Clip> | null;
  if (!c || c.format !== FORMAT) return { error: 'the clipboard holds no Designer components' };
  if (c.version !== VERSION) return { error: `clipboard format version ${String(c.version)} is not supported` };
  if (!Array.isArray(c.nodes) || !c.nodes.length || !c.nodes.every(isNode)) return { error: 'the clipboard components are malformed' };
  const total = c.nodes.reduce((a, n) => a + count(n), 0);
  if (total > MAX_NODES) return { error: `more than ${MAX_NODES} components to paste` };
  return { nodes: c.nodes.map((n) => ({ ...structuredClone(n), props: n.props ?? {} })) };
}

/** Where a paste goes: into the single selected container, after the single
 * selected node, after the last of several, else at the end of the page. */
export function pasteTarget(root: DesignNode, selected: string[], takesChildren: (type: string) => boolean): DropTarget {
  const top = topLevel(root, selected);
  return insertTarget(root, top.length ? top[top.length - 1] : selected.includes(root.id) ? root.id : null, takesChildren);
}

export function pasteCommand(page: string, t: DropTarget, nodes: DesignNode[]): Command {
  return { op: 'paste_nodes', page, parent: t.parent, slot: t.slot, index: t.index, nodes: nodes as unknown as Json };
}

/** One duplicate_node per top-level selected node (one gesture). */
export function duplicateCommands(root: DesignNode, page: string, selected: Iterable<string>): Command[] {
  return topLevel(root, selected).map((node) => ({ op: 'duplicate_node', page, node }));
}

/** One remove_node per top-level selected node (one gesture). */
export function deleteCommands(root: DesignNode, page: string, selected: Iterable<string>): Command[] {
  return topLevel(root, selected).map((node) => ({ op: 'remove_node', page, node }));
}

/** New ids of a copying edit's result (`ids` of designer_edit), in command order. */
export function copiedIds(result: { ids?: { command: number; ids: Record<string, string> }[] } | null | undefined, originals: string[]): string[] {
  const out: string[] = [];
  for (const m of result?.ids ?? []) for (const o of originals) if (m.ids[o]) out.push(m.ids[o]);
  return out;
}

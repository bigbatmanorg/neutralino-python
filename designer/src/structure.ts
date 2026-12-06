// Where a component may stand, from the catalogue Python sends (F04 DESIGN
// "Structure rules"): `parents` (an ancestor of one of these types), and per
// slot `slots_info` (`accepts`, `multiple`). Python refuses a wrong placement
// with INVALID_PARENT; the page checks first so a drop is rejected visibly
// before anything is sent, and the outline shows a row per named slot.
import { childLists, find, ids } from './doc.ts';
import type { Catalogue } from './optimistic.ts';
import type { DesignNode } from './types.ts';

export interface NodeRow {
  kind: 'node';
  id: string;
  type: string;
  depth: number;
  parent: string | null;
  slot: string;
  index: number;
}

/** A named slot of a node (AppShell header, navbar, ...), shown even when empty. */
export interface SlotRow {
  kind: 'slot';
  /** dnd-kit / React key: `s:<parent>:<slot>`. */
  key: string;
  parent: string;
  slot: string;
  depth: number;
  count: number;
}

export type Row = NodeRow | SlotRow;

export const slotKey = (parent: string, slot: string) => `s:${parent}:${slot}`;

/** Named slots of `type` in catalogue order ("children" is not one). */
export function namedSlots(cat: Catalogue, type: string): string[] {
  const e = cat.get(type);
  const fromInfo = Object.keys(e?.slots_info ?? {}).filter((s) => s !== 'children');
  return fromInfo.length ? fromInfo : (e?.slots ?? []).map((s) => (typeof s === 'string' ? s : String((s as { name: string }).name)));
}

/** The outline rows: nodes in document order; a node's children first, then a
 * row per named slot followed by that slot's nodes. */
export function outline(root: DesignNode, cat: Catalogue): Row[] {
  const out: Row[] = [];
  const walk = (n: DesignNode, depth: number, parent: string | null, slot: string, index: number) => {
    out.push({ kind: 'node', id: n.id, type: n.type, depth, parent, slot, index });
    (n.children ?? []).forEach((k, i) => walk(k, depth + 1, n.id, 'children', i));
    const named = namedSlots(cat, n.type);
    const extra = Object.keys(n.slots ?? {}).filter((s) => !named.includes(s));
    for (const s of [...named, ...extra]) {
      const kids = n.slots?.[s] ?? [];
      out.push({ kind: 'slot', key: slotKey(n.id, s), parent: n.id, slot: s, depth: depth + 1, count: kids.length });
      kids.forEach((k, i) => walk(k, depth + 2, n.id, s, i));
    }
  };
  walk(root, 0, null, '', 0);
  return out;
}

/** Types from the page root down to `id` (inclusive). */
export function pathTypes(root: DesignNode, id: string): string[] | null {
  const out: string[] = [];
  const go = (n: DesignNode): boolean => {
    out.push(n.type);
    if (n.id === id) return true;
    for (const [, kids] of childLists(n)) for (const k of kids) if (go(k)) return true;
    out.pop();
    return false;
  };
  return go(root) ? out : null;
}

/** Why `node` cannot go into `slot` of `parent` (null: allowed). `moving`: the
 * node is already on the page (a move), so it does not count as taking the slot. */
export function placementError(cat: Catalogue, root: DesignNode, node: DesignNode, parent: string, slot: string, moving = false): string | null {
  const at = find(root, parent);
  if (!at) return `no node ${parent}`;
  const p = at.node;
  const pe = cat.get(p.type);
  if (!pe) return `unknown component ${p.type}`;
  if (moving && ids(node).has(parent)) return 'a node cannot move into itself';
  if (slot === 'children') {
    if (pe.children !== true) return `${p.type} takes no children`;
  } else if (!namedSlots(cat, p.type).includes(slot)) return `${p.type} has no slot ${slot}`;
  const info = pe.slots_info?.[slot];
  if (info?.accepts && !info.accepts.includes(node.type)) return `${p.type} takes only ${info.accepts.join(' / ')} in ${slot}, not ${node.type}`;
  if (info && info.multiple === false && slot !== 'children') {
    const others = (slot === 'children' ? p.children : p.slots?.[slot])?.filter((k) => k.id !== node.id) ?? [];
    if (others.length) return `${slot} of ${p.type} takes one component`;
  }
  const above = pathTypes(root, parent) ?? [];
  // the node and every descendant need their parent types above them
  const check = (n: DesignNode, ancestors: string[]): string | null => {
    const need = cat.get(n.type)?.parents;
    if (need && need.length && !need.some((t) => ancestors.includes(t))) return `${n.type} must stand inside ${need.join(' / ')}`;
    for (const [, kids] of childLists(n))
      for (const k of kids) {
        const e = check(k, [...ancestors, n.type]);
        if (e) return e;
      }
    return null;
  };
  return check(node, above);
}

export type MoveResult = { parent: string; slot: string; index: number } | { error: string };

/** Moving node `active` onto outline row `over` (a node id or a slot row key):
 * a node row takes the place of that node (or goes inside an empty container),
 * a slot row appends to that slot. Checked against the structure rules. */
export function moveOnto(root: DesignNode, cat: Catalogue, active: string, over: string, takesChildren: (type: string) => boolean): MoveResult | null {
  const a = find(root, active);
  if (!a || !a.parent || active === over) return null;
  let t: { parent: string; slot: string; index: number } | null = null;
  if (over.startsWith('s:')) {
    const [, parent, slot] = over.split(':');
    const p = find(root, parent);
    if (!p) return null;
    const count = (slot === 'children' ? p.node.children : p.node.slots?.[slot])?.length ?? 0;
    const same = a.parent.id === parent && a.slot === slot;
    t = { parent, slot, index: same ? count - 1 : count };
  } else {
    const o = find(root, over);
    if (!o) return null;
    if (ids(a.node).has(over)) return { error: 'a node cannot move into itself' };
    if (takesChildren(o.node.type) && !o.node.children?.length) t = { parent: o.node.id, slot: 'children', index: 0 };
    else if (o.parent) t = { parent: o.parent.id, slot: o.slot, index: o.index };
  }
  if (!t) return null;
  const err = placementError(cat, root, a.node, t.parent, t.slot, true);
  return err ? { error: err } : t;
}

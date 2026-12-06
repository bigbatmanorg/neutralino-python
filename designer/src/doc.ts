// Local, optimistic application of design commands to a copy of the working
// document. It mirrors the semantics of neutralino.development.design
// (insert/move/update/unset/remove) for immediate feedback only: Python stays
// the source of truth and its answer replaces this copy.
import type { Binding, CatalogueEntry, Command, DesignDoc, DesignNode, DesignPage, FunctionDescriptor, JsonObject } from './types.ts';

export const ID_RE = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;

export interface Located {
  node: DesignNode;
  parent: DesignNode | null;
  slot: string;
  index: number;
}

/** Child lists of a node in document order: [slot, nodes] ("children" first). */
export function childLists(n: DesignNode): [string, DesignNode[]][] {
  const out: [string, DesignNode[]][] = [];
  if (Array.isArray(n.children)) out.push(['children', n.children]);
  for (const [k, v] of Object.entries(n.slots ?? {})) if (Array.isArray(v)) out.push([k, v]);
  return out;
}

export function find(root: DesignNode, id: string): Located | null {
  if (root.id === id) return { node: root, parent: null, slot: '', index: 0 };
  const stack = [root];
  while (stack.length) {
    const n = stack.pop()!;
    for (const [slot, kids] of childLists(n))
      for (let i = 0; i < kids.length; i++) {
        if (kids[i].id === id) return { node: kids[i], parent: n, slot, index: i };
        stack.push(kids[i]);
      }
  }
  return null;
}

export function ids(n: DesignNode): Set<string> {
  const out = new Set<string>();
  const stack = [n];
  while (stack.length) {
    const c = stack.pop()!;
    out.add(c.id);
    for (const [, kids] of childLists(c)) stack.push(...kids);
  }
  return out;
}

export function page(doc: DesignDoc, pid: string): DesignPage {
  const p = doc.pages.find((x) => x.id === pid);
  if (!p) throw new Error(`no page ${pid}`);
  return p;
}

function container(parent: DesignNode, slot: string): DesignNode[] {
  if (slot === 'children') return (parent.children ??= []);
  parent.slots ??= {};
  return (parent.slots[slot] ??= []);
}

function prune(parent: DesignNode) {
  if (parent.children && parent.children.length === 0) delete parent.children;
  if (parent.slots) {
    for (const k of Object.keys(parent.slots)) if (parent.slots[k].length === 0) delete parent.slots[k];
    if (Object.keys(parent.slots).length === 0) delete parent.slots;
  }
}

const clamp = (i: unknown, size: number) => {
  if (typeof i !== 'number' || !Number.isInteger(i) || i < 0) throw new Error('index must be an integer >= 0');
  return Math.min(i, size);
};

function must(root: DesignNode, id: unknown): Located {
  const l = typeof id === 'string' ? find(root, id) : null;
  if (!l) throw new Error(`no node ${String(id)}`);
  return l;
}

/** Ops this module can apply locally; others wait for Python's answer. */
export const LOCAL_OPS = new Set([
  'insert_node',
  'move_node',
  'update_props',
  'unset_props',
  'remove_node',
  'set_function',
  'remove_function',
  'set_binding',
  'remove_binding',
  'set_state',
]);

const isObj = (v: unknown): v is JsonObject => !!v && typeof v === 'object' && !Array.isArray(v);

/** Document-level ops (functions, bindings, state), as design.py applies them:
 * a set replaces the entry with the same id and puts it last. */
function applyLogic(d: DesignDoc, c: Command) {
  switch (c.op) {
    case 'set_function': {
      if (!isObj(c.function)) throw new Error('function must be an object');
      const f = structuredClone(c.function) as unknown as FunctionDescriptor;
      d.functions = [...(d.functions ?? []).filter((x) => x.id !== f.id), f];
      break;
    }
    case 'remove_function': {
      const used = (d.bindings ?? []).filter((b) => b.function === c.id).map((b) => b.id);
      if (used.length && !c.remove_references) throw new Error(`bindings ${used.join(', ')} call this function`);
      d.bindings = (d.bindings ?? []).filter((b) => b.function !== c.id);
      d.functions = (d.functions ?? []).filter((f) => f.id !== c.id);
      break;
    }
    case 'set_binding': {
      if (!isObj(c.binding)) throw new Error('binding must be an object');
      const b = structuredClone(c.binding) as unknown as Binding;
      d.bindings = [...(d.bindings ?? []).filter((x) => x.id !== b.id), b];
      break;
    }
    case 'remove_binding': {
      const before = d.bindings?.length ?? 0;
      d.bindings = (d.bindings ?? []).filter((b) => b.id !== c.id);
      if (d.bindings.length === before) throw new Error(`no binding ${String(c.id)}`);
      break;
    }
    case 'set_state': {
      if (typeof c.name !== 'string') throw new Error('name must be a string');
      const state = (d.state ??= {});
      if (c.remove) delete state[c.name];
      else if (!('value' in c)) throw new Error('set_state needs value (or remove)');
      else state[c.name] = structuredClone(c.value);
      break;
    }
  }
}

const LOGIC_OPS = new Set(['set_function', 'remove_function', 'set_binding', 'remove_binding', 'set_state']);

/** A new document with `commands` applied; throws (with no partial change) on an invalid command. */
export function applyLocal(doc: DesignDoc, commands: Command[]): DesignDoc {
  const d = structuredClone(doc);
  for (const c of commands) {
    if (!LOCAL_OPS.has(c.op)) continue;
    if (LOGIC_OPS.has(c.op)) {
      applyLogic(d, c);
      continue;
    }
    const root = page(d, String(c.page)).root;
    switch (c.op) {
      case 'insert_node': {
        const parent = must(root, c.parent).node;
        const node = structuredClone(c.node) as unknown as DesignNode;
        if (!node || typeof node !== 'object' || typeof node.type !== 'string') throw new Error('node must be an object');
        const taken = ids(root);
        for (const id of ids(node)) if (taken.has(id)) throw new Error(`node id ${id} is already used on this page`);
        const items = container(parent, String(c.slot));
        items.splice(clamp(c.index, items.length), 0, node);
        break;
      }
      case 'move_node': {
        const at = must(root, c.node);
        if (!at.parent) throw new Error('the page root cannot be moved');
        if (ids(at.node).has(String(c.parent))) throw new Error('a node cannot move into itself or its descendants');
        const np = must(root, c.parent).node;
        container(at.parent, at.slot).splice(at.index, 1);
        const items = container(np, String(c.slot));
        items.splice(clamp(c.index, items.length), 0, at.node);
        prune(at.parent);
        break;
      }
      case 'update_props': {
        const n = must(root, c.node).node;
        if (!c.props || typeof c.props !== 'object' || Array.isArray(c.props)) throw new Error('props must be an object');
        Object.assign(n.props, structuredClone(c.props as JsonObject));
        break;
      }
      case 'unset_props': {
        const n = must(root, c.node).node;
        for (const k of (c.properties as string[]) ?? []) delete n.props[k];
        break;
      }
      case 'remove_node': {
        const at = must(root, c.node);
        if (!at.parent) throw new Error('the page root cannot be removed');
        container(at.parent, at.slot).splice(at.index, 1);
        prune(at.parent);
        break;
      }
    }
  }
  return d;
}

export interface OutlineRow {
  id: string;
  type: string;
  depth: number;
  parent: string | null;
  slot: string;
  index: number;
}

/** The page tree flattened in document order (the outline's rows). */
export function outlineRows(root: DesignNode): OutlineRow[] {
  const out: OutlineRow[] = [];
  const walk = (n: DesignNode, depth: number, parent: string | null, slot: string, index: number) => {
    out.push({ id: n.id, type: n.type, depth, parent, slot, index });
    for (const [s, kids] of childLists(n)) kids.forEach((k, i) => walk(k, depth + 1, n.id, s, i));
  };
  walk(root, 0, null, '', 0);
  return out;
}

/** A fresh node id for `type` on the page: `button1`, `button2`, ... */
export function freshId(root: DesignNode, type: string): string {
  const taken = ids(root);
  const base = (type.replace(/[^A-Za-z0-9]/g, '').replace(/^[^A-Za-z]+/, '') || 'node').toLowerCase().slice(0, 56);
  for (let i = 1; ; i++) if (!taken.has(`${base}${i}`)) return `${base}${i}`;
}

/** The node the palette inserts: the entry's `insert_props` (validated by
 * Python), else its first example's props, else none. */
export function paletteNode(entry: CatalogueEntry, id: string): DesignNode {
  const props = structuredClone(entry.insert_props ?? entry.examples?.[0]?.props ?? {});
  return { id, type: entry.name, props };
}

export interface DropTarget {
  parent: string;
  slot: string;
  index: number;
}

/** Where a palette insert goes: into the selected node when it takes
 * children (at the end), else after it in its parent; the page root otherwise. */
export function insertTarget(root: DesignNode, selected: string | null, takesChildren: (type: string) => boolean): DropTarget {
  const at = selected ? find(root, selected) : null;
  if (!at || takesChildren(at.node.type)) {
    const n = at?.node ?? root;
    return { parent: n.id, slot: 'children', index: n.children?.length ?? 0 };
  }
  if (!at.parent) return { parent: root.id, slot: 'children', index: root.children?.length ?? 0 };
  return { parent: at.parent.id, slot: at.slot, index: at.index + 1 };
}

/** Moving `active` onto outline row `over`: the place `over` holds (or inside
 * `over` when it is an empty container). Null when the move is invalid or a no-op. */
export function moveTarget(root: DesignNode, active: string, over: string, takesChildren: (type: string) => boolean): DropTarget | null {
  if (active === over) return null;
  const a = find(root, active);
  const o = find(root, over);
  if (!a || !o || !a.parent) return null;
  if (ids(a.node).has(over)) return null; // into itself or a descendant
  if (takesChildren(o.node.type) && !(o.node.children?.length)) return { parent: o.node.id, slot: 'children', index: 0 };
  if (!o.parent) return null;
  // Python pops the node first, then inserts at `index`: within one list the
  // node lands where `over` was (arrayMove semantics).
  return { parent: o.parent.id, slot: o.slot, index: o.index };
}

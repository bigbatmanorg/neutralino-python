// Store ops that preview a command batch on the canvas before Python answers.
// Design props are Python names; the canvas store holds wire names (catalogue
// `wire`). A preview is approximate (no SDK coercion or defaults): the wire tree
// Python returns replaces it.
import type { Op, Props, WireNode } from '../../renderer/src/runtime/store.ts';
import type { CatalogueEntry, Command, DesignNode, JsonObject } from './types.ts';

export type Catalogue = Map<string, CatalogueEntry>;

export function wireProps(cat: Catalogue, type: string, props: JsonObject): Props {
  const entry = cat.get(type);
  const out: Props = {};
  for (const [k, v] of Object.entries(props)) {
    const p = entry?.props.find((x) => x.name === k);
    out[p?.wire ?? k] = v;
  }
  return out;
}

export function wireNode(cat: Catalogue, n: DesignNode): WireNode {
  const slots: Record<string, WireNode[]> = {};
  if (n.children?.length) slots.children = n.children.map((c) => wireNode(cat, c));
  for (const [k, v] of Object.entries(n.slots ?? {})) slots[k] = v.map((c) => wireNode(cat, c));
  return { id: n.id, type: n.type, props: wireProps(cat, n.type, n.props ?? {}), slots, events: [] };
}

/** Ops for the commands of `page`; `typeOf` gives the type of a node already on the canvas. */
export function previewOps(cat: Catalogue, page: string, commands: Command[], typeOf: (id: string) => string | undefined): Op[] {
  const ops: Op[] = [];
  for (const c of commands) {
    if (c.page !== undefined && c.page !== page) continue;
    switch (c.op) {
      case 'insert_node':
        ops.push({ op: 'insert', parent: c.parent, slot: c.slot, index: c.index, node: wireNode(cat, c.node as unknown as DesignNode) });
        break;
      case 'move_node':
        ops.push({ op: 'move', id: c.node, parent: c.parent, slot: c.slot, index: c.index });
        break;
      case 'remove_node':
        ops.push({ op: 'remove', id: c.node });
        break;
      case 'update_props': {
        const type = typeOf(String(c.node));
        if (type) ops.push({ op: 'set', id: c.node, props: wireProps(cat, type, c.props as JsonObject) });
        break;
      }
      case 'unset_props': {
        const type = typeOf(String(c.node));
        if (!type) break;
        const names = Object.keys(wireProps(cat, type, Object.fromEntries(((c.properties as string[]) ?? []).map((k) => [k, null]))));
        ops.push({ op: 'set', id: c.node, props: { __unset: names } });
        break;
      }
    }
  }
  return ops;
}

/** Simulate-mode policy: every event the component's contract declares is
 * active, so interactions are logged even where the design has no handler yet
 * (the wire lists only events with a Python handler). */
export function withContractEvents(n: WireNode, eventsOf: (type: string) => string[]): WireNode {
  const events = [...new Set([...(n.events ?? []), ...eventsOf(n.type)])].sort();
  const slots: Record<string, WireNode[]> = {};
  for (const [k, v] of Object.entries(n.slots ?? {})) slots[k] = v.map((c) => withContractEvents(c, eventsOf));
  return { ...n, events, slots };
}

/** Design-time overlay policy (F00 DECISION): overlays that act on the whole
 * document (scroll lock, focus trap and return) are rendered without them. */
const OVERLAYS = new Set(['Modal', 'Drawer', 'Popover', 'Menu', 'HoverCard', 'Tooltip', 'ComboboxPopover', 'EmojiPickerPopover']);

/** Types whose content is the application's own trusted code: the Designer
 * never renders it (raw HTML could restyle or navigate the workbench, a custom
 * component runs application JS). Trusted Html and every CustomComponent are
 * shown as a labelled placeholder in design and simulate mode; untrusted Html
 * goes through the renderer's sanitizer as in the runtime. */
export function isTrustedCode(n: Pick<WireNode, 'type' | 'props'>): boolean {
  return n.type === 'CustomComponent' || (n.type === 'Html' && n.props?.trusted === true);
}

export function placeholder(n: WireNode): WireNode {
  const what = n.type === 'Html' ? 'Html (trusted markup)' : `CustomComponent ${String(n.props?.component ?? '')}`.trim();
  return {
    id: n.id,
    type: 'Alert',
    props: { title: what, text: 'Trusted application code: not rendered in the Designer. Run the app to see it.', color: 'gray', variant: 'outline' },
    slots: {},
    events: [],
  };
}

/** A project asset (`asset:<id>`) is a file of the application package, which
 * the Designer page does not serve: the canvas shows a labelled image instead. */
export function assetPlaceholder(id: string): string {
  const label = id.replace(/[^A-Za-z0-9_-]/g, '').slice(0, 64);
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="160" height="90"><rect width="160" height="90" fill="#e9ecef" stroke="#adb5bd"/><text x="80" y="50" font-family="sans-serif" font-size="12" text-anchor="middle" fill="#495057">asset ${label}</text></svg>`;
  return `data:image/svg+xml,${encodeURIComponent(svg)}`;
}

/** `openOverlays`: Modal/Drawer/Popover ids the workbench shows open on the canvas. */
export function designPolicy(n: WireNode, openOverlays: ReadonlySet<string> = new Set()): WireNode {
  if (isTrustedCode(n)) return placeholder(n);
  const props = { ...(n.props ?? {}) };
  for (const [k, v] of Object.entries(props)) if (typeof v === 'string' && v.startsWith('asset:')) props[k] = assetPlaceholder(v.slice(6));
  if (OVERLAYS.has(n.type)) Object.assign(props, { lockScroll: false, trapFocus: false, returnFocus: false });
  if (openOverlays.has(n.id)) props.opened = true;
  const slots: Record<string, WireNode[]> = {};
  for (const [k, v] of Object.entries(n.slots ?? {})) slots[k] = v.map((c) => designPolicy(c, openOverlays));
  return { ...n, props, slots };
}

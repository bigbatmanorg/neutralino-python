// Node store: an index of the retained tree mirrored from Python.
// Every node state object is immutable; a change replaces it and notifies
// only that node's subscribers (fine-grained re-render).

export type JSONValue = null | boolean | number | string | JSONValue[] | { [k: string]: JSONValue };
export type Props = Record<string, JSONValue>;

export interface WireNode {
  id: string;
  type: string;
  props?: Props;
  slots?: Record<string, WireNode[]>;
  events?: string[];
  vrev?: number;
  remote?: boolean;
  qgen?: number;
}

export interface NodeState {
  id: string;
  type: string;
  parent: string | null;
  slot: string | null;
  props: Props;
  slots: Record<string, string[]>;
  events: ReadonlySet<string>;
  vrev: number;
  remote: boolean;
  qgen: number;
}

export interface Op {
  op: string;
  [k: string]: unknown;
}

export interface Draft {
  value: JSONValue;
  vrev: number;
  dirty: boolean;
}

type Listener = () => void;

export class Store {
  nodes = new Map<string, NodeState>();
  rootId: string | null = null;
  /** Called whenever a snapshot or route op shows a route (hash sync). */
  onRoute?: (route: string) => void;
  /** Python changed the window title (``title`` op). */
  onTitle?: (title: string) => void;
  route = '/';
  theme: Props = {};
  drafts = new Map<string, Draft>();
  refs = new Map<string, { focus?: () => void; blur?: () => void; select?: () => void; el?: HTMLElement | null; reset?: () => void }>();
  private listeners = new Map<string, Set<Listener>>();
  private rootListeners = new Set<Listener>();
  /** Called when Python replaced an input value (drop pending edits of that id). */
  onValueReplaced: (id: string) => void = () => {};

  subscribe(id: string, fn: Listener): () => void {
    let s = this.listeners.get(id);
    if (!s) this.listeners.set(id, (s = new Set()));
    s.add(fn);
    return () => {
      s!.delete(fn);
      if (s!.size === 0) this.listeners.delete(id);
    };
  }

  subscribeRoot(fn: Listener): () => void {
    this.rootListeners.add(fn);
    return () => this.rootListeners.delete(fn);
  }

  listenerCount(): number {
    let n = this.rootListeners.size;
    for (const s of this.listeners.values()) n += s.size;
    return n;
  }

  get(id: string): NodeState | undefined {
    return this.nodes.get(id);
  }

  private notify(id: string) {
    const s = this.listeners.get(id);
    if (s) for (const fn of [...s]) fn();
  }

  private notifyRoot() {
    for (const fn of [...this.rootListeners]) fn();
  }

  private index(n: WireNode, parent: string | null, slot: string | null) {
    const slots: Record<string, string[]> = {};
    for (const [name, kids] of Object.entries(n.slots ?? {})) {
      slots[name] = kids.map((k) => k.id);
      for (const k of kids) this.index(k, n.id, name);
    }
    const prev = this.nodes.get(n.id);
    this.nodes.set(n.id, {
      id: n.id,
      type: n.type,
      parent,
      slot,
      props: n.props ?? {},
      slots,
      events: new Set(n.events ?? []),
      vrev: n.vrev ?? 0,
      remote: !!n.remote,
      qgen: n.qgen ?? 0,
    });
    // A (re)inserted input starts from the authoritative value unless the
    // user's draft is newer and still based on the same value revision.
    const d = this.drafts.get(n.id);
    if (d && d.vrev !== (n.vrev ?? 0)) this.drafts.delete(n.id);
    if (prev) this.notify(n.id);
  }

  private unindex(id: string) {
    const n = this.nodes.get(id);
    if (!n) return;
    for (const kids of Object.values(n.slots)) for (const k of kids) this.unindex(k);
    this.nodes.delete(id);
    this.drafts.delete(id);
    this.refs.delete(id);
  }

  load(root: WireNode, route: string, theme?: Props) {
    for (const id of [...this.nodes.keys()]) if (!this.isIn(id, root)) this.drafts.delete(id);
    this.nodes.clear();
    this.index(root, null, null);
    this.rootId = root.id;
    this.route = route;
    if (theme) this.theme = theme;
    this.onRoute?.(route);
    this.notifyRoot();
    for (const id of this.listeners.keys()) this.notify(id);
  }

  private isIn(id: string, root: WireNode): boolean {
    const stack = [root];
    while (stack.length) {
      const n = stack.pop()!;
      if (n.id === id) return true;
      for (const kids of Object.values(n.slots ?? {})) stack.push(...kids);
    }
    return false;
  }

  private replaceNode(id: string, patch: Partial<NodeState>) {
    const n = this.nodes.get(id);
    if (!n) return;
    this.nodes.set(id, { ...n, ...patch });
    this.notify(id);
  }

  private setSlots(id: string, slot: string, fn: (ids: string[]) => string[]) {
    const n = this.nodes.get(id);
    if (!n) throw new Error(`unknown parent ${id}`);
    const next = fn([...(n.slots[slot] ?? [])]);
    const slots = { ...n.slots };
    if (next.length) slots[slot] = next;
    else delete slots[slot];
    this.replaceNode(id, { slots });
  }

  /** Apply ordered operations atomically (throws -> caller requests resync). */
  apply(ops: Op[]) {
    for (const op of ops) {
      switch (op.op) {
        case 'set': {
          const id = op.id as string;
          const n = this.nodes.get(id);
          if (!n) break; // removed meanwhile: ignore
          const raw = op.props as Props;
          const props = { ...n.props };
          let vrev = n.vrev;
          let events = n.events;
          let qgen = n.qgen;
          for (const [k, v] of Object.entries(raw)) {
            if (k === '__unset') for (const key of v as string[]) delete props[key];
            else if (k === '__vrev') vrev = v as number;
            else if (k === '__events') events = new Set(v as string[]);
            else if (k === '__qgen') qgen = v as number;
            else props[k] = v;
          }
          if (vrev !== n.vrev) {
            this.drafts.delete(id);
            this.onValueReplaced(id);
          }
          this.replaceNode(id, { props, vrev, events, qgen });
          break;
        }
        case 'insert': {
          const node = op.node as WireNode;
          const parent = op.parent as string;
          const slot = op.slot as string;
          this.index(node, parent, slot);
          this.setSlots(parent, slot, (ids) => {
            const i = Math.min(op.index as number, ids.length);
            ids.splice(i, 0, node.id);
            return ids;
          });
          break;
        }
        case 'remove': {
          const id = op.id as string;
          const n = this.nodes.get(id);
          if (!n) break;
          if (n.parent) this.setSlots(n.parent, n.slot!, (ids) => ids.filter((x) => x !== id));
          this.unindex(id);
          break;
        }
        case 'move': {
          const id = op.id as string;
          const n = this.nodes.get(id);
          if (!n) break;
          if (n.parent) this.setSlots(n.parent, n.slot!, (ids) => ids.filter((x) => x !== id));
          const parent = op.parent as string;
          const slot = op.slot as string;
          this.setSlots(parent, slot, (ids) => {
            ids.splice(Math.min(op.index as number, ids.length), 0, id);
            return ids;
          });
          this.replaceNode(id, { parent, slot });
          break;
        }
        case 'replace': {
          const node = op.node as WireNode;
          const old = this.nodes.get(op.id as string);
          if (!old) break;
          this.unindex(old.id);
          this.index(node, old.parent, old.slot);
          if (old.parent) this.setSlots(old.parent, old.slot!, (ids) => ids.map((x) => (x === old.id ? node.id : x)));
          break;
        }
        case 'append': {
          const id = op.id as string;
          const n = this.nodes.get(id);
          if (!n) break;
          const key = op.key as string;
          const cur = Array.isArray(n.props[key]) ? (n.props[key] as JSONValue[]) : [];
          const max = (op.max as number) || 1000;
          const next = cur.concat(op.items as JSONValue[]);
          this.replaceNode(id, { props: { ...n.props, [key]: next.length > max ? next.slice(next.length - max) : next } });
          break;
        }
        case 'theme':
          this.theme = op.theme as Props;
          this.notifyRoot();
          break;
        case 'title':
          this.onTitle?.(String(op.title ?? ''));
          break;
        case 'route':
        case 'snapshot':
          this.load(op.root as WireNode, op.route as string, op.theme as Props | undefined);
          break;
        default:
          throw new Error(`unknown op ${op.op}`);
      }
    }
  }

  /** Mirror a value the page just committed to Python (Python stores it
   * without echoing a patch back). ``notify`` re-renders the node. */
  commitLocal(id: string, prop: string, value: JSONValue, notify = false) {
    const n = this.nodes.get(id);
    if (!n) return;
    this.nodes.set(id, { ...n, props: { ...n.props, [prop]: value } });
    if (notify) this.notify(id);
  }

  /** Ids of value components below ``id`` (forms). */
  descendants(id: string): string[] {
    const out: string[] = [];
    const stack = [id];
    while (stack.length) {
      const cur = this.nodes.get(stack.pop()!);
      if (!cur) continue;
      for (const kids of Object.values(cur.slots)) for (const k of kids) {
        out.push(k);
        stack.push(k);
      }
    }
    return out;
  }
}

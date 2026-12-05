// F00-02 design-host prototype. Renders the stock renderer adapters (unchanged,
// imported from renderer/src) into independent canvases backed by a local
// DesignSession: no PythonBackend, no Neutralino.init per canvas, no project
// execution. The workbench (this page) talks to Python only for the test harness.
import { useEffect, useState, useSyncExternalStore } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MantineProvider, type MantineColorSchemeManager } from '@mantine/core';
import { Notifications, createNotificationsStore, showNotification } from '@mantine/notifications';
import { DndContext, KeyboardSensor, PointerSensor, closestCenter, useSensor, useSensors, type DragEndEvent } from '@dnd-kit/core';
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy, arrayMove } from '@dnd-kit/sortable';
import { CSS as DndCSS } from '@dnd-kit/utilities';
import '@mantine/core/styles.css';
import '@mantine/charts/styles.css';
import '@mantine/notifications/styles.css';
import { PythonBackend } from '@bridge';
import { Store, type JSONValue, type WireNode, type Props } from '@renderer/runtime/store';
import { buildTheme } from '@renderer/runtime/theme';
import { NodeView, SessionCtx } from '@renderer/runtime/node';
import { contracts, type Session, type Notify, type CommandHandler, type NotifyArgs } from '@renderer/runtime/session';
import './workbench.css';
import.meta.glob('@renderer/adapters/*.tsx', { eager: true });

declare const NL_PYTHON_EXTENSION_ID: string;
declare const Neutralino: { init(): void };

type Mode = 'design' | 'simulate';
interface LogEntry { mode: Mode; kind: string; id: string; name: string; payload?: JSONValue }

/** The local session a canvas renders against. Same members the adapters use. */
class DesignSession {
  generation = 0;
  revision = 0;
  status: 'ready' = 'ready';
  error: string | null = null;
  pendingForms = new Set<string>();
  stats = { patches: 0, ops: 0, eventsSent: 0, batches: 0 };
  delayMs = 0;
  mode: Mode = 'design';
  log: LogEntry[] = [];
  commands = new Map<string, CommandHandler>();
  notify: Notify = () => {};
  constructor(public store: Store) {}
  onStatus(_fn: () => void) { return () => false; }
  registerCommand(name: string, fn: CommandHandler) { this.commands.set(name, fn); }
  edit(id: string, value: JSONValue, _sync: string, _ms: number) {
    const n = this.store.get(id);
    if (!n) return;
    this.store.drafts.set(id, { value, vrev: n.vrev, dirty: true });
    if (this.mode === 'simulate') this.store.commitLocal(id, contracts.get(n.type)?.value?.prop ?? 'value', value);
    this.log.push({ mode: this.mode, kind: 'edit', id, name: 'change', payload: value });
  }
  commitNow(_id: string) {}
  flushDrafts() {}
  emit(id: string, name: string, payload: Record<string, JSONValue> = {}) {
    this.log.push({ mode: this.mode, kind: 'event', id, name, payload });
  }
  report(id: string, name: string, payload: Record<string, JSONValue>) {
    this.log.push({ mode: this.mode, kind: 'report', id, name, payload });
  }
  async flush() {}
  formDrafts(formId: string): Record<string, JSONValue> {
    const values: Record<string, JSONValue> = {};
    for (const id of this.store.descendants(formId)) {
      const n = this.store.get(id);
      if (!n || typeof n.props.name !== 'string' || !n.props.name) continue;
      const c = contracts.get(n.type);
      if (!c?.value) continue;
      const d = this.store.drafts.get(id);
      values[id] = d ? d.value : (n.props[c.value.prop] ?? null);
    }
    return values;
  }
  async submit(formId: string, values: Record<string, JSONValue>) {
    this.log.push({ mode: this.mode, kind: 'submit', id: formId, name: 'submit', payload: values });
    return { ok: true, errors: {}, error: null };
  }
  async query(id: string, q: Record<string, JSONValue>) {
    this.log.push({ mode: this.mode, kind: 'query', id, name: 'query', payload: q });
    const rows = ((this.store.get(id)?.props.rows as Record<string, JSONValue>[] | undefined) ?? []);
    const offset = (q.offset as number) ?? 0;
    const limit = (q.limit as number) ?? 10;
    return { rows: rows.slice(offset, offset + limit), total: rows.length, offset };
  }
  dispose(_reason: string) {}
}

const memoryScheme = (s: 'light' | 'dark'): MantineColorSchemeManager => ({
  get: () => s, set: () => {}, subscribe: () => {}, unsubscribe: () => {}, clear: () => {},
});

class Canvas {
  frame: HTMLDivElement;
  content: HTMLDivElement;
  portals: HTMLDivElement;
  overlay: HTMLDivElement;
  sel: HTMLDivElement;
  hover: HTMLDivElement;
  handle: HTMLDivElement;
  store = new Store();
  session: DesignSession;
  proxy: Session;
  accessed = new Set<string>();
  notifStore = createNotificationsStore();
  root: Root | null = null;
  selected: string | null = null;
  commits = 0;
  hoverTimes: number[] = [];

  constructor(host: HTMLElement, public name: string, public scheme: 'light' | 'dark', public w: number, public h: number, public scale: number) {
    const mk = (cls: string, parent: HTMLElement) => {
      const d = document.createElement('div');
      d.className = cls;
      parent.appendChild(d);
      return d;
    };
    const wrap = mk('f00-wrap', host);
    wrap.style.width = `${w * scale}px`;
    wrap.style.height = `${h * scale}px`;
    this.frame = mk('f00-frame', wrap);
    this.frame.dataset.canvas = name;
    Object.assign(this.frame.style, { width: `${w}px`, height: `${h}px`, transform: `scale(${scale})` });
    this.content = mk('f00-content', this.frame);
    this.portals = mk('f00-portals', this.frame);
    this.overlay = mk('f00-overlay', this.frame);
    this.hover = mk('f00-hover', this.overlay);
    this.sel = mk('f00-sel', this.overlay);
    this.handle = mk('f00-handle', this.overlay);
    this.handle.dataset.testid = `handle-${name}`;
    this.session = new DesignSession(this.store);
    const accessed = this.accessed;
    this.proxy = new Proxy(this.session, {
      get(t, p, r) {
        if (typeof p === 'string') accessed.add(p);
        return Reflect.get(t, p, r);
      },
    }) as unknown as Session;
    this.session.notify = (a: NotifyArgs) => showNotification({ ...a, autoClose: false }, this.notifStore);
    this.installInteraction();
  }

  mount(wire: WireNode, route: string, theme: Props) {
    this.store.load(wire, route, theme);
    this.root = createRoot(this.content);
    const self = this;
    function CanvasRoot() {
      const rootId = useSyncExternalStore((cb) => self.store.subscribeRoot(cb), () => self.store.rootId);
      const t = useSyncExternalStore((cb) => self.store.subscribeRoot(cb), () => self.store.theme);
      const base = buildTheme(t);
      const theme = {
        ...base,
        components: { ...(base.components ?? {}), Portal: { defaultProps: { target: self.portals } } },
      };
      return (
        <MantineProvider
          theme={theme}
          cssVariablesSelector={`[data-canvas="${self.name}"]`}
          getRootElement={() => self.frame}
          forceColorScheme={self.scheme}
          colorSchemeManager={memoryScheme(self.scheme)}
        >
          <Notifications store={self.notifStore} portalProps={{ target: self.portals }} position="top-right" />
          <SessionCtx.Provider value={self.proxy}>{rootId && <NodeView id={rootId} />}</SessionCtx.Provider>
        </MantineProvider>
      );
    }
    this.root.render(<CanvasRoot />);
  }

  /** Canvas-scoped node lookup: ids repeat across canvases by design. */
  el(id: string): HTMLElement | null {
    return this.frame.querySelector(`[data-ui-id="${CSS.escape(id)}"]`);
  }

  /** Client rect of a node in canvas (unscaled) coordinates. */
  local(el: Element) {
    const f = this.frame.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    return { x: (r.left - f.left) / this.scale, y: (r.top - f.top) / this.scale, w: r.width / this.scale, h: r.height / this.scale };
  }

  place(box: HTMLDivElement, el: Element | null) {
    if (!el) {
      box.style.display = 'none';
      return;
    }
    const r = this.local(el);
    Object.assign(box.style, { display: 'block', left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
  }

  hit(target: EventTarget | null): string | null {
    const el = (target as Element | null)?.closest?.('[data-ui-id]');
    return el && this.frame.contains(el) ? el.getAttribute('data-ui-id') : null;
  }

  select(id: string | null) {
    this.selected = id;
    const el = id ? this.el(id) : null;
    this.place(this.sel, el);
    if (el) {
      const r = this.local(el);
      Object.assign(this.handle.style, { display: 'block', left: `${r.x + r.w - 6}px`, top: `${r.y + r.h - 6}px` });
    } else this.handle.style.display = 'none';
    selectionListeners.forEach((f) => f());
  }

  /** Design mode: the canvas swallows input before React sees it (capture on an
   * ancestor of the React root) and turns it into selection. */
  installInteraction() {
    const block = (e: Event) => {
      if (this.session.mode !== 'design') return;
      if (e.target === this.handle) return;
      e.preventDefault();
      e.stopPropagation();
    };
    for (const t of ['click', 'dblclick', 'mousedown', 'mouseup', 'pointerup', 'keydown', 'keyup', 'input', 'change', 'submit', 'focusin', 'contextmenu'])
      this.frame.addEventListener(t, block, true);
    this.frame.addEventListener(
      'pointerdown',
      (e) => {
        if (this.session.mode !== 'design' || e.target === this.handle) return;
        e.preventDefault();
        e.stopPropagation();
        this.select(this.hit(e.target));
      },
      true,
    );
    let pending = false;
    this.frame.addEventListener(
      'pointermove',
      (e) => {
        if (this.session.mode !== 'design' || pending) return;
        pending = true;
        requestAnimationFrame(() => {
          const t0 = performance.now();
          const id = this.hit(e.target);
          this.place(this.hover, id ? this.el(id) : null);
          this.hoverTimes.push(performance.now() - t0);
          pending = false;
        });
      },
      true,
    );
    // Resize: live preview on the DOM only; one store commit on release.
    let start: { x: number; w: number; el: HTMLElement; id: string } | null = null;
    this.handle.addEventListener('pointerdown', (e) => {
      if (!this.selected) return;
      const el = this.el(this.selected);
      if (!el) return;
      e.preventDefault();
      e.stopPropagation();
      this.handle.setPointerCapture(e.pointerId);
      start = { x: e.clientX, w: this.local(el).w, el, id: this.selected };
    });
    this.handle.addEventListener('pointermove', (e) => {
      if (!start) return;
      const w = Math.max(80, Math.round(start.w + (e.clientX - start.x) / this.scale));
      start.el.style.width = `${w}px`;
      this.place(this.sel, start.el);
    });
    this.handle.addEventListener('pointerup', (e) => {
      if (!start) return;
      const w = Math.max(80, Math.round(start.w + (e.clientX - start.x) / this.scale));
      start.el.style.width = '';
      this.store.apply([{ op: 'set', id: start.id, props: { w } }]);
      this.commits++;
      const id = start.id;
      start = null;
      requestAnimationFrame(() => this.select(id));
    });
  }
}

const selectionListeners = new Set<() => void>();
const canvases = new Map<string, Canvas>();

// ---- outline with dnd-kit (pointer + keyboard), committing one move per drop
function OutlineItem({ id, label }: { id: string; label: string }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id });
  return (
    <li ref={setNodeRef} data-outline={id} {...attributes} {...listeners}
      style={{ transform: DndCSS.Transform.toString(transform), transition, opacity: isDragging ? 0.5 : 1 }}>
      {label}
    </li>
  );
}

function Outline({ canvas, parentId }: { canvas: Canvas; parentId: string }) {
  const children = useSyncExternalStore(
    (cb) => canvas.store.subscribe(parentId, cb),
    () => canvas.store.get(parentId)?.slots.children ?? [],
  );
  const sensors = useSensors(useSensor(PointerSensor), useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }));
  const onDragEnd = (e: DragEndEvent) => {
    if (!e.over || e.active.id === e.over.id) return;
    const from = children.indexOf(String(e.active.id));
    const to = children.indexOf(String(e.over.id));
    const next = arrayMove(children, from, to);
    canvas.store.apply([{ op: 'move', id: String(e.active.id), parent: parentId, slot: 'children', index: next.indexOf(String(e.active.id)) }]);
    canvas.commits++;
  };
  return (
    <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
      <SortableContext items={children} strategy={verticalListSortingStrategy}>
        <ol className="f00-outline">
          {children.map((id) => (
            <OutlineItem key={id} id={id} label={`${canvas.store.get(id)?.type} ${id}`} />
          ))}
        </ol>
      </SortableContext>
    </DndContext>
  );
}

function Workbench({ outlineFor }: { outlineFor: { canvas: Canvas; parent: string } | null }) {
  const [, force] = useState(0);
  useEffect(() => {
    const f = () => force((x) => x + 1);
    selectionListeners.add(f);
    return () => void selectionListeners.delete(f);
  }, []);
  const a = canvases.get('A');
  return (
    <MantineProvider>
      <div className="f00-bench">
        <b>Workbench</b> selected: <span data-testid="selected">{a?.selected ?? '-'}</span>
        {outlineFor && <Outline canvas={outlineFor.canvas} parentId={outlineFor.parent} />}
      </div>
    </MantineProvider>
  );
}

// ---- test harness (workbench <-> Python); canvases never see this backend
Neutralino.init();
const backend = new PythonBackend(NL_PYTHON_EXTENSION_ID, { timeoutMs: 30000 });
const errors: string[] = [];
window.addEventListener('error', (e) => errors.push(String(e.message)));
const origError = console.error.bind(console);
console.error = (...a: unknown[]) => {
  errors.push(a.map(String).join(' ').slice(0, 300));
  origError(...a);
};
const benchRoot = createRoot(document.getElementById('bench')!);
const host = document.getElementById('canvases')!;
const frames = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));

function semantics(c: Canvas) {
  const out: Record<string, unknown> = {};
  for (const el of c.frame.querySelectorAll('[data-ui-id]')) {
    const id = el.getAttribute('data-ui-id')!;
    if (out[id]) continue;
    const r = c.local(el);
    out[id] = {
      type: c.store.get(id)?.type ?? null,
      tag: el.tagName.toLowerCase(),
      role: el.getAttribute('role'),
      text: ((el as HTMLElement).innerText || '').replace(/\s+/g, ' ').trim().slice(0, 120),
      w: Math.round(r.w),
      h: Math.round(r.h),
      shown: r.w > 0 && r.h > 0,
      inPortal: !!el.closest('[data-portal], .f00-portals'),
    };
  }
  return out;
}

/** Design-time overlay policy: wire props of overlays that would otherwise act
 * on the whole document (scroll lock, focus trap/return). Adapters unchanged. */
const OVERLAYS = new Set(['Modal', 'Drawer', 'Popover', 'Menu', 'HoverCard', 'Tooltip', 'ComboboxPopover', 'EmojiPickerPopover']);
function designPolicy(n: WireNode): WireNode {
  const props = { ...(n.props ?? {}) };
  if (OVERLAYS.has(n.type)) Object.assign(props, { lockScroll: false, trapFocus: false, returnFocus: false });
  const slots: Record<string, WireNode[]> = {};
  for (const [k, v] of Object.entries(n.slots ?? {})) slots[k] = v.map(designPolicy);
  return { ...n, props, slots };
}

function unmountAll() {
  for (const c of canvases.values()) c.root?.unmount();
  host.replaceChildren();
  canvases.clear();
}

function rectIn(inner: DOMRect, outer: DOMRect) {
  return inner.left >= outer.left - 1 && inner.top >= outer.top - 1 && inner.right <= outer.right + 1 && inner.bottom <= outer.bottom + 1;
}

const R = (name: string, fn: (p: Record<string, JSONValue>) => unknown) => backend.register(`f00.${name}`, fn as never);

R('mount', async ({ wire, route, theme, w, h, policy }) => {
  unmountAll();
  document.body.focus();
  const A = new Canvas(host, 'A', 'light', w as number, h as number, 1);
  const B = new Canvas(host, 'B', 'dark', w as number, h as number, 0.5);
  canvases.set('A', A).set('B', B);
  const tree = policy ? designPolicy(wire as unknown as WireNode) : (wire as unknown as WireNode);
  for (const c of [A, B]) c.mount(tree, route as string, (theme ?? {}) as Props);
  const mainId = [...A.store.nodes.values()].find((n) => n.type === 'Stack' && n.slots.children?.length === 3)?.id ?? null;
  benchRoot.render(<Workbench outlineFor={mainId ? { canvas: A, parent: mainId } : null} />);
  await frames();
  return { ok: true, mainId };
});

R('inspect', async () => {
  await frames();
  const A = canvases.get('A')!;
  const B = canvases.get('B')!;
  const fA = A.frame.getBoundingClientRect();
  const fB = B.frame.getBoundingClientRect();
  const dialogs = (c: Canvas) => [...c.portals.querySelectorAll('[role="dialog"], .mantine-Popover-dropdown, .mantine-Modal-content')].map((e) => e.getBoundingClientRect());
  const bg = (c: Canvas) => getComputedStyle(c.content.firstElementChild ?? c.content).backgroundColor;
  const firstOf = (c: Canvas, type: string) => [...c.store.nodes.values()].find((n) => n.type === type)?.id;
  const style = (c: Canvas, type: string, prop: 'color' | 'backgroundColor') => {
    const id = firstOf(c, type);
    const el = id ? c.el(id) : null;
    return el ? getComputedStyle(el)[prop] : null;
  };
  const layer = (c: Canvas) => [...c.portals.children].map((e) => ({
    cls: (e.getAttribute('class') ?? '').split(' ').filter((x) => x.startsWith('mantine-') || x.startsWith('m_')).slice(0, 3).join(' '),
    role: e.querySelector('[role]')?.getAttribute('role') ?? null,
    text: ((e as HTMLElement).innerText || '').replace(/\s+/g, ' ').trim().slice(0, 60),
    inside: rectIn(e.getBoundingClientRect(), c.frame.getBoundingClientRect()),
  }));
  const extra = {
    portalLayer: { A: layer(A), B: layer(B) },
    bodyAttrs: [...document.body.attributes].map((a) => `${a.name}=${a.value.slice(0, 60)}`),
    bodyOverflow: getComputedStyle(document.body).overflow,
    titleColor: { A: style(A, 'Title', 'color'), B: style(B, 'Title', 'color') },
    cardBackground: { A: style(A, 'Card', 'backgroundColor'), B: style(B, 'Card', 'backgroundColor') },
    frameText: { A: A.frame.innerText.includes('only in B'), B: B.frame.innerText.includes('only in B') },
    activeOutline: document.activeElement?.getAttribute('data-outline') ?? null,
  };
  return {
    ...extra,
    semanticsA: semantics(A),
    semanticsB: semantics(B),
    accessed: { A: [...A.accessed].sort(), B: [...B.accessed].sort() },
    documentScheme: document.documentElement.getAttribute('data-mantine-color-scheme'),
    frameScheme: { A: A.frame.getAttribute('data-mantine-color-scheme'), B: B.frame.getAttribute('data-mantine-color-scheme') },
    background: { A: bg(A), B: bg(B), body: getComputedStyle(document.body).backgroundColor },
    bodyPortals: document.querySelectorAll('body > [data-portal]').length,
    portalsIn: { A: A.portals.querySelectorAll('[data-portal]').length, B: B.portals.querySelectorAll('[data-portal]').length },
    overlaysInsideFrame: { A: dialogs(A).map((r) => rectIn(r, fA)), B: dialogs(B).map((r) => rectIn(r, fB)) },
    bodyStyle: { overflow: getComputedStyle(document.body).overflow, removeScroll: document.body.hasAttribute('data-remove-scroll-bar') || !!document.querySelector('style[data-remove-scroll]') || document.body.style.overflow },
    activeElement: { tag: document.activeElement?.tagName ?? null, inA: A.frame.contains(document.activeElement), inB: B.frame.contains(document.activeElement) },
    duplicateIdsInDocument: (() => {
      const seen = new Map<string, number>();
      document.querySelectorAll('[data-ui-id]').forEach((e) => seen.set(e.getAttribute('data-ui-id')!, (seen.get(e.getAttribute('data-ui-id')!) ?? 0) + 1));
      return [...seen.values()].filter((n) => n > 1).length;
    })(),
    logs: { A: A.session.log, B: B.session.log },
    commits: { A: A.commits, B: B.commits },
    selected: A.selected,
    errors,
  };
});

R('rect', ({ canvas, id, outline }) => {
  const c = canvases.get(canvas as string)!;
  const el = outline ? document.querySelector(`[data-outline="${id}"]`) : id === '__handle' ? c.handle : c.el(id as string);
  if (!el) return null;
  const r = el.getBoundingClientRect();
  return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), w: r.width, h: r.height, scale: c.scale };
});

R('focusOutline', ({ id }) => {
  const el = document.querySelector<HTMLElement>(`[data-outline="${id}"]`);
  el?.focus();
  return document.activeElement === el;
});

R('mode', ({ canvas, mode }) => {
  canvases.get(canvas as string)!.session.mode = mode as Mode;
  return true;
});

R('notify', ({ canvas, message }) => {
  canvases.get(canvas as string)!.session.notify({ message: message as string, title: 'F00' });
  return true;
});

R('children', ({ canvas, id }) => canvases.get(canvas as string)!.store.get(id as string)?.slots.children ?? null);
R('props', ({ canvas, id }) => canvases.get(canvas as string)!.store.get(id as string)?.props ?? null);
R('width', ({ canvas, id }) => {
  const c = canvases.get(canvas as string)!;
  const el = c.el(id as string);
  return el ? Math.round(c.local(el).w) : null;
});

/** 1,000+ node design: mount time, local hover hit-test, local prop commit to paint. */
R('perf', async ({ cards }) => {
  const n = cards as number;
  const kids: WireNode[] = [];
  for (let i = 0; i < n; i++)
    kids.push({ id: `c${i}`, type: 'Card', props: { with_border: true, padding: 'xs' }, slots: { children: [
      { id: `t${i}`, type: 'Text', props: { text: `Row ${i}` } },
      { id: `b${i}`, type: 'Button', props: { label: `Act ${i}`, size: 'xs' } },
      { id: `i${i}`, type: 'TextInput', props: { label: `Field ${i}`, value: '' } },
    ] } });
  const wire: WireNode = { id: 'perfroot', type: 'Page', props: {}, slots: { children: [{ id: 'grid', type: 'SimpleGrid', props: { cols: 4 }, slots: { children: kids } }] } };
  const nodes = 2 + n * 4;
  unmountAll();
  const C = new Canvas(host, 'C', 'light', 1000, 720, 1);
  canvases.set('C', C);
  const t0 = performance.now();
  C.mount(wire, '/', {});
  while (!C.el(`t${n - 1}`)) await new Promise((r) => setTimeout(r, 5));
  await frames();
  const mountMs = performance.now() - t0;
  // hover hit-test + overlay placement over random nodes
  const hit: number[] = [];
  for (let k = 0; k < 300; k++) {
    const el = C.el(`b${(k * 37) % n}`)!;
    const t = performance.now();
    const id = C.hit(el);
    C.place(C.hover, id ? C.el(id) : null);
    hit.push(performance.now() - t);
  }
  // local prop commit -> painted frame
  const commit: number[] = [];
  for (let k = 0; k < 60; k++) {
    const id = `t${(k * 53) % n}`;
    const t = performance.now();
    C.store.apply([{ op: 'set', id, props: { text: `Edited ${k}` } }]);
    await new Promise((r) => requestAnimationFrame(r));
    commit.push(performance.now() - t);
  }
  const q = (a: number[], p: number) => [...a].sort((x, y) => x - y)[Math.min(a.length - 1, Math.floor(a.length * p))];
  return {
    nodes,
    domNodes: C.frame.getElementsByTagName('*').length,
    mountMs: Math.round(mountMs),
    hitP50: q(hit, 0.5), hitP95: q(hit, 0.95),
    commitP50: q(commit, 0.5), commitP95: q(commit, 0.95),
    heapMB: (performance as unknown as { memory?: { usedJSHeapSize: number } }).memory?.usedJSHeapSize ?? null,
  };
});

backend.invoke('f00_ready', {}).catch((e: unknown) => console.error('ready failed', e));

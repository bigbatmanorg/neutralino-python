// A Designer canvas: the stock renderer adapters in their own React root with a
// scoped MantineProvider (CSS variables, colour scheme and typography on the
// frame, not the document), their own portal layer and notifications store, and
// a selection overlay found by `data-ui-id`. Ported from the F00 prototype.
import { useSyncExternalStore } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MantineProvider, type MantineColorSchemeManager } from '@mantine/core';
import { Notifications, createNotificationsStore, showNotification } from '@mantine/notifications';
import { Store, type Op, type Props, type WireNode } from '@renderer/runtime/store';
import { buildTheme } from '@renderer/runtime/theme';
import { NodeView, SessionCtx } from '@renderer/runtime/node';
import type { NotifyArgs } from '@renderer/runtime/host';
import { DesignerSession, type Mode } from './session.ts';
import { designPolicy, withContractEvents } from './optimistic.ts';
import { CONTRACTS } from '@renderer/generated/contracts';

const TRUSTED_TYPES = new Set(['Html', 'CustomComponent']);
const EVENTS = new Map(CONTRACTS.map((c) => [c.name, Object.keys(c.events)]));
const contractEvents = (type: string) => EVENTS.get(type) ?? [];
import type { SimLog } from './simlog.ts';

const memoryScheme = (s: 'light' | 'dark'): MantineColorSchemeManager => ({
  get: () => s,
  set: () => {},
  subscribe: () => {},
  unsubscribe: () => {},
  clear: () => {},
});

/** Input the canvas swallows in design mode (capture phase, before React).
 * Not pointerup/mouseup: a workbench drag (palette to canvas) ends with them on
 * the document; with the press and the click blocked they start nothing. */
const BLOCKED = ['click', 'dblclick', 'mousedown', 'keydown', 'keyup', 'keypress', 'input', 'change', 'submit', 'focusin', 'contextmenu', 'wheel', 'touchstart'];

let counter = 0;

export class Canvas {
  readonly name: string;
  readonly frame: HTMLDivElement;
  readonly content: HTMLDivElement;
  readonly portals: HTMLDivElement;
  readonly overlay: HTMLDivElement;
  private sel: HTMLDivElement;
  private hover: HTMLDivElement;
  readonly store = new Store();
  readonly session: DesignerSession;
  private notifStore = createNotificationsStore();
  private root: Root | null = null;
  private scheme: 'light' | 'dark' = 'light';
  private viewListeners = new Set<() => void>();
  private epoch = 0;
  selected: string | null = null;
  /** Overlay ids shown open on the canvas (design-time only, never saved). */
  openOverlays: ReadonlySet<string> = new Set();
  private log: SimLog;
  /** Called with the node id picked on the canvas in design mode (null: none). */
  onPick: (id: string | null) => void = () => {};
  private offs: (() => void)[] = [];

  constructor(host: HTMLElement, log: SimLog) {
    this.name = `c${++counter}`;
    const mk = (cls: string, parent: HTMLElement) => {
      const d = document.createElement('div');
      d.className = cls;
      parent.appendChild(d);
      return d;
    };
    this.frame = mk('dz-frame', host);
    this.frame.dataset.canvas = this.name;
    this.frame.dataset.testid = 'canvas';
    this.content = mk('dz-content', this.frame);
    this.portals = mk('dz-portals', this.frame);
    this.overlay = mk('dz-overlay', this.frame);
    this.hover = mk('dz-hover', this.overlay);
    this.sel = mk('dz-sel', this.overlay);
    this.sel.dataset.testid = 'selection';
    this.log = log;
    this.session = new DesignerSession(this.store, () => this.frame, log);
    this.session.notify = (a: NotifyArgs) => showNotification({ ...a, autoClose: false }, this.notifStore);
    this.installInteraction();
  }

  get mode(): Mode {
    return this.session.mode;
  }

  /** A mode switch remounts the tree: adapters keep values typed while
   * simulating in their own React state, which a store reload does not reset. */
  set mode(m: Mode) {
    if (m !== this.session.mode) {
      this.epoch++;
      for (const fn of [...this.viewListeners]) fn();
    }
    this.session.mode = m;
    this.frame.dataset.mode = m;
    this.place(this.hover, null);
  }

  setScheme(s: 'light' | 'dark') {
    if (s === this.scheme) return;
    this.scheme = s;
    for (const fn of [...this.viewListeners]) fn();
  }

  /** Show `wire` (design policy applied; in simulate mode every contract event
   * is active). Local drafts from a simulate session are dropped: the canvas
   * shows exactly Python's tree. Keeps the React root across loads. */
  load(wire: WireNode, route: string, theme: Props) {
    const shown = designPolicy(wire, this.openOverlays);
    this.store.drafts.clear();
    this.store.load(this.session.mode === 'simulate' ? withContractEvents(shown, contractEvents) : shown, route, theme);
    if (!this.root) this.mount();
    requestAnimationFrame(() => this.select(this.selected));
  }

  clear() {
    this.store.load({ id: '__empty', type: 'Page', props: {}, slots: {} }, '/', {});
    this.select(null);
  }

  /** Optimistic preview; an op that does not apply is skipped (reconcile fixes it). */
  preview(ops: Op[]) {
    for (let op of ops)
      try {
        // trusted code never renders, not even before Python's answer
        if (op.op === 'insert') op = { ...op, node: designPolicy(op.node as WireNode, this.openOverlays) };
        if (op.op === 'set' && TRUSTED_TYPES.has(this.store.get(String(op.id))?.type ?? '')) continue;
        this.store.apply([op]);
      } catch {
        // the canvas waits for Python's wire tree
      }
    requestAnimationFrame(() => this.select(this.selected));
  }

  private mount() {
    this.root = createRoot(this.content);
    const self = this;
    function CanvasRoot() {
      const rootId = useSyncExternalStore((cb) => self.store.subscribeRoot(cb), () => self.store.rootId);
      const t = useSyncExternalStore((cb) => self.store.subscribeRoot(cb), () => self.store.theme);
      const view = useSyncExternalStore(
        (cb) => {
          self.viewListeners.add(cb);
          return () => void self.viewListeners.delete(cb);
        },
        () => `${self.scheme}|${self.epoch}`,
      );
      const [scheme, epoch] = view.split('|') as ['light' | 'dark', string];
      const base = buildTheme(t);
      const theme = { ...base, components: { ...(base.components ?? {}), Portal: { defaultProps: { target: self.portals } } } };
      return (
        <MantineProvider
          theme={theme}
          cssVariablesSelector={`[data-canvas="${self.name}"]`}
          getRootElement={() => self.frame}
          forceColorScheme={scheme}
          colorSchemeManager={memoryScheme(scheme)}
        >
          <Notifications store={self.notifStore} portalProps={{ target: self.portals }} position="top-right" />
          <SessionCtx.Provider value={self.session}>{rootId && <NodeView key={epoch} id={rootId} />}</SessionCtx.Provider>
        </MantineProvider>
      );
    }
    this.root.render(<CanvasRoot />);
  }

  dispose() {
    for (const off of this.offs.splice(0)) off();
    this.root?.unmount();
    this.root = null;
    this.frame.remove();
  }

  /** Canvas-scoped node lookup (ids repeat across canvases by design). */
  el(id: string): HTMLElement | null {
    return this.frame.querySelector(`[data-ui-id="${CSS.escape(id)}"]`);
  }

  private local(el: Element) {
    const f = this.frame.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    return { x: r.left - f.left, y: r.top - f.top, w: r.width, h: r.height };
  }

  private place(box: HTMLDivElement, el: Element | null) {
    if (!el) {
      box.style.display = 'none';
      return;
    }
    const r = this.local(el);
    Object.assign(box.style, { display: 'block', left: `${r.x}px`, top: `${r.y}px`, width: `${r.w}px`, height: `${r.h}px` });
  }

  private hit(target: EventTarget | null): string | null {
    const el = (target as Element | null)?.closest?.('[data-ui-id]');
    if (!el || !this.frame.contains(el)) return null;
    const id = el.getAttribute('data-ui-id');
    return id && this.store.get(id) ? id : null;
  }

  select(id: string | null) {
    this.selected = id && this.store.get(id) ? id : null;
    this.place(this.sel, this.selected ? this.el(this.selected) : null);
  }

  private installInteraction() {
    const on = (t: EventTarget, type: string, fn: (e: Event) => void, capture = true) => {
      t.addEventListener(type, fn, capture);
      this.offs.push(() => t.removeEventListener(type, fn, capture));
    };
    const block = (e: Event) => {
      if (this.session.mode !== 'design') return;
      e.preventDefault();
      e.stopPropagation();
    };
    for (const t of BLOCKED) on(this.frame, t, block);
    // Simulate has no network and never leaves the Designer: a link click is
    // logged, not opened (the runtime would call Neutralino.os.open).
    const link = (e: Event) => {
      if (this.session.mode !== 'simulate') return;
      const a = (e.target as Element | null)?.closest?.('a[href]');
      if (!a || !this.frame.contains(a)) return;
      e.preventDefault();
      e.stopPropagation();
      if (e.type === 'click') this.log.add('event', this.hit(a) ?? '', 'link', { href: a.getAttribute('href') ?? '' });
    };
    on(this.frame, 'click', link);
    on(this.frame, 'auxclick', link);
    on(this.frame, 'pointerdown', (e) => {
      if (this.session.mode !== 'design') return;
      e.preventDefault();
      e.stopPropagation();
      const id = this.hit(e.target);
      this.select(id);
      this.onPick(id);
    });
    // Mantine's outside-click handlers listen on the document: remember where
    // the latest press was, so a close caused by a press elsewhere is dropped.
    on(document, 'pointerdown', (e) => {
      this.session.outsidePointer = !this.frame.contains(e.target as Node);
    });
    let pending = false;
    on(this.frame, 'pointermove', (e) => {
      if (this.session.mode !== 'design' || pending) return;
      pending = true;
      requestAnimationFrame(() => {
        const id = this.hit(e.target);
        this.place(this.hover, id ? this.el(id) : null);
        pending = false;
      });
    });
    on(this.frame, 'pointerleave', () => this.place(this.hover, null));
    const ro = new ResizeObserver(() => this.select(this.selected));
    ro.observe(this.content);
    this.offs.push(() => ro.disconnect());
    on(this.content, 'scroll', () => this.select(this.selected));
  }
}

// The workbench's state and actions (no React): catalogue, the open project
// through EditSync, the selected page and nodes, design/simulate mode, the
// canvas and its preview settings, clipboard, undo/redo, draft and external
// change handling, fragments, adoption and the run/screenshot/stop service.
// React views subscribe to it.
import type { WireNode } from '@renderer/runtime/store';
import { rpc, syncRpc, type AdoptResult, type FragmentInfo, type RunState } from './rpc.ts';
import { EditSync, type EditDone, type SyncEvent } from './sync.ts';
import { SimLog, type LogEntry } from './simlog.ts';
import { find, freshId, insertTarget, paletteNode, type DropTarget } from './doc.ts';
import { previewOps, type Catalogue } from './optimistic.ts';
import { moveOnto, placementError } from './structure.ts';
import { copiedIds, deleteCommands, duplicateCommands, parse as parseClip, pasteCommand, pasteTarget, serialize, topLevel } from './clipboard.ts';
import { resizeCommand, resizeKind, type ResizeContext } from './resize.ts';
import { bindingCommand, draftFromBinding, eventsOf, firstPlannedPage, functionCommand, newDraft, type BindingDraft } from './logic.ts';
import { errorDiagnostics } from './sync.ts';
import {
  isWireError,
  type CatalogueEntry,
  type Command,
  type DesignAsset,
  type DesignNode,
  type DesignPage,
  type DesignWindow,
  type Discovery,
  type FunctionDescriptor,
  type Json,
  type JsonObject,
  type PyDiagnostic,
  type QuickGuiResult,
} from './types.ts';
import type { Canvas } from './canvas.tsx';
import type { Mode } from './session.ts';
import { Productivity } from './toolsctl.ts';

export interface Screenshot {
  png_base64: string;
  width: number;
  height: number;
}

/** Canvas viewport presets, in CSS px of the canvas (not device pixels). */
export const VIEWPORTS: Record<string, { label: string; w: number; h: number } | null> = {
  fit: null,
  desktop: { label: 'Desktop 1280 x 800 px', w: 1280, h: 800 },
  laptop: { label: 'Laptop 1024 x 640 px', w: 1024, h: 640 },
  tablet: { label: 'Tablet 768 x 1024 px', w: 768, h: 1024 },
  mobile: { label: 'Mobile 375 x 667 px', w: 375, h: 667 },
};

export const OVERLAY_TYPES = new Set(['Modal', 'Drawer', 'Popover']);
const RESIZE_PROPS = new Set(['w', 'h', 'span', 'sizes']);

export type LogicTab = 'functions' | 'bindings' | 'state';

/** The Quick GUI wizard: file -> discover -> choose -> confirm -> preview -> apply. */
export interface QuickState {
  open: boolean;
  step: 'file' | 'choose' | 'confirm' | 'preview' | 'done';
  file: string;
  discovery: Discovery | null;
  chosen: string[];
  preview: QuickGuiResult | null;
  error: string | null;
  diagnostics: PyDiagnostic[];
}

const QUICK0: QuickState = { open: false, step: 'file', file: '', discovery: null, chosen: [], preview: null, error: null, diagnostics: [] };

const errText = (e: unknown) => {
  const x = e as { code?: string; message?: string };
  return x?.code ? `${x.code}: ${x.message ?? ''}` : String(x?.message ?? e);
};

const basename = (p: string) => p.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || 'App';

/** Design theme (SDK names) -> the canvas wire theme (renderer names). */
function wireTheme(t: JsonObject): JsonObject {
  const map: Record<string, string> = { primary_color: 'primaryColor', font_family: 'fontFamily', font_sizes: 'fontSizes', color_scheme: 'colorScheme' };
  const out: JsonObject = {};
  for (const [k, v] of Object.entries(t)) out[map[k] ?? k] = v;
  return out;
}

export class Controller {
  catalogue: Catalogue = new Map();
  readonly sync = new EditSync(syncRpc);
  readonly log = new SimLog();
  canvas: Canvas | null = null;
  pageId: string | null = null;
  /** The primary selection (inspector, docs); `selection` has every selected node. */
  selected: string | null = null;
  selection: string[] = [];
  mode: Mode = 'design';
  message = '';
  busy = '';
  runState: RunState | null = null;
  screenshot: Screenshot | null = null;
  /** In-page clipboard (also put on the system clipboard by copy events). */
  clip: string | null = null;
  /** An outline row whose drop was refused (shown until the next gesture). */
  rejected: { row: string; reason: string } | null = null;
  /** Canvas-only preview settings: never saved into the design. */
  scheme: 'design' | 'light' | 'dark' = 'design';
  primary: string | null = null;
  viewport = 'fit';
  overlays = new Set<string>();
  fragments: FragmentInfo[] = [];
  /** The external change the user chose to keep their version over. */
  externalKept: number | null | undefined = undefined;
  adopt: { open: boolean; path: string | null; result: AdoptResult | null; error: string | null } = { open: false, path: null, result: null, error: null };
  // ---- F05: functions, bindings, state, Quick GUI
  /** The logic view (functions, bindings, state) over the canvas area. */
  logic: { open: boolean; tab: LogicTab } = { open: false, tab: 'functions' };
  /** The last discovery (static or approved dynamic inspection). */
  discovery: { target: string; result: Discovery | null; error: string | null; dynamic: boolean } = { target: '', result: null, error: null, dynamic: false };
  /** A module waiting for the user's approval to be inspected by running it. */
  inspectAsk: string | null = null;
  /** `designer_stale`: changed or missing functions. */
  stale: PyDiagnostic[] = [];
  /** Python's diagnostics of the last refused edit. */
  diagnostics: PyDiagnostic[] = [];
  /** The binding being edited (new or existing). */
  bindingDraft: BindingDraft | null = null;
  quick: QuickState = { ...QUICK0 };
  // ---- F06: launcher, wizard, jobs, settings, library (toolsctl.ts)
  readonly tools: Productivity = new Productivity(this);
  private version = 0;
  private listeners = new Set<() => void>();
  private poll: number | null = null;
  private watch: number | null = null;

  constructor() {
    this.sync.subscribe((e) => this.onSync(e));
    this.log.subscribe(() => this.changed());
  }

  // ------------------------------------------------------------ subscription
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => void this.listeners.delete(fn);
  };
  snapshot = () => this.version;
  changed() {
    this.version++;
    for (const fn of [...this.listeners]) fn();
  }

  // ------------------------------------------------------------ queries
  get page(): DesignPage | null {
    const doc = this.sync.view;
    if (!doc || !this.pageId) return null;
    return doc.pages.find((p) => p.id === this.pageId) ?? null;
  }

  node(id: string | null): DesignNode | null {
    const p = this.page;
    return p && id ? (find(p.root, id)?.node ?? null) : null;
  }

  takesChildren = (type: string) => this.catalogue.get(type)?.children === true;

  get draft() {
    return this.sync.confirmed?.draft ?? null;
  }

  get external() {
    const x = this.sync.confirmed?.external;
    return x?.changed && x.disk_revision !== this.externalKept ? x : null;
  }

  /** Read-only snapshot for test drivers (`window.__designer.state()`). */
  inspect(): Json {
    const c = this.sync.confirmed;
    return JSON.parse(
      JSON.stringify({
        project: c?.project ?? null,
        revision: c?.revision ?? null,
        saved_revision: c?.saved_revision ?? null,
        dirty: this.sync.dirty,
        pending: this.sync.pendingCount,
        page: this.pageId,
        selected: this.selected,
        selection: this.selection,
        mode: this.mode,
        message: this.message,
        doc: this.sync.view,
        run: this.runState,
        dropped: this.canvas?.session.droppedCount ?? 0,
        can_undo: c?.can_undo ?? false,
        can_redo: c?.can_redo ?? false,
        draft: c?.draft ?? null,
        external: c?.external ?? null,
        clip: this.clip !== null,
        rejected: this.rejected,
        scheme: this.scheme,
        primary: this.primary,
        viewport: this.viewport,
        overlays: [...this.overlays],
        logic: this.logic,
        discovery: this.discovery,
        inspect_ask: this.inspectAsk,
        stale: this.stale,
        diagnostics: this.diagnostics,
        binding_draft: this.bindingDraft,
        quick: this.quick,
        tools: {
          recent: this.tools.recent,
          wizard: this.tools.wizard,
          plan: this.tools.plan,
          wizard_error: this.tools.wizardError,
          jobs: this.tools.jobs.jobs,
          job: this.tools.jobs.selected,
          job_lines: this.tools.jobs.lines.length,
          job_error: this.tools.jobs.error,
          artifacts: this.tools.jobs.artifacts,
          settings: this.tools.settings,
          diff: this.tools.diff,
          data: this.tools.data,
          library: this.tools.library,
          favourites: this.tools.favourites,
        },
      }),
    ) as Json;
  }

  logEntries(): LogEntry[] {
    return structuredClone(this.log.entries);
  }

  // ------------------------------------------------------------ lifecycle
  async start() {
    try {
      const [cat, state] = await Promise.all([rpc.catalogue(), rpc.state()]);
      this.catalogue = new Map(cat.components.map((c: CatalogueEntry) => [c.name, c]));
      this.sync.load(state);
      if (state.project) void this.refreshFragments();
    } catch (e) {
      this.say(`Could not load the Designer state: ${errText(e)}`);
    }
    void this.tools.loadRecent();
    void this.tools.jobs.refresh();
    this.startWatching();
  }

  attach(canvas: Canvas) {
    this.canvas = canvas;
    canvas.mode = this.mode;
    canvas.onPick = (id, how) => this.select(id, false, how);
    canvas.resizable = (id) => this.resizable(id);
    canvas.onResize = (id, dx, dy, ctx) => this.resize(id, dx, dy, ctx);
    this.showCanvas();
  }

  stopWatching() {
    if (this.watch !== null) clearInterval(this.watch);
    this.watch = null;
  }

  /** Poll `designer_external` every 2 s while a project is open. */
  private startWatching() {
    if (this.watch !== null) return;
    this.watch = window.setInterval(() => {
      const c = this.sync.confirmed;
      if (!c?.project || this.busy) return;
      rpc.external().then(
        (x) => {
          const cur = this.sync.confirmed;
          if (!cur?.project) return;
          const before = JSON.stringify(cur.external ?? null);
          if (before === JSON.stringify(x)) return;
          this.sync.confirmed = { ...cur, external: x };
          this.changed();
        },
        () => {
          // the next poll tries again; errors of real gestures are shown
        },
      );
    }, 2000);
  }

  private onSync(e: SyncEvent) {
    if (e.kind === 'reload') {
      const doc = this.sync.view;
      if (!doc || !doc.pages.some((p) => p.id === this.pageId)) this.pageId = doc?.pages[0]?.id ?? null;
      this.pruneSelection();
      this.showCanvas();
    } else if (e.kind === 'reconcile') {
      this.pruneSelection();
      this.showCanvas();
    } else if (e.kind === 'optimistic' && this.canvas && this.pageId) {
      const c = this.canvas;
      c.preview(previewOps(this.catalogue, this.pageId, e.commands ?? [], (id) => c.store.get(id)?.type));
    } else if (e.kind === 'error') {
      this.diagnostics = e.diagnostics ?? [];
      this.say(e.error ?? 'error');
    }
    if (e.kind === 'reload' && this.logic.open) void this.refreshStale();
    this.changed();
  }

  private pruneSelection() {
    this.selection = this.selection.filter((id) => this.node(id));
    if (this.selected && !this.node(this.selected)) this.selected = this.selection.at(-1) ?? null;
    for (const id of [...this.overlays]) if (!this.node(id)) this.overlays.delete(id);
  }

  /** Python's wire tree of the current page (or its build error) on the canvas. */
  wireError: Json = null;
  private showCanvas() {
    const c = this.canvas;
    if (!c) return;
    const wire = this.pageId ? this.sync.confirmed?.wires[this.pageId] : undefined;
    this.wireError = null;
    if (!wire || isWireError(wire)) {
      this.wireError = wire ? wire.error : null;
      c.clear();
      return;
    }
    const doc = this.sync.view;
    const theme = wireTheme((doc?.theme ?? {}) as JsonObject);
    if (this.primary) theme.primaryColor = this.primary;
    const scheme = this.scheme === 'design' ? theme.colorScheme : this.scheme;
    c.setScheme(scheme === 'dark' ? 'dark' : 'light');
    c.openOverlays = new Set(this.overlays);
    c.load(wire as WireNode, this.page?.route ?? '/', theme);
    c.select(this.selected, this.selection);
  }

  say(msg: string) {
    this.message = msg;
    this.changed();
  }

  // ------------------------------------------------------------ selection
  /** `how`: replace (click), toggle (Ctrl), range (Shift: outline order). */
  select(id: string | null, toCanvas = true, how: 'replace' | 'toggle' | 'range' = 'replace') {
    this.rejected = null;
    if (id === null) this.selection = [];
    else if (how === 'toggle') this.selection = this.selection.includes(id) ? this.selection.filter((x) => x !== id) : [...this.selection, id];
    else if (how === 'range' && this.selected && this.page) {
      const order: string[] = [];
      const walk = (n: DesignNode) => {
        order.push(n.id);
        for (const k of n.children ?? []) walk(k);
        for (const v of Object.values(n.slots ?? {})) for (const k of v) walk(k);
      };
      walk(this.page.root);
      const [a, b] = [order.indexOf(this.selected), order.indexOf(id)].sort((x, y) => x - y);
      this.selection = a < 0 ? [id] : order.slice(a, b + 1);
    } else this.selection = [id];
    this.selected = id !== null && this.selection.includes(id) ? id : (this.selection.at(-1) ?? null);
    if (toCanvas || how !== 'replace') this.canvas?.select(this.selected, this.selection);
    this.changed();
  }

  /** Select exactly `ids` (the last one is the primary selection). */
  setSelection(ids: string[]) {
    this.rejected = null;
    this.selection = [...ids];
    this.selected = ids.at(-1) ?? null;
    this.canvas?.select(this.selected, this.selection);
    this.changed();
  }

  setPage(id: string) {
    this.pageId = id;
    this.selected = null;
    this.selection = [];
    this.showCanvas();
    this.changed();
  }

  setMode(m: Mode) {
    this.mode = m;
    if (this.canvas) this.canvas.mode = m;
    // Each mode starts from Python's tree: values typed while simulating are dropped.
    this.showCanvas();
    if (m === 'simulate') this.canvas?.select(null);
    this.changed();
  }

  // ------------------------------------------------------------ canvas preview
  setScheme(s: 'design' | 'light' | 'dark') {
    this.scheme = s;
    this.showCanvas();
    this.changed();
  }

  setPrimary(color: string | null) {
    this.primary = color;
    this.showCanvas();
    this.changed();
  }

  setViewport(v: string) {
    if (!(v in VIEWPORTS)) return;
    this.viewport = v;
    this.changed();
    requestAnimationFrame(() => this.canvas?.select(this.selected, this.selection));
  }

  /** Show or hide an overlay (Modal, Drawer, Popover) open on the canvas only. */
  toggleOverlay(id: string) {
    if (this.overlays.has(id)) this.overlays.delete(id);
    else this.overlays.add(id);
    this.showCanvas();
    this.changed();
  }

  // ------------------------------------------------------------ editing
  edit(commands: Command[]) {
    if (!this.pageId) return Promise.resolve('rejected' as const);
    this.rejected = null;
    return this.sync.edit(commands);
  }

  private editFull(commands: Command[]): Promise<EditDone> {
    this.rejected = null;
    return this.sync.editFull(commands);
  }

  insert(type: string, at?: DropTarget) {
    const p = this.page;
    const entry = this.catalogue.get(type);
    if (!p || !entry) return;
    const t = at ?? insertTarget(p.root, this.selected, this.takesChildren);
    const node: DesignNode = entry.skeleton ? structuredClone(entry.skeleton) : paletteNode(entry, freshId(p.root, type));
    const err = placementError(this.catalogue, p.root, node, t.parent, t.slot);
    if (err) return this.say(`Cannot insert ${type} there: ${err}`);
    if (entry.skeleton) {
      // a ready structure (Tabs with a list and panels): Python gives it free ids
      void this.editFull([pasteCommand(p.id, t, [node])]).then((d) => {
        const [id] = copiedIds(d.result, [node.id]);
        if (d.outcome === 'ok' && id) this.select(id);
      });
      return;
    }
    void this.edit([{ op: 'insert_node', page: p.id, parent: t.parent, slot: t.slot, index: t.index, node: node as unknown as Json }]).then(
      (o) => o === 'ok' && this.select(node.id),
    );
  }

  /** Palette item dropped on an outline row (a node id or a slot key) or the canvas (null). */
  dropNew(type: string, over: string | null) {
    const p = this.page;
    if (!p) return;
    if (over?.startsWith('s:')) {
      const [, parent, slot] = over.split(':');
      const n = find(p.root, parent)?.node;
      const count = (slot === 'children' ? n?.children : n?.slots?.[slot])?.length ?? 0;
      return this.insert(type, { parent, slot, index: count });
    }
    this.insert(type, insertTarget(p.root, over ?? this.selected, this.takesChildren));
  }

  /** Outline move of `active` onto row `over` (node id or slot key). */
  move(active: string, over: string): boolean {
    const p = this.page;
    if (!p) return false;
    const t = moveOnto(p.root, this.catalogue, active, over, this.takesChildren);
    if (!t) return false;
    if ('error' in t) {
      this.rejected = { row: over, reason: t.error };
      this.say(`Cannot move ${active} there: ${t.error}`);
      return false;
    }
    void this.edit([{ op: 'move_node', page: p.id, node: active, parent: t.parent, slot: t.slot, index: t.index }]);
    return true;
  }

  setProp(id: string, name: string, value: Json | undefined) {
    const p = this.page;
    if (!p) return;
    const cur = this.node(id)?.props[name];
    if (value === undefined) {
      if (cur !== undefined) void this.edit([{ op: 'unset_props', page: p.id, node: id, properties: [name] }]);
      return;
    }
    if (JSON.stringify(cur) === JSON.stringify(value)) return;
    void this.edit([{ op: 'update_props', page: p.id, node: id, props: { [name]: value } }]);
  }

  remove(id: string) {
    const p = this.page;
    if (!p || id === p.root.id) return;
    this.selected = null;
    this.selection = [];
    void this.edit([{ op: 'remove_node', page: p.id, node: id }]);
  }

  // ------------------------------------------------------------ resize
  resizable(id: string): boolean {
    const p = this.page;
    const at = p ? find(p.root, id) : null;
    return !!at && this.mode === 'design' && resizeKind(this.catalogue, at.node, at.parent) !== null;
  }

  /** One resize gesture -> one update_props. */
  resize(id: string, dx: number, dy: number, measured: Omit<ResizeContext, 'node' | 'parent'>) {
    const p = this.page;
    const at = p ? find(p.root, id) : null;
    if (!p || !at) return;
    const cmd = resizeCommand(this.catalogue, p.id, { ...measured, node: at.node, parent: at.parent }, dx, dy);
    if (!cmd) return this.select(this.selected, true);
    const props = Object.keys(cmd.props as JsonObject);
    if (!props.every((k) => RESIZE_PROPS.has(k))) return;
    void this.edit([cmd]);
  }

  // ------------------------------------------------------------ clipboard, multi-select
  copy(): string | null {
    const p = this.page;
    if (!p) return null;
    const text = serialize(p.root, p.id, this.selection);
    if (!text) {
      this.say('Select components to copy');
      return null;
    }
    this.clip = text;
    this.say(`Copied ${topLevel(p.root, this.selection).length} component(s)`);
    return text;
  }

  paste(text: string | null = this.clip) {
    const p = this.page;
    if (!p || !text) return;
    const got = parseClip(text);
    if ('error' in got) return this.say(got.error);
    const t = pasteTarget(p.root, this.selection, this.takesChildren);
    for (const n of got.nodes) {
      const err = placementError(this.catalogue, p.root, n, t.parent, t.slot);
      if (err) return this.say(`Cannot paste ${n.type} there: ${err}`);
    }
    const originals = got.nodes.map((n) => n.id);
    void this.editFull([pasteCommand(p.id, t, got.nodes)]).then((d) => {
      const fresh = copiedIds(d.result, originals);
      if (d.outcome === 'ok' && fresh.length) {
        this.setSelection(fresh);
        this.say(`Pasted ${fresh.length} component(s)`);
      }
    });
  }

  duplicate() {
    const p = this.page;
    if (!p) return;
    const cmds = duplicateCommands(p.root, p.id, this.selection);
    if (!cmds.length) return this.say('Select components to duplicate');
    const originals = cmds.map((c) => String(c.node));
    void this.editFull(cmds).then((d) => {
      const fresh = copiedIds(d.result, originals);
      if (d.outcome === 'ok' && fresh.length) {
        this.setSelection(fresh);
      }
    });
  }

  deleteSelected() {
    const p = this.page;
    if (!p) return;
    const cmds = deleteCommands(p.root, p.id, this.selection);
    if (!cmds.length) return;
    this.selected = null;
    this.selection = [];
    void this.edit(cmds);
  }

  undo() {
    if (!this.sync.confirmed?.can_undo && !this.sync.pendingCount) return;
    void this.sync.remote((base) => rpc.undo(base));
  }

  redo() {
    if (!this.sync.confirmed?.can_redo) return;
    void this.sync.remote((base) => rpc.redo(base));
  }

  // ------------------------------------------------------------ pages, windows, theme, assets
  addPage(id: string, route: string, title: string) {
    const window = this.sync.view?.windows?.[0]?.id ?? 'main';
    const page = { id, route, title, root: { id: 'root', type: 'Stack', props: { gap: 'md', p: 'md' } } };
    return this.sync.edit([{ op: 'add_page', page: page as unknown as Json, window }]).then((o) => {
      if (o === 'ok') this.setPage(id);
      return o;
    });
  }

  updatePage(id: string, fields: { title?: string; route?: string }) {
    return this.sync.edit([{ op: 'update_page', page: id, ...fields }]);
  }

  removePage(id: string) {
    return this.sync.edit([{ op: 'remove_page', page: id }]);
  }

  setWindow(w: DesignWindow) {
    return this.sync.edit([{ op: 'set_window', window: w as unknown as Json }]);
  }

  setAsset(a: DesignAsset) {
    return this.sync.edit([{ op: 'set_asset', asset: a as unknown as Json }]);
  }

  removeAsset(id: string) {
    return this.sync.edit([{ op: 'remove_asset', id }]);
  }

  // ------------------------------------------------------------ fragments
  async refreshFragments() {
    try {
      this.fragments = (await rpc.fragments()).fragments;
    } catch (e) {
      this.fragments = [];
      this.say(`Fragments: ${errText(e)}`);
    }
    this.changed();
  }

  saveFragment(name: string) {
    const p = this.page;
    if (!p) return Promise.resolve();
    const nodes = topLevel(p.root, this.selection);
    if (!nodes.length) {
      this.say('Select components to save as a fragment');
      return Promise.resolve();
    }
    return this.task('Save fragment', async () => {
      await this.sync.whenIdle();
      const r = await rpc.saveFragment(name, p.id, nodes);
      this.message = `Saved fragment ${r.name} (${r.nodes} component(s))`;
      await this.refreshFragments();
    });
  }

  insertFragment(name: string) {
    return this.task('Insert fragment', async () => {
      const f = await rpc.fragment(name);
      this.paste(JSON.stringify({ format: 'neutralino-designer/nodes', version: 1, page: this.pageId, nodes: f.nodes }));
    });
  }

  // ------------------------------------------------------------ draft, external changes
  restoreDraft(accept: boolean) {
    return this.task(accept ? 'Restore' : 'Discard', async () => {
      this.sync.load(await rpc.restoreDraft(accept));
      this.message = accept ? 'Restored the unsaved changes' : 'Discarded the unsaved changes';
    });
  }

  reloadFromDisk() {
    return this.task('Reload', async () => {
      this.sync.load(await rpc.reload(true));
      this.externalKept = undefined;
      this.message = 'Reloaded the design from disk';
    });
  }

  keepMine() {
    this.externalKept = this.sync.confirmed?.external?.disk_revision ?? null;
    this.say('Kept your version; saving will report the conflict with the file on disk');
  }

  // ------------------------------------------------------------ adoption
  openAdopt() {
    this.adopt = { open: true, path: null, result: null, error: null };
    this.changed();
  }

  closeAdopt() {
    this.adopt = { open: false, path: null, result: null, error: null };
    this.changed();
  }

  adoptCheck(path?: string) {
    return this.task('Adopt check', async () => {
      let where = path ?? null;
      if (!where) where = (await rpc.chooseFolder('Choose a code-managed project to adopt')).path;
      if (!where) return;
      this.adopt = { open: true, path: where, result: null, error: null };
      try {
        this.adopt = { ...this.adopt, result: await rpc.adopt(where, true) };
      } catch (e) {
        this.adopt = { ...this.adopt, error: errText(e) };
      }
    });
  }

  adoptApply() {
    const where = this.adopt.path;
    if (!where) return Promise.resolve();
    return this.task('Adopt', async () => {
      try {
        await rpc.adopt(where, false);
      } catch (e) {
        this.adopt = { ...this.adopt, error: errText(e) };
        return;
      }
      this.sync.load(await rpc.open(where));
      this.closeAdopt();
      this.message = `Adopted ${where}`;
      await this.refreshFragments();
    });
  }

  // ------------------------------------------------------------ F05 logic view: functions, bindings, state
  openLogic(tab?: LogicTab) {
    this.logic = { open: true, tab: tab ?? this.logic.tab };
    void this.refreshStale();
    this.changed();
  }

  closeLogic() {
    this.logic = { ...this.logic, open: false };
    this.changed();
  }

  setLogicTab(tab: LogicTab) {
    this.logic = { ...this.logic, tab };
    this.changed();
  }

  get functions(): FunctionDescriptor[] {
    return this.sync.view?.functions ?? [];
  }

  /** `designer_stale` (changed or missing functions); only while the logic view is open. */
  async refreshStale() {
    if (!this.sync.confirmed?.project) {
      this.stale = [];
      return;
    }
    try {
      this.stale = (await rpc.stale()).diagnostics;
    } catch (e) {
      this.stale = [{ code: 'STALE_CHECK_FAILED', message: errText(e), severity: 'warning' }];
    }
    this.changed();
  }

  /** Static discovery of a project module: Python parses it, nothing is imported. */
  discover(target: string) {
    return this.task('Discover', async () => {
      this.discovery = { target, result: null, error: null, dynamic: false };
      try {
        this.discovery = { ...this.discovery, result: await rpc.discover(target) };
      } catch (e) {
        this.discovery = { ...this.discovery, error: errText(e) };
      }
    });
  }

  askInspect(target: string) {
    this.inspectAsk = target;
    this.changed();
  }

  cancelInspect() {
    this.inspectAsk = null;
    this.changed();
  }

  /** Inspect by running (imports the module in a separate process): only
   * called from the approval dialog's confirm button. */
  inspectApproved() {
    const target = this.inspectAsk;
    if (!target) return Promise.resolve();
    this.inspectAsk = null;
    return this.task('Inspect', async () => {
      this.discovery = { target, result: null, error: null, dynamic: true };
      try {
        this.discovery = { ...this.discovery, result: await rpc.inspect(target) };
      } catch (e) {
        this.discovery = { ...this.discovery, error: errText(e) };
      }
    });
  }

  /** Add (or update) discovered functions: one gesture, one set_function each. */
  addFunctions(fns: FunctionDescriptor[]) {
    if (!fns.length) return Promise.resolve('rejected' as const);
    this.diagnostics = [];
    return this.sync.edit(fns.map(functionCommand)).then((o) => {
      if (o === 'ok') {
        this.say(`Set ${fns.length} function(s): ${fns.map((f) => f.id).join(', ')}`);
        void this.refreshStale();
      }
      return o;
    });
  }

  updateFunction(fn: FunctionDescriptor) {
    this.diagnostics = [];
    return this.sync.edit([functionCommand(fn)]);
  }

  removeFunction(id: string, withBindings: boolean) {
    this.diagnostics = [];
    const cmd: Command = { op: 'remove_function', id };
    if (withBindings) cmd.remove_references = true;
    return this.sync.edit([cmd]);
  }

  /** A new binding of function `fnId` on the current page, triggered by the
   * selected component (its click, else its first event) or the page build. */
  newBinding(fnId: string) {
    const fn = this.functions.find((f) => f.id === fnId);
    const p = this.page;
    if (!fn || !p) return;
    const sel = this.selected && this.selected !== p.root.id ? this.node(this.selected) : null;
    const events = sel ? eventsOf(this.catalogue.get(sel.type)) : [];
    const trigger = sel && events.length ? { node: sel.id, event: events.includes('click') ? 'click' : events[0] } : null;
    this.bindingDraft = newDraft(this.sync.view, p.id, fn, trigger);
    this.editingBinding = null;
    this.diagnostics = [];
    this.logic = { open: true, tab: 'bindings' };
    this.changed();
  }

  /** The id of the stored binding the draft edits (null: a new one). */
  editingBinding: string | null = null;

  editBinding(id: string) {
    const b = this.sync.view?.bindings?.find((x) => x.id === id);
    if (!b) return;
    if (b.page !== this.pageId && this.sync.view?.pages.some((p) => p.id === b.page)) this.setPage(b.page);
    this.bindingDraft = draftFromBinding(b, this.functions.find((f) => f.id === b.function));
    this.editingBinding = id;
    this.diagnostics = [];
    this.logic = { open: true, tab: 'bindings' };
    this.changed();
  }

  setBindingDraft(d: BindingDraft) {
    this.bindingDraft = d;
    this.changed();
  }

  cancelBinding() {
    this.bindingDraft = null;
    this.editingBinding = null;
    if (this.diagnostics.length) this.message = ''; // the refusal no longer applies
    this.diagnostics = [];
    this.changed();
  }

  /** One gesture: set_binding (after remove_binding when the id was renamed).
   * Shape problems stay in the page; Python's refusals come back as diagnostics. */
  saveBinding() {
    const d = this.bindingDraft;
    const fn = d ? this.functions.find((f) => f.id === d.function) : undefined;
    if (!d || !fn) return Promise.resolve('rejected' as const);
    const r = bindingCommand(d, fn);
    if ('errors' in r) {
      this.diagnostics = r.errors.map((message) => ({ code: 'INCOMPLETE', message, severity: 'error' }));
      this.changed();
      return Promise.resolve('rejected' as const);
    }
    this.diagnostics = [];
    const cmds: Command[] = [];
    if (this.editingBinding && this.editingBinding !== d.id) cmds.push({ op: 'remove_binding', id: this.editingBinding });
    cmds.push(r.command);
    return this.sync.edit(cmds).then((o) => {
      if (o === 'ok') {
        this.bindingDraft = null;
        this.editingBinding = null;
        this.say(`Saved binding ${d.id}`);
      }
      return o;
    });
  }

  removeBinding(id: string) {
    this.diagnostics = [];
    if (this.editingBinding === id) this.cancelBinding();
    return this.sync.edit([{ op: 'remove_binding', id }]);
  }

  setStateValue(name: string, value: Json) {
    this.diagnostics = [];
    return this.sync.edit([{ op: 'set_state', name, value }]);
  }

  removeStateValue(name: string) {
    this.diagnostics = [];
    return this.sync.edit([{ op: 'set_state', name, remove: true }]);
  }

  // ------------------------------------------------------------ F05 Quick GUI wizard
  openQuick() {
    this.quick = { ...QUICK0, open: true };
    this.changed();
  }

  closeQuick() {
    this.quick = { ...QUICK0 };
    this.changed();
  }

  quickStep(step: QuickState['step']) {
    this.quick = { ...this.quick, step, error: null };
    this.changed();
  }

  quickChoose(names: string[]) {
    this.quick = { ...this.quick, chosen: names, preview: null };
    this.changed();
  }

  /** Step 1 -> 2: static discovery of the file (nothing is imported). */
  quickDiscover(file: string) {
    return this.task('Discover', async () => {
      this.quick = { ...this.quick, file, discovery: null, chosen: [], preview: null, error: null, diagnostics: [] };
      try {
        const r = await rpc.discover(file);
        this.quick = { ...this.quick, discovery: r, chosen: r.functions.map((f) => f.callable), step: 'choose' };
      } catch (e) {
        this.quick = { ...this.quick, error: errText(e), diagnostics: errorDiagnostics(e) };
      }
    });
  }

  /** Step 3 -> 4: Python plans the commands (dry run: nothing changes). */
  quickPreview() {
    const q = this.quick;
    return this.task('Preview', async () => {
      try {
        const r = await rpc.quickgui(q.file, q.chosen, true);
        this.quick = { ...this.quick, preview: r, step: 'preview', error: null, diagnostics: r.diagnostics ?? [] };
      } catch (e) {
        this.quick = { ...this.quick, error: errText(e), diagnostics: errorDiagnostics(e) };
      }
    });
  }

  /** Step 4 -> done: Python applies the plan to the open project as one edit. */
  quickApply() {
    const q = this.quick;
    return this.task('Quick GUI', async () => {
      await this.sync.whenIdle();
      try {
        const r = await rpc.quickgui(q.file, q.chosen, false);
        this.quick = { ...this.quick, step: 'done', error: null, diagnostics: r.diagnostics ?? [] };
      } catch (e) {
        this.quick = { ...this.quick, error: errText(e), diagnostics: errorDiagnostics(e) };
        return;
      }
      await this.sync.reload();
      const first = firstPlannedPage(this.quick.preview?.commands ?? []);
      if (first && this.sync.view?.pages.some((p) => p.id === first)) this.setPage(first);
      this.message = `Quick GUI: ${q.chosen.join(', ')} from ${q.file}`;
    });
  }

  // ------------------------------------------------------------ project
  async task(label: string, fn: () => Promise<void>) {
    if (this.busy) return;
    this.busy = label;
    this.changed();
    try {
      await fn();
    } catch (e) {
      this.message = `${label} failed: ${errText(e)}`;
    } finally {
      this.busy = '';
      this.changed();
    }
  }

  newProject() {
    return this.task('New', async () => {
      const { path } = await rpc.chooseFolder('Choose an empty folder for the new project');
      if (!path) return;
      this.sync.load(await rpc.newProject(path, basename(path)));
      this.log.clear();
      this.message = `Created ${path}`;
      await this.refreshFragments();
    });
  }

  openProject() {
    return this.task('Open', async () => {
      const { path } = await rpc.chooseFolder('Open a Designer project folder');
      if (!path) return;
      this.sync.load(await rpc.open(path));
      this.log.clear();
      this.message = `Opened ${path}`;
      await this.refreshFragments();
    });
  }

  save() {
    return this.task('Save', async () => {
      await this.sync.whenIdle();
      const r = await rpc.save();
      this.sync.saved(r.revision, r.saved_revision);
      this.externalKept = undefined;
      const c = this.sync.confirmed;
      if (c) this.sync.confirmed = { ...c, external: { changed: false, disk_revision: r.saved_revision } };
      this.message = `Saved revision ${r.saved_revision}`;
    });
  }

  /** Only called after the user confirmed in the page's dialog. */
  run() {
    return this.task('Run', async () => {
      await this.sync.whenIdle();
      const r = await rpc.run();
      this.message = `Running (pid ${r.pid})`;
      await this.sync.reload(); // Python saved first
      await this.refreshRun();
      this.startPolling();
    });
  }

  private startPolling() {
    if (this.poll !== null) return;
    this.poll = window.setInterval(() => {
      void this.refreshRun().then(() => {
        if (!this.runState?.running && this.poll !== null) {
          clearInterval(this.poll);
          this.poll = null;
        }
      });
    }, 1000);
  }

  private async refreshRun() {
    try {
      this.runState = await rpc.runState();
    } catch (e) {
      this.message = `Run state failed: ${errText(e)}`;
    }
    this.changed();
  }

  takeScreenshot() {
    return this.task('Screenshot', async () => {
      this.screenshot = await rpc.screenshot();
      this.message = `Screenshot ${this.screenshot.width}x${this.screenshot.height}`;
    });
  }

  stop() {
    return this.task('Stop', async () => {
      const r = await rpc.stop();
      this.message = `Stopped (exit code ${r.exit_code ?? 'none'})`;
      await this.refreshRun();
    });
  }
}

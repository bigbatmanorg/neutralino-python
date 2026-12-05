// The workbench's state and actions (no React): catalogue, the open project
// through EditSync, the selected page and node, design/simulate mode, the
// canvas, and the run/screenshot/stop service. React views subscribe to it.
import type { WireNode } from '@renderer/runtime/store';
import { rpc, syncRpc, type RunState } from './rpc.ts';
import { EditSync, type SyncEvent } from './sync.ts';
import { SimLog, type LogEntry } from './simlog.ts';
import { find, freshId, insertTarget, moveTarget, paletteNode, type DropTarget } from './doc.ts';
import { previewOps, type Catalogue } from './optimistic.ts';
import { isWireError, type CatalogueEntry, type Command, type DesignNode, type DesignPage, type Json } from './types.ts';
import type { Canvas } from './canvas.tsx';
import type { Mode } from './session.ts';

export interface Screenshot {
  png_base64: string;
  width: number;
  height: number;
}

const errText = (e: unknown) => {
  const x = e as { code?: string; message?: string };
  return x?.code ? `${x.code}: ${x.message ?? ''}` : String(x?.message ?? e);
};

const basename = (p: string) => p.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || 'App';

export class Controller {
  catalogue: Catalogue = new Map();
  readonly sync = new EditSync(syncRpc);
  readonly log = new SimLog();
  canvas: Canvas | null = null;
  pageId: string | null = null;
  selected: string | null = null;
  mode: Mode = 'design';
  message = '';
  busy = '';
  runState: RunState | null = null;
  screenshot: Screenshot | null = null;
  private version = 0;
  private listeners = new Set<() => void>();
  private poll: number | null = null;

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
  private changed() {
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
        mode: this.mode,
        message: this.message,
        doc: this.sync.view,
        run: this.runState,
        dropped: this.canvas?.session.droppedCount ?? 0,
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
    } catch (e) {
      this.say(`Could not load the Designer state: ${errText(e)}`);
    }
  }

  attach(canvas: Canvas) {
    this.canvas = canvas;
    canvas.mode = this.mode;
    canvas.onPick = (id) => this.select(id, false);
    this.showCanvas();
  }

  private onSync(e: SyncEvent) {
    if (e.kind === 'reload') {
      const doc = this.sync.view;
      if (!doc || !doc.pages.some((p) => p.id === this.pageId)) this.pageId = doc?.pages[0]?.id ?? null;
      if (this.selected && !this.node(this.selected)) this.selected = null;
      this.showCanvas();
    } else if (e.kind === 'reconcile') {
      if (this.selected && !this.node(this.selected)) this.selected = null;
      this.showCanvas();
    } else if (e.kind === 'optimistic' && this.canvas && this.pageId) {
      const c = this.canvas;
      c.preview(previewOps(this.catalogue, this.pageId, e.commands ?? [], (id) => c.store.get(id)?.type));
    } else if (e.kind === 'error') {
      this.say(e.error ?? 'error');
    }
    this.changed();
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
    const theme = (doc?.theme ?? {}) as Record<string, Json>;
    const scheme = theme.colorScheme ?? theme.color_scheme;
    c.setScheme(scheme === 'dark' ? 'dark' : 'light');
    c.load(wire as WireNode, this.page?.route ?? '/', theme);
    c.select(this.selected);
  }

  say(msg: string) {
    this.message = msg;
    this.changed();
  }

  // ------------------------------------------------------------ editing
  select(id: string | null, toCanvas = true) {
    this.selected = id;
    if (toCanvas) this.canvas?.select(id);
    this.changed();
  }

  setPage(id: string) {
    this.pageId = id;
    this.selected = null;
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

  edit(commands: Command[]) {
    if (!this.pageId) return Promise.resolve('rejected' as const);
    return this.sync.edit(commands);
  }

  insert(type: string, at?: DropTarget) {
    const p = this.page;
    const entry = this.catalogue.get(type);
    if (!p || !entry) return;
    const id = freshId(p.root, type);
    const t = at ?? insertTarget(p.root, this.selected, this.takesChildren);
    void this.edit([{ op: 'insert_node', page: p.id, parent: t.parent, slot: t.slot, index: t.index, node: paletteNode(entry, id) as unknown as Json }]).then(
      (o) => o === 'ok' && this.select(id),
    );
  }

  /** Palette item dropped on outline row `over` (null: on the canvas). */
  dropNew(type: string, over: string | null) {
    const p = this.page;
    if (!p) return;
    this.insert(type, insertTarget(p.root, over ?? this.selected, this.takesChildren));
  }

  move(active: string, over: string): boolean {
    const p = this.page;
    if (!p) return false;
    const t = moveTarget(p.root, active, over, this.takesChildren);
    if (!t) {
      this.say(`Cannot move ${active} there`);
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
    void this.edit([{ op: 'remove_node', page: p.id, node: id }]);
  }

  // ------------------------------------------------------------ project
  private async task(label: string, fn: () => Promise<void>) {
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
    });
  }

  openProject() {
    return this.task('Open', async () => {
      const { path } = await rpc.chooseFolder('Open a Designer project folder');
      if (!path) return;
      this.sync.load(await rpc.open(path));
      this.log.clear();
      this.message = `Opened ${path}`;
    });
  }

  save() {
    return this.task('Save', async () => {
      await this.sync.whenIdle();
      const r = await rpc.save();
      this.sync.saved(r.revision, r.saved_revision);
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

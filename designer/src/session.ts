// DesignerSession: the RenderHost a Designer canvas renders against. A local
// Store, no backend, no Python call, no process. Design mode drops everything
// adapters send (input is also blocked before it reaches them); simulate mode
// applies edits locally and logs every event, edit, report, submit and query
// with deterministic mocks (submit ok, empty query results).
// This module must never import the bridge (tests/frontend/designer_*.test.ts).
import { CONTRACTS } from '../../renderer/src/generated/contracts.ts';
import type { JSONValue, Store } from '../../renderer/src/runtime/store.ts';
import type {
  CommandHandler,
  HostStatus,
  Notify,
  QueryResult,
  RenderHost,
  SubmitResult,
} from '../../renderer/src/runtime/host.ts';
import { SimLog } from './simlog.ts';

export type Mode = 'design' | 'simulate';

const valueProp = new Map<string, string>(CONTRACTS.filter((c) => c.value).map((c) => [c.name, c.value!.prop]));

export class DesignerSession implements RenderHost {
  readonly store: Store;
  readonly generation = 0;
  readonly status: HostStatus = 'ready';
  readonly error: string | null = null;
  readonly pendingForms = new Set<string>();
  readonly backend = null;
  readonly log: SimLog;
  mode: Mode = 'design';
  notify: Notify = () => {};
  /** True while the latest pointer press was outside this canvas: Mantine's
   * document-level outside-click `close` from another canvas or the workbench
   * is then dropped (F00 finding 3). Set by the Canvas. */
  outsidePointer = false;
  /** Events dropped by the design policy or the outside-click rule. */
  droppedCount = 0;
  readonly commands = new Map<string, CommandHandler>();
  private rootEl: () => HTMLElement | Document;

  constructor(store: Store, root: () => HTMLElement | Document, log: SimLog = new SimLog()) {
    this.store = store;
    this.rootEl = root;
    this.log = log;
  }

  root(): HTMLElement | Document {
    return this.rootEl();
  }

  onStatus(_fn: () => void): () => void {
    return () => {};
  }

  registerCommand(name: string, fn: CommandHandler) {
    this.commands.set(name, fn);
  }

  private live(): boolean {
    if (this.mode === 'simulate') return true;
    this.droppedCount++;
    return false;
  }

  edit(id: string, value: JSONValue, _sync: string, _debounceMs: number) {
    if (!this.live()) return;
    const n = this.store.get(id);
    if (!n) return;
    this.store.drafts.set(id, { value, vrev: n.vrev, dirty: false });
    this.store.commitLocal(id, valueProp.get(n.type) ?? 'value', value);
    this.log.add('edit', id, 'change', { value });
  }

  commitNow(_id: string) {}

  flushDrafts() {}

  emit(id: string, name: string, payload: Record<string, JSONValue> = {}) {
    if (!this.live()) return;
    if (name === 'close' && this.outsidePointer) {
      this.droppedCount++;
      return;
    }
    this.log.add('event', id, name, payload);
  }

  report(id: string, name: string, payload: Record<string, JSONValue>) {
    if (!this.live()) return;
    this.log.add('report', id, name, payload);
  }

  async flush(): Promise<void> {}

  formDrafts(formId: string): Record<string, JSONValue> {
    const values: Record<string, JSONValue> = {};
    for (const id of this.store.descendants(formId)) {
      const n = this.store.get(id);
      if (!n || typeof n.props.name !== 'string' || !n.props.name) continue;
      const vp = valueProp.get(n.type);
      if (!vp) continue;
      const d = this.store.drafts.get(id);
      values[id] = d ? d.value : (n.props[vp] ?? null);
    }
    return values;
  }

  async submit(formId: string, values: Record<string, JSONValue>): Promise<SubmitResult> {
    if (!this.live()) return { ok: false, errors: {}, error: 'design mode' };
    this.log.add('submit', formId, 'submit', values);
    return { ok: true, errors: {}, error: null };
  }

  async query(id: string, query: Record<string, JSONValue>): Promise<QueryResult> {
    const offset = typeof query.offset === 'number' ? query.offset : 0;
    if (this.mode === 'simulate') this.log.add('query', id, 'query', query);
    return { rows: [], total: 0, offset };
  }
}

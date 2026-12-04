// Connection to Python over the SDK RPC bridge (no other transport).
// Outgoing events go through one ordered outbox: pending debounced input
// commits are always flushed before an action event, so a click right after
// typing sees the latest value in Python.

import { PythonBackend, RpcError } from '@bridge';
import type { JSONValue, Op, Store, WireNode, Props } from './store';
import { CONTRACTS } from '../generated/contracts';
import type { ContractEntry } from '../contracts-types';

export const PROTOCOL = 1;
export const RENDERER_BUILD: string = (import.meta.env.VITE_RENDERER_BUILD as string | undefined) ?? 'dev';

declare global {
  const NL_PYTHON_EXTENSION_ID: string;
  const Neutralino: { init(): void; events: { on(e: string, h: (ev: CustomEvent) => void): Promise<unknown> } };
  interface Window {
    __neutralinoUI?: Session;
  }
}

export const contracts = new Map<string, ContractEntry>(CONTRACTS.map((c) => [c.name, c]));

interface OutEvent {
  eid: string;
  id: string;
  name: string;
  payload: Record<string, JSONValue>;
  vrev?: number;
}

export interface Snapshot {
  generation: number;
  revision: number;
  route: string;
  root: WireNode;
  theme: Props;
  title?: string | null;
  limits?: Record<string, number>;
  custom?: { css: string[]; js: string[] };
}

let eidCounter = 0;
const eid = () => `e${Date.now().toString(36)}${(++eidCounter).toString(36)}`;

export interface NotifyArgs {
  message: string;
  title?: string;
  color?: string;
  id?: string;
  autoClose?: number | boolean;
  loading?: boolean;
  withCloseButton?: boolean;
}
export type Notify = (args: NotifyArgs) => void;
/** Handler of an allowlisted page-level command (registered by runtime modules). */
export type CommandHandler = (args: Record<string, JSONValue>) => JSONValue | Promise<JSONValue>;

export class Session {
  backend: PythonBackend;
  generation = 0;
  revision = 0;
  status: 'connecting' | 'ready' | 'error' | 'stale' = 'connecting';
  error: string | null = null;
  private queue: OutEvent[] = [];
  private sending = false;
  private timers = new Map<string, { timer: number; fire: () => void }>();
  private statusListeners = new Set<() => void>();
  pendingForms = new Set<string>();
  notify: Notify = () => {};
  /** Extra allowlisted commands (Python validates the names; see _protocol.COMMANDS). */
  private commands = new Map<string, CommandHandler>();
  stats = { patches: 0, ops: 0, eventsSent: 0, batches: 0 };
  /** Artificial delay (ms) for tests: simulates a slow transport. */
  delayMs = 0;

  constructor(public store: Store) {
    this.backend = new PythonBackend(NL_PYTHON_EXTENSION_ID, { timeoutMs: 30000 });
    store.onValueReplaced = (id) => this.dropPending(id);
    store.onTitle = (title) => {
      document.title = title;
    };
    // Local routing: the hash mirrors the Python route; back/forward and
    // "#/route" links ask Python to navigate (validated there).
    let first = true;
    store.onRoute = (route) => {
      const want = `#${route}`;
      if (location.hash !== want) {
        if (first) history.replaceState(history.state, '', want);
        else history.pushState(null, '', want);
      }
      first = false;
    };
    window.addEventListener('hashchange', () => {
      const route = decodeURIComponent(location.hash.slice(1)) || '/';
      if (this.status === 'ready' && this.store.rootId && route !== this.store.route) this.emit(this.store.rootId, 'navigate', { value: route });
    });
    this.backend.register('ui_internal.patch', (p) => this.onPatch(p as Record<string, JSONValue>));
    this.backend.register('ui_internal.command', (p) => this.onCommand(p as Record<string, JSONValue>));
  }

  registerCommand(name: string, fn: CommandHandler) {
    this.commands.set(name, fn);
  }

  onStatus(fn: () => void) {
    this.statusListeners.add(fn);
    return () => this.statusListeners.delete(fn);
  }

  private setStatus(s: Session['status'], error: string | null = null) {
    this.status = s;
    this.error = error;
    for (const fn of [...this.statusListeners]) fn();
  }

  async start(): Promise<Snapshot> {
    const token = new URLSearchParams(location.search).get('w');
    try {
      const snap = (await this.backend.invoke('ui_internal.hello', {
        protocol: PROTOCOL,
        renderer: RENDERER_BUILD,
        token,
        capabilities: ['patch', 'command', 'custom-js'],
      })) as unknown as Snapshot;
      this.generation = snap.generation;
      this.revision = snap.revision;
      this.store.load(snap.root, snap.route, snap.theme);
      if (snap.title) document.title = snap.title;
      this.setStatus('ready');
      return snap;
    } catch (e) {
      const err = e as RpcError;
      this.setStatus('error', `${err.code ?? 'ERROR'}: ${err.message}`);
      throw e;
    }
  }

  private async wait() {
    if (this.delayMs > 0) await new Promise((r) => setTimeout(r, this.delayMs));
  }

  // ------------------------------------------------------------ incoming
  private async onPatch(p: Record<string, JSONValue>): Promise<JSONValue> {
    await this.wait();
    if (p.generation !== this.generation) return { ok: false, reason: 'generation' };
    const ops = p.ops as unknown as Op[];
    const isSnapshot = ops.length === 1 && ops[0].op === 'snapshot';
    if (!isSnapshot && p.base !== this.revision) {
      // Python retries with a full snapshot (never applies on a wrong base).
      return { ok: false, reason: 'base-mismatch', revision: this.revision };
    }
    try {
      this.store.apply(ops);
    } catch (e) {
      console.error('[neutralino-ui] patch failed, requesting resync', e);
      void this.resync('apply-failed');
      return { ok: false, reason: 'apply-failed' };
    }
    this.revision = p.revision as number;
    this.stats.patches++;
    this.stats.ops += (p.ops as JSONValue[]).length;
    return { ok: true, revision: this.revision };
  }

  async resync(reason: string) {
    try {
      const snap = (await this.backend.invoke('ui_internal.resync', { generation: this.generation, reason })) as unknown as Snapshot;
      this.revision = snap.revision;
      this.store.load(snap.root, snap.route, snap.theme);
    } catch (e) {
      const err = e as RpcError;
      if ((err.details as { stale?: boolean } | undefined)?.stale) this.setStatus('stale', 'This window was replaced by a newer page load.');
    }
  }

  private async onCommand(p: Record<string, JSONValue>): Promise<JSONValue> {
    if (p.generation !== this.generation) throw new RpcError('UNSUPPORTED', 'stale generation');
    const id = p.id as string | null;
    const args = (p.args ?? {}) as Record<string, JSONValue>;
    const ref = id ? this.store.refs.get(id) : undefined;
    switch (p.command) {
      case 'focus':
        ref?.focus?.();
        return null;
      case 'blur':
        ref?.blur?.();
        return null;
      case 'select':
        ref?.select?.();
        return null;
      case 'scroll_into_view': {
        const block = (['start', 'center', 'end', 'nearest'] as const).find((b) => b === args.align) ?? 'nearest';
        const target = ref?.el ?? (id ? document.querySelector(`[data-ui-id="${CSS.escape(id)}"]`) : null);
        target?.scrollIntoView({ block, behavior: args.smooth === true ? 'smooth' : 'auto' });
        return null;
      }
      case 'reset': {
        if (!id) return null;
        for (const d of [id, ...this.store.descendants(id)]) {
          this.dropPending(d);
          this.store.drafts.delete(d);
          this.store.refs.get(d)?.reset?.();
        }
        return null;
      }
      case 'get_value': {
        if (!id) throw new RpcError('INVALID_PARAMS', 'id required');
        const d = this.store.drafts.get(id);
        const n = this.store.get(id);
        const c = n && contracts.get(n.type);
        if (c?.renderer.adapter === 'form') return { value: this.formDrafts(id) };
        const vp = c?.value?.prop ?? 'value';
        return { value: d ? d.value : (n?.props[vp] ?? null) };
      }
      case 'notify':
        this.notify(args as unknown as NotifyArgs);
        return null;
      case 'custom': {
        const r = ref as unknown as { command?: (n: string, d: JSONValue) => unknown } | undefined;
        if (!r?.command) throw new RpcError('UNSUPPORTED', 'component has no command handler');
        return ((await r.command(String(args.name), (args.data ?? null) as JSONValue)) ?? null) as JSONValue;
      }
      case 'clipboard':
        await navigator.clipboard.writeText(String(args.text ?? ''));
        return null;
      default: {
        const h = this.commands.get(String(p.command));
        if (h) return (await h(args)) ?? null;
        throw new RpcError('INVALID_PARAMS', `unknown command ${String(p.command)}`);
      }
    }
  }

  // ------------------------------------------------------------ outgoing
  /** Record an input draft and schedule its commit per the sync policy. */
  edit(id: string, value: JSONValue, sync: string, debounceMs: number) {
    const n = this.store.get(id);
    if (!n) return;
    // Per-instance policy (``sync=`` of a Python value component) wins over the
    // adapter's contract default; an adapter holding a gesture ('blur' while
    // dragging) keeps holding.
    const own = n.props.sync;
    if ((own === 'change' || own === 'debounce' || own === 'blur') && sync !== 'blur') sync = own;
    this.store.drafts.set(id, { value, vrev: n.vrev, dirty: true });
    const commit = () => {
      this.timers.delete(id);
      const d = this.store.drafts.get(id);
      const cur = this.store.get(id);
      if (!d || !cur) return;
      this.queue = this.queue.filter((e) => !(e.id === id && e.name === 'change'));
      const c = contracts.get(cur.type);
      this.store.commitLocal(id, c?.value?.prop ?? 'value', d.value);
      this.enqueue({ eid: eid(), id, name: c?.value?.event ?? 'change', payload: { value: d.value }, vrev: d.vrev });
    };
    const prev = this.timers.get(id);
    if (prev) clearTimeout(prev.timer);
    if (sync === 'change') {
      commit();
      return;
    }
    if (sync === 'blur') {
      this.timers.set(id, { timer: -1, fire: commit });
      return;
    }
    this.timers.set(id, { timer: window.setTimeout(commit, debounceMs), fire: commit });
  }

  /** Commit a pending draft now (blur, Enter, before actions). */
  commitNow(id: string) {
    const t = this.timers.get(id);
    if (t) {
      clearTimeout(t.timer);
      t.fire();
    }
  }

  flushDrafts() {
    for (const [, t] of [...this.timers]) {
      clearTimeout(t.timer);
      t.fire();
    }
  }

  private dropPending(id: string) {
    const t = this.timers.get(id);
    if (t) clearTimeout(t.timer);
    this.timers.delete(id);
    this.queue = this.queue.filter((e) => !(e.id === id && e.name === 'change'));
  }

  /** An action event (click, close, ...): earlier input commits go first. */
  emit(id: string, name: string, payload: Record<string, JSONValue> = {}) {
    this.flushDrafts();
    this.enqueue({ eid: eid(), id, name, payload });
  }

  /** A page-state report (environment, idle): queued in order but, unlike
   * ``emit``, it does not commit pending input drafts early. */
  report(id: string, name: string, payload: Record<string, JSONValue>) {
    this.enqueue({ eid: eid(), id, name, payload });
  }

  private enqueue(ev: OutEvent) {
    this.queue.push(ev);
    void this.pump();
  }

  /** Resolves when everything queued so far was delivered. */
  async flush(): Promise<void> {
    this.flushDrafts();
    while (this.queue.length || this.sending) {
      await new Promise((r) => setTimeout(r, 5));
      void this.pump();
    }
  }

  private async pump() {
    if (this.sending || this.status !== 'ready') return;
    this.sending = true;
    try {
      while (this.queue.length) {
        const max = 200;
        const batch = this.queue.splice(0, max);
        await this.wait();
        try {
          const res = (await this.backend.invoke('ui_internal.events', {
            generation: this.generation,
            revision: this.revision,
            events: batch as unknown as JSONValue,
          })) as { stale?: boolean };
          this.stats.eventsSent += batch.length;
          this.stats.batches++;
          if (res?.stale) this.setStatus('stale', 'This window was replaced by a newer page load.');
        } catch (e) {
          console.error('[neutralino-ui] event delivery failed', e);
        }
      }
    } finally {
      this.sending = false;
    }
  }

  /** Current value of every named value component below a form (draft if
   * any, else committed), keyed by component id: the submit snapshot. */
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
    await this.flush();
    this.pendingForms.add(formId);
    try {
      await this.wait();
      return (await this.backend.invoke('ui_internal.submit', {
        generation: this.generation,
        revision: this.revision,
        form: formId,
        submission: eid(),
        values,
      })) as { ok: boolean; errors: Record<string, string>; error: string | null; busy?: boolean };
    } finally {
      this.pendingForms.delete(formId);
    }
  }

  async query(id: string, query: Record<string, JSONValue>) {
    await this.wait();
    return (await this.backend.invoke('ui_internal.query', { generation: this.generation, id, query })) as {
      rows: Record<string, JSONValue>[];
      total: number | null;
      offset: number;
    };
  }

  dispose(reason: string) {
    void this.backend
      .invoke('ui_internal.dispose', { generation: this.generation, reason }, { timeoutMs: 1000 })
      .catch(() => {});
  }
}

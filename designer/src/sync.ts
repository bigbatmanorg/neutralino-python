// Optimistic edit and reconcile (DESIGN.md "Behaviour"). One command batch per
// gesture: the page applies it to its local copy at once, sends `designer_edit`
// with the revision it was based on, and takes Python's answer (doc + wires) as
// the new truth. Batches are sent one at a time in order; batches still waiting
// are re-applied on top of each answer. A CONFLICT drops every pending batch and
// reloads `designer_state`; any other error rolls the batch back.
import { applyLocal } from './doc.ts';
import type { Command, DesignDoc, DesignerState, EditResult, PyDiagnostic } from './types.ts';

export interface SyncRpc {
  state(): Promise<DesignerState>;
  edit(base: number, commands: Command[]): Promise<EditResult>;
}

export type EditOutcome = 'ok' | 'conflict' | 'error' | 'rejected';

export interface SyncEvent {
  /** optimistic: local doc changed; reconcile: Python answered with no batch
   * left pending (canvas reloads from `wires`); reload: state replaced after
   * CONFLICT or a load; error: a batch failed and was rolled back. */
  kind: 'optimistic' | 'reconcile' | 'reload' | 'error';
  commands?: Command[];
  error?: string;
  /** Python's diagnostics of a refused batch (`INVALID_PARAMS` details). */
  diagnostics?: PyDiagnostic[];
}

/** `details.diagnostics` of a Python RpcError, if any. */
export function errorDiagnostics(e: unknown): PyDiagnostic[] {
  const d = (e as { details?: { diagnostics?: unknown } } | null)?.details?.diagnostics;
  return Array.isArray(d) ? (d.filter((x) => x && typeof x === 'object') as PyDiagnostic[]) : [];
}

export interface EditDone {
  outcome: EditOutcome;
  /** Python's answer when the outcome is ok (its `ids` map copies). */
  result?: EditResult;
}

interface Pending {
  commands: Command[];
  /** A gesture Python performs itself (undo, redo): no local preview. */
  send?: (base: number) => Promise<EditResult>;
  resolve: (o: EditDone) => void;
}

const errText = (e: unknown) => {
  const x = e as { code?: string; message?: string };
  return x?.code ? `${x.code}: ${x.message ?? ''}` : String(x?.message ?? e);
};

export class EditSync {
  /** Python's last answer (the confirmed state). */
  confirmed: DesignerState | null = null;
  /** Confirmed doc plus every pending batch: what the workbench shows. */
  view: DesignDoc | null = null;
  private pending: Pending[] = [];
  private sending = false;
  private listeners = new Set<(e: SyncEvent) => void>();
  private rpc: SyncRpc;

  constructor(rpc: SyncRpc) {
    this.rpc = rpc;
  }

  subscribe(fn: (e: SyncEvent) => void): () => void {
    this.listeners.add(fn);
    return () => void this.listeners.delete(fn);
  }

  private fire(e: SyncEvent) {
    for (const fn of [...this.listeners]) fn(e);
  }

  /** Resolves once no batch is pending (before a save or a run). */
  whenIdle(): Promise<void> {
    if (!this.pending.length) return Promise.resolve();
    return new Promise((resolve) => {
      const off = this.subscribe(() => {
        if (this.pending.length) return;
        off();
        resolve();
      });
    });
  }

  get pendingCount(): number {
    return this.pending.length;
  }

  get dirty(): boolean {
    const c = this.confirmed;
    return this.pending.length > 0 || (!!c && (c.dirty || c.revision !== c.saved_revision));
  }

  /** Replace the whole state (designer_state / new / open). Pending batches are dropped. */
  load(s: DesignerState) {
    for (const p of this.pending.splice(0)) p.resolve({ outcome: 'conflict' });
    this.confirmed = s;
    this.view = s.doc;
    this.fire({ kind: 'reload' });
  }

  async reload(): Promise<void> {
    this.load(await this.rpc.state());
  }

  /** After a save: Python's revisions, same doc. */
  saved(revision: number, savedRevision: number) {
    if (!this.confirmed) return;
    this.confirmed = { ...this.confirmed, revision, saved_revision: savedRevision, dirty: revision !== savedRevision };
    this.fire({ kind: 'reload' });
  }

  /** One gesture. Resolves when Python answered (or the batch was rejected locally). */
  edit(commands: Command[]): Promise<EditOutcome> {
    return this.editFull(commands).then((d) => d.outcome);
  }

  /** A gesture Python performs (designer_undo / designer_redo): queued after
   * every pending batch, at the revision they reach. */
  remote(send: (base: number) => Promise<EditResult>): Promise<EditDone> {
    if (!this.confirmed?.doc) return Promise.resolve({ outcome: 'rejected' });
    return new Promise((resolve) => {
      this.pending.push({ commands: [], send, resolve });
      void this.pump();
    });
  }

  /** As `edit`, resolving with Python's result too. */
  editFull(commands: Command[]): Promise<EditDone> {
    if (!this.confirmed?.doc || !this.view || commands.length === 0) return Promise.resolve({ outcome: 'rejected' });
    let next: DesignDoc;
    try {
      next = applyLocal(this.view, commands);
    } catch (e) {
      this.fire({ kind: 'error', error: errText(e) });
      return Promise.resolve({ outcome: 'rejected' });
    }
    this.view = next;
    this.fire({ kind: 'optimistic', commands });
    return new Promise((resolve) => {
      this.pending.push({ commands, resolve });
      void this.pump();
    });
  }

  private rebuildView() {
    let v = this.confirmed?.doc ?? null;
    for (const p of this.pending)
      if (v)
        try {
          v = applyLocal(v, p.commands);
        } catch {
          // the batch no longer applies locally; Python decides when it is sent
        }
    this.view = v;
  }

  private async pump() {
    if (this.sending) return;
    this.sending = true;
    try {
      while (this.pending.length && this.confirmed) {
        const head = this.pending[0];
        const base = this.confirmed.revision;
        let outcome: EditOutcome;
        let result: EditResult | undefined;
        try {
          const r = head.send ? await head.send(base) : await this.rpc.edit(base, head.commands);
          if (this.pending[0] !== head) continue; // dropped by a load meanwhile
          this.pending.shift();
          const c = this.confirmed!;
          this.confirmed = {
            ...c,
            revision: r.revision,
            doc: r.doc,
            wires: r.wires,
            dirty: r.dirty ?? r.revision !== c.saved_revision,
            can_undo: r.can_undo ?? c.can_undo,
            can_redo: r.can_redo ?? c.can_redo,
          };
          this.rebuildView();
          outcome = 'ok';
          result = r;
          if (!this.pending.length) this.fire({ kind: 'reconcile' });
        } catch (e) {
          if (this.pending[0] !== head) continue;
          if ((e as { code?: string })?.code === 'CONFLICT') {
            const dropped = this.pending.splice(0);
            try {
              const s = await this.rpc.state();
              this.confirmed = s;
              this.view = s.doc;
              this.fire({ kind: 'reload' });
            } catch (e2) {
              this.rebuildView();
              this.fire({ kind: 'error', error: `reload after conflict failed: ${errText(e2)}` });
            }
            head.resolve({ outcome: 'conflict' });
            for (const p of dropped.slice(1)) p.resolve({ outcome: 'conflict' });
            continue;
          }
          this.pending.shift();
          this.rebuildView();
          this.fire({ kind: 'error', error: errText(e), diagnostics: errorDiagnostics(e) });
          outcome = 'error';
          if (!this.pending.length) this.fire({ kind: 'reconcile' });
        }
        head.resolve({ outcome, result });
      }
    } finally {
      this.sending = false;
    }
  }
}

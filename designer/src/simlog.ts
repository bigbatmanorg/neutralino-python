// Simulate-mode log: what the canvas would have sent to Python (events, edits,
// reports, submits, queries), kept in the page only. Deterministic: entries
// carry a sequence number, never a clock, and payloads are JSON copies.
import type { JSONValue } from '../../renderer/src/runtime/store.ts';

export type LogKind = 'event' | 'edit' | 'report' | 'submit' | 'query';

export interface LogEntry {
  seq: number;
  kind: LogKind;
  id: string;
  name: string;
  payload: JSONValue;
}

export const LOG_LIMIT = 1000;

export class SimLog {
  entries: LogEntry[] = [];
  /** Entries dropped from the front past the limit. */
  dropped = 0;
  private seq = 0;
  private listeners = new Set<() => void>();
  private limit: number;

  constructor(limit = LOG_LIMIT) {
    this.limit = limit;
  }

  add(kind: LogKind, id: string, name: string, payload: JSONValue = null): LogEntry {
    const e: LogEntry = { seq: ++this.seq, kind, id, name, payload: JSON.parse(JSON.stringify(payload ?? null)) as JSONValue };
    this.entries = [...this.entries, e];
    if (this.entries.length > this.limit) {
      const n = this.entries.length - this.limit;
      this.entries = this.entries.slice(n);
      this.dropped += n;
    }
    for (const fn of [...this.listeners]) fn();
    return e;
  }

  clear() {
    this.entries = [];
    this.dropped = 0;
    this.seq = 0;
    for (const fn of [...this.listeners]) fn();
  }

  subscribe(fn: () => void): () => void {
    this.listeners.add(fn);
    return () => void this.listeners.delete(fn);
  }

  /** One line per entry, stable across runs (tests compare it). */
  lines(): string[] {
    return this.entries.map((e) => `${e.seq} ${e.kind} ${e.id} ${e.name} ${JSON.stringify(e.payload)}`);
  }
}

// RenderHost: what adapters, editors, extensions, dates and custom adapters use
// from the session behind a rendered tree. The runtime `Session` implements it
// over the SDK RPC bridge; the Designer's `DesignerSession` implements it over a
// local store with no backend. Only type imports: no bridge at run time.

import type { PythonBackend } from '@bridge';
import type { JSONValue, Store } from './store';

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

export type HostStatus = 'connecting' | 'ready' | 'error' | 'stale';

export interface SubmitResult {
  ok: boolean;
  errors: Record<string, string>;
  error: string | null;
  busy?: boolean;
}

export interface QueryResult {
  rows: Record<string, JSONValue>[];
  total: number | null;
  offset: number;
}

/** The bridge calls streaming components, the terminal and LogViewer make. */
export type HostBackend = Pick<PythonBackend, 'invoke' | 'stream'>;

export interface RenderHost {
  readonly store: Store;
  /** UI session generation (changes on resync; streams and queries carry it). */
  readonly generation: number;
  readonly status: HostStatus;
  readonly error: string | null;
  /** Forms with a submit in flight. */
  readonly pendingForms: Set<string>;
  /** Python bridge for streams, terminal and log queries; null when the host
   * has no backend (Designer canvases): those components then stay idle. */
  readonly backend: HostBackend | null;
  notify: Notify;
  onStatus(fn: () => void): () => void;
  registerCommand(name: string, fn: CommandHandler): void;
  /** Record an input draft and schedule its commit per the sync policy. */
  edit(id: string, value: JSONValue, sync: string, debounceMs: number): void;
  commitNow(id: string): void;
  flushDrafts(): void;
  emit(id: string, name: string, payload?: Record<string, JSONValue>): void;
  report(id: string, name: string, payload: Record<string, JSONValue>): void;
  flush(): Promise<void>;
  formDrafts(formId: string): Record<string, JSONValue>;
  submit(formId: string, values: Record<string, JSONValue>): Promise<SubmitResult>;
  query(id: string, query: Record<string, JSONValue>): Promise<QueryResult>;
  /** The element (or document) this host's tree is rendered in: DOM lookups
   * by id stay inside it, so several hosts can share one document. */
  root(): HTMLElement | Document;
}

/** First element matching `[data-ui-id=id]` (or, with `domId`, a DOM id too) inside the host root. */
export function findInRoot(root: HTMLElement | Document, id: string, domId = false): HTMLElement | null {
  const esc = CSS.escape(id);
  if (domId) {
    const byId = root.querySelector<HTMLElement>(`#${esc}`);
    if (byId) return byId;
  }
  return root.querySelector<HTMLElement>(`[data-ui-id="${esc}"]`);
}

// The Designer page's only connection to Python: the SDK RPC bridge, calling
// the methods `neutralino.designer.app` exposes (DESIGN.md RPC table). This is
// the only module of designer/src that imports the bridge; canvases never see it.
import { PythonBackend } from '@bridge';
import type { CatalogueEntry, Command, DesignerState, EditResult, JsonObject } from './types.ts';
import type { SyncRpc } from './sync.ts';

declare const NL_PYTHON_EXTENSION_ID: string;
declare const Neutralino: { init(): void };

let backend: PythonBackend | null = null;

/** Connect once (the page calls this before anything else). */
export function connect(): void {
  if (backend) return;
  Neutralino.init();
  backend = new PythonBackend(NL_PYTHON_EXTENSION_ID, { timeoutMs: 120000 });
}

async function call<T>(name: string, params: JsonObject = {}): Promise<T> {
  if (!backend) throw new Error('rpc.connect() was not called');
  return backend.invoke<T>(name, params);
}

export interface RunState {
  running: boolean;
  pid: number | null;
  exit_code: number | null;
  log_tail: string | string[] | null;
}

export interface SaveResult {
  revision: number;
  saved_revision: number;
  written: unknown;
}

export const rpc = {
  catalogue: () => call<{ components: CatalogueEntry[] }>('designer_catalogue'),
  state: () => call<DesignerState>('designer_state'),
  newProject: (path: string, title: string) => call<DesignerState>('designer_new', { path, title }),
  open: (path: string) => call<DesignerState>('designer_open', { path }),
  chooseFolder: (title: string) => call<{ path: string | null }>('designer_choose_folder', { title }),
  edit: (base: number, commands: Command[]) => call<EditResult>('designer_edit', { base, commands }),
  save: () => call<SaveResult>('designer_save'),
  /** Only after the user confirmed in the page. */
  run: () => call<{ pid: number }>('designer_run', { approved: true }),
  runState: () => call<RunState>('designer_run_state'),
  screenshot: () => call<{ png_base64: string; width: number; height: number }>('designer_screenshot'),
  stop: () => call<{ exit_code: number | null }>('designer_stop'),
};

export type Rpc = typeof rpc;
export const syncRpc: SyncRpc = { state: rpc.state, edit: rpc.edit };

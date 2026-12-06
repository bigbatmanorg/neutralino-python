// The Designer page's only connection to Python: the SDK RPC bridge, calling
// the methods `neutralino.designer.app` exposes (DESIGN.md RPC table). This is
// the only module of designer/src that imports the bridge; canvases never see it.
import { PythonBackend } from '@bridge';
import type {
  CatalogueEntry,
  Command,
  DesignNode,
  DesignerState,
  Discovery,
  EditResult,
  External,
  Json,
  JsonObject,
  PyDiagnostic,
  QuickGuiResult,
} from './types.ts';
import type { SyncRpc } from './sync.ts';
import type { CreateParams, DataPreview, FeatureInfo, PlanFile, RecentProject, TemplateInfo, ToolsRpc } from './tools.ts';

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
  // F04 (reports/final-cycle/F04/DESIGN.md "RPC additions")
  undo: (base: number) => call<EditResult>('designer_undo', { base }),
  redo: (base: number) => call<EditResult>('designer_redo', { base }),
  restoreDraft: (accept: boolean) => call<DesignerState>('designer_restore_draft', { accept }),
  external: () => call<External>('designer_external'),
  reload: (discard: boolean) => call<DesignerState>('designer_reload', { discard }),
  fragments: () => call<{ fragments: FragmentInfo[] }>('designer_fragments'),
  fragment: (name: string) => call<{ name: string; nodes: DesignNode[] }>('designer_fragment', { name }),
  saveFragment: (name: string, page: string, nodes: string[]) =>
    call<{ name: string; nodes: number; path: string }>('designer_save_fragment', { name, page, nodes }),
  adopt: (path: string, dryRun: boolean) => call<AdoptResult>('designer_adopt', { path, dry_run: dryRun }),
  // F05 (reports/final-cycle/F05/DESIGN.md "RPC and CLI")
  /** Static discovery (ast only: nothing is imported). */
  discover: (target: string) => call<Discovery>('designer_discover', { target }),
  /** Imports the module in a separate process: only after the user approved in the page. */
  inspect: (target: string) => call<Discovery>('designer_inspect', { target, approved: true }),
  quickgui: (file: string, functions: string[], dryRun: boolean) => call<QuickGuiResult>('designer_quickgui', { file, functions, dry_run: dryRun }),
  stale: () => call<{ diagnostics: PyDiagnostic[] }>('designer_stale'),
  // F06 (reports/final-cycle/F06/DESIGN.md "Designer RPC additions")
  recent: () => call<{ projects: RecentProject[] }>('designer_recent'),
  forget: (path: string) => call<{ projects: RecentProject[] }>('designer_forget', { path }),
  projectSettings: (changes?: JsonObject) => call<ProjectSettings>('designer_project_settings', changes ? { changes } : {}),
  planDiff: () => call<{ files: PlanFile[] }>('designer_plan_diff'),
  templates: () => call<{ templates: TemplateInfo[]; features: FeatureInfo[] }>('designer_templates'),
  create: (p: CreateParams) => call<Json>('designer_create', { ...p }),
  openEditor: (path: string, line?: number) => call<{ opened: boolean }>('designer_open_editor', line ? { path, line } : { path }),
  inspectData: (params: JsonObject) => call<DataPreview>('designer_inspect_data', params),
  library: (path: string) => call<LibraryInfo>('designer_library', { path }),
  librarySave: (path: string, name: string, page: string, nodes: string[]) => call<Json>('designer_library_save', { path, name, page, nodes }),
  libraryFragment: (path: string, name: string) => call<{ name: string; nodes: DesignNode[] }>('designer_library_fragment', { path, name }),
};

/** Only after the user approved in the page (`approved` is literal true). */
export const toolsRpc: ToolsRpc = {
  jobs: () => call('designer_jobs'),
  jobStart: (kind) => call('designer_job_start', { kind, approved: true }),
  jobLog: (id, since) => call('designer_job_log', { id, since }),
  jobCancel: (id) => call('designer_job_cancel', { id }),
  build: () => call('designer_build', { approved: true }),
};

export interface ProjectSettings {
  identity: JsonObject;
  icon?: Json;
  updates?: Json;
  dependencies?: Json;
  [k: string]: Json | undefined;
}

export interface LibraryInfo {
  path?: string;
  schema_version?: number;
  fragments: FragmentInfo[];
}

export interface FragmentInfo {
  name: string;
  nodes?: number;
  error?: string;
}

export interface AdoptDiagnostic {
  code: string;
  file: string;
  line: number;
  message: string;
}

/** `adopt.adopt(...)`: pages found in the code and whether each was adopted. */
export interface AdoptResult {
  pages: { route: string; title?: string | null; file: string; adopted: boolean; diagnostics: AdoptDiagnostic[] }[];
  design?: Json;
  diagnostics?: AdoptDiagnostic[];
  written?: Json;
}

export type Rpc = typeof rpc;
export const syncRpc: SyncRpc = { state: rpc.state, edit: rpc.edit };

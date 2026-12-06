// F06 productivity tools of the Designer page (reports/final-cycle/F06/DESIGN.md
// "Designer RPC additions"): jobs and their logs, the New wizard, favourites,
// data previews and copyable source. Pure logic over an injected RPC interface,
// so tests run it with mocks; this module never imports the bridge.
import type { Json, JsonObject } from './types.ts';

export interface Artifact {
  path: string;
  sha256: string;
}

export interface Job {
  id: string;
  kind: string;
  status: string;
  exit_code?: number | null;
  duration?: number | null;
  argv?: string[];
  artifacts?: Artifact[];
}

export interface LogLine {
  seq: number;
  stream: string;
  text: string;
}

export interface LogChunk {
  lines: LogLine[];
  next: number;
  /** Lines the bounded log dropped before `since`. */
  dropped?: number;
  status: string;
  exit_code?: number | null;
  artifacts?: Artifact[];
}

export interface RecentProject {
  path: string;
  name: string;
  sdk_version?: string | null;
  exists: boolean;
  /** false: a code-managed project (no design to open); absent: unknown, opened as before. */
  designer?: boolean;
}

/** What the launcher offers for a recent project. */
export function recentAction(p: RecentProject): 'open' | 'adopt' | 'missing' {
  if (!p.exists) return 'missing';
  return p.designer === false ? 'adopt' : 'open';
}

/** designer_project_settings `changes` from the edited fields: only what
 * differs from `current`; a cleared update repository is null (removal). */
export function settingsChanges(draft: Record<string, string>, current: Record<string, string>): JsonObject {
  const out: JsonObject = {};
  for (const [k, v] of Object.entries(draft)) {
    if (k === 'updates_repo') {
      const repo = v.trim();
      if (repo !== (current[k] ?? '').trim()) out[k] = repo || null;
    } else if (v !== current[k]) out[k] = v;
  }
  return out;
}

export interface TemplateInfo {
  id: string;
  title?: string;
  description?: string;
  features?: string[];
  capabilities?: string[];
  kind?: string;
}

export interface FeatureInfo {
  name: string;
  description?: string;
  requires?: string[];
  conflicts?: string[];
}

export interface PlanFile {
  path: string;
  action: string;
  owner?: string | null;
  expected_sha256?: string | null;
  actual_sha256?: string | null;
}

export interface DataPreview {
  kind: string;
  rows?: Json[];
  columns?: string[];
  json?: Json;
  /** Too large for `json`: its first characters. */
  text?: string;
  total?: number;
  truncated?: boolean;
}

export interface CreateParams {
  path: string;
  name: string;
  template: string;
  features: string[];
  updates_repo?: string;
  dry_run: boolean;
}

export interface ToolsRpc {
  jobs(): Promise<{ jobs: Job[] }>;
  jobStart(kind: string): Promise<Job>;
  jobLog(id: string, since: number): Promise<LogChunk>;
  jobCancel(id: string): Promise<Job>;
  build(): Promise<Job>;
}

/** Job states that will not change any more. */
export const DONE = new Set(['succeeded', 'failed', 'cancelled', 'exited']);
export const finished = (status: string | undefined) => !!status && DONE.has(status);
export const JOB_KINDS = ['run', 'watch', 'test', 'build'] as const;
/** Lines the page keeps per job (Python bounds its own log too). */
export const MAX_LINES = 5000;

/** Runs `fn` after `ms` (setTimeout; tests pass their own). */
export type Schedule = (fn: () => unknown, ms: number) => void;

/** The jobs panel and distribution wizard state: list, the selected job's log, polling. */
export class Jobs {
  jobs: Job[] = [];
  selected: string | null = null;
  lines: LogLine[] = [];
  dropped = 0;
  next = 0;
  artifacts: Artifact[] = [];
  error: string | null = null;
  private rpc: ToolsRpc;
  private changed: () => void;
  private schedule: Schedule;
  private following = false;

  constructor(rpc: ToolsRpc, changed: () => void = () => {}, schedule: Schedule = (fn, ms) => void setTimeout(fn, ms)) {
    this.rpc = rpc;
    this.changed = changed;
    this.schedule = schedule;
  }

  /** Poll the selected job's log until it ends. One loop at a time; a job
   * selected while a request is in flight is polled next. */
  follow() {
    if (this.following) return;
    this.following = true;
    const tick = async () => {
      const id = this.selected;
      const more = await this.poll();
      if (more || this.selected !== id) this.schedule(() => tick(), more ? 500 : 0);
      else this.following = false;
    };
    this.schedule(() => tick(), 0);
  }

  get current(): Job | null {
    return this.jobs.find((j) => j.id === this.selected) ?? null;
  }

  async refresh() {
    try {
      this.jobs = (await this.rpc.jobs()).jobs;
      this.error = null;
    } catch (e) {
      this.error = errText(e);
    }
    this.changed();
  }

  select(id: string | null) {
    if (id === this.selected) return;
    this.selected = id;
    this.lines = [];
    this.dropped = 0;
    this.next = 0;
    this.artifacts = this.current?.artifacts ?? [];
    this.changed();
  }

  /** Only after the user approved in the page. */
  async start(kind: string): Promise<Job | null> {
    return this.begin(() => (kind === 'build' ? this.rpc.build() : this.rpc.jobStart(kind)));
  }

  private async begin(fn: () => Promise<Job>): Promise<Job | null> {
    try {
      const job = await fn();
      this.jobs = [...this.jobs.filter((j) => j.id !== job.id), job];
      this.error = null;
      this.select(job.id);
      return job;
    } catch (e) {
      this.error = errText(e);
      this.changed();
      return null;
    }
  }

  /** Cancel the named job (never implicitly the selected one). */
  async cancel(id: string | null) {
    if (!id) return;
    try {
      this.merge(await this.rpc.jobCancel(id));
    } catch (e) {
      this.error = errText(e);
    }
    this.changed();
  }

  /** Fetch new log lines of the selected job; true while it still runs. */
  async poll(): Promise<boolean> {
    const id = this.selected;
    if (!id) return false;
    try {
      const chunk = await this.rpc.jobLog(id, this.next);
      if (id !== this.selected) return false;
      this.append(chunk.lines);
      this.dropped += chunk.dropped ?? 0;
      this.next = chunk.next;
      if (chunk.artifacts) this.artifacts = chunk.artifacts;
      const cur = this.current;
      if (cur) this.merge({ ...cur, status: chunk.status, exit_code: chunk.exit_code ?? cur.exit_code ?? null });
      if (finished(chunk.status) && !this.artifacts.length && cur?.kind === 'build') {
        await this.refresh(); // the finished build job carries its artifacts
        this.artifacts = this.current?.artifacts ?? [];
      }
      this.changed();
      // a log is paged: a finished job may still have lines to read
      return !finished(chunk.status) || chunk.lines.length > 0;
    } catch (e) {
      this.error = errText(e);
      this.changed();
      return false;
    }
  }

  private merge(job: Job) {
    this.jobs = this.jobs.map((j) => (j.id === job.id ? { ...j, ...job } : j));
    if (job.artifacts && job.id === this.selected) this.artifacts = job.artifacts;
  }

  private append(lines: LogLine[]) {
    const have = this.lines.at(-1)?.seq ?? -1;
    this.lines.push(...lines.filter((l) => l.seq > have));
    const over = this.lines.length - MAX_LINES;
    if (over > 0) {
      this.lines.splice(0, over);
      this.dropped += over;
    }
  }

  text(): string {
    return this.lines.map((l) => (l.stream === 'stderr' ? `[stderr] ${l.text}` : l.text)).join('\n');
  }
}

export const errText = (e: unknown) => {
  const x = e as { code?: string; message?: string };
  return x?.code ? `${x.code}: ${x.message ?? ''}` : String(x?.message ?? e);
};

/** A source location in a log line: Python tracebacks and `path:line:` forms. */
export function sourceRef(text: string): { path: string; line: number } | null {
  const tb = /File "([^"]+)", line (\d+)/.exec(text);
  if (tb) return { path: tb[1], line: Number(tb[2]) };
  const colon = /(?:^|\s)((?:[\w.~-]+[\\/])*[\w.-]+\.(?:py|toml|json|js|ts|tsx|css|html)):(\d+)(?::\d+)?/.exec(text);
  return colon ? { path: colon[1], line: Number(colon[2]) } : null;
}

// ------------------------------------------------------------------ New wizard
export const WIZARD_STEPS = ['identity', 'template', 'features', 'plan'] as const;
export type WizardStep = (typeof WIZARD_STEPS)[number];

export interface Wizard {
  step: WizardStep;
  path: string;
  name: string;
  template: string;
  features: string[];
  updates_repo: string;
}

export const NAME_RE = /^[A-Za-z][A-Za-z0-9 _-]{0,63}$/;

export function newWizard(): Wizard {
  return { step: 'identity', path: '', name: '', template: 'blank', features: ['tests'], updates_repo: '' };
}

/** Problems of the current choice (Python checks again before writing anything). */
export function wizardErrors(w: Wizard, features: FeatureInfo[]): string[] {
  const out: string[] = [];
  if (!w.path) out.push('Choose a folder for the project.');
  if (!NAME_RE.test(w.name)) out.push('The name starts with a letter: letters, digits, space, _ or -.');
  if (!w.template) out.push('Choose a template.');
  const byName = new Map(features.map((f) => [f.name, f]));
  for (const name of w.features) {
    const f = byName.get(name);
    if (!f) {
      out.push(`Unknown feature ${name}.`);
      continue;
    }
    for (const r of f.requires ?? []) if (!w.features.includes(r)) out.push(`${name} needs ${r}.`);
    // the backend's `updates` feature requires no other feature but a repository
    if (name === 'updates' && !w.updates_repo.trim()) out.push(`${name} needs an update repository.`);
    for (const c of f.conflicts ?? []) if (w.features.includes(c)) out.push(`${[name, c].sort().join(' conflicts with ')}.`);
  }
  return [...new Set(out)];
}

export function createParams(w: Wizard, dryRun: boolean): CreateParams {
  const p: CreateParams = { path: w.path, name: w.name.trim(), template: w.template, features: [...w.features].sort(), dry_run: dryRun };
  if (w.features.includes('updates') && w.updates_repo.trim()) p.updates_repo = w.updates_repo.trim();
  return p;
}

export function toggle(list: string[], item: string): string[] {
  return list.includes(item) ? list.filter((x) => x !== item) : [...list, item];
}

const obj = (x: Json | undefined): JsonObject | null => (x && typeof x === 'object' && !Array.isArray(x) ? x : null);

export function isState(x: Json): boolean {
  const o = obj(x);
  return !!o && 'revision' in o && 'project' in o;
}

/** `designer_create` `{plan, created, state}`: the opened Designer state, or
 * null when the template made a code-managed project (no design to open). */
export function createdState(x: Json): JsonObject | null {
  const s = obj(obj(x)?.state);
  return s && isState(s) ? s : null;
}

/** Files of a plan: `{plan: {files}}` from designer_create or `{files}`; a
 * plan entry without an action is a file to create. */
export function planFiles(x: Json): PlanFile[] {
  const o = obj(x);
  const files = obj(o?.plan)?.files ?? o?.files;
  if (!Array.isArray(files)) return [];
  return files.map((f) => {
    const e = obj(f) ?? {};
    const out: PlanFile = { path: String(e.path ?? ''), action: typeof e.action === 'string' ? e.action : 'create', owner: typeof e.owner === 'string' ? e.owner : null };
    if ('expected_sha256' in e) out.expected_sha256 = (e.expected_sha256 as string | null) ?? null;
    if ('actual_sha256' in e) out.actual_sha256 = (e.actual_sha256 as string | null) ?? null;
    return out;
  });
}

// ------------------------------------------------------------------ favourites
export const FAV_KEY = 'neutralino-designer/favourites';

export function loadFavourites(store: Pick<Storage, 'getItem'> | null): string[] {
  try {
    const v = JSON.parse(store?.getItem(FAV_KEY) ?? '[]');
    return Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : [];
  } catch {
    return [];
  }
}

export function saveFavourites(store: Pick<Storage, 'setItem'> | null, favs: string[]) {
  try {
    store?.setItem(FAV_KEY, JSON.stringify([...new Set(favs)].sort()));
  } catch {
    // a full or blocked storage keeps the favourites of this session only
  }
}

// ------------------------------------------------------------------ data preview
/** Columns and rows of a preview: records give a table, other values JSON. */
export function previewTable(p: DataPreview): { columns: string[]; rows: Json[][] } | null {
  if (!p.rows?.length) return null;
  const cols = p.columns?.length ? p.columns : [...new Set(p.rows.flatMap((r) => (r && typeof r === 'object' && !Array.isArray(r) ? Object.keys(r) : [])))];
  const rows = p.rows.map((r) => (Array.isArray(r) ? r : cols.map((c) => (r && typeof r === 'object' ? ((r as JsonObject)[c] ?? null) : null))));
  return { columns: cols, rows };
}

// ------------------------------------------------------------------ copyable source
export function pyLiteral(v: Json): string {
  if (v === null) return 'None';
  if (v === true) return 'True';
  if (v === false) return 'False';
  if (typeof v === 'number') return String(v);
  if (typeof v === 'string') return JSON.stringify(v);
  if (Array.isArray(v)) return `[${v.map(pyLiteral).join(', ')}]`;
  return `{${Object.entries(v).map(([k, x]) => `${JSON.stringify(k)}: ${pyLiteral(x)}`).join(', ')}}`;
}

const PY_NAME = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** `ui.Type(prop=value, ...)` for a catalogue example. */
export function pythonSource(type: string, props: JsonObject = {}): string {
  const args = Object.entries(props)
    .filter(([k]) => PY_NAME.test(k))
    .map(([k, v]) => `${k}=${pyLiteral(v)}`);
  return `ui.${type}(${args.join(', ')})`;
}

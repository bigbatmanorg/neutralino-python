// Functions, bindings and state of the design (F05 DESIGN.md "Page"): the
// binding editor's draft and its conversion to and from a `set_binding`
// command, parameter metadata edits (`set_function` with `override`), and the
// Quick GUI preview summary. Shape checks only: Python validates every rule
// (required parameters, types, nodes, events) and the page shows its diagnostics.
import { ID_RE, childLists } from './doc.ts';
import type {
  Binding,
  CatalogueEntry,
  Command,
  Concurrency,
  Conversion,
  DesignDoc,
  DesignNode,
  FunctionDescriptor,
  FunctionParameter,
  Intent,
  Json,
  JsonObject,
  Output,
  PyDiagnostic,
  Source,
  Transform,
} from './types.ts';

export const CONTEXT_PARAMETER = 'ctx';
export const CONVERSIONS: Conversion[] = ['int', 'float', 'str', 'bool', 'date'];
export const CONCURRENCY: Concurrency[] = ['single_flight', 'latest_wins', 'parallel'];
export const INTENTS: Intent[] = ['none', 'file', 'directory', 'save_file', 'secret'];
export const NOTIFY_LEVELS = ['info', 'success', 'warning', 'error'] as const;
/** Append-only components: their output pseudo-property (bindings.py APPEND_TYPES). */
export const APPEND_TYPES: Record<string, string> = { LogViewer: 'log' };

export type ArgKind = 'omit' | 'null' | 'literal' | 'component' | 'state' | 'event' | 'selection';
export const ARG_KINDS: { value: ArgKind; label: string }[] = [
  { value: 'omit', label: 'not passed (default)' },
  { value: 'component', label: 'component property' },
  { value: 'literal', label: 'literal value' },
  { value: 'null', label: 'None (unset)' },
  { value: 'state', label: 'state' },
  { value: 'event', label: 'event field' },
  { value: 'selection', label: 'selected rows' },
];

/** One parameter row of the binding editor. */
export interface ArgDraft {
  kind: ArgKind;
  /** literal: the value as typed. */
  text: string;
  /** component, selection. */
  node: string;
  /** component. */
  property: string;
  /** state. */
  name: string;
  /** event, selection: a dotted field path (`value`, `row.name`). */
  path: string;
  /** transform path, dotted (`items.0.name`); digits are list indexes. */
  tpath: string;
  convert: '' | Conversion;
}

export type OutputKind = Output['kind'];

export interface OutputDraft {
  kind: OutputKind;
  node: string;
  property: string;
  key: string;
  path: string;
  level: '' | (typeof NOTIFY_LEVELS)[number];
  route: string;
}

export interface BindingDraft {
  id: string;
  page: string;
  function: string;
  trigger: 'event' | 'page_build';
  node: string;
  event: string;
  args: Record<string, ArgDraft>;
  outputs: OutputDraft[];
  concurrency: Concurrency;
  /** Node whose loading/disabled is set while running ('' none). */
  loading: string;
  progressNode: string;
  progressProperty: string;
  error: 'none' | 'notify' | 'component';
  errorNode: string;
  errorProperty: string;
  cancelNode: string;
  cancelEvent: string;
}

export const emptyArg = (kind: ArgKind = 'omit'): ArgDraft => ({ kind, text: '', node: '', property: '', name: '', path: '', tpath: '', convert: '' });

export const emptyOutput = (kind: OutputKind = 'component'): OutputDraft => ({ kind, node: '', property: '', key: '', path: '', level: '', route: '' });

/** Parameters a binding can bind: not `ctx` (the call context) and not variadic. */
export function bindableParams(fn: FunctionDescriptor): FunctionParameter[] {
  return fn.parameters.filter((p) => p.name !== CONTEXT_PARAMETER && p.kind !== 'var_positional' && p.kind !== 'var_keyword');
}

// ------------------------------------------------------------------ literals and paths
type LiteralKind = 'str' | 'int' | 'float' | 'bool' | 'json';

/** How a literal for this annotation is read: text for str/Path, numbers,
 * booleans, else JSON (a bare word that is not JSON stays text). */
export function literalKind(p: FunctionParameter | undefined): LiteralKind {
  if (!p) return 'json';
  if (p.structure === 'enum' || p.structure === 'dataclass') return 'json';
  let t = (p.type ?? '').replace(/\s+/g, '');
  const opt = /^(?:typing\.)?Optional\[(.*)\]$/.exec(t);
  if (opt) t = opt[1];
  t = t.split('|').filter((x) => x !== 'None').join('|');
  if (t === 'str' || t === 'Path' || t === 'pathlib.Path' || t === 'PurePath') return 'str';
  if (t === 'int' || t === 'float' || t === 'bool') return t;
  return 'json';
}

export function parseLiteral(text: string, p: FunctionParameter | undefined): { value: Json } | { error: string } {
  const k = literalKind(p);
  const s = text.trim();
  if (k === 'str') return { value: text };
  if (k === 'int') return /^-?\d+$/.test(s) ? { value: Number(s) } : { error: 'a whole number' };
  if (k === 'float') {
    const n = Number(s);
    return s !== '' && Number.isFinite(n) ? { value: n } : { error: 'a number' };
  }
  if (k === 'bool') return s === 'true' ? { value: true } : s === 'false' ? { value: false } : { error: 'true or false' };
  if (s === '') return { error: 'a value (JSON, or text)' };
  try {
    return { value: JSON.parse(s) as Json };
  } catch {
    return { value: text };
  }
}

export function literalText(value: Json, p: FunctionParameter | undefined): string {
  if (literalKind(p) === 'str' && typeof value === 'string') return value;
  if (literalKind(p) === 'json' && typeof value === 'string') {
    // a word that is not JSON reads back as itself
    try {
      JSON.parse(value);
    } catch {
      return value;
    }
  }
  return JSON.stringify(value);
}

/** `a.0.b` -> ['a', 0, 'b'] (digits are list indexes). */
export function parsePath(text: string): (string | number)[] {
  return text
    .split('.')
    .map((s) => s.trim())
    .filter((s) => s !== '')
    .map((s) => (/^\d+$/.test(s) ? Number(s) : s));
}

export const pathText = (p: (string | number)[] | undefined) => (p ?? []).map(String).join('.');

const IDENT = /^[A-Za-z_][A-Za-z0-9_]*$/;

function fieldPath(text: string): string[] | null {
  const parts = text.split('.').map((s) => s.trim()).filter((s) => s !== '');
  return parts.length && parts.every((s) => IDENT.test(s)) ? parts : null;
}

// ------------------------------------------------------------------ draft <-> binding
function transformOf(a: ArgDraft): Transform | undefined {
  const t: Transform = {};
  const path = parsePath(a.tpath);
  if (path.length) t.path = path;
  if (a.convert) t.convert = a.convert;
  return Object.keys(t).length ? t : undefined;
}

function sourceOf(name: string, a: ArgDraft, p: FunctionParameter | undefined, errors: string[]): Source | null {
  const withT = <S extends Source>(s: S): S => {
    const t = transformOf(a);
    return t ? ({ ...s, transform: t } as S) : s;
  };
  switch (a.kind) {
    case 'omit':
      return null;
    case 'null':
      return { kind: 'literal', value: null };
    case 'literal': {
      const r = parseLiteral(a.text, p);
      if ('error' in r) {
        errors.push(`${name}: the literal must be ${r.error}`);
        return null;
      }
      return { kind: 'literal', value: r.value };
    }
    case 'component':
      if (!a.node || !a.property) {
        errors.push(`${name}: choose a component and its property`);
        return null;
      }
      return withT({ kind: 'component', node: a.node, property: a.property });
    case 'state':
      if (!a.name) {
        errors.push(`${name}: choose a state key`);
        return null;
      }
      return withT({ kind: 'state', name: a.name });
    case 'event': {
      const path = fieldPath(a.path);
      if (!path) {
        errors.push(`${name}: the event field is a dotted name (value, row.id)`);
        return null;
      }
      return withT({ kind: 'event', path });
    }
    case 'selection': {
      const path = fieldPath(a.path);
      if (!a.node || !path) {
        errors.push(`${name}: choose a table and the field of the selected rows`);
        return null;
      }
      return withT({ kind: 'selection', node: a.node, path });
    }
  }
}

function outputOf(i: number, o: OutputDraft, errors: string[]): Output | null {
  const path = parsePath(o.path);
  const at = `output ${i + 1}`;
  switch (o.kind) {
    case 'component':
      if (!o.node || !o.property) {
        errors.push(`${at}: choose a component and its property`);
        return null;
      }
      return { kind: 'component', node: o.node, property: o.property, ...(path.length ? { path } : {}) };
    case 'state':
      if (!o.key) {
        errors.push(`${at}: choose a state key`);
        return null;
      }
      return { kind: 'state', key: o.key, ...(path.length ? { path } : {}) };
    case 'notify':
      return o.level ? { kind: 'notify', level: o.level } : { kind: 'notify' };
    case 'navigate':
      if (!o.route.startsWith('/')) {
        errors.push(`${at}: choose a page route`);
        return null;
      }
      return { kind: 'navigate', route: o.route };
  }
}

/** The binding the draft describes, or the shape problems that stop it. */
export function toBinding(d: BindingDraft, fn: FunctionDescriptor): { binding: Binding } | { errors: string[] } {
  const errors: string[] = [];
  if (!ID_RE.test(d.id)) errors.push('the binding id is letters, digits, _ and - (starting with a letter)');
  if (d.trigger === 'event' && (!d.node || !d.event)) errors.push('choose the trigger component and its event');
  const params = new Map(fn.parameters.map((p) => [p.name, p]));
  const args: Record<string, Source> = {};
  for (const [name, a] of Object.entries(d.args)) {
    const s = sourceOf(name, a, params.get(name), errors);
    if (s) args[name] = s;
  }
  const outputs: Output[] = [];
  d.outputs.forEach((o, i) => {
    const out = outputOf(i, o, errors);
    if (out) outputs.push(out);
  });
  const b: Binding = {
    id: d.id,
    page: d.page,
    trigger: d.trigger === 'page_build' ? { lifecycle: 'page_build' } : { node: d.node, event: d.event },
    function: fn.id,
    arguments: args,
  };
  if (outputs.length) b.outputs = outputs;
  if (d.concurrency !== 'single_flight') b.concurrency = d.concurrency;
  if (d.loading) b.loading = { node: d.loading };
  if (d.progressNode || d.progressProperty) {
    if (!d.progressNode || !d.progressProperty) errors.push('progress: choose a component and its property');
    else b.progress = { node: d.progressNode, property: d.progressProperty };
  }
  if (d.error === 'notify') b.error = { kind: 'notify' };
  else if (d.error === 'component') {
    if (!d.errorNode || !d.errorProperty) errors.push('error: choose a component and its property');
    else b.error = { kind: 'component', node: d.errorNode, property: d.errorProperty };
  }
  if (d.cancelNode || d.cancelEvent) {
    if (!d.cancelNode || !d.cancelEvent) errors.push('cancel: choose a component and its event');
    else b.cancel = { node: d.cancelNode, event: d.cancelEvent };
  }
  return errors.length ? { errors } : { binding: b };
}

/** One gesture: the `set_binding` command of the draft. */
export function bindingCommand(d: BindingDraft, fn: FunctionDescriptor): { command: Command } | { errors: string[] } {
  const r = toBinding(d, fn);
  if ('errors' in r) return r;
  return { command: { op: 'set_binding', binding: r.binding as unknown as Json } };
}

function argDraft(s: Source, p: FunctionParameter | undefined): ArgDraft {
  const a = emptyArg();
  if (s.kind === 'fields') return a; // nested dataclass sources are not edited here
  if (s.kind !== 'literal' && s.transform) {
    a.tpath = pathText(s.transform.path);
    a.convert = s.transform.convert ?? '';
  }
  switch (s.kind) {
    case 'literal':
      if (s.value === null) a.kind = 'null';
      else {
        a.kind = 'literal';
        a.text = literalText(s.value, p);
      }
      break;
    case 'component':
      Object.assign(a, { kind: 'component', node: s.node, property: s.property });
      break;
    case 'state':
      Object.assign(a, { kind: 'state', name: s.name });
      break;
    case 'event':
      Object.assign(a, { kind: 'event', path: s.path.join('.') });
      break;
    case 'selection':
      Object.assign(a, { kind: 'selection', node: s.node, path: s.path.join('.') });
      break;
  }
  return a;
}

function outputDraft(o: Output): OutputDraft {
  const d = emptyOutput(o.kind);
  if (o.kind === 'component') Object.assign(d, { node: o.node, property: o.property, path: pathText(o.path) });
  else if (o.kind === 'state') Object.assign(d, { key: o.key, path: pathText(o.path) });
  else if (o.kind === 'notify') d.level = o.level ?? '';
  else d.route = o.route;
  return d;
}

/** The editor's draft of an existing binding (`result` becomes the first output). */
export function draftFromBinding(b: Binding, fn: FunctionDescriptor | undefined): BindingDraft {
  const params = new Map((fn?.parameters ?? []).map((p) => [p.name, p]));
  const args: Record<string, ArgDraft> = {};
  for (const p of fn ? bindableParams(fn) : []) args[p.name] = emptyArg();
  for (const [name, s] of Object.entries(b.arguments ?? {})) args[name] = argDraft(s, params.get(name));
  const outputs: OutputDraft[] = [];
  if (b.result) outputs.push(outputDraft({ kind: 'component', ...b.result }));
  for (const o of b.outputs ?? []) outputs.push(outputDraft(o));
  const ev = 'node' in b.trigger ? b.trigger : null;
  return {
    id: b.id,
    page: b.page,
    function: b.function,
    trigger: ev ? 'event' : 'page_build',
    node: ev?.node ?? '',
    event: ev?.event ?? '',
    args,
    outputs,
    concurrency: b.concurrency ?? 'single_flight',
    loading: b.loading?.node ?? '',
    progressNode: b.progress?.node ?? '',
    progressProperty: b.progress?.property ?? '',
    error: b.error?.kind ?? 'none',
    errorNode: b.error?.kind === 'component' ? b.error.node : '',
    errorProperty: b.error?.kind === 'component' ? b.error.property : '',
    cancelNode: b.cancel?.node ?? '',
    cancelEvent: b.cancel?.event ?? '',
  };
}

/** A free binding id: `<function>_<node>` (or `<function>_build`), numbered when taken. */
export function freshBindingId(doc: DesignDoc | null, fnId: string, node: string | null): string {
  const taken = new Set((doc?.bindings ?? []).map((b) => b.id));
  const base = `${fnId}_${node || 'build'}`.replace(/[^A-Za-z0-9_-]/g, '_').replace(/^[^A-Za-z]+/, '').slice(0, 56) || 'binding';
  if (!taken.has(base)) return base;
  for (let i = 2; ; i++) if (!taken.has(`${base}${i}`)) return `${base}${i}`;
}

/** A new binding of `fn` on `page`: triggered by `trigger` (a node and one of
 * its events) or by the page build; every bindable parameter not passed yet. */
export function newDraft(doc: DesignDoc | null, page: string, fn: FunctionDescriptor, trigger: { node: string; event: string } | null): BindingDraft {
  const args: Record<string, ArgDraft> = {};
  for (const p of bindableParams(fn)) args[p.name] = emptyArg();
  return {
    id: freshBindingId(doc, fn.id, trigger?.node ?? null),
    page,
    function: fn.id,
    trigger: trigger ? 'event' : 'page_build',
    node: trigger?.node ?? '',
    event: trigger?.event ?? '',
    args,
    outputs: [],
    concurrency: 'single_flight',
    loading: trigger?.node ?? '',
    progressNode: '',
    progressProperty: '',
    error: 'notify',
    errorNode: '',
    errorProperty: '',
    cancelNode: '',
    cancelEvent: '',
  };
}

// ------------------------------------------------------------------ page nodes for the pickers
export interface NodeChoice {
  value: string;
  label: string;
  type: string;
}

/** Every node of a page tree (document order) as a select choice. */
export function nodeChoices(root: DesignNode | undefined, keep: (type: string) => boolean = () => true): NodeChoice[] {
  const out: NodeChoice[] = [];
  const walk = (n: DesignNode) => {
    if (keep(n.type)) out.push({ value: n.id, label: `${n.id} (${n.type})`, type: n.type });
    for (const [, kids] of childLists(n)) kids.forEach(walk);
  };
  if (root) walk(root);
  return out;
}

export const eventsOf = (entry: CatalogueEntry | undefined) => (entry?.events ?? []).map((e) => e.name);

/** Props a binding can write (outputs): the contract props, plus `log` of an append-only type. */
export function outputProps(entry: CatalogueEntry | undefined): string[] {
  if (!entry) return [];
  const names = entry.props.map((p) => p.name);
  const extra = APPEND_TYPES[entry.name];
  return extra ? [extra, ...names] : names;
}

// ------------------------------------------------------------------ function metadata
/** Parameter metadata the user may edit (discovery keeps it with `override`). */
export interface ParamEdit {
  type?: string;
  intent?: Intent;
  widget?: string | null;
  secret?: boolean;
  constraints?: FunctionParameter['constraints'] | null;
}

/** `fn` with one parameter's metadata changed and `override: true` (so a
 * rediscovery keeps it). `null`/'' removes widget and constraints, intent
 * `none` removes the intent. */
export function editParameter(fn: FunctionDescriptor, name: string, edit: ParamEdit): FunctionDescriptor {
  const out = structuredClone(fn);
  const p = out.parameters.find((x) => x.name === name);
  if (!p) throw new Error(`${fn.callable} has no parameter ${name}`);
  if (edit.type !== undefined) p.type = edit.type;
  if (edit.intent !== undefined) {
    if (edit.intent === 'none') delete p.intent;
    else p.intent = edit.intent;
  }
  if (edit.widget !== undefined) {
    if (edit.widget) p.widget = edit.widget;
    else delete p.widget;
  }
  if (edit.secret !== undefined) {
    if (edit.secret) p.secret = true;
    else delete p.secret;
  }
  if (edit.constraints !== undefined) {
    const c = Object.fromEntries(Object.entries(edit.constraints ?? {}).filter(([, v]) => v !== undefined && v !== null));
    if (Object.keys(c).length) p.constraints = c;
    else delete p.constraints;
  }
  out.override = true;
  return out;
}

export const functionCommand = (fn: FunctionDescriptor): Command => ({ op: 'set_function', function: fn as unknown as Json });

/** Constraints typed as text: `min`, `max` (numbers), `options` (one JSON value or word per line). */
export function parseConstraints(min: string, max: string, options: string): { constraints: NonNullable<FunctionParameter['constraints']> } | { error: string } {
  const c: NonNullable<FunctionParameter['constraints']> = {};
  for (const [k, v] of [['min', min], ['max', max]] as const) {
    if (v.trim() === '') continue;
    const n = Number(v);
    if (!Number.isFinite(n)) return { error: `${k} must be a number` };
    c[k] = n;
  }
  const lines = options.split('\n').map((s) => s.trim()).filter((s) => s !== '');
  if (lines.length)
    c.options = lines.map((s) => {
      try {
        const v = JSON.parse(s) as Json;
        return v !== null && typeof v === 'object' ? s : v;
      } catch {
        return s;
      }
    });
  return { constraints: c };
}

/** Stale / missing warnings of `designer_stale` for one function id. */
export const diagnosticsOf = (diags: PyDiagnostic[], fnId: string) => diags.filter((d) => d.function === fnId);

/** Discovery results to add or update: one `set_function` each; a function
 * already in the design keeps its id (Python merged its overrides). */
export function addFunctionCommands(fns: FunctionDescriptor[]): Command[] {
  return fns.map(functionCommand);
}

// ------------------------------------------------------------------ Quick GUI preview
export interface QuickGuiSummary {
  pages: string[];
  functions: string[];
  bindings: string[];
  nodes: number;
  other: string[];
}

function countNodes(n: JsonObject | undefined): number {
  if (!n || typeof n !== 'object') return 0;
  let c = 1;
  for (const k of (n.children as JsonObject[] | undefined) ?? []) c += countNodes(k);
  for (const v of Object.values((n.slots as Record<string, JsonObject[]> | undefined) ?? {})) for (const k of v) c += countNodes(k);
  return c;
}

/** The first page a plan adds or fills (opened after applying it). */
export function firstPlannedPage(commands: Command[]): string | null {
  for (const c of commands) {
    if (c.op === 'add_page') return String((c.page as JsonObject)?.id);
    if (c.op === 'update_page' || c.op === 'insert_node') return String(c.page);
  }
  return null;
}

/** What a Quick GUI plan does, for the preview: pages added or filled,
 * functions and bindings set, nodes created, and any other ops. */
export function summarizeCommands(commands: Command[]): QuickGuiSummary {
  const s: QuickGuiSummary = { pages: [], functions: [], bindings: [], nodes: 0, other: [] };
  for (const c of commands) {
    if (c.op === 'add_page') {
      const p = c.page as JsonObject;
      s.pages.push(`${String(p?.id)} ${String(p?.route ?? '')}`.trim());
      s.nodes += countNodes(p?.root as JsonObject | undefined);
    } else if (c.op === 'update_page') s.pages.push(`${String(c.page)} (existing page)`);
    else if (c.op === 'set_function') s.functions.push(String((c.function as JsonObject)?.id));
    else if (c.op === 'set_binding') s.bindings.push(String((c.binding as JsonObject)?.id));
    else if (c.op === 'insert_node') s.nodes += countNodes(c.node as JsonObject);
    else s.other.push(c.op);
  }
  return s;
}

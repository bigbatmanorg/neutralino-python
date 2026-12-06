// Prop editors, the logic half (no React): which editor a catalogue prop gets,
// text <-> value conversion, and a shape check per kind. Python is the
// authority (it coerces and validates every edit); this only stops input that
// cannot be the right JSON shape and says why. One entry per prop kind of the
// contracts (designer_meta.KIND_EDITORS on the Python side).
import type { CatalogueEntry, CatalogueProp, Json, JsonObject } from './types.ts';

export const KINDS = [
  'boolean',
  'string',
  'size',
  'enum',
  'integer',
  'number',
  'color',
  'json',
  'date',
  'records',
  'string_list',
  'time',
  'dates',
  'number_list',
  'schedule_events',
  'icon',
  'any_scalar',
  'options',
  'datetime',
  'datetimes',
  'url',
] as const;
export type Kind = (typeof KINDS)[number];

/** Specialized editors beyond the kind: chart series and table columns are
 * `json` props whose items have a known set of keys. */
export type Editor = Kind | 'series' | 'columns';

/** Editor names (Python designer_meta.KIND_EDITORS; the coverage ledger):
 * the page's test ids are `editor-<name>`. */
export const EDITOR_NAMES: Record<Editor, string> = {
  boolean: 'switch',
  string: 'text',
  size: 'size',
  enum: 'select',
  integer: 'integer',
  number: 'number',
  color: 'color',
  json: 'json',
  date: 'date',
  records: 'records',
  string_list: 'string_list',
  time: 'time',
  dates: 'dates',
  number_list: 'number_list',
  schedule_events: 'schedule_events',
  icon: 'icon',
  any_scalar: 'scalar',
  options: 'options',
  datetime: 'datetime',
  datetimes: 'datetimes',
  url: 'url',
  series: 'series',
  columns: 'columns',
};

export const isKind = (k: string): k is Kind => (KINDS as readonly string[]).includes(k);

/** Keys offered as columns by the table editors (the contract docs' item keys). */
export const SUGGESTED: Record<string, string[]> = {
  series: ['name', 'label', 'color'],
  columns: ['key', 'title', 'kind', 'sortable', 'width', 'align'],
  schedule_events: ['id', 'title', 'start', 'end', 'color'],
  options: ['value', 'label', 'group', 'disabled'],
};

/** The editor of `prop` on `entry`. Unknown kinds fall back to json. */
export function editorFor(entry: Pick<CatalogueEntry, 'name' | 'family'> | undefined, prop: CatalogueProp): Editor {
  if (prop.kind === 'json') {
    if (entry?.family === 'charts' && prop.name === 'series') return 'series';
    if (entry?.family === 'charts' && prop.name === 'data') return 'records';
    if (prop.name === 'columns' && (entry?.name === 'DataTable' || entry?.name === 'Table')) return 'columns';
  }
  return isKind(prop.kind) ? prop.kind : 'json';
}

export type Parsed = { ok: true; value: Json | undefined } | { ok: false; error: string };
const ok = (value: Json | undefined): Parsed => ({ ok: true, value });
const bad = (error: string): Parsed => ({ ok: false, error });

const DATE = /^\d{4}-\d{2}-\d{2}$/;
const TIME = /^\d{2}:\d{2}(:\d{2})?$/;
const DATETIME = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?([+-]\d{2}:?\d{2}|Z)?$/;
const NUMERIC = /^-?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$/;
const OPTION_KEYS = new Set(['value', 'label', 'disabled', 'group', 'description']);

const validDate = (s: string) => DATE.test(s) && !Number.isNaN(Date.parse(`${s}T00:00:00Z`)) && new Date(`${s}T00:00:00Z`).toISOString().startsWith(s);
const isObj = (v: unknown): v is JsonObject => !!v && typeof v === 'object' && !Array.isArray(v);

/** Why `value` cannot be a value of `prop` (null: the shape is right).
 * `undefined` means "unset" and is always allowed. */
export function check(prop: CatalogueProp, value: Json | undefined, editor: Editor = isKind(prop.kind) ? prop.kind : 'json'): string | null {
  if (value === undefined) return null;
  if (value === null) return prop.nullable ? null : `${prop.name} cannot be None`;
  const limit = prop.max_items;
  const inRange = (n: number): string | null => {
    if (typeof prop.min === 'number' && n < prop.min) return `at least ${prop.min}`;
    if (typeof prop.max === 'number' && n > prop.max) return `at most ${prop.max}`;
    return null;
  };
  const list = (each: (x: Json, i: number) => string | null): string | null => {
    if (!Array.isArray(value)) return 'expected a list';
    if (typeof limit === 'number' && value.length > limit) return `at most ${limit} items`;
    for (let i = 0; i < value.length; i++) {
      const e = each(value[i], i);
      if (e) return `item ${i + 1}: ${e}`;
    }
    return null;
  };
  switch (editor) {
    case 'boolean':
      return typeof value === 'boolean' ? null : 'expected true or false';
    case 'string':
    case 'url':
    case 'color':
    case 'icon':
      if (typeof value !== 'string') return 'expected text';
      return typeof limit === 'number' && value.length > limit ? `at most ${limit} characters` : null;
    case 'size':
      return (typeof value === 'number' && Number.isFinite(value)) || (typeof value === 'string' && value !== '') || isObj(value)
        ? null
        : 'expected a number, a size name (xs..xl) or a CSS length';
    case 'enum':
      return (prop.values ?? []).some((v) => v === value) ? null : `expected one of ${(prop.values ?? []).map(String).join(', ')}`;
    case 'integer':
      return typeof value === 'number' && Number.isInteger(value) ? inRange(value) : 'expected a whole number';
    case 'number':
      return typeof value === 'number' && Number.isFinite(value) ? inRange(value) : 'expected a number';
    case 'date':
      return typeof value === 'string' && validDate(value) ? null : 'expected a date YYYY-MM-DD';
    case 'time':
      return typeof value === 'string' && TIME.test(value) ? null : 'expected a time HH:MM or HH:MM:SS';
    case 'datetime':
      return typeof value === 'string' && DATETIME.test(value) ? null : 'expected a date and time YYYY-MM-DD HH:MM';
    case 'dates':
    case 'datetimes': {
      const one = (x: Json) =>
        typeof x === 'string' && (editor === 'dates' ? validDate(x) || DATETIME.test(x) : DATETIME.test(x)) ? null : editor === 'dates' ? 'expected a date YYYY-MM-DD' : 'expected YYYY-MM-DD HH:MM';
      if (typeof value === 'string') return one(value);
      if (Array.isArray(value) && value.length > 1000) return 'more than 1000 dates';
      return list((x) => (x === null ? null : one(x)));
    }
    case 'number_list':
      return list((x) => (typeof x === 'number' && Number.isFinite(x) ? null : 'expected a number'));
    case 'string_list':
      return list((x) => (typeof x === 'string' ? null : 'expected text'));
    case 'records':
    case 'series':
    case 'columns':
    case 'schedule_events':
      return list((x) => (isObj(x) ? null : 'expected a row (an object)'));
    case 'options':
      return list((x) => {
        if (typeof x === 'string') return null;
        if (!isObj(x)) return 'expected text or {value, label}';
        const unknown = Object.keys(x).filter((k) => !OPTION_KEYS.has(k));
        if (unknown.length) return `unknown option keys ${unknown.join(', ')}`;
        return typeof x.value === 'string' ? null : 'value must be text';
      });
    case 'any_scalar':
      return ['string', 'number', 'boolean'].includes(typeof value) ? null : 'expected text, a number or true/false';
    case 'json':
      return null;
  }
}

/** A table cell or scalar typed as text: numbers, true/false/null and JSON
 * lists/objects are recognised; anything else is text. '' is "no value". */
export function scalarFromText(text: string): Json | undefined {
  const t = text.trim();
  if (t === '') return undefined;
  if (t === 'true') return true;
  if (t === 'false') return false;
  if (t === 'null') return null;
  if (NUMERIC.test(t)) return Number(t);
  if (t.startsWith('[') || t.startsWith('{'))
    try {
      return JSON.parse(t) as Json;
    } catch {
      // not JSON: text
    }
  return text;
}

export function scalarToText(v: Json | undefined): string {
  if (v === undefined) return '';
  if (typeof v === 'string') return v;
  return JSON.stringify(v);
}

const lines = (text: string) => text.split('\n').map((l) => l.trim()).filter((l) => l !== '');

/** Text typed into the editor of a text-based kind -> value (undefined: unset). */
export function fromText(prop: CatalogueProp, text: string, editor: Editor = isKind(prop.kind) ? prop.kind : 'json'): Parsed {
  let v: Json | undefined;
  if (text.trim() === '' && editor !== 'string') return ok(undefined);
  switch (editor) {
    case 'string':
    case 'url':
    case 'color':
    case 'icon':
      v = text === '' ? undefined : text;
      break;
    case 'date':
    case 'time':
    case 'datetime':
      v = text.trim();
      break;
    case 'size':
      v = NUMERIC.test(text.trim()) ? Number(text.trim()) : text.trim();
      break;
    case 'integer':
    case 'number':
      if (!NUMERIC.test(text.trim())) return bad(editor === 'integer' ? 'expected a whole number' : 'expected a number');
      v = Number(text.trim());
      break;
    case 'any_scalar':
      v = scalarFromText(text);
      break;
    case 'number_list': {
      const parts = text.split(/[\s,;]+/).filter((p) => p !== '');
      const bads = parts.filter((p) => !NUMERIC.test(p));
      if (bads.length) return bad(`not a number: ${bads[0]}`);
      v = parts.map(Number);
      break;
    }
    case 'string_list':
      v = lines(text);
      break;
    case 'dates':
    case 'datetimes':
      v = lines(text).map((l) => (l === 'null' || l === '-' ? null : l));
      break;
    default:
      try {
        v = JSON.parse(text) as Json;
      } catch (e) {
        return bad(`not JSON: ${(e as Error).message}`);
      }
  }
  const err = check(prop, v, editor);
  return err ? bad(err) : ok(v);
}

/** The text a text-based editor shows for `value`. */
export function toText(prop: CatalogueProp, value: Json | undefined, editor: Editor = isKind(prop.kind) ? prop.kind : 'json'): string {
  if (value === undefined || value === null) return '';
  switch (editor) {
    case 'number_list':
      return Array.isArray(value) ? value.map(String).join(', ') : JSON.stringify(value);
    case 'string_list':
    case 'dates':
    case 'datetimes':
      if (typeof value === 'string') return value;
      return Array.isArray(value) ? value.map((x) => (x === null ? 'null' : String(x))).join('\n') : JSON.stringify(value);
    case 'json':
      return JSON.stringify(value, null, 1);
    default:
      return scalarToText(value);
  }
}

// ------------------------------------------------------------------ tables
export interface Grid {
  columns: string[];
  rows: string[][];
}

/** Rows (objects) -> an editable grid: the union of keys in first-seen order,
 * after the `suggested` ones that are present or wanted. */
export function toGrid(value: Json | undefined, suggested: string[] = []): Grid {
  const items: Json[] = Array.isArray(value) ? value : [];
  const columns: string[] = [...suggested];
  for (const r of items) if (isObj(r)) for (const k of Object.keys(r)) if (!columns.includes(k)) columns.push(k);
  const rows = items.map((r) => columns.map((c) => (isObj(r) ? scalarToText(r[c]) : '')));
  return { columns, rows };
}

/** The grid back to rows: an empty cell leaves its key out; an empty row is dropped. */
export function fromGrid(g: Grid): JsonObject[] {
  const out: JsonObject[] = [];
  for (const cells of g.rows) {
    const row: JsonObject = {};
    g.columns.forEach((c, i) => {
      const v = scalarFromText(cells[i] ?? '');
      if (v !== undefined && c !== '') row[c] = v;
    });
    if (Object.keys(row).length) out.push(row);
  }
  return out;
}

/** Options as grid rows: a plain string is `{value, label: value}`. */
export function optionsToGrid(value: Json | undefined): Grid {
  const items: Json[] = Array.isArray(value) ? value : [];
  return toGrid(
    items.map((x) => (typeof x === 'string' ? { value: x } : x)),
    SUGGESTED.options,
  );
}

/** Grid rows back to options: a row with only a value (or label equal to it)
 * is the plain string; `value` stays text. */
export function optionsFromGrid(g: Grid): Json[] {
  return fromGrid(g).map((r) => {
    const value = r.value === undefined || r.value === null ? '' : String(r.value);
    const rest = Object.fromEntries(Object.entries(r).filter(([k]) => k !== 'value'));
    if (rest.label !== undefined) rest.label = String(rest.label);
    if (Object.keys(rest).length === 0 || (Object.keys(rest).length === 1 && rest.label === value)) return value;
    return { value, ...rest };
  });
}

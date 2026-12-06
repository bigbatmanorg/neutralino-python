// Shapes of the Designer RPC (reports/final-cycle/F03/DESIGN.md). Python owns
// the working document; these types describe what it sends.
import type { JSONValue, WireNode } from '../../renderer/src/runtime/store.ts';

export type { JSONValue };

export type Json = JSONValue;
export type JsonObject = { [k: string]: JSONValue };

/** One prop of a catalogue entry (`describe_component`): props is a list. */
export interface CatalogueProp {
  name: string;
  kind: string;
  nullable?: boolean;
  wire?: string;
  values?: JSONValue[];
  default?: JSONValue;
  required?: boolean;
  min?: number;
  max?: number;
  /** Lists: most items; text: most characters. */
  max_items?: number;
  doc?: string;
}

/** `structure.slot_rules`: `accepts` lists the only types a slot takes. */
export interface SlotInfo {
  multiple: boolean;
  accepts: string[] | null;
}

/** `neutralino.development.catalogue.describe_component(name)`. */
export interface CatalogueEntry {
  name: string;
  family?: string;
  description?: string;
  children?: boolean;
  slots?: (string | { name: string; multiple?: boolean })[];
  events?: { name: string; react?: string }[];
  examples?: { props?: JsonObject }[];
  /** Props the palette inserts with (checked by Python to insert into a page). */
  insert_props?: JsonObject;
  /** False: cannot stand in a page by itself; not offered in the palette. */
  insertable?: boolean;
  props: CatalogueProp[];
  keywords?: string[];
  /** designer_meta.classify (F04). */
  class?: 'visual' | 'structural' | 'behavior' | 'trusted_code_only' | 'unsupported';
  category?: string;
  reason?: string;
  /** A ready structure (Tabs with a list and panels...): inserted with paste_nodes. */
  skeleton?: DesignNode;
  /** One of these must stand above the node (an ancestor); null: anywhere. */
  parents?: string[] | null;
  slots_info?: Record<string, SlotInfo>;
}

/** A design node: `{id, type, props, children?, slots?}`. */
export interface DesignNode {
  id: string;
  type: string;
  props: JsonObject;
  children?: DesignNode[];
  slots?: Record<string, DesignNode[]>;
}

export interface DesignPage {
  id: string;
  route?: string;
  title?: string;
  root: DesignNode;
}

export interface DesignWindow {
  id: string;
  title?: string;
  pages?: string[];
  width?: number;
  height?: number;
  [k: string]: unknown;
}

export interface DesignAsset {
  id: string;
  path: string;
  kind: 'image' | 'icon' | 'font' | 'file';
}

export interface DesignDoc {
  pages: DesignPage[];
  theme?: JsonObject;
  windows?: DesignWindow[];
  assets?: DesignAsset[];
  functions?: FunctionDescriptor[];
  bindings?: Binding[];
  state?: JsonObject;
  [k: string]: unknown;
}

// ------------------------------------------------------------------ F05 functions and bindings
// Shapes frozen in reports/final-cycle/F05/DESIGN.md (bindings.py validates them).

export type Intent = 'none' | 'file' | 'directory' | 'save_file' | 'secret';
export type Conversion = 'int' | 'float' | 'str' | 'bool' | 'date';
export type Concurrency = 'single_flight' | 'latest_wins' | 'parallel';
export type Execution = 'sync' | 'async' | 'generator' | 'async_generator';

export interface Constraints {
  min?: number;
  max?: number;
  options?: JSONValue[];
  min_length?: number;
  max_length?: number;
}

export interface FunctionParameter {
  name: string;
  kind: 'positional_only' | 'positional_or_keyword' | 'keyword_only' | 'var_positional' | 'var_keyword';
  /** The annotation as text ('' when there is none). */
  type: string;
  required: boolean;
  default?: JSONValue;
  default_known?: boolean;
  secret?: boolean;
  intent?: Intent;
  constraints?: Constraints;
  widget?: string;
  structure?: 'enum' | 'dataclass';
  fields?: Omit<FunctionParameter, 'kind'>[];
}

export interface FunctionDescriptor {
  id: string;
  module: string;
  callable: string;
  execution: Execution;
  parameters: FunctionParameter[];
  returns?: string;
  description?: string;
  origin?: { path: string; line: number };
  source_digest?: string;
  signature_fingerprint?: string;
  discovery?: 'static' | 'dynamic' | 'manual';
  override?: boolean;
}

export interface Transform {
  path?: (string | number)[];
  convert?: Conversion;
}

export type Source =
  | { kind: 'literal'; value: JSONValue }
  | { kind: 'component'; node: string; property: string; transform?: Transform }
  | { kind: 'state'; name: string; transform?: Transform }
  | { kind: 'event'; path: string[]; transform?: Transform }
  | { kind: 'selection'; node: string; path: string[]; transform?: Transform }
  | { kind: 'fields'; fields: Record<string, Source> };

export type Output =
  | { kind: 'component'; node: string; property: string; path?: (string | number)[] }
  | { kind: 'state'; key: string; path?: (string | number)[] }
  | { kind: 'notify'; level?: 'info' | 'success' | 'warning' | 'error' }
  | { kind: 'navigate'; route: string };

export type Trigger = { node: string; event: string } | { lifecycle: 'page_build' };

export interface Binding {
  id: string;
  page: string;
  trigger: Trigger;
  function: string;
  arguments: Record<string, Source>;
  /** One-output shorthand ({node, property, path?}). */
  result?: { node: string; property: string; path?: (string | number)[] };
  outputs?: Output[];
  concurrency?: Concurrency;
  loading?: { node: string };
  progress?: { node: string; property: string };
  error?: { kind: 'notify' } | { kind: 'component'; node: string; property: string };
  cancel?: { node: string; event: string };
}

/** A Python diagnostic (design validation, discovery, stale checks). */
export interface PyDiagnostic {
  code: string;
  message: string;
  path?: string;
  node?: string | null;
  severity?: string;
  line?: number;
  function?: string;
}

/** `designer_discover` / `designer_inspect`: `discovery.discover(...)`. */
export interface Discovery {
  module?: string;
  path?: string;
  functions: FunctionDescriptor[];
  diagnostics: PyDiagnostic[];
}

/** `designer_quickgui`. */
export interface QuickGuiResult {
  commands: Command[];
  design?: JSONValue;
  diagnostics?: PyDiagnostic[];
  [k: string]: unknown;
}

export type PageWire = WireNode | { error: JSONValue };

export interface ProjectInfo {
  root: string;
  name: string;
  project_id: string;
}

/** `designer_state` (also returned by `designer_new` / `designer_open`). */
export interface DesignerState {
  project: ProjectInfo | null;
  revision: number;
  saved_revision: number;
  dirty: boolean;
  doc: DesignDoc | null;
  wires: Record<string, PageWire>;
  /** F04 additions (absent from an F03 Python). */
  can_undo?: boolean;
  can_redo?: boolean;
  draft?: { commands: number; base_revision: number } | null;
  external?: External;
}

export interface External {
  changed: boolean;
  disk_revision: number | null;
}

/** `designer_edit` / `designer_undo` / `designer_redo` result. */
export interface EditResult {
  revision: number;
  doc: DesignDoc;
  wires: Record<string, PageWire>;
  dirty?: boolean;
  can_undo?: boolean;
  can_redo?: boolean;
  /** Id maps of copying commands: `{command: i, ids: {old: new}}`. */
  ids?: { command: number; ids: Record<string, string> }[];
  /** Warnings of the accepted document (when Python sends them). */
  diagnostics?: PyDiagnostic[];
}

/** A design command (`commands.schema.json` item). */
export type Command = JsonObject & { op: string };

export const isWireError = (w: PageWire | undefined): w is { error: JSONValue } =>
  !!w && typeof w === 'object' && 'error' in w && !('type' in w);

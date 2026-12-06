// Shapes of the Designer RPC (reports/final-cycle/F03/DESIGN.md). Python owns
// the working document; these types describe what it sends.
import type { JSONValue, WireNode } from '../../renderer/src/runtime/store.ts';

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
}

/** `neutralino.development.catalogue.describe_component(name)`. */
export interface CatalogueEntry {
  name: string;
  family?: string;
  description?: string;
  children?: boolean;
  slots?: string[];
  events?: { name: string; react?: string }[];
  examples?: { props?: JsonObject }[];
  /** Props the palette inserts with (checked by Python to insert into a page). */
  insert_props?: JsonObject;
  /** False: cannot stand in a page by itself; not offered in the palette. */
  insertable?: boolean;
  props: CatalogueProp[];
  keywords?: string[];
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

export interface DesignDoc {
  pages: DesignPage[];
  theme?: JsonObject;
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
}

/** `designer_edit` result. */
export interface EditResult {
  revision: number;
  doc: DesignDoc;
  wires: Record<string, PageWire>;
}

/** A design command (`commands.schema.json` item). */
export type Command = JsonObject & { op: string };

export const isWireError = (w: PageWire | undefined): w is { error: JSONValue } =>
  !!w && typeof w === 'object' && 'error' in w && !('type' in w);

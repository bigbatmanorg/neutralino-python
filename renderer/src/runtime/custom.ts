// Custom components from trusted, application-owned local modules.
// Public API (version 1, documented in docs/custom-components.md):
//
// Plain JS:   NeutralinoUI.registerComponent('name', () => ({ mount(el, props, emit) {},
//               update(props) {}, command(name, data) {}, dispose() {} }))
// React:      NeutralinoUI.registerReactComponent('name', Component) — Component
//             receives { props, emit, onCommand }. It must use the renderer's React
//             (import 'react' resolves to the shared instance through the page's
//             import map), so hooks and the Mantine provider are the renderer's own.
//
// emit(name, data): name is a lowercase identifier, data JSON of at most
// MAX_EVENT_BYTES (UTF-8) — larger or non-JSON data throws in the caller.
// A throwing mount/update/command/dispose or render is contained (error notice
// in place of the component) and reported to Python (CustomComponent on_error,
// else the application's on_error).
import * as React from 'react';
import * as ReactDOM from 'react-dom';
import * as ReactDOMClient from 'react-dom/client';
import * as JsxRuntime from 'react/jsx-runtime';
import * as Mantine from '@mantine/core';
import * as MantineHooks from '@mantine/hooks';
import type { Session } from './session';
import type { JSONValue } from './store';

export type Emit = (name: string, data?: JSONValue) => void;
export const MAX_EVENT_BYTES = 256 * 1024;
export type CommandHandler = (name: string, data: JSONValue) => JSONValue | void | Promise<JSONValue | void>;
export interface JsAdapter {
  mount(container: HTMLElement, props: Record<string, JSONValue>, emit: Emit): void;
  update?(props: Record<string, JSONValue>): void;
  command?(name: string, data: JSONValue): JSONValue | void | Promise<JSONValue | void>;
  dispose?(): void;
}
export type JsFactory = () => JsAdapter;
export type ReactCustom = React.ComponentType<{
  props: Record<string, JSONValue>;
  emit: Emit;
  /** Install (or clear with null) the handler of Python's send()/request(). */
  onCommand: (handler: CommandHandler | null) => void;
}>;

type Entry = { kind: 'js'; factory: JsFactory } | { kind: 'react'; component: ReactCustom };
const registry = new Map<string, Entry>();
const listeners = new Set<() => void>();
const NAME = /^[a-z][a-z0-9-]{0,63}$/;

function register(name: string, e: Entry) {
  if (!NAME.test(name)) throw new TypeError(`invalid custom component name ${JSON.stringify(name)} (lowercase, digits, '-')`);
  if (registry.has(name)) throw new Error(`custom component ${name} is already registered`);
  registry.set(name, e);
  for (const fn of [...listeners]) fn();
}

export function getCustom(name: string): Entry | undefined {
  return registry.get(name);
}

export function onCustomRegistered(fn: () => void) {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

export interface NeutralinoUIGlobal {
  version: 1;
  limits: { maxEventBytes: number };
  registerComponent(name: string, factory: JsFactory): void;
  registerReactComponent(name: string, component: ReactCustom): void;
  React: typeof React;
  ReactDOM: typeof ReactDOM;
  ReactDOMClient: typeof ReactDOMClient;
  JsxRuntime: typeof JsxRuntime;
  Mantine: typeof Mantine;
  MantineHooks: typeof MantineHooks;
  session: Session;
}

declare global {
  interface Window {
    NeutralinoUI?: NeutralinoUIGlobal;
  }
}

export function installCustomRegistry(session: Session) {
  window.NeutralinoUI = Object.freeze({
    version: 1 as const,
    limits: Object.freeze({ maxEventBytes: MAX_EVENT_BYTES }),
    registerComponent: (name: string, factory: JsFactory) => {
      if (typeof factory !== 'function') throw new TypeError('registerComponent needs a factory function');
      register(name, { kind: 'js', factory });
    },
    registerReactComponent: (name: string, component: ReactCustom) => {
      if (typeof component !== 'function' && (typeof component !== 'object' || component === null))
        throw new TypeError('registerReactComponent needs a React component');
      register(name, { kind: 'react', component });
    },
    React,
    ReactDOM,
    ReactDOMClient,
    JsxRuntime,
    Mantine,
    MantineHooks,
    session,
  });
}

const SAFE_URL = /^custom\/(css|js)\/[A-Za-z0-9_.\-]+$/;

export async function loadCustomAssets(custom?: { css: string[]; js: string[] }) {
  if (!custom) return;
  for (const href of custom.css) {
    if (!SAFE_URL.test(href)) continue;
    const l = document.createElement('link');
    l.rel = 'stylesheet';
    l.href = href;
    document.head.appendChild(l);
  }
  for (const src of custom.js) {
    if (!SAFE_URL.test(src)) continue;
    try {
      await import(/* @vite-ignore */ new URL(src, document.baseURI).href);
    } catch (e) {
      console.error(`[neutralino-ui] custom module ${src} failed to load`, e);
    }
  }
}

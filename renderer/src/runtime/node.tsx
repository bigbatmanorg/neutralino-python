import { Component, createContext, useContext, useSyncExternalStore, type ReactNode } from 'react';
import { Alert, Box } from '@mantine/core';
import type { NodeState, JSONValue } from './store';
import type { RenderHost } from './host';
import { contracts } from './session';
import type { ContractEntry } from '../contracts-types';
import { NamedIcon } from './icons';

export const SessionCtx = createContext<RenderHost>(null as unknown as RenderHost);
export const useSession = () => useContext(SessionCtx);

export interface AdapterProps {
  node: NodeState;
  contract: ContractEntry | undefined;
}

export type Adapter = (p: AdapterProps) => ReactNode;
const adapters = new Map<string, Adapter>();
export function registerAdapter(kind: string, a: Adapter) {
  adapters.set(kind, a);
}

export function useNode(id: string): NodeState | undefined {
  const s = useSession();
  return useSyncExternalStore(
    (cb) => s.store.subscribe(id, cb),
    () => s.store.get(id),
  );
}

class NodeBoundary extends Component<{ type: string; children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error) {
    console.error(`[neutralino-ui] ${this.props.type} failed to render`, error);
  }
  render() {
    if (this.state.error)
      return (
        <Alert color="red" title={`${this.props.type} failed to render`} data-ui-error="">
          {String(this.state.error.message).slice(0, 300)}
        </Alert>
      );
    return this.props.children;
  }
}

export function NodeView({ id }: { id: string }) {
  const node = useNode(id);
  if (!node) return null;
  if (node.props.visible === false) return null;
  const contract = contracts.get(node.type);
  const kind = node.type === 'Page' ? 'page' : contract?.renderer.adapter ?? (adapters.has(node.type) ? node.type : 'unknown');
  const A = adapters.get(kind) ?? adapters.get('unknown')!;
  return (
    <NodeBoundary type={node.type}>
      <A node={node} contract={contract} />
    </NodeBoundary>
  );
}

export function Slot({ node, name }: { node: NodeState; name: string }) {
  const ids = node.slots[name];
  if (!ids || ids.length === 0) return null;
  return (
    <>
      {ids.map((id) => (
        <NodeView key={id} id={id} />
      ))}
    </>
  );
}

export function slotElement(node: NodeState, name: string): ReactNode | undefined {
  return node.slots[name]?.length ? <Slot node={node} name={name} /> : undefined;
}

const pascal = (s: string) => s.replace(/(^|_)([a-z])/g, (_, __, c: string) => c.toUpperCase());
const camel = (s: string) => s.replace(/_([a-z])/g, (_, c: string) => c.toUpperCase());

/** Wire props -> React props for a Mantine component (contract-driven). */
export function baseProps(node: NodeState, contract: ContractEntry | undefined, skip: string[] = []): Record<string, unknown> {
  const out: Record<string, unknown> = { 'data-ui-id': node.id };
  const textProp = contract?.renderer.text;
  for (const [k, v] of Object.entries(node.props)) {
    if (k === 'visible' || k === textProp || skip.includes(k)) continue;
    if (k === 'sync' && contract?.value) continue; // commit policy, not a DOM/Mantine prop
    // props of kind `icon` carry a registry name; render the bundled icon (lazy chunk)
    out[k] = contract?.props[k]?.kind === 'icon' && typeof v === 'string' ? <NamedIcon name={v} /> : v;
  }
  if (contract)
    for (const s of contract.slots) {
      if (skip.includes(s)) continue;
      const el = slotElement(node, s);
      if (el !== undefined) out[camel(s)] = el;
    }
  return out;
}

/** Turn React callback arguments into a JSON value (contract `extract`). */
export function extract(kind: string | undefined, args: unknown[]): JSONValue {
  type T = { currentTarget?: { value?: unknown; checked?: unknown } };
  const a0 = args[0] as T | JSONValue;
  switch (kind) {
    case 'target.value':
      return ((a0 as T).currentTarget?.value ?? '') as JSONValue;
    case 'target.checked':
      return !!(a0 as T).currentTarget?.checked;
    case 'arg0.length':
      return Array.isArray(a0) ? a0.length : 0;
    case 'arg0':
    default:
      return (a0 === undefined ? null : a0) as JSONValue;
  }
}

/** Generic event handlers for the node's active events; typed `value` payload when declared. */
export function eventProps(session: RenderHost, node: NodeState, contract: ContractEntry | undefined, skip: string[] = []) {
  const out: Record<string, unknown> = {};
  for (const name of node.events) {
    if (skip.includes(name)) continue;
    const react = contract?.events[name] || `on${pascal(name)}`;
    const how = contract?.payloads?.[name];
    out[react] = how
      ? (...args: unknown[]) => session.emit(node.id, name, { value: extract(how, args) })
      : () => session.emit(node.id, name, {});
  }
  return out;
}

export function textChild(node: NodeState, contract: ContractEntry | undefined): ReactNode {
  const tp = contract?.renderer.text;
  const v = tp ? node.props[tp] : undefined;
  return v === undefined || v === null ? undefined : String(v as JSONValue);
}

registerAdapter('unknown', ({ node }) => (
  <Alert color="orange" title={`Unknown component ${node.type}`} data-ui-error="">
    The renderer has no adapter for this component (renderer/backend version mismatch?).
  </Alert>
));

registerAdapter('page', ({ node }) => (
  <Box p="md" data-ui-id={node.id} data-ui-page="">
    <Slot node={node} name="children" />
    <Slot node={node} name="overlays" />
  </Box>
));

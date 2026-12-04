// P05.03: how a Vue/Svelte/vanilla app consumes the canonical bridge types
// (compiled, never run, by tests/frontend/test_bridge_consumer_types.py with the
// repository's pinned TypeScript from node_modules).
import { PythonBackend, RpcError } from './python-bridge.mjs';
import type { JSONValue, RpcStream } from './python-bridge.mjs';

// A framework-neutral store: what a Vue ref()/Svelte writable() would wrap.
type Listener<T> = (value: T) => void;
function store<T>(initial: T) {
  let value = initial;
  const listeners = new Set<Listener<T>>();
  return {
    get: () => value,
    set(v: T) { value = v; listeners.forEach((l) => l(v)); },
    subscribe(l: Listener<T>) { listeners.add(l); l(value); return () => listeners.delete(l); },
  };
}

interface User { department: string; name: string }

export async function load(backend: PythonBackend) {
  const users = store<User[]>([]);
  const progress = store<number[]>([]);
  const error = store<string | null>(null);
  users.set(await backend.invoke<User[]>('get_users', { department: 'IT' }));
  const s: RpcStream<number> = backend.stream<number>('count', { n: 10 });
  for await (const n of s) progress.set([...progress.get(), n]);
  try {
    await backend.invoke('fail');
  } catch (e) {
    if (e instanceof RpcError) error.set(e.code);
  }
  const off = backend.register('page.add', (p) => (Number(p.a) + Number(p.b)) as JSONValue);
  off();
  // @ts-expect-error params must be a JSON object or array, not a function
  await backend.invoke('x', () => 1);
  // @ts-expect-error a stored user is not a number
  const wrong: number = users.get()[0];
  return { users, progress, error, wrong };
}

export const backend = new PythonBackend('org.example.backend');

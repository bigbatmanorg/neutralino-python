// Thin React wrappers over the controllers in calls.ts (no logic of their own).
import { useCallback, useEffect, useRef, useSyncExternalStore } from 'react';
import { CallLog, MutationController, QueryController, StreamController } from './calls';
import type { CallRecord } from './calls';

export function useCallLog(log: CallLog): readonly CallRecord[] {
  return useSyncExternalStore(log.subscribe, log.getSnapshot);
}

/** Load on mount and whenever `deps` change; unmount or a new load aborts the previous request. */
export function useQuery<T>(fetcher: (signal: AbortSignal) => Promise<T>, deps: unknown[] = []) {
  const ref = useRef<QueryController<T> | null>(null);
  ref.current ??= new QueryController(fetcher);
  const ctrl = ref.current;
  ctrl.setFetcher(fetcher);
  const state = useSyncExternalStore(ctrl.subscribe, ctrl.getSnapshot);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    void ctrl.refetch();
    return () => ctrl.dispose();
  }, deps);
  const refetch = useCallback(() => ctrl.refetch(), [ctrl]);
  return { ...state, refetch, setData: (d: T | undefined) => ctrl.setData(d) };
}

export function useMutation<A extends unknown[], T>(action: (...args: A) => Promise<T>) {
  const ref = useRef<MutationController<A, T> | null>(null);
  ref.current ??= new MutationController(action);
  ref.current.setAction(action);
  const state = useSyncExternalStore(ref.current.subscribe, ref.current.getSnapshot);
  return { ...state, run: ref.current.run };
}

export function useStream<T>(open: (signal: AbortSignal) => AsyncIterable<T>, { keep = 200, auto = false } = {}) {
  const ref = useRef<StreamController<T> | null>(null);
  ref.current ??= new StreamController(open, keep);
  const ctrl = ref.current;
  ctrl.setOpen(open);
  const state = useSyncExternalStore(ctrl.subscribe, ctrl.getSnapshot);
  useEffect(() => {
    if (auto) void ctrl.start();
    return () => ctrl.stop();
  }, [auto, ctrl]);
  return { ...state, latest: state.items[state.items.length - 1], start: () => ctrl.start(), stop: () => ctrl.stop() };
}

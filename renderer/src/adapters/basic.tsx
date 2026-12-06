// Contract-driven adapters for Mantine components: generic display/layout,
// value inputs (draft + commit policy), overlays and forms.
import { createContext, useContext, useEffect, useRef, useState, type ComponentType, type ReactNode } from 'react';
import * as Core from '@mantine/core';
import { registerAdapter, baseProps, eventProps, extract, textChild, useSession, Slot, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';
import { enterBelongsToDropdown } from './enter';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const lib = Core as unknown as Record<string, ComponentType<any>>;
export function mantine(name: string | undefined): ComponentType<Record<string, unknown>> {
  const C = name ? lib[name] : undefined;
  if (!C) throw new Error(`Mantine has no component ${String(name)}`);
  return C;
}

export const FormCtx = createContext<{ submitting: boolean } | null>(null);

registerAdapter('mantine', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const form = useContext(FormCtx);
  // compose: ordered [wrapper | null, slot] children for compound parts (Menu.Target/Dropdown, ...)
  const compose = (contract?.renderer.compose as [string | null, string][] | undefined) ?? [];
  const props = { ...baseProps(node, contract, compose.map(([, sl]) => sl)), ...eventProps(s, node, contract) };
  if (contract?.renderer.component === 'Button' && node.props.type === 'submit' && form?.submitting) props.loading = true;
  let kids: ReactNode;
  if (compose.length) {
    kids = compose.map(([w, sl]) => {
      const inner = <Slot key={sl} node={node} name={sl} />;
      if (!w) return inner;
      const W = mantine(w);
      return <W key={sl}>{sl === 'children' || node.slots[sl]?.length ? inner : <span />}</W>;
    });
  } else kids = contract?.children ? <Slot node={node} name="children" /> : textChild(node, contract);
  return <C {...props}>{kids}</C>;
});

registerAdapter('input', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const vp = contract?.value?.prop ?? 'value';
  const valueKey = (contract?.renderer.react_value as string | undefined) ?? vp;
  const changeKey = (contract?.renderer.react_change as string | undefined) ?? 'onChange';
  const sync = contract?.value?.sync ?? 'change';
  const committed = node.props[vp] ?? null;
  const draft = s.store.drafts.get(node.id);
  const [local, setLocal] = useState<JSONValue>(draft ? draft.value : committed);
  const ref = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    // Python replaced the value (new vrev) or the draft was dropped: show it.
    if (!s.store.drafts.get(node.id)) setLocal(committed);
  }, [node.vrev, committed, s.store, node.id]);
  useEffect(() => {
    s.store.refs.set(node.id, {
      focus: () => ref.current?.focus(),
      blur: () => ref.current?.blur(),
      select: () => ref.current?.select?.(),
      el: ref.current,
      reset: () => setLocal(s.store.get(node.id)?.props[vp] ?? null),
    });
    return () => {
      s.store.refs.delete(node.id);
    };
  }, [s.store, node.id, vp]);
  const debounce = typeof node.props.debounce === 'number' ? node.props.debounce : 300;
  const props = baseProps(node, contract, [vp, 'debounce']);
  Object.assign(props, eventProps(s, node, contract, ['change', 'blur', 'focus', 'enter']));
  const onChange = (...args: unknown[]) => {
    const v = extract(contract?.renderer.extract as string | undefined, args);
    setLocal(v);
    s.edit(node.id, v, sync, debounce);
  };
  let shown: unknown = local;
  if (shown === null && (contract?.renderer.extract === 'target.value')) shown = '';
  return (
    <C
      {...props}
      ref={ref}
      {...{ [valueKey]: shown, [changeKey]: onChange }}
      onBlur={() => {
        s.commitNow(node.id);
        if (node.events.has('blur')) s.emit(node.id, 'blur');
      }}
      onFocus={node.events.has('focus') ? () => s.emit(node.id, 'focus') : undefined}
      onKeyDown={(e: KeyboardEvent) => {
        if (e.key === 'Enter') {
          s.commitNow(node.id);
          if (node.events.has('enter')) s.emit(node.id, 'enter');
        }
      }}
    />
  );
});

registerAdapter('overlay', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const props = baseProps(node, contract, ['opened']);
  Object.assign(props, eventProps(s, node, contract, ['close']));
  return (
    <C
      {...props}
      opened={node.props.opened === true}
      onClose={() => {
        // The frontend owns the immediate close; Python commits opened=False.
        s.store.commitLocal(node.id, 'opened', false, true);
        s.emit(node.id, 'close');
      }}
    >
      <Slot node={node} name="children" />
    </C>
  );
});

registerAdapter('form', ({ node }: AdapterProps) => {
  const s = useSession();
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const formError = (node.props.error as string | undefined) ?? error;
  const submit = async () => {
    if (submitting || node.props.disabled === true) return;
    const values = s.formDrafts(node.id);
    setSubmitting(true);
    setError(null);
    try {
      const r = await s.submit(node.id, values);
      if (!r.ok) setError(r.error ?? null);
    } catch (e) {
      setError(`Submission failed: ${(e as Error).message}`);
    } finally {
      setSubmitting(false);
    }
  };
  return (
    <FormCtx.Provider value={{ submitting }}>
      <form
        data-ui-id={node.id}
        noValidate
        className={(node.props.className as string | undefined) ?? undefined}
        aria-busy={submitting}
        onKeyDown={(e) => {
          // Bubbles after the field's own handlers: an open dropdown keeps its Enter.
          if (e.key === 'Enter' && enterBelongsToDropdown(e.target)) e.preventDefault();
        }}
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
        onReset={(e) => {
          // Python resets values/errors/lists and tells the page to drop drafts.
          e.preventDefault();
          setError(null);
          s.emit(node.id, 'reset');
        }}
      >
        <fieldset disabled={node.props.disabled === true} style={{ border: 0, padding: 0, margin: 0 }}>
          <Slot node={node} name="children" />
        </fieldset>
        {submitting && node.props.cancelable === true ? (
          <Core.Button mt="xs" variant="default" size="xs" data-ui-form-cancel="" onClick={() => s.emit(node.id, 'cancel')}>
            {(node.props.cancelLabel as string | undefined) ?? 'Cancel'}
          </Core.Button>
        ) : null}
        {formError ? (
          <Core.Alert color="red" mt="sm" role="alert" data-ui-form-error="">
            {formError}
          </Core.Alert>
        ) : null}
      </form>
    </FormCtx.Provider>
  );
});

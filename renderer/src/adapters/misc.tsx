// Adapters of the misc family: ComboboxPopover (options popover on any target),
// OverflowList (items as child components, "+N" overflow popover), Input (bare
// input with sections and clear button), FocusTrap, Portal, Transition and
// ThemeScope (nested theme through a scoped MantineProvider). Value components
// follow the shared draft/commit model: the page owns the immediate change,
// Python the committed value; Python updates win.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore, type CSSProperties, type ReactNode } from 'react';
import * as Core from '@mantine/core';
import { registerAdapter, baseProps, eventProps, useSession, Slot, NodeView, type AdapterProps } from '../runtime/node';
import type { JSONValue, NodeState } from '../runtime/store';
import { contracts } from '../runtime/session';
import { findInRoot } from '../runtime/host';
import { buildTheme } from '../runtime/theme';
import { groupOptions } from './inputs';

type Obj = Record<string, unknown>;
const BOX = { display: 'inline-block' } as const;
// Same rule as Python's Portal.target / scoped class names: ids only, never selectors.
const SAFE_ID = /^[A-Za-z][A-Za-z0-9_-]{0,63}$/;

/** Draft/commit value of a value component whose adapter owns its React props. */
function useDraft(node: NodeState) {
  const s = useSession();
  const vp = contracts.get(node.type)?.value?.prop ?? 'value';
  const committed = (node.props[vp] ?? null) as JSONValue;
  const draft = s.store.drafts.get(node.id);
  const [local, setLocal] = useState<JSONValue>(draft ? draft.value : committed);
  useEffect(() => {
    // Python replaced the value (new vrev) or the draft was dropped: show it.
    if (!s.store.drafts.get(node.id)) setLocal(committed);
  }, [node.vrev, committed, s.store, node.id]);
  return { s, vp, local, setLocal };
}

/** Visible child nodes (subscribed, so visibility changes re-render the parent). */
function useVisibleKids(node: NodeState, slot = 'children'): string[] {
  const s = useSession();
  const ids = node.slots[slot] ?? [];
  const key = ids.join('|');
  const cache = useRef<string[]>([]);
  const sub = useCallback(
    (cb: () => void) => {
      const offs = ids.map((id) => s.store.subscribe(id, cb));
      return () => offs.forEach((o) => o());
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [s, key],
  );
  const get = () => {
    const next = ids.filter((id) => {
      const n = s.store.get(id);
      return !!n && n.props.visible !== false;
    });
    const prev = cache.current;
    if (next.length === prev.length && next.every((x, i) => x === prev[i])) return prev;
    cache.current = next;
    return next;
  };
  return useSyncExternalStore(sub, get);
}

// --------------------------------------------------------- ComboboxPopover
registerAdapter('combobox_popover', ({ node }: AdapterProps) => {
  const { s, local, setLocal } = useDraft(node);
  const p = node.props;
  const multiple = p.multiple === true;
  const value = multiple
    ? (Array.isArray(local) ? local.filter((v): v is string => typeof v === 'string') : [])
    : typeof local === 'string' ? local : null;
  const comboboxProps: Obj = {};
  if (p.dropdownWidth !== undefined) comboboxProps.width = p.dropdownWidth;
  if (p.position !== undefined) comboboxProps.position = p.position;
  const CP = Core.ComboboxPopover as unknown as ((props: Obj) => ReactNode) & { Target: (props: Obj) => ReactNode };
  return (
    <CP
      multiple={multiple}
      data={groupOptions(p.data ?? [])}
      value={value}
      onChange={(v: unknown) => {
        const next = (v === undefined ? null : v) as JSONValue;
        setLocal(next);
        s.edit(node.id, next, 'change', 0);
      }}
      searchable={p.searchable === true}
      nothingFoundMessage={p.nothingFoundMessage}
      withCheckIcon={p.withCheckIcon}
      checkIconPosition={p.checkIconPosition}
      allowDeselect={p.allowDeselect}
      maxDropdownHeight={p.maxDropdownHeight}
      limit={p.limit}
      comboboxProps={comboboxProps}
    >
      <CP.Target>
        <span
          data-ui-id={node.id}
          className={p.className as string | undefined}
          style={{ ...BOX, ...((p.style as CSSProperties | undefined) ?? {}) }}
          aria-label={p['aria-label'] as string | undefined}
        >
          <Slot node={node} name="target" />
        </span>
      </CP.Target>
    </CP>
  );
});

// ------------------------------------------------------------ OverflowList
function MoreItems({ ids }: { ids: string[] }) {
  return (
    <Core.Popover withArrow shadow="md" position="bottom">
      <Core.Popover.Target>
        <Core.Badge component="button" type="button" variant="light" color="gray" style={{ cursor: 'pointer' }} data-ui-overflow-count={ids.length}>
          +{ids.length}
        </Core.Badge>
      </Core.Popover.Target>
      <Core.Popover.Dropdown>
        <Core.Group gap={4} maw={360} data-ui-overflow-items="">
          {ids.map((id) => (
            <NodeView key={id} id={id} />
          ))}
        </Core.Group>
      </Core.Popover.Dropdown>
    </Core.Popover>
  );
}

registerAdapter('overflow_list', ({ node, contract }: AdapterProps) => {
  const data = useVisibleKids(node);
  const custom = (node.slots.overflow?.length ?? 0) > 0;
  const props = baseProps(node, contract, ['overflow']);
  const OL = Core.OverflowList as unknown as (props: Obj) => ReactNode;
  return (
    <OL
      {...props}
      data={data}
      getItemKey={(id: string) => id}
      renderItem={(id: string) => <NodeView key={id} id={id} />}
      renderOverflow={(hidden: string[]) => (
        <span data-ui-overflow={hidden.length} style={BOX}>
          {custom ? <Slot node={node} name="overflow" /> : <MoreItems ids={hidden} />}
        </span>
      )}
    />
  );
});

// ------------------------------------------------------------------- Input
registerAdapter('plain_input', ({ node, contract }: AdapterProps) => {
  const { s, vp, local, setLocal } = useDraft(node);
  const ref = useRef<HTMLInputElement | null>(null);
  useEffect(() => {
    s.store.refs.set(node.id, {
      focus: () => ref.current?.focus(),
      blur: () => ref.current?.blur(),
      select: () => ref.current?.select(),
      el: ref.current,
      reset: () => setLocal(s.store.get(node.id)?.props[vp] ?? null),
    });
    return () => {
      s.store.refs.delete(node.id);
    };
  }, [s.store, node.id, vp, setLocal]);
  const debounce = typeof node.props.debounce === 'number' ? node.props.debounce : 300;
  const props = baseProps(node, contract, [vp, 'debounce', 'clearable']);
  Object.assign(props, eventProps(s, node, contract, ['change', 'blur', 'focus', 'enter']));
  const text = typeof local === 'string' ? local : '';
  const set = (v: string, sync: string) => {
    setLocal(v);
    s.edit(node.id, v, sync, debounce);
  };
  const clear =
    node.props.clearable === true && text !== '' && !node.slots.right_section?.length && node.props.disabled !== true && node.props.readOnly !== true ? (
      <Core.Input.ClearButton
        aria-label="Clear"
        data-ui-clear=""
        onMouseDown={(e: { preventDefault: () => void }) => e.preventDefault()}
        onClick={() => {
          set('', 'change');
          ref.current?.focus();
        }}
      />
    ) : undefined;
  if (clear) props.rightSection = clear;
  return (
    <Core.Input
      {...props}
      ref={ref}
      value={text}
      onChange={(e: { currentTarget: { value: string } }) => set(e.currentTarget.value, 'debounce')}
      onBlur={() => {
        s.commitNow(node.id);
        if (node.events.has('blur')) s.emit(node.id, 'blur');
      }}
      onFocus={node.events.has('focus') ? () => s.emit(node.id, 'focus') : undefined}
      onKeyDown={(e: { key: string }) => {
        if (e.key === 'Enter') {
          s.commitNow(node.id);
          if (node.events.has('enter')) s.emit(node.id, 'enter');
        }
      }}
    />
  );
});

// --------------------------------------------------------------- FocusTrap
registerAdapter('focus_trap', ({ node, contract }: AdapterProps) => (
  <Core.FocusTrap active={node.props.active !== false}>
    <div {...baseProps(node, contract, ['active'])}>
      <Slot node={node} name="children" />
    </div>
  </Core.FocusTrap>
));

// ------------------------------------------------------------------ Portal
/** Find the target element by DOM id or component id inside the host root;
 * retried for a while when it renders later. */
function usePortalTarget(target: unknown): HTMLElement | null | undefined {
  const s = useSession();
  const valid = typeof target === 'string' && SAFE_ID.test(target);
  const [el, setEl] = useState<HTMLElement | null>(null);
  useLayoutEffect(() => {
    if (!valid) return;
    let frames = 0;
    let raf = 0;
    const find = () => {
      const t = target as string;
      const found = findInRoot(s.root(), t, true);
      if (found) setEl(found);
      else if (frames++ < 120) raf = requestAnimationFrame(find);
    };
    find();
    return () => cancelAnimationFrame(raf);
  }, [target, valid, s]);
  if (target === undefined || target === null) return undefined; // document body
  return valid ? el : null;
}

registerAdapter('portal', ({ node, contract }: AdapterProps) => {
  const target = usePortalTarget(node.props.target);
  if (target === null) return null; // target not (yet) in the page
  return (
    <Core.Portal key={target ? 'target' : 'body'} target={target}>
      <div {...baseProps(node, contract, ['target'])}>
        <Slot node={node} name="children" />
      </div>
    </Core.Portal>
  );
});

// -------------------------------------------------------------- Transition
registerAdapter('transition', ({ node, contract }: AdapterProps) => {
  const p = node.props;
  const props = baseProps(node, contract, ['mounted', 'transition', 'duration', 'exitDuration', 'enterDelay', 'exitDelay', 'timingFunction', 'keepMounted']);
  const T = Core.Transition as unknown as (props: Obj) => ReactNode;
  return (
    <T
      mounted={p.mounted === true}
      transition={p.transition ?? 'fade'}
      duration={p.duration}
      exitDuration={p.exitDuration}
      enterDelay={p.enterDelay}
      exitDelay={p.exitDelay}
      timingFunction={p.timingFunction}
      keepMounted={p.keepMounted === true}
    >
      {(styles: CSSProperties) => (
        <div {...props} style={{ ...((props.style as CSSProperties | undefined) ?? {}), ...styles }}>
          <Slot node={node} name="children" />
        </div>
      )}
    </T>
  );
});

// -------------------------------------------------------------- ThemeScope
// A nested MantineProvider whose CSS variables are scoped to a class on the
// wrapper: components inside resolve the nested theme (React context) and the
// scoped variables (CSS); the page provider and :root variables are untouched.
registerAdapter('theme_scope', ({ node, contract }: AdapterProps) => {
  const ref = useRef<HTMLDivElement | null>(null);
  const outer = Core.useComputedColorScheme('light');
  const t = (node.props.theme ?? {}) as Obj;
  const scheme = t.colorScheme === 'light' || t.colorScheme === 'dark' ? t.colorScheme : outer;
  const cls = `ui-theme-scope-${node.id.replace(/[^A-Za-z0-9_-]/g, '')}`;
  const props = baseProps(node, contract, ['theme']);
  const className = [cls, props.className].filter(Boolean).join(' ');
  return (
    <div {...props} ref={ref} className={className} data-mantine-color-scheme={scheme}>
      <Core.MantineProvider
        theme={buildTheme(t as never)}
        cssVariablesSelector={`.${cls}`}
        getRootElement={() => ref.current ?? undefined}
        withGlobalClasses={false}
        deduplicateCssVariables={false}
        forceColorScheme={scheme}
      >
        <Slot node={node} name="children" />
      </Core.MantineProvider>
    </div>
  );
});

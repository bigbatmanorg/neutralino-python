// Navigation, overlay and feedback components that need more than the generic
// adapters: value containers (Tabs, Pagination, NavLink), floating panels with
// a target slot (Popover, Menu, Tooltip, HoverCard), compound parts that
// Mantine inspects as direct children (Stepper, Tour), Tree with lazy loading,
// and a few small special cases. All state commits follow the same model as
// the input adapters: the page owns the immediate change, Python the value.
import { useCallback, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ComponentType, type ReactNode } from 'react';
import * as Core from '@mantine/core';
import { useTree, type TreeNodeData } from '@mantine/core';
import {
  registerAdapter,
  baseProps,
  eventProps,
  extract,
  textChild,
  slotElement,
  useSession,
  NodeView,
  Slot,
  type AdapterProps,
} from '../runtime/node';
import type { JSONValue, NodeState } from '../runtime/store';
import type { RenderHost } from '../runtime/host';
import { mantine } from './basic';

type Rec = Record<string, unknown>;
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const C_ = Core as unknown as Record<string, any>;

/** True when ``node`` sits below a node of one of ``types`` (compound parts need their parent's context). */
function inside(s: RenderHost, node: NodeState, types: string[]): boolean {
  let p = node.parent;
  while (p) {
    const n = s.store.get(p);
    if (!n) return false;
    if (types.includes(n.type)) return true;
    p = n.parent;
  }
  return false;
}

/** Register an adapter; compound parts used outside their parent render nothing (and warn). */
function reg(kind: string, Inner: ComponentType<AdapterProps>) {
  registerAdapter(kind, (p: AdapterProps) => {
    const s = useSession();
    const parents = p.contract?.renderer.parent as string[] | undefined;
    if (parents && !inside(s, p.node, parents)) {
      console.warn(`[neutralino-ui] ${p.node.type} must be used inside ${parents.join(' / ')}`);
      return null;
    }
    return <Inner {...p} />;
  });
}

const hasKids = (node: NodeState, slot = 'children') => (node.slots[slot]?.length ?? 0) > 0;

function useNodes(ids: string[]): NodeState[] {
  const s = useSession();
  const cache = useRef<NodeState[]>([]);
  const key = ids.join('|');
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const sub = useCallback((cb: () => void) => {
    const offs = ids.map((id) => s.store.subscribe(id, cb));
    return () => offs.forEach((o) => o());
  }, [s, key]);
  const get = () => {
    const next = ids.map((id) => s.store.get(id)).filter((n): n is NodeState => !!n);
    const prev = cache.current;
    if (next.length === prev.length && next.every((n, i) => n === prev[i])) return prev;
    cache.current = next;
    return next;
  };
  return useSyncExternalStore(sub, get);
}

// ----------------------------------------------------------------- mantinex
// Like `mantine`, plus: text AND children together, parent checks.
reg('mantinex', ({ node, contract }) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const compose = (contract?.renderer.compose as [string | null, string][] | undefined) ?? [];
  const props = { ...baseProps(node, contract, compose.map(([, sl]) => sl)), ...eventProps(s, node, contract) };
  let kids: ReactNode;
  if (compose.length) {
    kids = compose.map(([w, sl]) => {
      const inner = <Slot key={sl} node={node} name={sl} />;
      if (!w) return inner;
      if (!hasKids(node, sl)) return null;
      const W = mantine(w);
      return <W key={sl}>{inner}</W>;
    });
  } else if (contract?.children && hasKids(node)) kids = <Slot node={node} name="children" />;
  else kids = textChild(node, contract);
  return <C {...props}>{kids}</C>;
});

// -------------------------------------------------------------------- value
// Components whose value is committed from the page (Tabs, Pagination, NavLink,
// menu checkbox/radio): same draft/commit model as the input adapter.
reg('value', ({ node, contract }) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const vp = contract?.value?.prop ?? 'value';
  const valueKey = (contract?.renderer.react_value as string | undefined) ?? vp;
  const changeKey = (contract?.renderer.react_change as string | undefined) ?? 'onChange';
  const dflt = contract?.renderer.default as JSONValue | undefined;
  const committed = node.props[vp] ?? null;
  const draft = s.store.drafts.get(node.id);
  const [local, setLocal] = useState<JSONValue>(draft ? draft.value : committed);
  useEffect(() => {
    if (!s.store.drafts.get(node.id)) setLocal(committed);
  }, [node.vrev, committed, s.store, node.id]);
  const props = baseProps(node, contract, [vp]);
  Object.assign(props, eventProps(s, node, contract, [contract?.value?.event ?? 'change']));
  const onChange = (...args: unknown[]) => {
    const v = extract(contract?.renderer.extract as string | undefined, args);
    setLocal(v);
    s.edit(node.id, v, 'change', 0);
  };
  const shown = local === null && dflt !== undefined ? dflt : local;
  const kids = contract?.children && hasKids(node) ? <Slot node={node} name="children" /> : textChild(node, contract);
  return (
    <C {...props} {...{ [valueKey]: shown, [changeKey]: onChange }}>
      {kids}
    </C>
  );
});

// ----------------------------------------------------------------- floating
const BOX = { display: 'inline-block' } as const;

function target(node: NodeState, slot: 'target' | 'children', onClick?: () => void) {
  return (
    <span data-ui-id={node.id} style={BOX} onClick={onClick}>
      <Slot node={node} name={slot} />
    </span>
  );
}

reg('floating', ({ node, contract }) => {
  const s = useSession();
  const name = contract?.renderer.component as string;
  const C = mantine(name);
  const controlled = contract?.events.open !== undefined && node.type !== 'HoverCard';
  const skip = controlled ? ['opened', 'target'] : ['target'];
  const props = baseProps(node, contract, skip);
  Object.assign(props, eventProps(s, node, contract, controlled ? ['open', 'close'] : []));
  const opened = node.props.opened === true;
  const onChange = (o: boolean) => {
    if (o === (node.props.opened === true)) return;
    s.store.commitLocal(node.id, 'opened', o, true);
    s.emit(node.id, o ? 'open' : 'close');
  };
  // Escape closes even when focus is still on the page (opened from Python).
  const escape = controlled && opened && node.props.closeOnEscape !== false;
  useEffect(() => {
    if (!escape) return;
    // On the host root (the document in a runtime window): a Designer canvas
    // does not react to keys typed elsewhere in the workbench.
    const r = s.root();
    const h = (e: Event) => {
      if ((e as KeyboardEvent).key === 'Escape') onChange(false);
    };
    r.addEventListener('keydown', h);
    return () => r.removeEventListener('keydown', h);
  });
  if (name === 'Tooltip' || name === 'TooltipFloating')
    return <C {...props}>{target(node, 'children')}</C>;
  const T = C_[`${name}Target`] ?? C_[name].Target;
  const D = C_[`${name}Dropdown`] ?? C_[name].Dropdown;
  const first = node.slots.target?.[0];
  const ctx = first ? s.store.get(first)?.type === 'MenuContextMenu' : false;
  const extra = controlled ? { opened, onChange } : {};
  return (
    <C {...props} {...extra}>
      {ctx ? <Slot node={node} name="target" /> : <T>{target(node, 'target', name === 'Popover' ? () => onChange(!opened) : undefined)}</T>}
      <D>
        <Slot node={node} name="children" />
      </D>
    </C>
  );
});

// --------------------------------------------------------------------- menu
reg('menuitem', ({ node, contract }) => {
  const s = useSession();
  const t = (node.props.itemType as string | undefined) ?? 'item';
  const label = node.props.label as string | undefined;
  if (t === 'divider') return <Core.Menu.Divider data-ui-id={node.id} />;
  if (t === 'label') return <Core.Menu.Label data-ui-id={node.id}>{label}</Core.Menu.Label>;
  const props = { ...baseProps(node, contract, ['itemType', 'label']), ...eventProps(s, node, contract) };
  return <Core.Menu.Item {...props}>{label}</Core.Menu.Item>;
});

reg('menusub', ({ node, contract }) => {
  const props = baseProps(node, contract, ['label', 'color', 'left_section', 'right_section', 'leftSection', 'rightSection']);
  delete props['data-ui-id'];
  return (
    <Core.Menu.Sub {...props}>
      <Core.Menu.Sub.Target>
        <Core.Menu.Sub.Item
          data-ui-id={node.id}
          color={node.props.color as string | undefined}
          leftSection={slotElement(node, 'left_section')}
          rightSection={slotElement(node, 'right_section')}
        >
          {node.props.label as string | undefined}
        </Core.Menu.Sub.Item>
      </Core.Menu.Sub.Target>
      <Core.Menu.Sub.Dropdown>
        <Slot node={node} name="children" />
      </Core.Menu.Sub.Dropdown>
    </Core.Menu.Sub>
  );
});

reg('menucontext', ({ node, contract }) => {
  const props = baseProps(node, contract, []);
  delete props['data-ui-id'];
  return (
    <Core.Menu.ContextMenu {...props}>
      <div data-ui-id={node.id}>
        <Slot node={node} name="children" />
      </div>
    </Core.Menu.ContextMenu>
  );
});

reg('menubarmenu', ({ node, contract }) => {
  const props = baseProps(node, contract, ['label']);
  delete props['data-ui-id'];
  return (
    <Core.Menubar.Menu {...props}>
      <Core.Menubar.Target>
        <Core.Button data-ui-id={node.id} variant="subtle" color="gray" size="compact-sm" disabled={node.props.disabled === true}>
          {node.props.label as string | undefined}
        </Core.Button>
      </Core.Menubar.Target>
      <Core.Menubar.Dropdown>
        <Slot node={node} name="children" />
      </Core.Menubar.Dropdown>
    </Core.Menubar.Menu>
  );
});

// ------------------------------------------------------------------ stepper
registerAdapter('stepper', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const steps = useNodes(node.slots.children ?? []);
  const props = { ...baseProps(node, contract, ['completed']), ...eventProps(s, node, contract) };
  return (
    <Core.Stepper {...(props as Rec)} active={(node.props.active as number | undefined) ?? 0}>
      {steps.map((st) => (
        <Core.Stepper.Step
          key={st.id}
          data-ui-id={st.id}
          label={st.props.label as string | undefined}
          description={st.props.description as string | undefined}
          loading={st.props.loading === true}
          allowStepSelect={st.props.allowStepSelect as boolean | undefined}
          color={st.props.color as string | undefined}
          icon={slotElement(st, 'icon')}
          completedIcon={slotElement(st, 'completed_icon')}
          progressIcon={slotElement(st, 'progress_icon')}
        >
          <Slot node={st} name="children" />
        </Core.Stepper.Step>
      ))}
      {hasKids(node, 'completed') ? (
        <Core.Stepper.Completed>
          <Slot node={node} name="completed" />
        </Core.Stepper.Completed>
      ) : null}
    </Core.Stepper>
  );
});

// --------------------------------------------------------------------- tour
reg('tour', ({ node, contract }) => {
  const s = useSession();
  const steps = useNodes(node.slots.children ?? []);
  if (node.type === 'TourStep') return null;
  const stepCommitted = typeof node.props.step === 'number' ? node.props.step : 0;
  const draft = s.store.drafts.get(node.id);
  const [step, setStep] = useState<number>(draft ? (draft.value as number) : stepCommitted);
  useEffect(() => {
    if (!s.store.drafts.get(node.id)) setStep(stepCommitted);
  }, [node.vrev, stepCommitted, s.store, node.id]);
  const props = baseProps(node, contract, ['opened', 'step']);
  Object.assign(props, eventProps(s, node, contract, ['close', 'change']));
  delete props['data-ui-id'];
  return (
    <Core.Tour
      {...(props as Rec)}
      active={node.props.opened === true}
      step={step}
      onStepChange={(n: number) => {
        setStep(n);
        s.edit(node.id, n, 'change', 0);
      }}
      onClose={() => {
        s.store.commitLocal(node.id, 'opened', false, true);
        s.emit(node.id, 'close');
      }}
    >
      {steps.map((st) => (
        <Core.Tour.Step
          key={st.id}
          target={st.props.target as string | undefined}
          title={st.props.title as string | undefined}
          position={st.props.position as never}
          withOverlay={st.props.withOverlay as boolean | undefined}
          spotlightPadding={st.props.spotlightPadding as number | undefined}
        >
          <Slot node={st} name="children" />
        </Core.Tour.Step>
      ))}
    </Core.Tour>
  );
});

// --------------------------------------------------------------------- tree
type WireTree = { value: string; label?: string; children?: WireTree[]; has_children?: boolean; hasChildren?: boolean };
function toTreeData(data: unknown): TreeNodeData[] {
  if (!Array.isArray(data)) return [];
  return (data as WireTree[]).map((n) => ({
    value: String(n.value),
    label: n.label ?? String(n.value),
    ...(n.children ? { children: toTreeData(n.children) } : {}),
    ...(n.has_children || n.hasChildren ? { hasChildren: true } : {}),
  }));
}
const expandedMap = (vals: unknown) => Object.fromEntries(((vals as string[] | undefined) ?? []).map((v) => [v, true]));
const same = (a: string[], b: string[]) => a.length === b.length && a.every((x, i) => x === b[i]);

registerAdapter('tree', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const data = useMemo(() => toTreeData(node.props.data), [node.props.data]);
  const vp = 'selected';
  const committed = (node.props[vp] as string[] | undefined) ?? [];
  const draft = s.store.drafts.get(node.id);
  const [selected, setSelected] = useState<string[]>(draft ? (draft.value as string[]) : committed);
  useEffect(() => {
    if (!s.store.drafts.get(node.id)) setSelected(committed);
  }, [node.vrev, committed, s.store, node.id]);
  const expandedProp = node.props.expanded;
  const [expanded, setExpanded] = useState<Record<string, boolean>>(expandedMap(expandedProp));
  const lastExpanded = useRef<string>(Object.keys(expandedMap(expandedProp)).sort().join('\u0000'));
  useEffect(() => {
    lastExpanded.current = Object.keys(expandedMap(expandedProp)).sort().join('\u0000');
    setExpanded(expandedMap(expandedProp));
  }, [expandedProp]);
  const checkedProp = (node.props.checked as string[] | undefined) ?? [];
  const [checked, setChecked] = useState<string[]>(checkedProp);
  useEffect(() => setChecked(checkedProp), [node.props.checked]); // eslint-disable-line react-hooks/exhaustive-deps
  const waiters = useRef<(() => void)[]>([]);
  useEffect(() => {
    const w = waiters.current;
    waiters.current = [];
    w.forEach((f) => f());
  }, [node.props.data]);
  const tree = useTree({
    multiple: node.props.multiple === true,
    checkStrictly: node.props.checkStrictly === true,
    expandedState: expanded,
    onExpandedStateChange: (st) => {
      setExpanded(st);
      const open = Object.keys(st).filter((k) => st[k]);
      const key = [...open].sort().join('\u0000');
      if (key === lastExpanded.current) return;
      lastExpanded.current = key;
      if (node.events.has('expand')) s.emit(node.id, 'expand', { value: open });
    },
    selectedState: selected,
    onSelectedStateChange: (v) => {
      if (same(v, selected)) return;
      setSelected(v);
      s.edit(node.id, v, 'change', 0);
    },
    checkedState: checked,
    onCheckedStateChange: (v) => {
      setChecked(v);
      if (node.events.has('check')) s.emit(node.id, 'check', { value: v });
    },
    onLoadChildren: (value) =>
      new Promise<void>((resolve) => {
        if (!node.events.has('load_children')) return resolve();
        waiters.current.push(resolve);
        s.emit(node.id, 'load_children', { value });
        setTimeout(resolve, 15000); // never leave the node spinning forever
      }),
  });
  const props = baseProps(node, contract, ['data', 'selected', 'expanded', 'checked', 'multiple', 'checkStrictly', 'withCheckboxes']);
  const withBoxes = node.props.withCheckboxes === true;
  return (
    <Core.Tree
      {...(props as Rec)}
      data={data}
      tree={tree}
      renderNode={
        withBoxes
          ? ({ node: n, expanded: ex, hasChildren, elementProps, tree: t }) => (
              <Core.Group gap={6} wrap="nowrap" {...elementProps}>
                <Core.Checkbox.Indicator
                  size="xs"
                  checked={t.isNodeChecked(n.value)}
                  indeterminate={t.isNodeIndeterminate(n.value)}
                  onClick={() => (t.isNodeChecked(n.value) ? t.uncheckNode(n.value) : t.checkNode(n.value))}
                />
                <span>
                  {hasChildren ? (ex ? '▾ ' : '▸ ') : ''}
                  {n.label}
                </span>
              </Core.Group>
            )
          : undefined
      }
    />
  );
});

// -------------------------------------------------------------- breadcrumbs
registerAdapter('breadcrumbs', ({ node, contract }: AdapterProps) => (
  <Core.Breadcrumbs {...(baseProps(node, contract) as Rec)}>
    {(node.slots.children ?? []).map((id) => (
      <NodeView key={id} id={id} />
    ))}
  </Core.Breadcrumbs>
));

// ------------------------------------------------------------------ overlays
registerAdapter('loadingoverlay', ({ node, contract }: AdapterProps) => (
  <Core.LoadingOverlay {...(baseProps(node, contract) as Rec)} visible />
));

registerAdapter('floatingwindow', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const props = { ...baseProps(node, contract, ['resizable']), ...eventProps(s, node, contract) };
  return (
    <Core.FloatingWindow {...(props as Rec)}>
      <Slot node={node} name="children" />
      {node.props.resizable === true ? <Core.FloatingWindow.ResizeHandle /> : null}
    </Core.FloatingWindow>
  );
});

// ----------------------------------------------------------------- progress
type Section = { value: number; color?: string; label?: string; tooltip?: string; striped?: boolean; animated?: boolean };
registerAdapter('progress', ({ node, contract }: AdapterProps) => {
  const sections = node.props.sections as Section[] | undefined;
  if (!Array.isArray(sections)) {
    const C = mantine('Progress');
    return <C {...baseProps(node, contract, ['sections'])} />;
  }
  const props = baseProps(node, contract, ['sections', 'value', 'striped', 'animated', 'color']);
  return (
    <Core.Progress.Root {...(props as Rec)}>
      {sections.map((sec, i) => {
        const el = (
          <Core.Progress.Section key={i} value={sec.value} color={sec.color} striped={sec.striped} animated={sec.animated}>
            {sec.label ? <Core.Progress.Label>{sec.label}</Core.Progress.Label> : null}
          </Core.Progress.Section>
        );
        return sec.tooltip ? (
          <Core.Tooltip key={i} label={sec.tooltip}>
            {el}
          </Core.Tooltip>
        ) : (
          el
        );
      })}
    </Core.Progress.Root>
  );
});
registerAdapter('part', () => null); // rendered by the parent adapter (Stepper, Tour)

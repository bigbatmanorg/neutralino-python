// Adapters for layout and data-display components that need more than the generic
// `mantine` adapter: text + children, compound parts, controlled values, safe links.
import { useCallback, useRef, useSyncExternalStore, useEffect, useState, type ComponentType, type ReactNode } from 'react';
import * as Core from '@mantine/core';
import { registerAdapter, baseProps, eventProps, textChild, useSession, Slot, NodeView, type AdapterProps } from '../runtime/node';
import type { JSONValue, NodeState } from '../runtime/store';
import { contracts } from '../runtime/session';
import { NamedIcon } from '../runtime/icons';
import { mantine } from './basic';

type Any = Record<string, unknown>;

/** Subscribe to several nodes at once (parents that build Mantine compound children themselves). */
function useNodes(ids: string[]): NodeState[] {
  const s = useSession();
  const cache = useRef<NodeState[]>([]);
  const key = ids.join('|');
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const subscribe = useCallback(
    (cb: () => void) => {
      const offs = ids.map((id) => s.store.subscribe(id, cb));
      return () => offs.forEach((o) => o());
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [s, key],
  );
  const get = () => {
    const next = ids.map((id) => s.store.get(id)).filter((n): n is NodeState => !!n && n.props.visible !== false);
    const prev = cache.current;
    if (next.length === prev.length && next.every((n, i) => n === prev[i])) return prev;
    cache.current = next;
    return next;
  };
  return useSyncExternalStore(subscribe, get);
}

/** The draft/commit model of value components for adapters that own their React props. */
function useValue(node: NodeState, sync: 'change' | 'debounce', debounce = 0) {
  const s = useSession();
  const contract = contracts.get(node.type);
  const vp = contract?.value?.prop ?? 'value';
  const committed = (node.props[vp] ?? null) as JSONValue;
  const draft = s.store.drafts.get(node.id);
  const [local, setLocal] = useState<JSONValue>(draft ? draft.value : committed);
  useEffect(() => {
    // Python replaced the value (new vrev) or the draft was dropped: show it.
    if (!s.store.drafts.get(node.id)) setLocal(committed);
  }, [node.vrev, committed, s.store, node.id]);
  const set = (v: JSONValue) => {
    setLocal(v);
    s.edit(node.id, v, sync, debounce);
  };
  return [local, set] as const;
}

// Compound parts need their Mantine parent context. Used under the right parent they
// render as-is; used elsewhere they get a minimal parent so they never crash the page.
const STANDALONE: Record<string, { needs: string[]; wrap: (k: ReactNode) => ReactNode }> = {
  CardSection: { needs: ['Card'], wrap: (k) => <Core.Card>{k}</Core.Card> },
  GridColumn: { needs: ['Grid'], wrap: (k) => <Core.Grid>{k}</Core.Grid> },
  ToolbarGroup: { needs: ['Toolbar'], wrap: (k) => <Core.Toolbar>{k}</Core.Toolbar> },
  ToolbarDivider: { needs: ['Toolbar'], wrap: (k) => <Core.Toolbar>{k}</Core.Toolbar> },
  ToolbarToggle: { needs: ['Toolbar'], wrap: (k) => <Core.Toolbar>{k}</Core.Toolbar> },
  ToolbarToggleGroup: { needs: ['Toolbar'], wrap: (k) => <Core.Toolbar>{k}</Core.Toolbar> },
  ToolbarToggleItem: {
    needs: ['ToolbarToggleGroup'],
    wrap: (k) => (
      <Core.Toolbar>
        <Core.ToolbarToggleGroup type="single">{k}</Core.ToolbarToggleGroup>
      </Core.Toolbar>
    ),
  },
  ListItem: { needs: ['List'], wrap: (k) => <Core.List>{k}</Core.List> },
  AccordionItem: { needs: ['Accordion'], wrap: (k) => <Core.Accordion>{k}</Core.Accordion> },
  DataListItem: { needs: ['DataList'], wrap: (k) => <Core.DataList>{k}</Core.DataList> },
};

function useWithParent(node: NodeState, kid: ReactNode): ReactNode {
  const s = useSession();
  const sa = STANDALONE[node.type];
  if (!sa) return kid;
  for (let p = node.parent; p; ) {
    const n = s.store.get(p);
    if (!n) break;
    if (sa.needs.includes(n.type)) return kid;
    p = n.parent;
  }
  return sa.wrap(kid);
}

// ------------------------------------------------------------------ generic
// Mantine component with the contract's text prop and/or children and compound parts
// (a wrapper is only rendered when its slot has content).
registerAdapter('display', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const C = mantine(contract?.renderer.component);
  const compose = (contract?.renderer.compose as [string | null, string][] | undefined) ?? [];
  const props = { ...baseProps(node, contract, compose.map(([, sl]) => sl)), ...eventProps(s, node, contract) };
  const kids: ReactNode[] = [];
  if (compose.length) {
    for (const [w, sl] of compose) {
      if (sl !== 'children' && !node.slots[sl]?.length) continue;
      const inner = <Slot key={sl} node={node} name={sl} />;
      const W = w ? mantine(w) : null;
      kids.push(W ? <W key={sl}>{inner}</W> : inner);
    }
  } else {
    const t = textChild(node, contract) ?? (contract?.renderer.text_default as string | undefined);
    if (t !== undefined) kids.push(t);
    if (contract?.children) kids.push(<Slot key="children" node={node} name="children" />);
  }
  return useWithParent(node, <C {...props}>{kids.length === 0 ? undefined : kids.length === 1 ? kids[0] : kids}</C>);
});

// ------------------------------------------------------------------ links
const SAFE_HREF = /^(https?:\/\/|mailto:|#)/i;

function openExternal(url: string) {
  const n = (window as unknown as { Neutralino?: { os?: { open?: (u: string) => Promise<unknown> } } }).Neutralino;
  // Never navigate the app window away: open in the system browser or not at all.
  void n?.os?.open?.(url)?.catch(() => undefined);
}

registerAdapter('anchor', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const raw = typeof node.props.href === 'string' ? node.props.href.trim() : '';
  const safe = raw !== '' && SAFE_HREF.test(raw);
  const external = safe && !raw.startsWith('#');
  const props = baseProps(node, contract, ['href', 'target']);
  return (
    <Core.Anchor
      {...props}
      href={safe ? raw : undefined}
      target={external ? ((node.props.target as string | undefined) ?? '_blank') : undefined}
      rel={external ? 'noopener noreferrer' : undefined}
      data-ui-blocked={raw !== '' && !safe ? '' : undefined}
      onClick={(e: { preventDefault(): void }) => {
        if (external) {
          e.preventDefault();
          openExternal(raw);
        }
        if (node.events.has('click')) s.emit(node.id, 'click');
      }}
    >
      {textChild(node, contract)}
    </Core.Anchor>
  );
});

// ------------------------------------------------------------------ icons
registerAdapter('icon', ({ node }: AdapterProps) => {
  const p = node.props as Any;
  return (
    <NamedIcon
      id={node.id}
      name={String(p.name ?? '')}
      size={(p.size as number | string | undefined) ?? 20}
      color={p.color as string | undefined}
      stroke={p.stroke as number | undefined}
      label={p['aria-label'] as string | undefined}
    />
  );
});

// ------------------------------------------------------------------ app shell
registerAdapter('appshell', ({ node, contract }: AdapterProps) => {
  const p = node.props as Any;
  const has = (n: string) => !!node.slots[n]?.length;
  const num = (v: unknown, d: number) => (typeof v === 'number' || typeof v === 'string' ? v : d);
  const collapsed = (v: unknown) => ({ mobile: v === true, desktop: v === true });
  const config: Any = {};
  if (has('header')) config.header = { height: num(p.headerHeight, 60) };
  if (has('footer')) config.footer = { height: num(p.footerHeight, 40) };
  if (has('navbar'))
    config.navbar = { width: num(p.navbarWidth, 240), breakpoint: (p.navbarBreakpoint as string) ?? 'sm', collapsed: collapsed(p.navbarCollapsed) };
  if (has('aside'))
    config.aside = { width: num(p.asideWidth, 240), breakpoint: (p.asideBreakpoint as string) ?? 'md', collapsed: collapsed(p.asideCollapsed) };
  const skip = ['headerHeight', 'footerHeight', 'navbarWidth', 'navbarBreakpoint', 'navbarCollapsed', 'asideWidth', 'asideBreakpoint', 'asideCollapsed', 'header', 'navbar', 'aside', 'footer', 'main'];
  const A = Core.AppShell;
  return (
    <A {...baseProps(node, contract, skip)} {...config}>
      {has('header') && (
        <A.Header>
          <Slot node={node} name="header" />
        </A.Header>
      )}
      {has('navbar') && (
        <A.Navbar>
          <Slot node={node} name="navbar" />
        </A.Navbar>
      )}
      <A.Main>
        <Slot node={node} name="children" />
        <Slot node={node} name="main" />
      </A.Main>
      {has('aside') && (
        <A.Aside>
          <Slot node={node} name="aside" />
        </A.Aside>
      )}
      {has('footer') && (
        <A.Footer>
          <Slot node={node} name="footer" />
        </A.Footer>
      )}
    </A>
  );
});

// Card: sections are rendered here so they get the first/last/orientation markers
// Mantine's Card would otherwise add by cloning its direct children.
registerAdapter('card', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const kids = useNodes(node.slots.children ?? []);
  const orientation = (node.props.orientation as string | undefined) ?? 'vertical';
  const sectionContract = contracts.get('CardSection');
  return (
    <Core.Card {...baseProps(node, contract)} {...eventProps(s, node, contract)}>
      {kids.map((n, i) =>
        n.type === 'CardSection' ? (
          <Core.Card.Section
            key={n.id}
            {...baseProps(n, sectionContract)}
            data-orientation={orientation}
            data-first-section={i === 0 || undefined}
            data-last-section={i === kids.length - 1 || undefined}
          >
            <Slot node={n} name="children" />
          </Core.Card.Section>
        ) : (
          <NodeView key={n.id} id={n.id} />
        ),
      )}
    </Core.Card>
  );
});

registerAdapter('scrollarea', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const C = (node.props.autosize ? Core.ScrollArea.Autosize : Core.ScrollArea) as ComponentType<Any>;
  return (
    <C {...baseProps(node, contract, ['autosize'])} {...eventProps(s, node, contract)}>
      <Slot node={node} name="children" />
    </C>
  );
});

// ------------------------------------------------------------------ splitter
registerAdapter('splitter', ({ node, contract }: AdapterProps) => {
  const s = useSession();
  const panes = useNodes(node.slots.children ?? []).filter((n) => n.type === 'SplitterPane');
  const [sizes, setSizes] = useValue(node, 'debounce', 120);
  return (
    <Core.Splitter
      {...(baseProps(node, contract, ['sizes']) as Any)}
      sizes={Array.isArray(sizes) ? (sizes as never) : undefined}
      onSizeChange={(v: unknown) => setSizes(v as JSONValue)}
      onResizeEnd={() => s.commitNow(node.id)}
    >
      {panes.map((n) => (
        <Core.SplitterPane
          key={n.id}
          data-ui-id={n.id}
          defaultSize={(n.props.size as never) ?? (`${100 / panes.length}%` as never)}
          min={n.props.min as never}
          max={n.props.max as never}
          collapsible={n.props.collapsible === true}
          collapseThreshold={n.props.collapseThreshold as never}
        >
          <Slot node={n} name="children" />
        </Core.SplitterPane>
      ))}
    </Core.Splitter>
  );
});
// Panes and timeline items are rendered by their parent.
registerAdapter('splitter_pane', () => null);
registerAdapter('timeline_item', () => null);

registerAdapter('timeline', ({ node, contract }: AdapterProps) => {
  const items = useNodes(node.slots.children ?? []).filter((n) => n.type === 'TimelineItem');
  const ic = contracts.get('TimelineItem');
  return (
    <Core.Timeline {...baseProps(node, contract)}>
      {items.map((n) => (
        <Core.Timeline.Item key={n.id} {...baseProps(n, ic)}>
          <Slot node={n} name="children" />
        </Core.Timeline.Item>
      ))}
    </Core.Timeline>
  );
});

// ------------------------------------------------------------------ controlled values
// Accordion (value), Spoiler (expanded), ToolbarToggleGroup (value): Python owns the
// value; the user's change is applied at once and committed through the draft model.
registerAdapter('controlled', ({ node, contract }: AdapterProps) => {
  const C = mantine(contract?.renderer.component);
  const r = (contract?.renderer ?? {}) as Any;
  const vp = contract?.value?.prop ?? 'value';
  const [value, set] = useValue(node, 'change');
  const multi = node.props.multiple === true || node.props.type === 'multiple';
  let v: unknown = value;
  if (r.value_default !== undefined) v = value ?? r.value_default;
  else if (multi) v = Array.isArray(value) ? value : value === null ? [] : [value];
  else v = Array.isArray(value) ? (value[0] ?? null) : value;
  const key = (r.react_value as string) ?? vp;
  const change = (r.react_change as string) ?? 'onChange';
  return useWithParent(
    node,
    <C {...(r.defaults as Any)} {...baseProps(node, contract, [vp])} {...{ [key]: v, [change]: (x: JSONValue) => set(x) }}>
      <Slot node={node} name="children" />
    </C>,
  );
});

// ------------------------------------------------------------------ parts with props
registerAdapter('accordion_item', ({ node, contract }: AdapterProps) => {
  const p = node.props as Any;
  const A = Core.Accordion;
  return useWithParent(
    node,
    <A.Item {...baseProps(node, contract, ['label', 'icon', 'disabled'])} value={String(p.value ?? node.id)}>
      <A.Control icon={typeof p.icon === 'string' ? <NamedIcon name={p.icon} /> : undefined} disabled={p.disabled === true}>
        {p.label as string | undefined}
      </A.Control>
      <A.Panel>
        <Slot node={node} name="children" />
      </A.Panel>
    </A.Item>,
  );
});

registerAdapter('datalist_item', ({ node, contract }: AdapterProps) =>
  useWithParent(
    node,
    <Core.DataListItem {...baseProps(node, contract, ['label'])}>
      <Core.DataListItemLabel>{node.props.label as string | undefined}</Core.DataListItemLabel>
      <Core.DataListItemValue>
        <Slot node={node} name="children" />
      </Core.DataListItemValue>
    </Core.DataListItem>,
  ),
);

// ------------------------------------------------------------------ static table
const cellOf = (v: unknown): ReactNode =>
  v === null || v === undefined ? '' : typeof v === 'string' || typeof v === 'number' ? v : typeof v === 'boolean' ? String(v) : JSON.stringify(v);

registerAdapter('table', ({ node, contract }: AdapterProps) => {
  const d = (node.props.data ?? {}) as { head?: unknown[]; body?: unknown[][]; foot?: unknown[]; caption?: unknown };
  const data = {
    head: Array.isArray(d.head) ? d.head.map(cellOf) : undefined,
    body: Array.isArray(d.body) ? d.body.map((row) => (Array.isArray(row) ? row.map(cellOf) : [cellOf(row)])) : undefined,
    foot: Array.isArray(d.foot) ? d.foot.map(cellOf) : undefined,
    caption: d.caption === undefined ? undefined : String(d.caption),
  };
  const table = <Core.Table {...(baseProps(node, contract, ['data', 'scrollMinWidth']) as Any)} data={data} />;
  const min = node.props.scrollMinWidth;
  return typeof min === 'number' && min > 0 ? <Core.Table.ScrollContainer minWidth={min}>{table}</Core.Table.ScrollContainer> : table;
});

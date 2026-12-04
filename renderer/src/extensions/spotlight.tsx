// Spotlight (@mantine/spotlight). Lazy chunk. One store per instance.
// 'opened' is owned by Python (open/close commands are prop changes); the
// shortcut, Escape and action triggers change it in the page and report
// 'open'/'close'. The query is a committed value (debounced). Actions are
// plain data; a trigger sends 'action' with the action id.
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Kbd } from '@mantine/core';
import { Spotlight, createSpotlight, type SpotlightActionData, type SpotlightActionGroupData } from '@mantine/spotlight';

type SpotlightActions = SpotlightActionData | SpotlightActionGroupData;
import '@mantine/spotlight/styles.css';
import { baseProps, useSession, type AdapterProps } from '../runtime/node';
import { NamedIcon } from '../runtime/icons';

interface Action {
  id: string;
  label: string;
  description?: string;
  group?: string;
  keywords?: string[];
  icon?: string;
  disabled?: boolean;
  hotkey?: string;
}

const OWN = ['opened', 'actions', 'query', 'filter', 'shortcut', 'nothingFound', 'searchPlaceholder', 'debounce'];

export default function SpotlightAdapter({ node, contract }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const [store, ctl] = useMemo(() => createSpotlight(), []);
  const nodeRef = useRef(node);
  nodeRef.current = node;

  // Python -> page: opened.
  useEffect(() => {
    const open = store.getState().opened;
    if (p.opened === true && !open) ctl.open();
    else if (p.opened !== true && open) ctl.close();
  }, [p.opened, store, ctl]);

  // Query: draft in the page, committed debounced; a Python value replaces it.
  const committed = typeof p.query === 'string' ? p.query : '';
  const [query, setQuery] = useState(committed);
  useEffect(() => {
    if (!s.store.drafts.get(id)) setQuery(committed);
  }, [node.vrev, committed, s.store, id]);

  const actions = useMemo<SpotlightActions[]>(() => {
    const raw = Array.isArray(p.actions) ? (p.actions as unknown as Action[]) : [];
    const out: SpotlightActions[] = [];
    const groups = new Map<string, SpotlightActionGroupData>();
    for (const a of raw) {
      const left: ReactNode = a.icon ? <NamedIcon name={a.icon} /> : undefined;
      const right: ReactNode = a.hotkey ? <Kbd size="xs">{a.hotkey}</Kbd> : undefined;
      const d: SpotlightActionData = {
        id: a.id,
        label: a.label,
        description: a.description,
        keywords: a.keywords,
        leftSection: left,
        rightSection: right,
        disabled: a.disabled === true,
        'data-action-id': a.id,
        onClick: () => s.emit(id, 'action', { value: a.id }),
      } as SpotlightActionData;
      if (a.group) {
        let g = groups.get(a.group);
        if (!g) {
          g = { group: a.group, actions: [] };
          groups.set(a.group, g);
          out.push(g);
        }
        g.actions.push(d);
      } else out.push(d);
    }
    return out;
  }, [p.actions, s, id]);

  const shortcut = Array.isArray(p.shortcut) ? (p.shortcut.length ? (p.shortcut as string[]) : null) : undefined;
  const props = baseProps(node, contract, OWN);
  return (
    <Spotlight
      {...props}
      store={store}
      actions={actions}
      shortcut={shortcut}
      query={query}
      onQueryChange={(q: string) => {
        setQuery(q);
        const deb = typeof nodeRef.current.props.debounce === 'number' ? nodeRef.current.props.debounce : 250;
        if (q !== (nodeRef.current.props.query ?? '')) s.edit(id, q, 'debounce', deb);
      }}
      filter={p.filter === 'python' ? (_q: string, a: SpotlightActions[]) => a : undefined}
      nothingFound={typeof p.nothingFound === 'string' ? p.nothingFound : 'Nothing found'}
      searchProps={{ placeholder: typeof p.searchPlaceholder === 'string' ? p.searchPlaceholder : 'Search...' }}
      onSpotlightOpen={() => {
        if (nodeRef.current.props.opened !== true) {
          s.store.commitLocal(id, 'opened', true, true);
          s.emit(id, 'open');
        }
      }}
      onSpotlightClose={() => {
        if (nodeRef.current.props.opened === true) {
          s.store.commitLocal(id, 'opened', false, true);
          s.emit(id, 'close');
        }
      }}
    />
  );
}

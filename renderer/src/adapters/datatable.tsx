// DataTable: typed columns, stable row keys, local rows or a Python provider
// answered in bounded pages. Paged mode fetches one page per request; virtual
// mode renders only the rows in view and fetches the missing blocks after
// scrolling settles (debounced, one request in flight, bounded block cache).
// Sorting, filters, search, selection, inline edit and row actions are sent
// to Python, which validates them against the column/action specs.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from 'react';
import { Badge, Box, Button, Center, Checkbox, Group, Loader, Modal, NativeSelect, Pagination, Table, Text, TextInput } from '@mantine/core';
import { registerAdapter, baseProps, useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';

type Row = Record<string, JSONValue>;
interface Column {
  key: string;
  title?: string;
  sortable?: boolean;
  filter?: 'text' | 'select';
  options?: string[];
  width?: number | string;
  align?: 'left' | 'center' | 'right';
  editable?: boolean;
  kind?: 'text' | 'number' | 'boolean' | 'date' | 'badge';
}
interface RowAction {
  action: string;
  label?: string;
  color?: string;
  confirm?: string;
  variant?: 'subtle' | 'light' | 'filled' | 'outline';
  when?: string; // shown only on rows where this field is truthy
}
type Sort = { key: string; dir: 'asc' | 'desc' } | null;

const SKIP = ['columns', 'rows', 'rowKey', 'pageSize', 'total', 'selection', 'selected', 'searchable', 'striped', 'highlightOnHover',
  'loading', 'emptyText', 'rowActions', 'height', 'virtual', 'rowHeight', 'caption'];
const MAX_BLOCKS = 8; // virtual mode: cached blocks of page_size rows
const SCROLL_SETTLE_MS = 120; // virtual mode: fetch after scrolling settles
const FILTER_DEBOUNCE_MS = 250;

function cell(col: Column, v: JSONValue) {
  if (v === null || v === undefined) return <Text c="dimmed" size="sm">—</Text>;
  switch (col.kind) {
    case 'boolean':
      return v ? '✓' : '✗';
    case 'badge':
      return <Badge variant="light">{String(v)}</Badge>;
    case 'number':
      return typeof v === 'number' ? v.toLocaleString() : String(v);
    default:
      return typeof v === 'object' ? JSON.stringify(v) : String(v);
  }
}

function compare(a: JSONValue, b: JSONValue): number {
  if (a === b) return 0;
  if (a === null || a === undefined) return 1;
  if (b === null || b === undefined) return -1;
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return String(a).localeCompare(String(b));
}

/** A confirm text template: "{column}" becomes the row's value as plain text. */
function fill(template: string, row: Row): string {
  return template.replace(/\{([A-Za-z_][A-Za-z0-9_.-]{0,63})\}/g, (_, k: string) => {
    const v = row[k];
    return v === null || v === undefined ? '' : typeof v === 'object' ? JSON.stringify(v) : String(v);
  });
}

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function EditableCell({ col, value, onCommit }: { col: Column; value: JSONValue; onCommit: (v: JSONValue) => void }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(String(value ?? ''));
  if (col.kind === 'boolean')
    return <Checkbox aria-label={`Edit ${col.title ?? col.key}`} checked={value === true} onClick={(e) => e.stopPropagation()}
      onChange={(e) => onCommit(e.currentTarget.checked)} data-ui-editable="" />;
  if (!editing)
    return (
      <Box style={{ cursor: 'text', minHeight: 20 }} tabIndex={0} data-ui-editable=""
        onDoubleClick={() => { setDraft(String(value ?? '')); setEditing(true); }}
        onKeyDown={(e) => { if (e.key === 'Enter' || e.key === 'F2') { e.stopPropagation(); setDraft(String(value ?? '')); setEditing(true); } }}>
        {cell(col, value)}
      </Box>
    );
  const commit = () => {
    setEditing(false);
    if (draft === String(value ?? '')) return;
    if (col.kind === 'number' && draft.trim() !== '' && !isNaN(Number(draft))) onCommit(Number(draft));
    else onCommit(draft);
  };
  return (
    <TextInput size="xs" autoFocus value={draft} aria-label={`Edit ${col.title ?? col.key}`} onChange={(e) => setDraft(e.currentTarget.value)}
      onClick={(e) => e.stopPropagation()} onBlur={commit}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Enter') (e.currentTarget as HTMLInputElement).blur();
        if (e.key === 'Escape') { setDraft(String(value ?? '')); setEditing(false); }
      }} />
  );
}

registerAdapter('datatable', ({ node }: AdapterProps) => {
  const s = useSession();
  const p = node.props;
  const columns = useMemo(() => (Array.isArray(p.columns) ? p.columns : []) as unknown as Column[], [p.columns]);
  const rowKey = (p.rowKey as string) || 'id';
  const pageSize = (p.pageSize as number) || 25;
  const selection = (p.selection as string) || 'none';
  const actions = (Array.isArray(p.rowActions) ? p.rowActions : []) as unknown as RowAction[];
  const virtual = p.virtual === true;
  const rowH = (p.rowHeight as number) || 36;
  const [page, setPage] = useState(1);
  const [sort, setSort] = useState<Sort>(null);
  const [search, setSearch] = useState('');
  const [filters, setFilters] = useState<Record<string, string>>({});
  const searchQ = useDebounced(search, FILTER_DEBOUNCE_MS);
  const filtersQ = useDebounced(filters, FILTER_DEBOUNCE_MS);
  const activeFilters = useMemo(() => Object.fromEntries(Object.entries(filtersQ).filter(([, v]) => v !== '')), [filtersQ]);
  const filterKey = JSON.stringify(activeFilters);
  const [confirm, setConfirm] = useState<{ action: RowAction; row: Row } | null>(null);
  const selectedRaw = useMemo(() => (Array.isArray(p.selected) ? p.selected : []) as JSONValue[], [p.selected]);
  const selected = useMemo(() => new Set(selectedRaw.map(String)), [selectedRaw]);
  const bodyRef = useRef<HTMLDivElement | null>(null);

  // ------------------------------------------------------------ paged remote
  const [remote, setRemote] = useState<{ rows: Row[]; total: number | null; loading: boolean; error: string | null }>(
    { rows: [], total: null, loading: node.remote, error: null });
  const seq = useRef(0);
  useEffect(() => {
    if (!node.remote || virtual) return;
    const my = ++seq.current;
    setRemote((r) => ({ ...r, loading: true, error: null }));
    s.query(node.id, { offset: (page - 1) * pageSize, limit: pageSize, sort: sort?.key ?? null, direction: sort?.dir ?? 'asc', search: searchQ || null, filters: activeFilters })
      .then((res) => { if (my === seq.current) setRemote({ rows: res.rows, total: res.total, loading: false, error: null }); })
      .catch((e: Error) => { if (my === seq.current) setRemote({ rows: [], total: null, loading: false, error: e.message }); });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node.remote, virtual, node.qgen, node.id, page, pageSize, sort?.key, sort?.dir, searchQ, filterKey, s]);

  // ----------------------------------------------------------- virtual window
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(400);
  const blocks = useRef(new Map<number, Row[]>());
  const [vTotal, setVTotal] = useState<number | null>(null);
  const [vTick, setVTick] = useState(0);
  const [vError, setVError] = useState<string | null>(null);
  const inflight = useRef<number | null>(null);
  const vGen = useRef(0);
  useEffect(() => {
    // New query shape: forget cached blocks and start at the top.
    vGen.current++;
    blocks.current.clear();
    inflight.current = null;
    setVTotal(null);
    setVError(null);
    if (bodyRef.current) bodyRef.current.scrollTop = 0;
    setScrollTop(0);
    setVTick((t) => t + 1);
  }, [node.qgen, sort?.key, sort?.dir, searchQ, filterKey]);
  useEffect(() => {
    const el = bodyRef.current;
    if (el) setViewH(el.clientHeight || 400);
  }, [p.height]);
  const first = Math.max(0, Math.floor(scrollTop / rowH));
  const visibleCount = Math.ceil(viewH / rowH) + 1;
  useEffect(() => {
    if (!virtual || !node.remote) return;
    const gen = vGen.current;
    const t = window.setTimeout(async () => {
      if (inflight.current !== null) return; // one request at a time; re-checked when it lands
      const want = [Math.floor(first / pageSize), Math.floor((first + visibleCount) / pageSize)];
      for (let b = want[0]; b <= want[1]; b++) {
        if (gen !== vGen.current) return;
        if (blocks.current.has(b) || inflight.current === b) continue;
        if (vTotal !== null && b * pageSize >= vTotal) continue;
        inflight.current = b;
        try {
          const res = await s.query(node.id, { offset: b * pageSize, limit: pageSize, sort: sort?.key ?? null, direction: sort?.dir ?? 'asc', search: searchQ || null, filters: activeFilters });
          if (gen !== vGen.current) return;
          blocks.current.set(b, res.rows);
          // bounded cache: drop the blocks farthest from the view
          while (blocks.current.size > MAX_BLOCKS) {
            let far = -1, dist = -1;
            for (const k of blocks.current.keys()) { const d = Math.abs(k - b); if (d > dist) { dist = d; far = k; } }
            blocks.current.delete(far);
          }
          if (res.total !== null) setVTotal(res.total);
          else if (res.rows.length < pageSize) setVTotal(b * pageSize + res.rows.length);
          setVError(null);
        } catch (e) {
          if (gen === vGen.current) setVError((e as Error).message);
          return;
        } finally {
          if (inflight.current === b) inflight.current = null;
        }
        setVTick((x) => x + 1);
      }
    }, SCROLL_SETTLE_MS);
    return () => clearTimeout(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [virtual, node.remote, first, visibleCount, pageSize, vTick, vTotal, s, node.id]);

  // ------------------------------------------------------------------ local
  const localAll = useMemo(() => {
    if (node.remote) return [] as Row[];
    let rows = (Array.isArray(p.rows) ? p.rows : []) as Row[];
    if (searchQ) {
      const q = searchQ.toLowerCase();
      rows = rows.filter((r) => columns.some((c) => String(r[c.key] ?? '').toLowerCase().includes(q)));
    }
    for (const [k, v] of Object.entries(activeFilters)) {
      const col = columns.find((c) => c.key === k);
      rows = rows.filter((r) => (col?.filter === 'select' ? String(r[k] ?? '') === v : String(r[k] ?? '').toLowerCase().includes(v.toLowerCase())));
    }
    if (sort) rows = [...rows].sort((a, b) => compare(a[sort.key], b[sort.key]) * (sort.dir === 'asc' ? 1 : -1));
    return rows;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node.remote, p.rows, searchQ, filterKey, sort, columns]);

  // ------------------------------------------------------------ what to show
  let shown: (Row | null)[]; // null: a row of a block not loaded yet
  let total: number | null;
  let topPad = 0, bottomPad = 0;
  if (virtual) {
    total = node.remote ? vTotal ?? (p.total as number | null) ?? null : localAll.length;
    const n = total ?? first + visibleCount + pageSize;
    const last = Math.min(n, first + visibleCount);
    shown = [];
    for (let i = first; i < last; i++) {
      if (!node.remote) shown.push(localAll[i]);
      else shown.push(blocks.current.get(Math.floor(i / pageSize))?.[i % pageSize] ?? null);
    }
    if (node.remote) while (shown.length && shown[shown.length - 1] === null && total !== null && first + shown.length > total) shown.pop();
    topPad = first * rowH;
    bottomPad = Math.max(0, (n - last) * rowH);
  } else if (node.remote) {
    shown = remote.rows;
    total = remote.total ?? (p.total as number | null) ?? null;
  } else {
    shown = localAll.slice((page - 1) * pageSize, page * pageSize);
    total = localAll.length;
  }
  void vTick;
  const pages = total === null ? page + (shown.length === pageSize ? 1 : 0) : Math.max(1, Math.ceil(total / pageSize));
  // Data changed under the current page (a Python-side filter and refresh(), or
  // fewer local rows): go to the last page instead of showing an empty one.
  useEffect(() => { if (total !== null && page > pages) setPage(pages); }, [total, page, pages]);
  const realRows = shown.filter((r): r is Row => r !== null);

  // -------------------------------------------------------------- selection
  const emitSelection = (keys: JSONValue[]) => {
    s.store.commitLocal(node.id, 'selected', keys, true);
    s.emit(node.id, 'selection_change', { keys });
  };
  const toggle = (r: Row) => {
    const k = r[rowKey];
    const has = selected.has(String(k));
    if (selection === 'single') emitSelection(has ? [] : [k]);
    else emitSelection(has ? selectedRaw.filter((x) => String(x) !== String(k)) : [...selectedRaw, k]);
  };
  const pageKeys = realRows.map((r) => r[rowKey]);
  const pageSelected = pageKeys.filter((k) => selected.has(String(k))).length;
  const toggleAll = () => {
    if (pageSelected === pageKeys.length) emitSelection(selectedRaw.filter((x) => !pageKeys.some((k) => String(k) === String(x))));
    else emitSelection([...selectedRaw, ...pageKeys.filter((k) => !selected.has(String(k)))]);
  };

  const onSort = (c: Column) => {
    if (!c.sortable) return;
    const next: Sort = sort?.key === c.key && sort.dir === 'asc' ? { key: c.key, dir: 'desc' } : { key: c.key, dir: 'asc' };
    setSort(next);
    setPage(1);
    if (node.events.has('sort')) s.emit(node.id, 'sort', { keys: [], column: next.key, value: next.dir });
  };
  const runAction = (a: RowAction, r: Row) => {
    if (a.confirm) setConfirm({ action: a, row: r });
    else s.emit(node.id, 'row_action', { action: a.action, key: r[rowKey] });
  };
  const rowKeyDown = (e: KeyboardEvent<HTMLTableRowElement>, r: Row) => {
    if (e.target !== e.currentTarget) return;
    if (e.key === 'Enter' && node.events.has('row_click')) s.emit(node.id, 'row_click', { keys: [r[rowKey]] });
    else if (e.key === ' ' && selection !== 'none') { e.preventDefault(); toggle(r); }
    else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const sib = (e.key === 'ArrowDown' ? e.currentTarget.nextElementSibling : e.currentTarget.previousElementSibling) as HTMLElement | null;
      if (sib?.hasAttribute('data-row-key')) sib.focus();
    }
  };
  const hasFilters = columns.some((c) => c.filter);
  const colCount = columns.length + (selection !== 'none' ? 1 : 0) + (actions.length ? 1 : 0);

  const table = (
    <Table striped={p.striped === true} highlightOnHover={p.highlightOnHover !== false} stickyHeader={!!p.height} data-ui-table=""
      aria-rowcount={total ?? undefined} layout={virtual ? 'fixed' : undefined}>
      {typeof p.caption === 'string' ? <Table.Caption>{p.caption}</Table.Caption> : null}
      <Table.Thead>
        <Table.Tr>
          {selection !== 'none' && (
            <Table.Th w={40}>
              {selection === 'multiple' && pageKeys.length > 0 ? (
                <Checkbox aria-label="Select all rows in view" data-ui-select-all="" checked={pageSelected > 0 && pageSelected === pageKeys.length}
                  indeterminate={pageSelected > 0 && pageSelected < pageKeys.length} onChange={toggleAll} />
              ) : null}
            </Table.Th>
          )}
          {columns.map((c) => (
            <Table.Th key={c.key} style={{ width: c.width, textAlign: c.align, cursor: c.sortable ? 'pointer' : undefined }}
              onClick={() => onSort(c)} tabIndex={c.sortable ? 0 : undefined} data-col={c.key}
              onKeyDown={(e) => { if (c.sortable && (e.key === 'Enter' || e.key === ' ')) { e.preventDefault(); onSort(c); } }}
              aria-sort={sort?.key === c.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined}>
              {c.title ?? c.key}{sort?.key === c.key ? (sort.dir === 'asc' ? ' ▲' : ' ▼') : ''}
            </Table.Th>
          ))}
          {actions.length > 0 && <Table.Th />}
        </Table.Tr>
        {hasFilters && (
          <Table.Tr data-ui-filters="">
            {selection !== 'none' && <Table.Th />}
            {columns.map((c) => (
              <Table.Th key={c.key}>
                {c.filter === 'text' ? (
                  <TextInput size="xs" placeholder="Filter" aria-label={`Filter ${c.title ?? c.key}`} data-filter={c.key} value={filters[c.key] ?? ''}
                    onChange={(e) => { const v = e.currentTarget.value; setFilters((f) => ({ ...f, [c.key]: v })); setPage(1); }} />
                ) : c.filter === 'select' ? (
                  <NativeSelect size="xs" aria-label={`Filter ${c.title ?? c.key}`} data-filter={c.key} value={filters[c.key] ?? ''}
                    data={[{ value: '', label: 'All' }, ...(c.options ?? []).map((o) => ({ value: o, label: o }))]}
                    onChange={(e) => { const v = e.currentTarget.value; setFilters((f) => ({ ...f, [c.key]: v })); setPage(1); }} />
                ) : null}
              </Table.Th>
            ))}
            {actions.length > 0 && <Table.Th />}
          </Table.Tr>
        )}
      </Table.Thead>
      <Table.Tbody>
        {topPad > 0 && <tr aria-hidden style={{ height: topPad }} data-ui-pad="top"><td colSpan={colCount} /></tr>}
        {shown.map((r, i) => {
          if (r === null)
            return (
              <Table.Tr key={`loading-${first + i}`} style={{ height: rowH }} data-row-loading="">
                <Table.Td colSpan={colCount}><Text size="xs" c="dimmed">…</Text></Table.Td>
              </Table.Tr>
            );
          const k = String(r[rowKey]);
          const isSel = selected.has(k);
          return (
            <Table.Tr key={k} data-row-key={k} tabIndex={0} aria-selected={selection !== 'none' ? isSel : undefined}
              style={virtual ? { height: rowH } : undefined} bg={isSel ? 'var(--mantine-primary-color-light)' : undefined}
              onKeyDown={(e) => rowKeyDown(e, r)}
              onClick={node.events.has('row_click') ? () => s.emit(node.id, 'row_click', { keys: [r[rowKey]] }) : undefined}>
              {selection !== 'none' && (
                <Table.Td>
                  <Checkbox aria-label={`Select row ${k}`} checked={isSel} onChange={() => toggle(r)} onClick={(e) => e.stopPropagation()} />
                </Table.Td>
              )}
              {columns.map((c) => (
                <Table.Td key={c.key} style={{ textAlign: c.align, overflow: virtual ? 'hidden' : undefined, whiteSpace: virtual ? 'nowrap' : undefined }} data-col={c.key}>
                  {c.editable ? (
                    <EditableCell col={c} value={r[c.key]} onCommit={(v) => s.emit(node.id, 'cell_edit', { keys: [r[rowKey]], column: c.key, value: v })} />
                  ) : cell(c, r[c.key])}
                </Table.Td>
              ))}
              {actions.length > 0 && (
                <Table.Td>
                  <Group gap={4} wrap="nowrap" justify="flex-end">
                    {actions.filter((a) => !a.when || Boolean(r[a.when])).map((a) => (
                      <Button key={a.action} size="compact-xs" variant={a.variant ?? 'subtle'} color={a.color} data-action={a.action}
                        onClick={(e) => { e.stopPropagation(); runAction(a, r); }}>
                        {a.label ?? a.action}
                      </Button>
                    ))}
                  </Group>
                </Table.Td>
              )}
            </Table.Tr>
          );
        })}
        {bottomPad > 0 && <tr aria-hidden style={{ height: bottomPad }} data-ui-pad="bottom"><td colSpan={colCount} /></tr>}
      </Table.Tbody>
    </Table>
  );
  const error = node.remote ? (virtual ? vError : remote.error) : null;
  const loading = node.remote ? (virtual ? shown.some((r) => r === null) : remote.loading) : p.loading === true;
  return (
    <Box {...baseProps(node, undefined, SKIP)} pos="relative">
      {p.searchable === true && (
        <TextInput mb="xs" placeholder="Search" value={search} aria-label="Search table" data-ui-search=""
          onChange={(e) => { setSearch(e.currentTarget.value); setPage(1); }} />
      )}
      {p.height || virtual ? (
        <div ref={bodyRef} data-ui-vscroll="" style={{ height: (p.height as number | string | undefined) ?? 400, overflowY: 'auto', position: 'relative' }}
          onScroll={(e) => setScrollTop(e.currentTarget.scrollTop)}>
          {table}
        </div>
      ) : table}
      {error ? <Text c="red" size="sm" role="alert">{error}</Text> : null}
      {!loading && total === 0 && !error ? <Center p="md"><Text c="dimmed" data-ui-empty="">{(p.emptyText as string) ?? 'No data'}</Text></Center> : null}
      {loading ? <Center p="xs" data-ui-loading=""><Loader size="sm" /></Center> : null}
      <Group justify="space-between" mt="xs">
        <Text size="xs" c="dimmed" data-ui-total="">{total === null ? '' : `${total.toLocaleString()} ${total === 1 ? 'row' : 'rows'}`}</Text>
        {!virtual && pages > 1 && <Pagination size="sm" value={page} onChange={setPage} total={pages} />}
      </Group>
      <Modal opened={confirm !== null} onClose={() => setConfirm(null)} title={confirm?.action.label ?? confirm?.action.action ?? ''} centered>
        {confirm ? (
          <>
            <Text data-ui-confirm-text="">{fill(confirm.action.confirm ?? '', confirm.row)}</Text>
            <Group justify="flex-end" mt="md">
              <Button variant="default" data-ui-confirm="cancel" onClick={() => setConfirm(null)}>Cancel</Button>
              <Button color={confirm.action.color} data-ui-confirm="ok" onClick={() => {
                const c = confirm;
                setConfirm(null);
                s.emit(node.id, 'row_action', { action: c.action.action, key: c.row[rowKey] });
              }}>Confirm</Button>
            </Group>
          </>
        ) : null}
      </Modal>
    </Box>
  );
});

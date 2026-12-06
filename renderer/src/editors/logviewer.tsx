// LogViewer (F02C): a rolling log of structured records held in Python. Rows are a
// hand-written virtual list (the datatable.tsx pattern): fixed row height, only the
// rows in view plus a small overscan in the DOM, the window fetched with
// `ui_internal.log_query`. New records are announced by the internal prop
// `logState` ({rev, count, dropped}, set patches only); the page re-queries at most
// every 100 ms. A missing logState means "unknown": the page queries on mount and
// after a resync. Messages are text, never HTML. Lazy chunk.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Box, Chip, Group, NativeSelect, Switch, Text, TextInput } from '@mantine/core';
import { useSession, type AdapterProps } from '../runtime/node';
import {
  covers,
  formatLogTime,
  missesTail,
  nearBottom,
  queryWindow,
  tailScrollTop,
  Throttle,
  visibleRows,
  wantedRows,
} from './streaming/scroll';

const LEVELS = ['debug', 'info', 'warning', 'error'] as const;
const LEVEL_COLOR: Record<string, string> = { debug: 'gray', info: 'blue', warning: 'yellow', error: 'red' };
const ROW_H = 22;
const OVERSCAN = 10;
const MAX_COUNT = 500;
const REQUERY_MS = 100;
const SEARCH_DEBOUNCE_MS = 250;
const MAX_TAIL_CHASE = 3; // re-queries in a row to reach a tail that keeps moving

interface LogRecord {
  seq: number;
  time: string;
  level: string;
  source: string;
  message: string;
}
interface Answer {
  total: number;
  dropped: number;
  first_seq: number;
  sources: string[];
  rows: LogRecord[];
}
interface Cache {
  key: string;
  start: number;
  count: number;
  rows: LogRecord[];
}

const css = (v: unknown, d: string) => (typeof v === 'number' ? `${v}px` : typeof v === 'string' && v ? v : d);
const int = (v: unknown) => (typeof v === 'number' && Number.isSafeInteger(v) && v >= 0 ? v : 0);

function useDebounced<T>(value: T, ms: number): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = window.setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

function parseAnswer(raw: unknown): Answer {
  const a = (raw ?? {}) as Record<string, unknown>;
  const rows = Array.isArray(a.rows) ? (a.rows as Record<string, unknown>[]) : [];
  return {
    total: int(a.total),
    dropped: int(a.dropped),
    first_seq: int(a.first_seq),
    sources: Array.isArray(a.sources) ? a.sources.filter((x): x is string => typeof x === 'string') : [],
    rows: rows.map((r) => ({
      seq: int(r.seq),
      time: typeof r.time === 'string' ? r.time : '',
      level: typeof r.level === 'string' ? r.level : 'info',
      source: typeof r.source === 'string' ? r.source : '',
      message: typeof r.message === 'string' ? r.message : String(r.message ?? ''),
    })),
  };
}

export default function LogViewerAdapter({ node }: AdapterProps) {
  const s = useSession();
  const id = node.id;
  const p = node.props;
  const showTime = p.showTime !== false;
  const showSource = p.showSource !== false;
  const logState = (p.logState ?? null) as { rev?: unknown; count?: unknown; dropped?: unknown } | null;
  const rev = logState ? int(logState.rev) : -1;

  const [levels, setLevels] = useState<string[]>([...LEVELS]);
  const [source, setSource] = useState('');
  const [search, setSearch] = useState('');
  const searchQ = useDebounced(search, SEARCH_DEBOUNCE_MS);
  const [followOn, setFollowOn] = useState(p.follow !== false);
  const [scrollTop, setScrollTop] = useState(0);
  const [viewH, setViewH] = useState(0);
  const [cache, setCache] = useState<Cache | null>(null);
  const [meta, setMeta] = useState<{ total: number; dropped: number; sources: string[] }>({ total: 0, dropped: 0, sources: [] });
  const [error, setError] = useState<string | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const atBottom = useRef(true);
  const lastTop = useRef(0); // scrollTop after our last snap or the last scroll event

  const filter = useMemo(
    () => ({ levels: levels.length === LEVELS.length ? [] : levels, sources: source ? [source] : [], search: searchQ }),
    [levels, source, searchQ],
  );
  const filterKey = JSON.stringify(filter);
  const following = followOn && atBottom.current;
  const view = visibleRows(scrollTop, viewH, ROW_H, meta.total, OVERSCAN);

  // The query, always with the latest state (called by the throttle and effects).
  const inflight = useRef(false);
  const again = useRef(false);
  const chase = useRef(0);
  const knownTotal = useRef(0);
  const latest = useRef<() => void>(() => {});
  latest.current = () => {
    // A host without a backend (Designer canvas) has no log to query.
    const backend = s.backend;
    if (!backend) return;
    if (inflight.current) {
      again.current = true;
      return;
    }
    const follow = followOn && atBottom.current;
    // filtered, only the last answer's total is known; unfiltered, logState.count may be newer
    const filtered = filter.levels.length > 0 || filter.sources.length > 0 || filter.search !== '';
    const hint = Math.max(knownTotal.current, !filtered && logState ? int(logState.count) : 0);
    // not following: the rows at the scroll position, whatever total was known
    const el = scroller.current;
    const here = visibleRows(el ? el.scrollTop : scrollTop, el ? el.clientHeight : viewH, ROW_H, Number.MAX_SAFE_INTEGER, OVERSCAN);
    const rows = wantedRows(follow, hint, here, Math.ceil((el ? el.clientHeight : viewH) / ROW_H) + 2 * OVERSCAN);
    const w = queryWindow(rows.first, rows.last, MAX_COUNT);
    const key = filterKey;
    inflight.current = true;
    backend
      .invoke('ui_internal.log_query', { generation: s.generation, id, start: w.start, count: Math.max(1, w.count), ...filter })
      .then((raw) => {
        const a = parseAnswer(raw);
        knownTotal.current = a.total; // read by a re-query before React renders
        setCache({ key, start: w.start, count: a.rows.length, rows: a.rows });
        setMeta({ total: a.total, dropped: a.dropped, sources: a.sources });
        setError(null);
        if (follow && missesTail(w.start, a.rows.length, a.total) && chase.current < MAX_TAIL_CHASE) {
          chase.current++;
          again.current = true;
        } else chase.current = 0;
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => {
        inflight.current = false;
        if (again.current) {
          again.current = false;
          throttle.current.call();
        }
      });
  };
  const throttle = useRef(new Throttle(() => latest.current(), REQUERY_MS));
  useEffect(() => () => throttle.current.cancel(), []);

  // On mount, after a resync and on every announced change: query (throttled).
  useEffect(() => throttle.current.call(), [s.generation, rev]);

  // New filter: start over (at the tail when following, else at the top).
  const firstFilter = useRef(true);
  useEffect(() => {
    if (firstFilter.current) {
      firstFilter.current = false;
      return;
    }
    setCache(null);
    knownTotal.current = 0;
    if (!followOn && scroller.current) {
      scroller.current.scrollTop = 0;
      setScrollTop(0);
    }
    throttle.current.call();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterKey]);

  // Rows scrolled into view that the cache does not hold.
  const cacheOk = cache !== null && cache.key === filterKey;
  useEffect(() => {
    if (!cacheOk || !covers(cache, view.first, Math.min(view.last, meta.total))) throttle.current.call();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.first, view.last, cacheOk]);

  // View height.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el) return;
    setViewH(el.clientHeight);
    const ro = new ResizeObserver(() => setViewH(el.clientHeight));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Follow the tail after new rows.
  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el || !following) return;
    // The user scrolled up since the last snap, and this answer is applied
    // before that frame's scroll event: stop following instead of undoing it.
    if (el.scrollTop < lastTop.current - 1 && !nearBottom(el.scrollTop, el.clientHeight, el.scrollHeight)) {
      atBottom.current = false;
      lastTop.current = el.scrollTop;
      setScrollTop(el.scrollTop);
      return;
    }
    const top = tailScrollTop(meta.total, ROW_H, el.clientHeight);
    if (Math.abs(el.scrollTop - top) > 1) el.scrollTop = top;
    lastTop.current = el.scrollTop;
  }, [meta.total, following, cache]);

  const onScroll = () => {
    const el = scroller.current;
    if (!el) return;
    lastTop.current = el.scrollTop;
    atBottom.current = nearBottom(el.scrollTop, el.clientHeight, el.scrollHeight);
    setScrollTop(el.scrollTop);
  };
  const toggleFollow = (on: boolean) => {
    setFollowOn(on);
    if (on) {
      atBottom.current = true;
      const el = scroller.current;
      if (el) el.scrollTop = tailScrollTop(meta.total, ROW_H, el.clientHeight);
      throttle.current.call();
    }
  };

  const rows = [];
  for (let i = view.first; i < view.last; i++) {
    const r = cacheOk && i >= cache.start && i < cache.start + cache.rows.length ? cache.rows[i - cache.start] : null;
    rows.push(
      <div
        key={r ? `s${r.seq}` : `i${i}`}
        data-log-row={r ? r.seq : undefined}
        data-log-loading={r ? undefined : ''}
        role="row"
        style={{
          position: 'absolute',
          top: i * ROW_H,
          left: 0,
          right: 0,
          height: ROW_H,
          lineHeight: `${ROW_H}px`,
          display: 'flex',
          gap: 8,
          padding: '0 6px',
          whiteSpace: 'nowrap',
          overflow: 'hidden',
          fontFamily: 'var(--mantine-font-family-monospace)',
          fontSize: 'var(--mantine-font-size-xs)',
        }}
      >
        {r === null ? (
          <span style={{ color: 'var(--mantine-color-dimmed)' }}>…</span>
        ) : (
          <>
            {showTime && (
              <span title={r.time} style={{ flex: '0 0 auto', color: 'var(--mantine-color-dimmed)' }} data-log-time="">
                {formatLogTime(r.time)}
              </span>
            )}
            <span
              style={{ flex: '0 0 4.5em', color: `var(--mantine-color-${LEVEL_COLOR[r.level] ?? 'gray'}-text)` }}
              data-log-level={r.level}
            >
              {r.level}
            </span>
            {showSource && (
              <span style={{ flex: '0 0 8em', overflow: 'hidden', textOverflow: 'ellipsis' }} title={r.source} data-log-source="">
                {r.source}
              </span>
            )}
            <span style={{ flex: '1 1 auto', overflow: 'hidden', textOverflow: 'ellipsis' }} data-log-message="">
              {r.message}
            </span>
          </>
        )}
      </div>,
    );
  }

  return (
    <Box data-ui-id={id} data-log-total={meta.total} data-log-dropped={meta.dropped} data-log-following={following ? '' : undefined}>
      <Group gap="xs" mb={6} wrap="wrap" data-log-toolbar="">
        <Chip.Group multiple value={levels} onChange={(v) => v.length > 0 && setLevels(v)}>
          {LEVELS.map((l) => (
            <Chip key={l} value={l} size="xs" color={LEVEL_COLOR[l]} data-log-level-chip={l}>
              {l}
            </Chip>
          ))}
        </Chip.Group>
        {showSource && (
          <NativeSelect
            size="xs"
            aria-label="Source"
            data-log-source-select=""
            value={source}
            onChange={(e) => setSource(e.currentTarget.value)}
            data={[{ value: '', label: 'All sources' }, ...meta.sources.map((x) => ({ value: x, label: x }))]}
          />
        )}
        <TextInput
          size="xs"
          placeholder="Search"
          aria-label="Search log"
          data-log-search=""
          value={search}
          onChange={(e) => setSearch(e.currentTarget.value)}
        />
        <Switch size="xs" label="Follow" checked={followOn} onChange={(e) => toggleFollow(e.currentTarget.checked)} data-log-follow="" />
        {meta.dropped > 0 && (
          <Text size="xs" c="dimmed" data-log-dropped-text="">
            {`${meta.dropped.toLocaleString()} older ${meta.dropped === 1 ? 'record' : 'records'} dropped`}
          </Text>
        )}
      </Group>
      <div
        ref={scroller}
        onScroll={onScroll}
        role="table"
        aria-rowcount={meta.total}
        data-log-scroll=""
        style={{
          height: css(p.height, '400px'),
          overflowY: 'auto',
          position: 'relative',
          border: '1px solid var(--mantine-color-default-border)',
          borderRadius: 'var(--mantine-radius-sm)',
        }}
      >
        <div style={{ height: meta.total * ROW_H, position: 'relative' }}>{rows}</div>
      </div>
      {error ? (
        <Text c="red" size="sm" role="alert">
          {error}
        </Text>
      ) : null}
      {meta.total === 0 && !error ? (
        <Text size="xs" c="dimmed" data-ui-empty="">
          No records
        </Text>
      ) : null}
    </Box>
  );
}

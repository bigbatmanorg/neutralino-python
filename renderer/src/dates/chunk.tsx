// Lazy chunk of the dates and schedule adapters (see adapters/dates.tsx).
//
// Values travel as ISO strings exactly as @mantine/dates uses them
// ("YYYY-MM-DD", "YYYY-MM-DD HH:mm:ss", "HH:mm:ss"); Python types them.
// Callback props of the Mantine API are replaced by data props:
// excluded_dates -> excludeDate, selected_dates/indicators -> getDayProps/renderDay.
import { useEffect, useMemo, useRef, useState, type ComponentType, type ReactNode } from 'react';
import { Indicator } from '@mantine/core';
import * as Dates from '@mantine/dates';
import * as Schedule from '@mantine/schedule';
import dayjs from 'dayjs';
import customParseFormat from 'dayjs/plugin/customParseFormat';
// Bundled locales (offline); Python allows only these (ui.LOCALES).
import 'dayjs/locale/en-gb';
import 'dayjs/locale/cs';
import 'dayjs/locale/sk';
import 'dayjs/locale/de';
import 'dayjs/locale/fr';
import 'dayjs/locale/es';
import 'dayjs/locale/it';
import 'dayjs/locale/pt';
import 'dayjs/locale/pt-br';
import 'dayjs/locale/pl';
import 'dayjs/locale/nl';
import 'dayjs/locale/sv';
import 'dayjs/locale/da';
import 'dayjs/locale/nb';
import 'dayjs/locale/fi';
import 'dayjs/locale/hu';
import 'dayjs/locale/ro';
import 'dayjs/locale/ru';
import 'dayjs/locale/uk';
import 'dayjs/locale/tr';
import 'dayjs/locale/el';
import 'dayjs/locale/ja';
import 'dayjs/locale/ko';
import 'dayjs/locale/zh-cn';
import '@mantine/dates/styles.css';
import '@mantine/schedule/styles.css';
import { baseProps, eventProps, useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue, NodeState } from '../runtime/store';

dayjs.extend(customParseFormat);

type Obj = Record<string, unknown>;
type AnyComp = ComponentType<Obj>;
const datesLib = Dates as unknown as Record<string, AnyComp>;
const schedLib = Schedule as unknown as Record<string, AnyComp>;

function lib(source: Record<string, AnyComp>, name: unknown): AnyComp {
  const C = typeof name === 'string' ? source[name] : undefined;
  if (!C) throw new Error(`no date component ${String(name)}`);
  return C;
}

const strings = (v: unknown): string[] => (Array.isArray(v) ? v.filter((x): x is string => typeof x === 'string') : []);
const day = (d: string) => d.slice(0, 10);

// ------------------------------------------------------------------ dates
/** Empty value of a picker in the shape Mantine expects. */
function emptyValue(node: NodeState, component: string): unknown {
  if (node.props.type === 'range') return [null, null];
  if (node.props.type === 'multiple') return [];
  if (component === 'TimeInput' || component === 'TimePicker') return '';
  return null;
}

/** Mantine change arguments -> committed wire value. */
function toWire(component: string, args: unknown[]): JSONValue {
  const a0 = args[0] as unknown;
  if (component === 'TimeInput') {
    const v = (a0 as { currentTarget?: { value?: string } })?.currentTarget?.value ?? '';
    return v === '' ? null : v;
  }
  if (a0 === '' || a0 === undefined) return null;
  return a0 as JSONValue;
}

function useCommittedLocal(node: NodeState, prop: string) {
  const committed = (node.props[prop] ?? null) as JSONValue;
  const [local, setLocal] = useState<JSONValue>(committed);
  useEffect(() => setLocal(committed), [committed, node.vrev]);
  return [local, setLocal] as const;
}

function DatesView({ node, contract }: AdapterProps) {
  const s = useSession();
  const component = String(contract?.renderer.component);
  const C = lib(datesLib, component);
  const hasValue = !!contract?.value;
  const vp = contract?.value?.prop ?? 'value';
  const sync = contract?.value?.sync ?? 'change';
  const committed = (node.props[vp] ?? null) as JSONValue;
  const draft = s.store.drafts.get(node.id);
  const [local, setLocal] = useState<JSONValue>(draft ? draft.value : committed);
  useEffect(() => {
    // Python replaced the value (new vrev) or the draft was dropped: show it.
    if (!s.store.drafts.get(node.id)) setLocal(committed);
  }, [node.vrev, committed, s.store, node.id]);
  const [shownDate, setShownDate] = useCommittedLocal(node, 'date');
  const ref = useRef<HTMLElement | null>(null);
  useEffect(() => {
    if (!hasValue) return;
    s.store.refs.set(node.id, {
      focus: () => ref.current?.focus(),
      blur: () => ref.current?.blur(),
      el: ref.current,
      reset: () => setLocal((s.store.get(node.id)?.props[vp] ?? null) as JSONValue),
    });
    return () => {
      s.store.refs.delete(node.id);
    };
  }, [s.store, node.id, vp, hasValue]);

  const skip = ['timezone', 'excludedDates', 'indicators', 'selectedDates', 'date'];
  if (hasValue) skip.push(vp);
  const props = baseProps(node, contract, skip) as Obj;
  Object.assign(props, eventProps(s, node, contract, ['change', 'date_change', 'day_click']));

  const excluded = useMemo(() => new Set(strings(node.props.excludedDates)), [node.props.excludedDates]);
  const selected = useMemo(() => new Set(strings(node.props.selectedDates)), [node.props.selectedDates]);
  const indicators = useMemo(() => {
    const m = new Map<string, Obj>();
    if (Array.isArray(node.props.indicators))
      for (const i of node.props.indicators as Obj[]) if (typeof i.date === 'string') m.set(i.date, i);
    return m;
  }, [node.props.indicators]);
  if (node.props.excludedDates !== undefined) props.excludeDate = (d: string) => excluded.has(day(d));
  const dayClick = node.events.has('day_click');
  if (node.props.selectedDates !== undefined || dayClick)
    props.getDayProps = (d: string) => ({
      selected: selected.has(day(d)),
      'data-date': day(d),
      onClick: dayClick ? () => s.emit(node.id, 'day_click', { value: day(d) }) : undefined,
    });
  if (indicators.size)
    props.renderDay = (d: string) => {
      const ind = indicators.get(day(d));
      const label = <div>{dayjs(d).date()}</div>;
      if (!ind) return label;
      return (
        <Indicator size={ind.label ? 14 : 6} color={(ind.color as string) ?? 'red'} offset={-2} label={ind.label as ReactNode} data-indicator={day(d)}>
          {label}
        </Indicator>
      );
    };
  if ('date' in (contract?.props ?? {})) {
    if (shownDate !== null) props.date = shownDate;
    props.onDateChange = (d: string) => {
      setShownDate(d);
      s.store.commitLocal(node.id, 'date', d);
      s.emit(node.id, 'date_change', { value: day(d) });
    };
  }
  if (component === 'TimeValue') {
    // renders bare text: keep the node's id/class/style on a wrapper
    const { 'data-ui-id': uid, className, style, ...rest } = props;
    return (
      <span data-ui-id={uid as string} className={className as string | undefined} style={style as object | undefined}>
        {typeof rest.value === 'string' ? <C {...rest} /> : null}
      </span>
    );
  }
  if (!hasValue) return <C {...props} />;

  const shown = local === null ? emptyValue(node, component) : local;
  const onChange = (...args: unknown[]) => {
    const v = toWire(component, args);
    setLocal(v);
    s.edit(node.id, v, sync, 0);
  };
  return (
    <C
      {...props}
      ref={ref}
      value={shown}
      onChange={onChange}
      onBlur={() => {
        s.commitNow(node.id);
        if (node.events.has('blur')) s.emit(node.id, 'blur');
      }}
    />
  );
}

// --------------------------------------------------------------- schedule
type SchedEvent = { id: string | number; recurringEventId?: string | number; recurrenceId?: string };

function evRef(e: SchedEvent | undefined): Record<string, JSONValue> {
  if (!e) return {};
  const out: Record<string, JSONValue> = { id: e.id };
  if (e.recurringEventId !== undefined && e.recurrenceId) {
    out.series_id = e.recurringEventId;
    out.recurrence_id = e.recurrenceId;
  }
  return out;
}

const withResource = (p: Record<string, JSONValue>, rid: unknown) => {
  if (typeof rid === 'string' || typeof rid === 'number') p.resource_id = rid;
  return p;
};

function ScheduleView({ node, contract }: AdapterProps) {
  const s = useSession();
  const component = String(contract?.renderer.component);
  const C = lib(schedLib, component);
  const [shownDate, setShownDate] = useCommittedLocal(node, 'date');
  const [view, setView] = useCommittedLocal(node, 'view');
  const [selectedDate, setSelectedDate] = useCommittedLocal(node, 'selectedDate');
  const has = (e: string) => node.events.has(e);
  const wrapper = component === 'Schedule' || component === 'ResourcesSchedule';
  const skip = ['timezone', 'date', 'view', 'selectedDate'];
  if (wrapper) skip.push('firstDayOfWeek', 'weekendDays', 'startTime', 'endTime', 'intervalMinutes');
  const props = baseProps(node, contract, skip) as Obj;
  if (!Array.isArray(props.events)) props.events = [];
  // @mantine/schedule 9 calls onViewChange twice per switch (useUncontrolled's
  // onChange and again directly, synchronously, before any re-render): within
  // one render, report a range only once.
  let lastRange = '';
  const emitRange = (p: Record<string, JSONValue>) => {
    const key = JSON.stringify(p);
    if (key === lastRange) return;
    lastRange = key;
    s.emit(node.id, 'range_change', p);
  };
  if (component !== 'AgendaView') {
    props.date = shownDate ?? dayjs().format('YYYY-MM-DD');
    props.onDateChange = (d: string) => {
      setShownDate(day(d));
      s.store.commitLocal(node.id, 'date', day(d));
      const p: Record<string, JSONValue> = { date: day(d) };
      if (view !== null) p.view = view;
      emitRange(p);
    };
  }
  if (component === 'Schedule' || component === 'ResourcesSchedule') {
    if (view !== null) props.view = view;
    props.onViewChange = (v: string) => {
      setView(v);
      s.store.commitLocal(node.id, 'view', v);
      emitRange({ date: day(String(shownDate ?? dayjs().format('YYYY-MM-DD'))), view: v });
    };
    const grid: Obj = {};
    for (const k of ['startTime', 'endTime', 'intervalMinutes'] as const) if (node.props[k] !== undefined) grid[k] = node.props[k];
    props.dayViewProps = grid;
    props.weekViewProps = grid;
  }
  if (component === 'MobileMonthView') {
    props.selectedDate = selectedDate;
    props.onSelectedDateChange = (d: string | null) => {
      if (!d) return;
      setSelectedDate(day(d));
      s.store.commitLocal(node.id, 'selectedDate', day(d));
      if (has('day_click')) s.emit(node.id, 'day_click', { date: day(d) });
    };
  }
  if (has('event_click')) props.onEventClick = (e: SchedEvent) => s.emit(node.id, 'event_click', evRef(e));
  const move = (name: string) => (d: { eventId: string | number; newStart: string; newEnd: string; event?: SchedEvent; resourceId?: unknown }) =>
    s.emit(node.id, name, withResource({ ...evRef(d.event ?? { id: d.eventId }), start: d.newStart, end: d.newEnd }, d.resourceId));
  if (has('event_drop')) props.onEventDrop = move('event_drop');
  if (has('event_resize')) props.onEventResize = move('event_resize');
  if (has('slot_click'))
    props.onTimeSlotClick = (d: { slotStart: string; slotEnd: string; resourceId?: unknown }) =>
      s.emit(node.id, 'slot_click', withResource({ start: d.slotStart, end: d.slotEnd }, d.resourceId));
  if (has('day_click') && component !== 'MobileMonthView') {
    const click = (d: string | { date: string; resourceId?: unknown }) =>
      typeof d === 'string'
        ? s.emit(node.id, 'day_click', { date: day(d) })
        : s.emit(node.id, 'day_click', withResource({ date: day(d.date) }, d.resourceId));
    props.onDayClick = click;
    if (component === 'DayView' || component === 'WeekView' || component === 'Schedule') props.onAllDaySlotClick = click;
  }
  if (has('slot_select'))
    props.onSlotDragEnd = (a: string | { rangeStart: string; rangeEnd: string; resourceId?: unknown }, b?: string) =>
      typeof a === 'string'
        ? s.emit(node.id, 'slot_select', { start: a, end: String(b) })
        : s.emit(node.id, 'slot_select', withResource({ start: a.rangeStart, end: a.rangeEnd }, a.resourceId));
  const el = <C {...props} />;
  if (!wrapper) return el;
  const settings: Obj = {};
  if (node.props.firstDayOfWeek !== undefined) settings.firstDayOfWeek = node.props.firstDayOfWeek;
  if (node.props.weekendDays !== undefined) settings.weekendDays = node.props.weekendDays;
  if (node.props.locale !== undefined) settings.locale = node.props.locale;
  return <Dates.DatesProvider settings={settings}>{el}</Dates.DatesProvider>;
}

export default function DatesChunk({ kind, ...p }: AdapterProps & { kind: 'dates' | 'schedule' }) {
  return kind === 'dates' ? <DatesView {...p} /> : <ScheduleView {...p} />;
}


// Charts: every @mantine/charts component (lazy-loaded chunk) driven by typed wire props.
// No callbacks cross the protocol: formatters come from the `valueFormat` allowlist and
// click events are emitted as typed indexes/names that Python resolves against its own data.
import { lazy, Suspense, type ComponentType, type MouseEvent } from 'react';
import { Center, Loader } from '@mantine/core';
import { registerAdapter, baseProps, useSession, type AdapterProps } from '../runtime/node';
import type { JSONValue } from '../runtime/store';

// eslint-disable-next-line @typescript-eslint/no-explicit-any
const chartModule = () => import('@mantine/charts') as unknown as Promise<Record<string, ComponentType<any>>>;
const lazyCharts = new Map<string, ComponentType<Record<string, unknown>>>();
function lazyChart(name: string) {
  let C = lazyCharts.get(name);
  if (!C) {
    C = lazy(() => chartModule().then((m) => {
      const comp = m[name];
      if (!comp) throw new Error(`@mantine/charts has no ${name}`);
      return { default: comp };
    }));
    lazyCharts.set(name, C);
  }
  return C;
}

const PALETTE = ['blue.6', 'teal.6', 'orange.6', 'grape.6', 'red.6', 'cyan.6', 'lime.6', 'pink.6'];
const FORMATS: Record<string, (v: number) => string> = {
  default: (v) => String(v),
  integer: (v) => Math.round(v).toLocaleString(),
  one_decimal: (v) => v.toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 }),
  two_decimals: (v) => v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }),
  percent: (v) => `${(v * 100).toLocaleString(undefined, { maximumFractionDigits: 1 })}%`,
  percent_value: (v) => `${v.toLocaleString(undefined, { maximumFractionDigits: 1 })}%`,
  compact: (v) => new Intl.NumberFormat(undefined, { notation: 'compact', maximumFractionDigits: 1 }).format(v),
  bytes: (v) => {
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let i = 0;
    let x = Math.abs(v);
    while (x >= 1024 && i < u.length - 1) { x /= 1024; i++; }
    return `${v < 0 ? '-' : ''}${x.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${u[i]}`;
  },
  usd: (v) => v.toLocaleString(undefined, { style: 'currency', currency: 'USD' }),
  eur: (v) => v.toLocaleString(undefined, { style: 'currency', currency: 'EUR' }),
};

type Obj = Record<string, unknown>;
// Which Mantine prop carries recharts-level options (animation, click) per component.
const ANIM_KEYS: Record<string, string[]> = {
  LineChart: ['lineProps'], AreaChart: ['areaProps'], BarChart: ['barProps'],
  CompositeChart: ['lineProps', 'areaProps', 'barProps'], Sparkline: ['areaProps'],
  RadarChart: ['radarProps'], ScatterChart: ['scatterProps'], BubbleChart: ['scatterProps'],
  PieChart: ['pieProps'], DonutChart: ['pieProps'], FunnelChart: ['funnelProps'],
  RadialBarChart: ['radialBarProps'], Treemap: ['treemapProps'], SankeyChart: ['sankeyProps'],
  SunburstChart: ['sunburstChartProps'],
};
const ROOT_CLICK: Record<string, string> = {
  LineChart: 'lineChartProps', AreaChart: 'areaChartProps', BarChart: 'barChartProps',
  CompositeChart: 'composedChartProps', CandlestickChart: 'composedChartProps',
};
const WITH_SERIES = new Set(['LineChart', 'AreaChart', 'BarChart', 'CompositeChart', 'RadarChart']);
const DEFAULT_H: Record<string, number> = {
  LineChart: 240, AreaChart: 240, BarChart: 240, CompositeChart: 240, CandlestickChart: 240,
  ScatterChart: 240, BubbleChart: 240, RadarChart: 280, RadialBarChart: 280, Sparkline: 48,
};

function legendNames(type: string, props: Obj): string[] {
  const src = WITH_SERIES.has(type) ? props.series : props.data;
  return Array.isArray(src) ? (src as Obj[]).map((x) => String(x.name)) : [];
}

function Chart({ node, contract }: AdapterProps) {
  const session = useSession();
  const type = node.type;
  const C = lazyChart(contract?.renderer.component ?? type);
  const p = node.props;
  const props = baseProps(node, contract, ['maxPoints', 'yMin', 'yMax', 'animate', 'valueFormat']);
  const h = (p.h as number | string | undefined) ?? DEFAULT_H[type];
  if (h !== undefined) props.h = h;
  if (typeof p.valueFormat === 'string' && FORMATS[p.valueFormat]) props.valueFormatter = FORMATS[p.valueFormat];
  if (p.yMin !== undefined || p.yMax !== undefined) props.yAxisProps = { domain: [p.yMin ?? 'auto', p.yMax ?? 'auto'] };

  const anim = p.animate === true;
  for (const k of ANIM_KEYS[type] ?? []) props[k] = { ...(props[k] as Obj), isAnimationActive: anim };

  if (WITH_SERIES.has(type)) {
    props.series = (Array.isArray(p.series) ? (p.series as Obj[]) : []).map((s, i) => ({ color: PALETTE[i % PALETTE.length], ...s }));
  }
  if (Array.isArray(p.data) === false && type !== 'Heatmap' && type !== 'SankeyChart') props.data = [];

  const rows = Array.isArray(p.data) ? (p.data as Obj[]) : [];
  const emit = (name: string, payload: Record<string, JSONValue>) => session.emit(node.id, name, payload);
  const active = new Set(node.events);

  if (active.has('point_click') && ROOT_CLICK[type]) {
    const key = ROOT_CLICK[type];
    props[key] = {
      ...(props[key] as Obj),
      onClick: (state: { activeIndex?: string | number | null }) => {
        const i = Number(state?.activeIndex);
        if (Number.isInteger(i) && i >= 0 && i < rows.length) emit('point_click', { index: i });
      },
    };
  }
  if (active.has('slice_click')) {
    const key = type === 'FunnelChart' ? 'funnelProps' : 'pieProps';
    props[key] = {
      ...(props[key] as Obj),
      onClick: (_d: unknown, index: number) => {
        if (Number.isInteger(index) && index >= 0 && index < rows.length) emit('slice_click', { index });
      },
    };
  }
  if (active.has('bar_click') && type === 'BarsList') {
    props.getBarProps = (d: Obj) => ({
      style: { cursor: 'pointer' },
      onClick: () => {
        const i = rows.indexOf(d) >= 0 ? rows.indexOf(d) : rows.findIndex((r) => r.name === d.name && r.value === d.value);
        if (i >= 0) emit('bar_click', { index: i });
      },
    });
  }
  if (active.has('legend_click')) {
    const names = legendNames(type, p);
    const prev = props.onClick as ((e: MouseEvent<HTMLElement>) => void) | undefined;
    props.onClick = (e: MouseEvent<HTMLElement>) => {
      prev?.(e);
      const item = (e.target as HTMLElement).closest('.mantine-ChartLegend-legendItem, .recharts-legend-item');
      const list = item?.parentElement;
      if (!item || !list) return;
      const items = Array.from(list.children).filter((c) => c.matches('.mantine-ChartLegend-legendItem, .recharts-legend-item'));
      const name = names[items.indexOf(item)];
      if (name !== undefined) emit('legend_click', { series: name });
    };
  }
  return (
    <Suspense fallback={<Center h={typeof h === 'number' ? h : 240}><Loader size="sm" /></Center>}>
      <C {...props} />
    </Suspense>
  );
}

registerAdapter('chart', (a: AdapterProps) => <Chart {...a} />);

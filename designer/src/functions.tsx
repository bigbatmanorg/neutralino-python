// The logic view (F05): functions panel (discover a module, parameter
// metadata, stale warnings, inspect by running behind an approval dialog),
// bindings list and binding editor, state panel, and the Quick GUI wizard.
// Every change is a command (set_function, set_binding, set_state, remove_*);
// Python validates it and the view shows Python's diagnostics.
import { useState, type ReactNode } from 'react';
import {
  Badge,
  Button,
  Checkbox,
  CloseButton,
  Group,
  Modal,
  ScrollArea,
  SegmentedControl,
  Select,
  Stack,
  Table,
  Text,
  TextInput,
  Textarea,
} from '@mantine/core';
import type { Controller, LogicTab } from './controller.ts';
import {
  ARG_KINDS,
  CONCURRENCY,
  CONVERSIONS,
  INTENTS,
  NOTIFY_LEVELS,
  bindableParams,
  diagnosticsOf,
  editParameter,
  emptyOutput,
  eventsOf,
  nodeChoices,
  outputProps,
  parseConstraints,
  summarizeCommands,
  type ArgDraft,
  type ArgKind,
  type BindingDraft,
  type OutputDraft,
  type OutputKind,
} from './logic.ts';
import type { FunctionDescriptor, FunctionParameter, Json, PyDiagnostic } from './types.ts';

const COMBO = { withinPortal: true } as const;

function DiagList({ items, testid }: { items: PyDiagnostic[]; testid: string }) {
  if (!items.length) return null;
  return (
    <Stack gap={0} data-testid={testid}>
      {items.map((d, i) => (
        // a diagnostic without a severity is an error (refused edits)
        <Text key={i} size="xs" c={d.severity === 'warning' ? 'orange' : d.severity === 'info' ? 'dimmed' : 'red'} data-testid={`${testid}-item`} data-code={d.code}>
          {d.code}
          {d.line ? ` (line ${d.line})` : ''}
          {d.path ? ` ${d.path}` : ''}: {d.message}
        </Text>
      ))}
    </Stack>
  );
}

const sig = (f: FunctionDescriptor) =>
  `${f.callable}(${f.parameters.map((p) => `${p.kind === 'var_positional' ? '*' : p.kind === 'var_keyword' ? '**' : ''}${p.name}${p.type ? `: ${p.type}` : ''}${p.required ? '' : ' = …'}`).join(', ')})${f.returns ? ` -> ${f.returns}` : ''}`;

// ------------------------------------------------------------------ functions panel
function ParamRow({ ctl, fn, p }: { ctl: Controller; fn: FunctionDescriptor; p: FunctionParameter }) {
  const widgets = [...ctl.catalogue.keys()].sort();
  const [type, setType] = useState(p.type);
  const [min, setMin] = useState(p.constraints?.min?.toString() ?? '');
  const [max, setMax] = useState(p.constraints?.max?.toString() ?? '');
  const [options, setOptions] = useState((p.constraints?.options ?? []).map((o) => (typeof o === 'string' ? o : JSON.stringify(o))).join('\n'));
  const [err, setErr] = useState<string | null>(null);
  const tid = `param-${fn.id}-${p.name}`;
  const save = (edit: Parameters<typeof editParameter>[2]) => void ctl.updateFunction(editParameter(fn, p.name, edit));
  const saveConstraints = () => {
    const r = parseConstraints(min, max, options);
    if ('error' in r) return setErr(r.error);
    setErr(null);
    const keep = { ...(p.constraints ?? {}) };
    delete keep.min;
    delete keep.max;
    delete keep.options;
    const next = { ...keep, ...r.constraints };
    if (JSON.stringify(next) !== JSON.stringify(p.constraints ?? {})) save({ constraints: next });
  };
  const variadic = p.kind === 'var_positional' || p.kind === 'var_keyword';
  return (
    <Table.Tr data-testid={tid}>
      <Table.Td>
        <Text size="xs" fw={600}>{p.name}</Text>
        <Text size="xs" c="dimmed">
          {p.kind.replace(/_/g, ' ')}
          {p.required ? ', required' : p.default_known === false ? ', default not a literal' : `, default ${JSON.stringify(p.default ?? null)}`}
        </Text>
        {variadic && <Text size="xs" c="orange">needs a wrapper function to bind</Text>}
      </Table.Td>
      <Table.Td>
        <TextInput size="xs" data-testid={`${tid}-type`} value={type} placeholder="no annotation" onChange={(e) => setType(e.currentTarget.value)} onBlur={() => type !== p.type && save({ type })} />
      </Table.Td>
      <Table.Td>
        <Select size="xs" w={100} data-testid={`${tid}-intent`} data={INTENTS} value={p.intent ?? 'none'} allowDeselect={false} comboboxProps={COMBO} onChange={(v) => v && v !== (p.intent ?? 'none') && save({ intent: v as FunctionParameter['intent'] })} />
      </Table.Td>
      <Table.Td>
        <Select size="xs" w={130} searchable clearable data-testid={`${tid}-widget`} placeholder="inferred" data={widgets} value={p.widget ?? null} comboboxProps={COMBO} onChange={(v) => (v ?? null) !== (p.widget ?? null) && save({ widget: v })} />
      </Table.Td>
      <Table.Td>
        <Checkbox size="xs" data-testid={`${tid}-secret`} checked={!!p.secret} onChange={(e) => save({ secret: e.currentTarget.checked })} aria-label="secret" />
      </Table.Td>
      <Table.Td>
        <Group gap={2} wrap="nowrap" align="flex-start">
          <TextInput size="xs" w={52} placeholder="min" data-testid={`${tid}-min`} value={min} onChange={(e) => setMin(e.currentTarget.value)} onBlur={saveConstraints} />
          <TextInput size="xs" w={52} placeholder="max" data-testid={`${tid}-max`} value={max} onChange={(e) => setMax(e.currentTarget.value)} onBlur={saveConstraints} />
          <Textarea size="xs" w={110} autosize minRows={1} maxRows={4} placeholder="options, one per line" data-testid={`${tid}-options`} value={options} onChange={(e) => setOptions(e.currentTarget.value)} onBlur={saveConstraints} />
        </Group>
        {err && <Text size="xs" c="red">{err}</Text>}
      </Table.Td>
    </Table.Tr>
  );
}

function FunctionRow({ ctl, fn }: { ctl: Controller; fn: FunctionDescriptor }) {
  const [open, setOpen] = useState(false);
  const stale = diagnosticsOf(ctl.stale, fn.id);
  const used = (ctl.sync.view?.bindings ?? []).filter((b) => b.function === fn.id).map((b) => b.id);
  return (
    <div className="dz-fn" data-testid={`fn-row-${fn.id}`} data-stale={stale.map((d) => d.code).join(' ') || undefined}>
      <Group gap={6} wrap="nowrap" justify="space-between">
        <button type="button" className="dz-link" data-testid={`fn-toggle-${fn.id}`} onClick={() => setOpen(!open)} title="Parameters">
          {open ? '▾' : '▸'} <code>{sig(fn)}</code>
        </button>
        <Group gap={4} wrap="nowrap">
          <Badge size="xs" variant="light">{fn.execution}</Badge>
          {fn.discovery && <Badge size="xs" variant="outline" color={fn.discovery === 'dynamic' ? 'orange' : 'gray'}>{fn.discovery}</Badge>}
          {fn.override && <Badge size="xs" variant="outline" color="grape" title="Your parameter metadata wins over rediscovery">edited</Badge>}
          <Button size="compact-xs" data-testid={`btn-bind-${fn.id}`} disabled={!ctl.page} onClick={() => ctl.newBinding(fn.id)}>Bind…</Button>
          <Button size="compact-xs" variant="subtle" color="red" data-testid={`btn-remove-fn-${fn.id}`} title={used.length ? `also removes bindings ${used.join(', ')}` : 'Remove'} onClick={() => void ctl.removeFunction(fn.id, used.length > 0)}>
            Remove
          </Button>
        </Group>
      </Group>
      <Text size="xs" c="dimmed">
        {fn.module}
        {fn.origin ? ` · ${fn.origin.path}:${fn.origin.line}` : ''}
        {used.length ? ` · bound by ${used.join(', ')}` : ''}
      </Text>
      {fn.description && <Text size="xs" lineClamp={2}>{fn.description}</Text>}
      <DiagList items={stale} testid={`fn-stale-${fn.id}`} />
      {open && (
        <Table withRowBorders={false} verticalSpacing={2} horizontalSpacing={4} className="dz-params" data-testid={`fn-params-${fn.id}`}>
          <Table.Thead>
            <Table.Tr>
              <Table.Th>parameter</Table.Th>
              <Table.Th>type</Table.Th>
              <Table.Th>intent</Table.Th>
              <Table.Th>widget</Table.Th>
              <Table.Th>secret</Table.Th>
              <Table.Th>constraints</Table.Th>
            </Table.Tr>
          </Table.Thead>
          <Table.Tbody>
            {fn.parameters.map((p) => (
              <ParamRow key={`${p.name}:${JSON.stringify(p)}`} ctl={ctl} fn={fn} p={p} />
            ))}
          </Table.Tbody>
        </Table>
      )}
    </div>
  );
}

function Discovered({ ctl }: { ctl: Controller }) {
  const d = ctl.discovery;
  const r = d.result;
  if (!r && !d.error) return null;
  const known = new Map(ctl.functions.map((f) => [`${f.module}:${f.callable}`, f]));
  return (
    <div className="dz-discovery" data-testid="discovery" data-dynamic={String(d.dynamic)}>
      <Text size="xs" fw={600}>
        {d.dynamic ? 'Inspected by running' : 'Discovered (static, not imported)'}: {d.target}
      </Text>
      {d.error && <Text size="xs" c="red" data-testid="discovery-error">{d.error}</Text>}
      {r && <DiagList items={r.diagnostics.filter((x) => !x.function)} testid="discovery-diagnostics" />}
      {r?.functions.map((f) => {
        const mine = known.get(`${f.module}:${f.callable}`);
        const changed = mine && mine.signature_fingerprint !== f.signature_fingerprint;
        return (
          <Group key={f.callable} gap={6} wrap="nowrap" justify="space-between" data-testid={`discovered-${f.callable}`}>
            <div style={{ minWidth: 0 }}>
              <Text size="xs" truncate><code>{sig(f)}</code></Text>
              <DiagList items={r.diagnostics.filter((x) => x.function === f.callable)} testid={`discovered-diagnostics-${f.callable}`} />
            </div>
            <Group gap={4} wrap="nowrap">
              {mine && <Badge size="xs" color={changed ? 'orange' : 'gray'}>{changed ? 'changed' : 'in design'}</Badge>}
              <Button size="compact-xs" variant="light" data-testid={`btn-add-fn-${f.callable}`} onClick={() => void ctl.addFunctions([f])}>
                {mine ? 'Update' : 'Add'}
              </Button>
            </Group>
          </Group>
        );
      })}
      {r && r.functions.length > 1 && (
        <Button size="compact-xs" mt={4} data-testid="btn-add-functions" onClick={() => void ctl.addFunctions(r.functions)}>
          Add all {r.functions.length}
        </Button>
      )}
      {r && !r.functions.length && <Text size="xs" c="dimmed">No top-level functions found.</Text>}
    </div>
  );
}

export function FunctionsPanel({ ctl }: { ctl: Controller }) {
  const [target, setTarget] = useState(ctl.discovery.target);
  const open = !!ctl.sync.confirmed?.project;
  const busy = !!ctl.busy;
  return (
    <div className="dz-pane" data-testid="functions-panel">
      <Group gap={4} align="flex-end" wrap="nowrap">
        <TextInput
          size="xs"
          style={{ flex: 1 }}
          label="Module (a .py path in the project)"
          placeholder="my_app/logic.py"
          data-testid="discover-target"
          value={target}
          onChange={(e) => setTarget(e.currentTarget.value)}
          onKeyDown={(e) => e.key === 'Enter' && target.trim() && void ctl.discover(target.trim())}
        />
        <Button size="xs" data-testid="btn-discover" disabled={!open || busy || !target.trim()} onClick={() => void ctl.discover(target.trim())}>
          Discover
        </Button>
        <Button size="xs" variant="default" color="orange" data-testid="btn-inspect" disabled={!open || busy || !target.trim()} onClick={() => ctl.askInspect(target.trim())}>
          Inspect by running…
        </Button>
        <Button size="xs" variant="default" data-testid="btn-stale" disabled={!open} onClick={() => void ctl.refreshStale()}>
          Check for changes
        </Button>
      </Group>
      <ScrollArea className="dz-scroll">
        <Discovered ctl={ctl} />
        <Text size="xs" fw={600} mt={6}>Functions in the design</Text>
        {ctl.functions.map((f) => (
          <FunctionRow key={`${f.id}:${f.signature_fingerprint ?? ''}`} ctl={ctl} fn={f} />
        ))}
        {!ctl.functions.length && <Text size="xs" c="dimmed">None yet: discover a module and add its functions.</Text>}
        <DiagList items={ctl.stale.filter((d) => !d.function || !ctl.functions.some((f) => f.id === d.function))} testid="stale-other" />
      </ScrollArea>
    </div>
  );
}

export function InspectDialog({ ctl }: { ctl: Controller }) {
  const target = ctl.inspectAsk;
  return (
    <Modal opened={!!target} onClose={() => ctl.cancelInspect()} title="Inspect by running?" centered>
      <div data-testid="dialog-inspect">
        <Text size="sm">
          This imports <code>{target}</code> with the project's Python in a separate process to read the real signatures. Importing runs the module's top-level code
          (and everything it imports) with your user's rights. A separate process is not a sandbox. It is stopped after 20 seconds.
        </Text>
        <Group justify="flex-end" mt="md">
          <Button variant="default" data-testid="btn-inspect-cancel" onClick={() => ctl.cancelInspect()}>Cancel</Button>
          <Button color="orange" data-testid="btn-inspect-confirm" onClick={() => void ctl.inspectApproved()}>Import and inspect</Button>
        </Group>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------------ binding editor
interface Pickers {
  nodes: { value: string; label: string }[];
  typeOf: (id: string) => string | undefined;
  propsOf: (id: string) => string[];
  outPropsOf: (id: string) => string[];
  eventsOf: (id: string) => string[];
  tables: { value: string; label: string }[];
  stateKeys: string[];
  routes: string[];
}

function usePickers(ctl: Controller): Pickers {
  const root = ctl.page?.root;
  const all = nodeChoices(root);
  const typeOf = (id: string) => all.find((n) => n.value === id)?.type;
  const entry = (id: string) => {
    const t = typeOf(id);
    return t ? ctl.catalogue.get(t) : undefined;
  };
  return {
    nodes: all.map(({ value, label }) => ({ value, label })),
    typeOf,
    propsOf: (id) => (entry(id)?.props ?? []).map((p) => p.name),
    outPropsOf: (id) => outputProps(entry(id)),
    eventsOf: (id) => eventsOf(entry(id)),
    tables: nodeChoices(root, (t) => /Table/.test(t)).map(({ value, label }) => ({ value, label })),
    stateKeys: Object.keys(ctl.sync.view?.state ?? {}),
    routes: (ctl.sync.view?.pages ?? []).map((p) => p.route ?? '/'),
  };
}

/** A searchable select of names (empty value = none). */
function Pick({ testid, data, value, onChange, placeholder, w = 140, label }: { testid: string; data: (string | { value: string; label: string })[]; value: string; onChange: (v: string) => void; placeholder?: string; w?: number; label?: string }) {
  return (
    <Select
      size="xs"
      w={w}
      label={label}
      searchable
      clearable
      data-testid={testid}
      placeholder={placeholder}
      data={data}
      value={value || null}
      onChange={(v) => onChange(v ?? '')}
      comboboxProps={COMBO}
      nothingFoundMessage="nothing"
    />
  );
}

function ArgRow({ p, a, set, pk }: { p: FunctionParameter; a: ArgDraft; set: (a: ArgDraft) => void; pk: Pickers }) {
  const tid = `binding-arg-${p.name}`;
  const up = (patch: Partial<ArgDraft>) => set({ ...a, ...patch });
  const transform = a.kind !== 'omit' && a.kind !== 'null' && a.kind !== 'literal';
  return (
    <div className="dz-arg" data-testid={tid} data-kind={a.kind}>
      <Group gap={4} wrap="wrap" align="flex-end">
        <div style={{ width: 120 }}>
          <Text size="xs" fw={600}>{p.name}{p.required ? ' *' : ''}</Text>
          <Text size="xs" c="dimmed" truncate>{p.type || 'no annotation'}{p.secret ? ' · secret' : ''}{p.intent && p.intent !== 'none' ? ` · ${p.intent}` : ''}</Text>
        </div>
        <Select size="xs" w={150} searchable data-testid={`${tid}-kind`} data={ARG_KINDS} value={a.kind} allowDeselect={false} comboboxProps={COMBO} onChange={(v) => v && up({ kind: v as ArgKind })} />
        {a.kind === 'literal' && <TextInput size="xs" w={180} data-testid={`${tid}-text`} placeholder={p.type || 'JSON or text'} value={a.text} onChange={(e) => up({ text: e.currentTarget.value })} />}
        {a.kind === 'component' && (
          <>
            <Pick testid={`${tid}-node`} data={pk.nodes} value={a.node} placeholder="component" onChange={(v) => up({ node: v, property: v && pk.propsOf(v).includes('value') ? 'value' : '' })} />
            <Pick testid={`${tid}-property`} w={110} data={a.node ? pk.propsOf(a.node) : []} value={a.property} placeholder="property" onChange={(v) => up({ property: v })} />
          </>
        )}
        {a.kind === 'state' && <Pick testid={`${tid}-state`} data={pk.stateKeys} value={a.name} placeholder="state key" onChange={(v) => up({ name: v })} />}
        {a.kind === 'event' && <TextInput size="xs" w={140} data-testid={`${tid}-path`} placeholder="event field (value)" value={a.path} onChange={(e) => up({ path: e.currentTarget.value })} />}
        {a.kind === 'selection' && (
          <>
            <Pick testid={`${tid}-node`} data={pk.tables} value={a.node} placeholder="table" onChange={(v) => up({ node: v })} />
            <TextInput size="xs" w={110} data-testid={`${tid}-path`} placeholder="row field" value={a.path} onChange={(e) => up({ path: e.currentTarget.value })} />
          </>
        )}
        {transform && (
          <>
            <TextInput size="xs" w={90} data-testid={`${tid}-tpath`} placeholder="field path" title="Take a field of the value: name, items.0.id" value={a.tpath} onChange={(e) => up({ tpath: e.currentTarget.value })} />
            <Select size="xs" w={80} clearable data-testid={`${tid}-convert`} placeholder="as is" data={CONVERSIONS} value={a.convert || null} comboboxProps={COMBO} onChange={(v) => up({ convert: (v ?? '') as ArgDraft['convert'] })} />
          </>
        )}
      </Group>
    </div>
  );
}

const OUTPUT_KINDS: { value: OutputKind; label: string }[] = [
  { value: 'component', label: 'component property' },
  { value: 'state', label: 'state' },
  { value: 'notify', label: 'notification' },
  { value: 'navigate', label: 'go to page' },
];

function OutputRow({ i, o, set, remove, pk }: { i: number; o: OutputDraft; set: (o: OutputDraft) => void; remove: () => void; pk: Pickers }) {
  const tid = `binding-output-${i}`;
  const up = (patch: Partial<OutputDraft>) => set({ ...o, ...patch });
  return (
    <Group gap={4} wrap="wrap" align="flex-end" data-testid={tid} data-kind={o.kind}>
      <Select size="xs" w={150} searchable data-testid={`${tid}-kind`} data={OUTPUT_KINDS} value={o.kind} allowDeselect={false} comboboxProps={COMBO} onChange={(v) => v && set({ ...emptyOutput(v as OutputKind) })} />
      {o.kind === 'component' && (
        <>
          <Pick testid={`${tid}-node`} data={pk.nodes} value={o.node} placeholder="component" onChange={(v) => up({ node: v, property: v ? (pk.outPropsOf(v).find((x) => ['log', 'text', 'value', 'data'].includes(x)) ?? '') : '' })} />
          <Pick testid={`${tid}-property`} w={110} data={o.node ? pk.outPropsOf(o.node) : []} value={o.property} placeholder="property" onChange={(v) => up({ property: v })} />
        </>
      )}
      {o.kind === 'state' && <Pick testid={`${tid}-key`} data={pk.stateKeys} value={o.key} placeholder="state key" onChange={(v) => up({ key: v })} />}
      {(o.kind === 'component' || o.kind === 'state') && (
        <TextInput size="xs" w={90} data-testid={`${tid}-path`} placeholder="result field" value={o.path} onChange={(e) => up({ path: e.currentTarget.value })} />
      )}
      {o.kind === 'notify' && <Select size="xs" w={100} clearable data-testid={`${tid}-level`} placeholder="info" data={[...NOTIFY_LEVELS]} value={o.level || null} comboboxProps={COMBO} onChange={(v) => up({ level: (v ?? '') as OutputDraft['level'] })} />}
      {o.kind === 'navigate' && <Pick testid={`${tid}-route`} data={pk.routes} value={o.route} placeholder="route" onChange={(v) => up({ route: v })} />}
      <CloseButton size="sm" data-testid={`${tid}-remove`} title="Remove output" onClick={remove} />
    </Group>
  );
}

export function BindingEditor({ ctl, d }: { ctl: Controller; d: BindingDraft }) {
  const fn = ctl.functions.find((f) => f.id === d.function);
  const pk = usePickers(ctl);
  const set = (patch: Partial<BindingDraft>) => ctl.setBindingDraft({ ...d, ...patch });
  if (!fn)
    return (
      <div data-testid="binding-editor">
        <Text size="xs" c="red">The function {d.function} is not in the design.</Text>
      </div>
    );
  const params = bindableParams(fn);
  const skipped = fn.parameters.filter((p) => !params.includes(p));
  return (
    <div className="dz-binding-editor" data-testid="binding-editor" data-binding={d.id}>
      <Group gap={6} align="flex-end" wrap="wrap">
        <TextInput size="xs" w={170} label="Binding id" data-testid="binding-id" value={d.id} onChange={(e) => set({ id: e.currentTarget.value })} />
        <Text size="xs" mb={6}>calls <code>{fn.callable}</code> ({fn.execution}) on page <code>{d.page}</code></Text>
      </Group>
      <Text size="xs" fw={600} mt={6}>When</Text>
      <Group gap={4} align="flex-end" wrap="wrap">
        <SegmentedControl
          size="xs"
          data-testid="binding-trigger"
          data-value={d.trigger}
          value={d.trigger}
          onChange={(v) => set({ trigger: v as BindingDraft['trigger'] })}
          data={[
            { value: 'event', label: 'a component event' },
            { value: 'page_build', label: 'the page is built' },
          ]}
        />
        {d.trigger === 'event' && (
          <>
            <Pick testid="binding-trigger-node" data={pk.nodes.filter((n) => pk.eventsOf(n.value).length)} value={d.node} placeholder="component" onChange={(v) => set({ node: v, event: v ? (pk.eventsOf(v).includes('click') ? 'click' : (pk.eventsOf(v)[0] ?? '')) : '' })} />
            <Pick testid="binding-trigger-event" w={110} data={d.node ? pk.eventsOf(d.node) : []} value={d.event} placeholder="event" onChange={(v) => set({ event: v })} />
          </>
        )}
      </Group>
      <Text size="xs" fw={600} mt={6}>Arguments</Text>
      {params.map((p) => (
        <ArgRow key={p.name} p={p} a={d.args[p.name] ?? { kind: 'omit', text: '', node: '', property: '', name: '', path: '', tpath: '', convert: '' }} pk={pk} set={(a) => set({ args: { ...d.args, [p.name]: a } })} />
      ))}
      {skipped.length > 0 && (
        <Text size="xs" c="dimmed">
          Not bound here: {skipped.map((p) => (p.name === 'ctx' ? 'ctx (the call context, passed by the generated code)' : `${p.name} (variadic: use a wrapper)`)).join(', ')}
        </Text>
      )}
      <Text size="xs" fw={600} mt={6}>Result goes to</Text>
      {d.outputs.map((o, i) => (
        <OutputRow
          key={i}
          i={i}
          o={o}
          pk={pk}
          set={(x) => set({ outputs: d.outputs.map((y, j) => (j === i ? x : y)) })}
          remove={() => set({ outputs: d.outputs.filter((_, j) => j !== i) })}
        />
      ))}
      <Button size="compact-xs" variant="light" mt={2} data-testid="btn-add-output" onClick={() => set({ outputs: [...d.outputs, emptyOutput()] })}>
        Add output
      </Button>
      <Text size="xs" fw={600} mt={6}>While it runs</Text>
      <Group gap={4} align="flex-end" wrap="wrap">
        <Select size="xs" w={130} label="repeated clicks" data-testid="binding-concurrency" data={CONCURRENCY.map((c) => ({ value: c, label: c.replace('_', ' ') }))} value={d.concurrency} allowDeselect={false} comboboxProps={COMBO} onChange={(v) => v && set({ concurrency: v as BindingDraft['concurrency'] })} />
        <Pick testid="binding-loading" label="loading on" data={pk.nodes.filter((n) => pk.propsOf(n.value).some((x) => x === 'loading' || x === 'disabled'))} value={d.loading} placeholder="none" onChange={(v) => set({ loading: v })} />
        {(fn.execution === 'generator' || fn.execution === 'async_generator') && (
          <>
            <Pick testid="binding-progress-node" label="progress to" data={pk.nodes} value={d.progressNode} placeholder="none" onChange={(v) => set({ progressNode: v, progressProperty: v && pk.propsOf(v).includes('value') ? 'value' : '' })} />
            <Pick testid="binding-progress-property" label="property" w={100} data={d.progressNode ? pk.propsOf(d.progressNode) : []} value={d.progressProperty} onChange={(v) => set({ progressProperty: v })} />
          </>
        )}
      </Group>
      <Group gap={4} align="flex-end" wrap="wrap" mt={4}>
        <Select
          size="xs"
          w={130}
          label="on error"
          data-testid="binding-error"
          data={[
            { value: 'notify', label: 'notification' },
            { value: 'component', label: 'component property' },
            { value: 'none', label: 'default (log)' },
          ]}
          value={d.error}
          allowDeselect={false}
          comboboxProps={COMBO}
          onChange={(v) => v && set({ error: v as BindingDraft['error'] })}
        />
        {d.error === 'component' && (
          <>
            <Pick testid="binding-error-node" label="component" data={pk.nodes} value={d.errorNode} onChange={(v) => set({ errorNode: v, errorProperty: v && pk.propsOf(v).includes('error') ? 'error' : v && pk.propsOf(v).includes('text') ? 'text' : '' })} />
            <Pick testid="binding-error-property" label="property" w={100} data={d.errorNode ? pk.propsOf(d.errorNode) : []} value={d.errorProperty} onChange={(v) => set({ errorProperty: v })} />
          </>
        )}
        <Pick testid="binding-cancel-node" label="cancel with" data={pk.nodes.filter((n) => pk.eventsOf(n.value).length)} value={d.cancelNode} placeholder="none" onChange={(v) => set({ cancelNode: v, cancelEvent: v ? (pk.eventsOf(v).includes('click') ? 'click' : (pk.eventsOf(v)[0] ?? '')) : '' })} />
        {d.cancelNode && <Pick testid="binding-cancel-event" label="event" w={100} data={pk.eventsOf(d.cancelNode)} value={d.cancelEvent} onChange={(v) => set({ cancelEvent: v })} />}
      </Group>
      {fn.execution === 'sync' && d.cancelNode && (
        <Text size="xs" c="dimmed">A sync function cannot be stopped: cancel drops its late result (and sets ctx.cancelled when it takes ctx).</Text>
      )}
      <Group justify="flex-end" gap={6} mt="sm">
        <Button size="xs" variant="default" data-testid="btn-binding-cancel" onClick={() => ctl.cancelBinding()}>Cancel</Button>
        <Button size="xs" data-testid="btn-binding-save" onClick={() => void ctl.saveBinding()}>Save binding</Button>
      </Group>
    </div>
  );
}

function triggerText(b: { trigger: { node?: string; event?: string; lifecycle?: string } }) {
  return b.trigger.lifecycle ? 'page build' : `${b.trigger.node}.${b.trigger.event}`;
}

export function BindingsPanel({ ctl }: { ctl: Controller }) {
  const bindings = ctl.sync.view?.bindings ?? [];
  const d = ctl.bindingDraft;
  return (
    <div className="dz-pane" data-testid="bindings-panel">
      <ScrollArea className="dz-scroll">
        {d && <BindingEditor key={`${ctl.editingBinding ?? 'new'}:${d.function}`} ctl={ctl} d={d} />}
        <Text size="xs" fw={600} mt={6}>Bindings</Text>
        {bindings.map((b) => (
          <Group key={b.id} gap={4} wrap="nowrap" justify="space-between" data-testid={`binding-row-${b.id}`}>
            <Text size="xs" truncate>
              <code>{b.id}</code>: {triggerText(b as never)} → {b.function}({Object.keys(b.arguments ?? {}).join(', ')}) on {b.page}
            </Text>
            <Group gap={2} wrap="nowrap">
              <Button size="compact-xs" variant="subtle" data-testid={`btn-edit-binding-${b.id}`} onClick={() => ctl.editBinding(b.id)}>Edit</Button>
              <Button size="compact-xs" variant="subtle" color="red" data-testid={`btn-remove-binding-${b.id}`} onClick={() => void ctl.removeBinding(b.id)}>Remove</Button>
            </Group>
          </Group>
        ))}
        {!bindings.length && <Text size="xs" c="dimmed">No bindings. Use Bind… on a function (select the trigger component first).</Text>}
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ state panel
export function StatePanel({ ctl }: { ctl: Controller }) {
  const state = ctl.sync.view?.state ?? {};
  const [name, setName] = useState('');
  const [text, setText] = useState('');
  const [err, setErr] = useState<string | null>(null);
  const parsed = (): { value: Json } | null => {
    try {
      return { value: JSON.parse(text) as Json };
    } catch {
      return null;
    }
  };
  const add = () => {
    const v = parsed();
    if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) return setErr('the key is a Python identifier');
    if (!v) return setErr('the value is JSON: 0, "text", [], {"a": 1}, null');
    setErr(null);
    void ctl.setStateValue(name, v.value).then((o) => o === 'ok' && (setName(''), setText('')));
  };
  return (
    <div className="dz-pane" data-testid="state-panel">
      <Text size="xs" c="dimmed">App state (<code>ui.State</code>): initial values, readable and writable by bindings.</Text>
      <ScrollArea className="dz-scroll">
        {Object.entries(state).map(([k, v]) => (
          <StateRow key={`${k}:${JSON.stringify(v)}`} ctl={ctl} name={k} value={v} />
        ))}
        {!Object.keys(state).length && <Text size="xs" c="dimmed">No state keys.</Text>}
        <Group gap={4} mt="sm" align="flex-end" wrap="nowrap">
          <TextInput size="xs" label="key" data-testid="state-new-name" value={name} onChange={(e) => setName(e.currentTarget.value)} />
          <TextInput size="xs" label="initial value (JSON)" data-testid="state-new-value" style={{ flex: 1 }} value={text} onChange={(e) => setText(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && add()} />
          <Button size="xs" data-testid="btn-add-state" disabled={!name || !text} onClick={add}>Set</Button>
        </Group>
        {err && <Text size="xs" c="red" data-testid="state-error">{err}</Text>}
      </ScrollArea>
    </div>
  );
}

function StateRow({ ctl, name, value }: { ctl: Controller; name: string; value: Json }) {
  const [text, setText] = useState(JSON.stringify(value));
  const [err, setErr] = useState(false);
  const commit = () => {
    try {
      const v = JSON.parse(text) as Json;
      setErr(false);
      if (JSON.stringify(v) !== JSON.stringify(value)) void ctl.setStateValue(name, v);
    } catch {
      setErr(true);
    }
  };
  return (
    <Group gap={4} wrap="nowrap" data-testid={`state-row-${name}`}>
      <Text size="xs" w={120} truncate><code>{name}</code></Text>
      <TextInput size="xs" style={{ flex: 1 }} data-testid={`state-value-${name}`} value={text} error={err ? 'not JSON' : undefined} onChange={(e) => setText(e.currentTarget.value)} onBlur={commit} onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()} />
      <CloseButton size="sm" data-testid={`state-remove-${name}`} title="Remove" onClick={() => void ctl.removeStateValue(name)} />
    </Group>
  );
}

// ------------------------------------------------------------------ the logic view
const TABS: { value: LogicTab; label: string }[] = [
  { value: 'functions', label: 'Functions' },
  { value: 'bindings', label: 'Bindings' },
  { value: 'state', label: 'State' },
];

export function LogicView({ ctl }: { ctl: Controller }): ReactNode {
  if (!ctl.logic.open) return null;
  const tab = ctl.logic.tab;
  return (
    <div className="dz-logic" data-testid="logic-view" data-tab={tab}>
      <Group justify="space-between" wrap="nowrap" className="dz-logic-head">
        <SegmentedControl size="xs" data-testid="logic-tabs" value={tab} onChange={(v) => ctl.setLogicTab(v as LogicTab)} data={TABS} />
        <Button size="compact-xs" variant="default" data-testid="btn-logic-close" onClick={() => ctl.closeLogic()}>Back to the canvas</Button>
      </Group>
      <DiagList items={ctl.diagnostics} testid="logic-diagnostics" />
      <div className="dz-logic-body">
        {tab === 'functions' && <FunctionsPanel ctl={ctl} />}
        {tab === 'bindings' && <BindingsPanel ctl={ctl} />}
        {tab === 'state' && <StatePanel ctl={ctl} />}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ Quick GUI wizard
const STEPS = ['file', 'choose', 'confirm', 'preview', 'done'] as const;

export function QuickGuiWizard({ ctl }: { ctl: Controller }) {
  const q = ctl.quick;
  const [file, setFile] = useState('');
  const busy = !!ctl.busy;
  const fns = q.discovery?.functions ?? [];
  const chosen = fns.filter((f) => q.chosen.includes(f.callable));
  const summary = q.preview ? summarizeCommands(q.preview.commands) : null;
  return (
    <Modal opened={q.open} onClose={() => ctl.closeQuick()} title="Quick GUI from a Python file" size="xl" centered>
      <Stack gap="xs" data-testid="quickgui-wizard" data-step={q.step}>
        <Text size="xs" c="dimmed">
          Step {STEPS.indexOf(q.step) + 1} of 5: {['choose a file', 'choose functions', 'check parameters and results', 'preview', 'done'][STEPS.indexOf(q.step)]}
        </Text>
        {q.step === 'file' && (
          <>
            <Text size="sm">A .py file of this project. It is read, not imported: nothing in it runs.</Text>
            <Group gap={4} align="flex-end" wrap="nowrap">
              <TextInput size="xs" style={{ flex: 1 }} label="File" placeholder="my_app/tools.py" data-testid="quickgui-file" value={file} onChange={(e) => setFile(e.currentTarget.value)} onKeyDown={(e) => e.key === 'Enter' && file.trim() && void ctl.quickDiscover(file.trim())} />
              <Button size="xs" data-testid="btn-quickgui-discover" disabled={busy || !file.trim() || !ctl.sync.confirmed?.project} onClick={() => void ctl.quickDiscover(file.trim())}>
                Discover
              </Button>
            </Group>
          </>
        )}
        {q.step === 'choose' && (
          <>
            <DiagList items={q.discovery?.diagnostics.filter((d) => !d.function) ?? []} testid="quickgui-diagnostics" />
            {fns.map((f) => (
              <Checkbox
                key={f.callable}
                size="xs"
                data-testid={`quickgui-fn-${f.callable}`}
                checked={q.chosen.includes(f.callable)}
                onChange={(e) => ctl.quickChoose(e.currentTarget.checked ? [...q.chosen, f.callable] : q.chosen.filter((x) => x !== f.callable))}
                label={<code>{sig(f)}</code>}
              />
            ))}
            {!fns.length && <Text size="xs" c="red">No top-level functions found in {q.file}.</Text>}
          </>
        )}
        {q.step === 'confirm' && (
          <ScrollArea.Autosize mah={360}>
            {chosen.map((f) => (
              <div key={f.callable} className="dz-prop" data-testid={`quickgui-confirm-${f.callable}`}>
                <Text size="xs" fw={600}><code>{sig(f)}</code> · {f.execution}</Text>
                {f.parameters.map((p) => (
                  <Text key={p.name} size="xs">
                    {p.name}: {p.type || 'no annotation'}{p.required ? ' (required)' : ''}{p.intent ? ` · ${p.intent}` : ''}{p.constraints?.options ? ` · options ${p.constraints.options.map(String).join('/')}` : ''}
                  </Text>
                ))}
                <Text size="xs">result: {f.returns || 'not annotated (shown as JSON)'}</Text>
                <DiagList items={q.discovery?.diagnostics.filter((d) => d.function === f.callable) ?? []} testid={`quickgui-warnings-${f.callable}`} />
              </div>
            ))}
            <Text size="xs" c="dimmed">Side effects of these functions are not known: they run only when you run the app and use its forms.</Text>
          </ScrollArea.Autosize>
        )}
        {q.step === 'preview' && summary && (
          <div data-testid="quickgui-preview">
            <Text size="sm">Python plans {q.preview!.commands.length} change(s) to this project:</Text>
            <Text size="xs">Pages: {summary.pages.join(', ') || 'none'}</Text>
            <Text size="xs">Functions: {summary.functions.join(', ') || 'none'}</Text>
            <Text size="xs">Bindings: {summary.bindings.join(', ') || 'none'}</Text>
            <Text size="xs">Components: {summary.nodes}{summary.other.length ? ` · other: ${summary.other.join(', ')}` : ''}</Text>
            <ScrollArea.Autosize mah={220}>
              <pre className="dz-docs-example" data-testid="quickgui-commands">{JSON.stringify(q.preview!.commands, null, 1)}</pre>
            </ScrollArea.Autosize>
          </div>
        )}
        {q.step === 'done' && <Text size="sm" data-testid="quickgui-done">Applied. The new pages are ordinary design pages: edit them like any other. Save to write the code.</Text>}
        {q.error && <Text size="xs" c="red" data-testid="quickgui-error">{q.error}</Text>}
        <DiagList items={q.diagnostics} testid="quickgui-python-diagnostics" />
        <Group justify="space-between">
          <Button variant="default" size="xs" data-testid="btn-quickgui-back" disabled={busy || q.step === 'file' || q.step === 'done'} onClick={() => ctl.quickStep(STEPS[STEPS.indexOf(q.step) - 1])}>
            Back
          </Button>
          <Group gap={6}>
            <Button variant="default" size="xs" data-testid="btn-quickgui-close" onClick={() => ctl.closeQuick()}>{q.step === 'done' ? 'Close' : 'Cancel'}</Button>
            {q.step === 'choose' && (
              <Button size="xs" data-testid="btn-quickgui-next" disabled={!q.chosen.length} onClick={() => ctl.quickStep('confirm')}>Next</Button>
            )}
            {q.step === 'confirm' && (
              <Button size="xs" data-testid="btn-quickgui-preview" disabled={busy || !q.chosen.length} onClick={() => void ctl.quickPreview()}>Preview</Button>
            )}
            {q.step === 'preview' && (
              <Button size="xs" color="green" data-testid="btn-quickgui-apply" disabled={busy} onClick={() => void ctl.quickApply()}>Apply to the project</Button>
            )}
          </Group>
        </Group>
      </Stack>
    </Modal>
  );
}

// The inspector: one editor per prop kind (editors.ts has the logic), with
// None and unset handling, plus the docs panel from the contract. Test ids:
// `editor-<name>` wraps a prop's editor (data-prop is the prop name);
// `inspector-prop-<prop>` is its main input.
import { useEffect, useState, type ReactNode } from 'react';
import { pythonSource } from './tools.ts';
import {
  Autocomplete,
  Button,
  Checkbox,
  ColorInput,
  Group,
  NumberInput,
  ScrollArea,
  Select,
  Switch,
  Text,
  TextInput,
  Textarea,
} from '@mantine/core';
import {
  EDITOR_NAMES,
  SUGGESTED,
  check,
  editorFor,
  fromGrid,
  fromText,
  optionsFromGrid,
  optionsToGrid,
  toGrid,
  toText,
  type Editor,
  type Grid,
} from './editors.ts';
import { OVERLAY_TYPES, type Controller } from './controller.ts';
import type { CatalogueEntry, CatalogueProp, Json } from './types.ts';

type Commit = (v: Json | undefined) => void;

const HINTS: Partial<Record<Editor, string>> = {
  size: 'xs..xl, 12, 50%, 2rem',
  date: 'YYYY-MM-DD',
  time: 'HH:MM or HH:MM:SS',
  datetime: 'YYYY-MM-DD HH:MM',
  dates: 'one date per line (null: empty)',
  datetimes: 'one date and time per line',
  number_list: '0, 6',
  string_list: 'one item per line',
  url: 'https://, mailto: or #route',
  any_scalar: 'text, number, true/false',
};

const TABLES = new Set<Editor>(['records', 'series', 'columns', 'schedule_events', 'options']);

let iconNames: Promise<string[]> | null = null;
const loadIcons = () => (iconNames ??= import('@renderer/generated/icon-registry').then((m) => Object.keys(m.ICONS).sort()));

function useIconNames(wanted: boolean): string[] {
  const [names, setNames] = useState<string[]>([]);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    void loadIcons().then((n) => live && setNames(n));
    return () => {
      live = false;
    };
  }, [wanted]);
  return names;
}

const onEnter = (e: { key: string; currentTarget: HTMLElement }) => {
  if (e.key === 'Enter' && !(e.currentTarget instanceof HTMLTextAreaElement)) e.currentTarget.blur();
};

/** Text-based editors: the draft is checked and converted on blur / Enter. */
function TextEditor({ prop, editor, value, commit, setError }: { prop: CatalogueProp; editor: Editor; value: Json | undefined; commit: Commit; setError: (e: string | null) => void }) {
  const [draft, setDraft] = useState(() => toText(prop, value, editor));
  const icons = useIconNames(editor === 'icon');
  const tid = `inspector-prop-${prop.name}`;
  const done = (text: string = draft) => {
    const r = fromText(prop, text, editor);
    if (!r.ok) return setError(r.error);
    setError(null);
    commit(r.value);
  };
  const multi = ['string_list', 'dates', 'datetimes', 'json'].includes(editor);
  if (multi)
    return (
      <Textarea
        size="xs"
        data-testid={tid}
        autosize
        minRows={2}
        maxRows={8}
        placeholder={HINTS[editor]}
        value={draft}
        onChange={(e) => setDraft(e.currentTarget.value)}
        onBlur={() => done()}
      />
    );
  if (editor === 'integer' || editor === 'number')
    return (
      <NumberInput
        size="xs"
        data-testid={tid}
        allowDecimal={editor === 'number'}
        min={prop.min}
        max={prop.max}
        value={draft}
        onChange={(v) => setDraft(String(v))}
        onBlur={() => done()}
        onKeyDown={onEnter}
      />
    );
  if (editor === 'color')
    return (
      <ColorInput
        size="xs"
        data-testid={tid}
        value={draft}
        placeholder="blue, blue.6 or #228be6"
        onChange={setDraft}
        onChangeEnd={(v) => done(v)}
        onBlur={() => done()}
        onKeyDown={onEnter}
        popoverProps={{ withinPortal: true }}
      />
    );
  if (editor === 'icon')
    return (
      <Autocomplete
        size="xs"
        data-testid={tid}
        data={icons}
        limit={30}
        value={draft}
        onChange={setDraft}
        onOptionSubmit={(v) => done(v)}
        onBlur={() => done()}
        onKeyDown={onEnter}
        comboboxProps={{ withinPortal: true }}
      />
    );
  return (
    <TextInput
      size="xs"
      data-testid={tid}
      placeholder={HINTS[editor]}
      value={draft}
      onChange={(e) => setDraft(e.currentTarget.value)}
      onBlur={() => done()}
      onKeyDown={onEnter}
    />
  );
}

/** Rows editor: records, chart series, table columns, schedule events, options. */
function TableEditor({ prop, editor, value, commit, setError }: { prop: CatalogueProp; editor: Editor; value: Json | undefined; commit: Commit; setError: (e: string | null) => void }) {
  const [grid, setGrid] = useState<Grid>(() => (editor === 'options' ? optionsToGrid(value) : toGrid(value, SUGGESTED[editor] ?? [])));
  const [col, setCol] = useState('');
  const save = (g: Grid) => {
    const v = editor === 'options' ? optionsFromGrid(g) : fromGrid(g);
    const err = check(prop, v, editor);
    if (err) return setError(err);
    setError(null);
    commit(v);
  };
  const setCell = (r: number, c: number, text: string) => setGrid((g) => ({ ...g, rows: g.rows.map((row, i) => (i === r ? row.map((x, j) => (j === c ? text : x)) : row)) }));
  return (
    <div className="dz-grid" data-testid={`inspector-prop-${prop.name}`}>
      <table>
        <thead>
          <tr>
            {grid.columns.map((c) => (
              <th key={c}>{c}</th>
            ))}
            <th />
          </tr>
        </thead>
        <tbody>
          {grid.rows.map((row, r) => (
            <tr key={r}>
              {row.map((cell, c) => (
                <td key={c}>
                  <input
                    className="dz-cell"
                    data-testid={`grid-cell-${r}-${c}`}
                    value={cell}
                    onChange={(e) => setCell(r, c, e.currentTarget.value)}
                    onBlur={() => save(grid)}
                    onKeyDown={onEnter}
                  />
                </td>
              ))}
              <td>
                <button
                  type="button"
                  className="dz-cell-x"
                  data-testid={`grid-remove-row-${r}`}
                  title="Remove row"
                  onClick={() => {
                    const g = { ...grid, rows: grid.rows.filter((_, i) => i !== r) };
                    setGrid(g);
                    save(g);
                  }}
                >
                  ×
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <Group gap={4} mt={4} wrap="nowrap">
        <Button size="compact-xs" variant="default" data-testid="grid-add-row" onClick={() => setGrid((g) => ({ ...g, rows: [...g.rows, g.columns.map(() => '')] }))}>
          + row
        </Button>
        <TextInput size="xs" placeholder="column" value={col} data-testid="grid-col-name" onChange={(e) => setCol(e.currentTarget.value)} style={{ flex: 1 }} />
        <Button
          size="compact-xs"
          variant="default"
          data-testid="grid-add-col"
          disabled={!col.trim() || grid.columns.includes(col.trim())}
          onClick={() => {
            setGrid((g) => ({ columns: [...g.columns, col.trim()], rows: g.rows.map((r) => [...r, '']) }));
            setCol('');
          }}
        >
          + column
        </Button>
      </Group>
    </div>
  );
}

export function PropField({ entry, prop, value, commit }: { entry: CatalogueEntry | undefined; prop: CatalogueProp; value: Json | undefined; commit: Commit }) {
  const editor = editorFor(entry, prop);
  const [error, setError] = useState<string | null>(null);
  const [asJson, setAsJson] = useState(false);
  const n = prop.name;
  let body: ReactNode;
  if (value === null) body = <Text size="xs" c="dimmed">None</Text>;
  else if (editor === 'boolean')
    body = <Switch size="xs" data-testid={`inspector-prop-${n}`} checked={value === true} onChange={(e) => commit(e.currentTarget.checked)} />;
  else if (editor === 'enum' && Array.isArray(prop.values))
    body = (
      <Select
        size="xs"
        data-testid={`inspector-prop-${n}`}
        data={prop.values.map((v) => ({ value: JSON.stringify(v), label: String(v) }))}
        value={value === undefined ? null : JSON.stringify(value)}
        onChange={(v) => commit(v === null ? undefined : (JSON.parse(v) as Json))}
        comboboxProps={{ withinPortal: true }}
      />
    );
  else if (TABLES.has(editor) && !asJson) body = <TableEditor prop={prop} editor={editor} value={value} commit={commit} setError={setError} />;
  else body = <TextEditor prop={prop} editor={TABLES.has(editor) ? 'json' : editor} value={value} commit={commit} setError={setError} />;
  return (
    <div className="dz-prop" data-testid={`editor-${EDITOR_NAMES[editor]}`} data-prop={n} data-kind={prop.kind} title={prop.doc}>
      <Group gap={4} justify="space-between" wrap="nowrap">
        <Text size="xs" fw={500} truncate>
          {n}
        </Text>
        <Group gap={4} wrap="nowrap">
          {TABLES.has(editor) && value !== null && (
            <button type="button" className="dz-link" data-testid={`inspector-json-${n}`} onClick={() => setAsJson(!asJson)}>
              {asJson ? 'table' : 'JSON'}
            </button>
          )}
          {prop.nullable && (
            <Checkbox size="xs" label="None" data-testid={`inspector-null-${n}`} checked={value === null} onChange={(e) => commit(e.currentTarget.checked ? null : undefined)} />
          )}
          {value !== undefined && (
            <button type="button" className="dz-link" data-testid={`inspector-unset-${n}`} title="Remove the value (use the default)" onClick={() => commit(undefined)}>
              unset
            </button>
          )}
        </Group>
      </Group>
      {body}
      {error && (
        <Text size="xs" c="red" data-testid={`inspector-error-${n}`}>
          {error}
        </Text>
      )}
    </div>
  );
}

export function Inspector({ ctl }: { ctl: Controller }) {
  const node = ctl.node(ctl.selected);
  if (!node)
    return (
      <div className="dz-pane dz-inspector" data-testid="inspector">
        <Text size="xs" c="dimmed">Select a component on the canvas or in the outline.</Text>
      </div>
    );
  const entry = ctl.catalogue.get(node.type);
  const isRoot = ctl.page?.root.id === node.id;
  const many = ctl.selection.length > 1;
  return (
    <div className="dz-pane dz-inspector" data-testid="inspector" data-node={node.id}>
      <Group justify="space-between" className="dz-title" wrap="nowrap">
        <span>
          {node.type} <code>{node.id}</code>
          {many && <Text span size="xs" c="dimmed" data-testid="selection-count"> +{ctl.selection.length - 1} selected</Text>}
        </span>
        <Group gap={4} wrap="nowrap">
          {OVERLAY_TYPES.has(node.type) && ctl.mode === 'design' && (
            <Button size="compact-xs" variant={ctl.overlays.has(node.id) ? 'filled' : 'light'} data-testid="btn-overlay" onClick={() => ctl.toggleOverlay(node.id)}>
              {ctl.overlays.has(node.id) ? 'Hide' : 'Show open'}
            </Button>
          )}
          {!isRoot && (
            <Button size="compact-xs" color="red" variant="subtle" data-testid="btn-delete" onClick={() => (many ? ctl.deleteSelected() : ctl.remove(node.id))}>
              Delete
            </Button>
          )}
        </Group>
      </Group>
      {entry?.reason && <Text size="xs" c="orange">{entry.reason}</Text>}
      <ScrollArea className="dz-scroll">
        {!entry && <Text size="xs" c="red">Unknown component {node.type}</Text>}
        {entry?.props.map((p) => {
          const v = node.props[p.name];
          return <PropField key={`${node.id}:${p.name}:${JSON.stringify(v ?? null)}:${v === undefined}`} entry={entry} prop={p} value={v} commit={(nv) => ctl.setProp(node.id, p.name, nv)} />;
        })}
      </ScrollArea>
    </div>
  );
}

const Markdownish = ({ text }: { text: string }) => <Text size="xs" style={{ whiteSpace: 'pre-wrap' }}>{text}</Text>;

/** Docs of the selected component's contract: description, props, events, examples. */
export function Docs({ ctl }: { ctl: Controller }) {
  const node = ctl.node(ctl.selected);
  const entry = node ? ctl.catalogue.get(node.type) : undefined;
  if (!entry)
    return (
      <div className="dz-pane" data-testid="docs-panel">
        <Text size="xs" c="dimmed">Select a component to see its documentation.</Text>
      </div>
    );
  return (
    <div className="dz-pane" data-testid="docs-panel" data-type={entry.name}>
      <ScrollArea className="dz-scroll">
        <Text fw={600} size="sm">{entry.name}</Text>
        <Text size="xs" c="dimmed">
          {entry.category ?? entry.family} · {entry.class ?? ''}
          {entry.parents?.length ? ` · inside ${entry.parents.join(' / ')}` : ''}
        </Text>
        {entry.description && <Markdownish text={entry.description} />}
        {entry.reason && <Text size="xs" c="orange">{entry.reason}</Text>}
        {entry.slots_info && Object.keys(entry.slots_info).length > 0 && (
          <Text size="xs" mt={4}>
            Slots:{' '}
            {Object.entries(entry.slots_info)
              .map(([s, i]) => `${s}${i.accepts ? ` (${i.accepts.join('/')})` : ''}${i.multiple ? '' : ' (one)'}`)
              .join(', ')}
          </Text>
        )}
        {!!entry.events?.length && <Text size="xs" mt={4}>Events: {entry.events.map((e) => e.name).join(', ')}</Text>}
        <Text size="xs" fw={600} mt={6}>Props</Text>
        <table className="dz-docs-props">
          <tbody>
            {entry.props.map((p) => (
              <tr key={p.name}>
                <td><code>{p.name}</code></td>
                <td>{p.kind}{p.nullable ? ' | None' : ''}</td>
                <td>{p.doc ?? (p.values ? p.values.map(String).join(', ') : '')}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!!entry.examples?.length && (
          <>
            <Text size="xs" fw={600} mt={6}>Examples</Text>
            {entry.examples.map((ex, i) => {
              const src = pythonSource(entry.name, ex.props ?? {});
              return (
                <div key={i} className="dz-prop" data-testid="docs-example">
                  <pre className="dz-docs-example" data-testid={`docs-source-${i}`}>{src}</pre>
                  <Group gap={4}>
                    <Button
                      size="compact-xs"
                      variant="default"
                      data-testid={`docs-copy-${i}`}
                      onClick={() =>
                        void navigator.clipboard.writeText(src).then(
                          () => ctl.say(`Copied ${entry.name} example source`),
                          (e: unknown) => ctl.say(`Copy failed: ${String((e as Error)?.message ?? e)}`),
                        )
                      }
                    >
                      Copy source
                    </Button>
                  </Group>
                </div>
              );
            })}
          </>
        )}
      </ScrollArea>
    </div>
  );
}

// The Designer workbench (loaded lazily by main.tsx with the renderer adapters):
// toolbar, palette, canvas, outline, inspector, simulate log and run panel.
// Local drag and drop with dnd-kit (pointer, and keyboard: Space, arrows, Space).
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import {
  Badge,
  Button,
  Group,
  MantineProvider,
  Modal,
  NumberInput,
  ScrollArea,
  Select,
  Switch,
  Text,
  TextInput,
  Textarea,
} from '@mantine/core';
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  pointerWithin,
  useDraggable,
  useDroppable,
  useSensor,
  useSensors,
  type CollisionDetection,
  type DragEndEvent,
} from '@dnd-kit/core';
import { SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy } from '@dnd-kit/sortable';
import { CSS as DndCSS } from '@dnd-kit/utilities';
import '@mantine/core/styles.css';
import '@mantine/charts/styles.css';
import '@mantine/notifications/styles.css';
import './workbench.css';
import { Canvas } from './canvas.tsx';
import { Controller } from './controller.ts';
import { outlineRows } from './doc.ts';
import type { CatalogueProp, Json } from './types.ts';

// Every renderer adapter module registers its adapters on import.
import.meta.glob('@renderer/adapters/*.tsx', { eager: true });

declare global {
  interface Window {
    __designer?: { state(): Json; select(id: string | null): void; log(): unknown[] };
  }
}

function useCtl(ctl: Controller) {
  useSyncExternalStore(ctl.subscribe, ctl.snapshot);
}

// ------------------------------------------------------------------ toolbar
function Toolbar({ ctl, onRun }: { ctl: Controller; onRun: () => void }) {
  useCtl(ctl);
  const c = ctl.sync.confirmed;
  const busy = !!ctl.busy;
  const open = !!c?.project;
  const running = !!ctl.runState?.running;
  return (
    <Group className="dz-toolbar" gap="xs" wrap="nowrap">
      <Button size="xs" variant="default" data-testid="btn-new" disabled={busy} onClick={() => void ctl.newProject()}>New</Button>
      <Button size="xs" variant="default" data-testid="btn-open" disabled={busy} onClick={() => void ctl.openProject()}>Open</Button>
      <Button size="xs" variant="default" data-testid="btn-save" disabled={busy || !open} onClick={() => void ctl.save()}>Save</Button>
      <Button
        size="xs"
        variant={ctl.mode === 'simulate' ? 'filled' : 'default'}
        data-testid="btn-mode"
        data-mode={ctl.mode}
        onClick={() => ctl.setMode(ctl.mode === 'design' ? 'simulate' : 'design')}
      >
        {ctl.mode === 'design' ? 'Design' : 'Simulate'}
      </Button>
      <Button size="xs" color="green" data-testid="btn-run" disabled={busy || !open || running} onClick={onRun}>Run app</Button>
      <Button size="xs" variant="default" data-testid="btn-screenshot" disabled={busy || !running} onClick={() => void ctl.takeScreenshot()}>Screenshot</Button>
      <Button size="xs" color="red" variant="light" data-testid="btn-stop" disabled={busy || !running} onClick={() => void ctl.stop()}>Stop</Button>
      <Text size="sm" fw={600} ml="md" data-testid="status-project">{c?.project?.name ?? 'No project'}</Text>
      <Text size="xs" c="dimmed">rev</Text>
      <Text size="xs" data-testid="status-revision">{c ? String(c.revision) : '-'}</Text>
      <Badge size="sm" variant="light" color={ctl.sync.dirty ? 'orange' : 'gray'} data-testid="status-dirty" data-dirty={String(ctl.sync.dirty)}>
        {ctl.sync.dirty ? 'unsaved' : 'saved'}
      </Badge>
      {ctl.busy && <Text size="xs" c="dimmed">{ctl.busy}…</Text>}
      <Text size="xs" c="dimmed" truncate data-testid="status-message" style={{ flex: 1 }}>{ctl.message}</Text>
    </Group>
  );
}

// ------------------------------------------------------------------ palette
function PaletteItem({ type, ctl }: { type: string; ctl: Controller }) {
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id: `p:${type}` });
  return (
    <button
      ref={setNodeRef}
      type="button"
      className="dz-palette-item"
      data-testid={`palette-item-${type}`}
      style={{ opacity: isDragging ? 0.5 : 1 }}
      {...attributes}
      {...listeners}
      onClick={() => ctl.insert(type)}
    >
      {type}
    </button>
  );
}

function Palette({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  const [q, setQ] = useState('');
  const groups = useMemo(() => {
    const out = new Map<string, string[]>();
    const needle = q.trim().toLowerCase();
    for (const e of [...ctl.catalogue.values()].sort((a, b) => a.name.localeCompare(b.name))) {
      if (e.insertable === false) continue;
      if (needle && !e.name.toLowerCase().includes(needle) && !(e.family ?? '').toLowerCase().includes(needle)) continue;
      const fam = e.family || 'other';
      if (!out.has(fam)) out.set(fam, []);
      out.get(fam)!.push(e.name);
    }
    return [...out.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [ctl.catalogue, q]);
  return (
    <div className="dz-pane dz-palette">
      <TextInput size="xs" placeholder="Search components" value={q} onChange={(e) => setQ(e.currentTarget.value)} data-testid="palette-search" />
      <ScrollArea className="dz-scroll">
        {groups.map(([fam, names]) => (
          <div key={fam}>
            <div className="dz-family">{fam}</div>
            {names.map((n) => <PaletteItem key={n} type={n} ctl={ctl} />)}
          </div>
        ))}
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ outline
function OutlineItem({ id, label, depth, root, selected, ctl }: { id: string; label: string; depth: number; root: boolean; selected: boolean; ctl: Controller }) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging, isOver } = useSortable({ id: `o:${id}`, disabled: root });
  return (
    <li
      ref={setNodeRef}
      data-testid={`outline-item-${id}`}
      data-outline={id}
      data-selected={selected ? '' : undefined}
      className={`dz-outline-item${selected ? ' is-selected' : ''}${isOver ? ' is-over' : ''}`}
      style={{ paddingLeft: 6 + depth * 14, transform: DndCSS.Transform.toString(transform), transition, opacity: isDragging ? 0.5 : 1 }}
      {...attributes}
      {...listeners}
      tabIndex={0}
      onClick={() => ctl.select(id)}
    >
      {label}
    </li>
  );
}

function Outline({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  const page = ctl.page;
  const rows = page ? outlineRows(page.root) : [];
  return (
    <div className="dz-pane dz-outline">
      <div className="dz-title">Outline</div>
      <ScrollArea className="dz-scroll">
        <SortableContext items={rows.map((r) => `o:${r.id}`)} strategy={verticalListSortingStrategy}>
          <ol className="dz-outline-list">
            {rows.map((r) => (
              <OutlineItem key={r.id} id={r.id} label={`${r.type} ${r.id}`} depth={r.depth} root={r.parent === null} selected={ctl.selected === r.id} ctl={ctl} />
            ))}
          </ol>
        </SortableContext>
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ inspector
const TEXT_KINDS = new Set(['string', 'url', 'color', 'icon', 'date', 'time', 'datetime']);

function parseSize(v: string): Json {
  return /^-?\d+(\.\d+)?$/.test(v.trim()) ? Number(v) : v;
}

function PropEditor({ prop, value, commit }: { prop: CatalogueProp; value: Json | undefined; commit: (v: Json | undefined) => void }) {
  const tid = `inspector-prop-${prop.name}`;
  const label = prop.name;
  const [draft, setDraft] = useState<string>(() => (value === undefined ? '' : typeof value === 'string' ? value : JSON.stringify(value)));
  const [error, setError] = useState<string | null>(null);
  const onKey = (e: { key: string; currentTarget: HTMLElement }) => {
    if (e.key === 'Enter') e.currentTarget.blur();
  };
  if (prop.kind === 'boolean')
    return <Switch size="xs" label={label} data-testid={tid} checked={value === true} onChange={(e) => commit(e.currentTarget.checked)} />;
  if (prop.kind === 'enum' && Array.isArray(prop.values))
    return (
      <Select
        size="xs"
        label={label}
        data-testid={tid}
        clearable
        data={prop.values.map((v) => ({ value: JSON.stringify(v), label: String(v) }))}
        value={value === undefined ? null : JSON.stringify(value)}
        onChange={(v) => commit(v === null ? undefined : (JSON.parse(v) as Json))}
        comboboxProps={{ withinPortal: true }}
      />
    );
  if (prop.kind === 'integer' || prop.kind === 'number')
    return (
      <NumberInput
        size="xs"
        label={label}
        data-testid={tid}
        allowDecimal={prop.kind === 'number'}
        value={draft}
        onChange={(v) => setDraft(String(v))}
        onBlur={() => commit(draft.trim() === '' ? undefined : Number(draft))}
        onKeyDown={onKey}
      />
    );
  if (TEXT_KINDS.has(prop.kind) || prop.kind === 'size')
    return (
      <TextInput
        size="xs"
        label={label}
        data-testid={tid}
        value={draft}
        onChange={(e) => setDraft(e.currentTarget.value)}
        onBlur={() => commit(draft === '' ? undefined : prop.kind === 'size' ? parseSize(draft) : draft)}
        onKeyDown={onKey}
      />
    );
  // every other kind: JSON
  return (
    <Textarea
      size="xs"
      label={`${label} (${prop.kind}, JSON)`}
      data-testid={tid}
      autosize
      maxRows={6}
      value={draft}
      error={error}
      onChange={(e) => setDraft(e.currentTarget.value)}
      onBlur={() => {
        if (draft.trim() === '') return commit(undefined);
        try {
          commit(JSON.parse(draft) as Json);
          setError(null);
        } catch (e) {
          setError(`Not JSON: ${(e as Error).message}`);
        }
      }}
    />
  );
}

function Inspector({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  const node = ctl.node(ctl.selected);
  if (!node)
    return (
      <div className="dz-pane dz-inspector" data-testid="inspector">
        <div className="dz-title">Inspector</div>
        <Text size="xs" c="dimmed">Select a component on the canvas or in the outline.</Text>
      </div>
    );
  const entry = ctl.catalogue.get(node.type);
  const isRoot = ctl.page?.root.id === node.id;
  return (
    <div className="dz-pane dz-inspector" data-testid="inspector" data-node={node.id}>
      <Group justify="space-between" className="dz-title">
        <span>{node.type} <code>{node.id}</code></span>
        {!isRoot && <Button size="compact-xs" color="red" variant="subtle" data-testid="btn-delete" onClick={() => ctl.remove(node.id)}>Delete</Button>}
      </Group>
      <ScrollArea className="dz-scroll">
        {!entry && <Text size="xs" c="red">Unknown component {node.type}</Text>}
        {entry?.props.map((p) => {
          const v = node.props[p.name];
          return (
            <div key={`${node.id}:${p.name}:${JSON.stringify(v ?? null)}`} className="dz-prop">
              <PropEditor prop={p} value={v} commit={(nv) => ctl.setProp(node.id, p.name, nv)} />
            </div>
          );
        })}
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ canvas, log, run panel
function CanvasPane({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  const host = useRef<HTMLDivElement>(null);
  const { setNodeRef, isOver } = useDroppable({ id: 'canvas-drop' });
  useEffect(() => {
    const c = new Canvas(host.current!, ctl.log);
    ctl.attach(c);
    return () => {
      ctl.canvas = null;
      c.dispose();
    };
  }, [ctl]);
  const pages = ctl.sync.view?.pages ?? [];
  return (
    <div className="dz-center">
      {pages.length > 1 && (
        <Select size="xs" data-testid="page-select" data={pages.map((p) => ({ value: p.id, label: p.title || p.id }))} value={ctl.pageId} onChange={(v) => v && ctl.setPage(v)} />
      )}
      <div ref={setNodeRef} className={`dz-canvas-wrap${isOver ? ' is-over' : ''}`} data-mode={ctl.mode}>
        <div ref={host} className="dz-canvas-host" />
        {ctl.wireError !== null && (
          <pre className="dz-wire-error" data-testid="wire-error">{JSON.stringify(ctl.wireError, null, 1)}</pre>
        )}
        {!ctl.sync.confirmed?.project && <div className="dz-empty">Create a project with New or open one with Open.</div>}
      </div>
    </div>
  );
}

function SimLogPane({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  return (
    <div className="dz-pane dz-log" data-testid="sim-log" data-count={ctl.log.entries.length}>
      <Group justify="space-between" className="dz-title">
        <span>Simulate log{ctl.mode === 'design' ? ' (switch to Simulate to interact)' : ''}</span>
        <Button size="compact-xs" variant="subtle" onClick={() => ctl.log.clear()}>Clear</Button>
      </Group>
      <ScrollArea className="dz-scroll">
        {ctl.log.dropped > 0 && <Text size="xs" c="dimmed">{ctl.log.dropped} older entries dropped</Text>}
        {ctl.log.entries.map((e) => (
          <div key={e.seq} className="dz-log-entry" data-testid="sim-log-entry">
            {e.seq} {e.kind} {e.id} {e.name} {JSON.stringify(e.payload)}
          </div>
        ))}
      </ScrollArea>
    </div>
  );
}

function RunPane({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  const r = ctl.runState;
  const tail = Array.isArray(r?.log_tail) ? r!.log_tail.join('\n') : (r?.log_tail ?? '');
  return (
    <div className="dz-pane dz-run" data-testid="run-panel">
      <div className="dz-title">Run</div>
      <Text size="xs" data-testid="run-state" data-running={String(!!r?.running)}>
        {r ? (r.running ? `running, pid ${r.pid}` : `not running${r.exit_code !== null ? `, exit code ${r.exit_code}` : ''}`) : 'not started'}
      </Text>
      {tail && <pre className="dz-run-log">{tail}</pre>}
      {ctl.screenshot && (
        <img
          data-testid="screenshot"
          alt="Screenshot of the running app window"
          src={`data:image/png;base64,${ctl.screenshot.png_base64}`}
          width={Math.min(ctl.screenshot.width, 320)}
        />
      )}
    </div>
  );
}

function RunConfirm({ opened, onClose, ctl }: { opened: boolean; onClose: () => void; ctl: Controller }) {
  return (
    <Modal opened={opened} onClose={onClose} title="Run the app?" centered>
      <Text size="sm">
        This saves the project and starts it with <code>uv run</code> as a separate process. The app's own code runs with your user's rights.
      </Text>
      <Group justify="flex-end" mt="md">
        <Button variant="default" data-testid="btn-run-cancel" onClick={onClose}>Cancel</Button>
        <Button
          color="green"
          data-testid="btn-run-confirm"
          onClick={() => {
            onClose();
            void ctl.run();
          }}
        >
          Run
        </Button>
      </Group>
    </Modal>
  );
}

// ------------------------------------------------------------------ layout
const collision: CollisionDetection = (args) => {
  const hits = pointerWithin(args);
  return hits.length ? hits : closestCenter(args);
};

function Workbench({ ctl }: { ctl: Controller }): ReactNode {
  const [confirm, setConfirm] = useState(false);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const onDragEnd = (e: DragEndEvent) => {
    const a = String(e.active.id);
    const o = e.over ? String(e.over.id) : null;
    if (!o) return;
    if (a.startsWith('p:')) ctl.dropNew(a.slice(2), o.startsWith('o:') ? o.slice(2) : null);
    else if (a.startsWith('o:') && o.startsWith('o:')) ctl.move(a.slice(2), o.slice(2));
  };
  return (
    <DndContext sensors={sensors} collisionDetection={collision} onDragEnd={onDragEnd}>
      <div className="dz-app">
        <Toolbar ctl={ctl} onRun={() => setConfirm(true)} />
        <div className="dz-main">
          <Palette ctl={ctl} />
          <div className="dz-middle">
            <CanvasPane ctl={ctl} />
            <div className="dz-bottom">
              <SimLogPane ctl={ctl} />
              <RunPane ctl={ctl} />
            </div>
          </div>
          <div className="dz-right">
            <Outline ctl={ctl} />
            <Inspector ctl={ctl} />
          </div>
        </div>
      </div>
      <RunConfirm opened={confirm} onClose={() => setConfirm(false)} ctl={ctl} />
    </DndContext>
  );
}

export function start(host: HTMLElement) {
  const ctl = new Controller();
  window.__designer = Object.freeze({
    state: () => ctl.inspect(),
    select: (id: string | null) => ctl.select(id),
    log: () => ctl.logEntries(),
  });
  createRoot(host).render(
    <MantineProvider defaultColorScheme="light">
      <Workbench ctl={ctl} />
    </MantineProvider>,
  );
  void ctl.start();
  return ctl;
}

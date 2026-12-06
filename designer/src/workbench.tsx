// The Designer workbench (loaded lazily by main.tsx with the renderer adapters):
// toolbar, palette, canvas, outline, inspector, simulate log and run panel.
// Local drag and drop with dnd-kit (pointer, and keyboard: Space, arrows, Space).
import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { Badge, Button, Group, MantineProvider, Modal, ScrollArea, SegmentedControl, Select, Tabs, Text, TextInput, Tooltip } from '@mantine/core';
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
import { Controller, VIEWPORTS } from './controller.ts';
import { outline, type Row } from './structure.ts';
import { Docs, Inspector } from './inspector.tsx';
import { AdoptWizard, AssetsPanel, DraftDialog, ExternalDialog, FragmentsPanel, PagesPanel } from './panels.tsx';
import { InspectDialog, LogicView, QuickGuiWizard } from './functions.tsx';
import { Launcher, NewWizard } from './launcher.tsx';
import { DistributeWizard, JobConfirm, JobsPane } from './jobs.tsx';
import { DataInspector, LibraryPanel, ProjectPanel } from './project.tsx';
import type { Json } from './types.ts';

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
  const sel = open && ctl.selection.some((id) => id !== ctl.page?.root.id);
  return (
    <Group className="dz-toolbar" gap="xs" wrap="wrap">
      <Button size="xs" variant="default" data-testid="btn-new" disabled={busy} onClick={() => void ctl.newProject()}>New</Button>
      <Button size="xs" variant="default" data-testid="btn-wizard" disabled={busy} onClick={() => void ctl.tools.openWizard()}>New from template…</Button>
      <Button size="xs" variant="default" data-testid="btn-open" disabled={busy} onClick={() => void ctl.openProject()}>Open</Button>
      <Button size="xs" variant="default" data-testid="btn-save" disabled={busy || !open} onClick={() => void ctl.save()}>Save</Button>
      <Tooltip label="Undo (Ctrl+Z)"><Button size="xs" variant="default" data-testid="btn-undo" disabled={!open || !c?.can_undo} onClick={() => ctl.undo()}>Undo</Button></Tooltip>
      <Tooltip label="Redo (Ctrl+Y)"><Button size="xs" variant="default" data-testid="btn-redo" disabled={!open || !c?.can_redo} onClick={() => ctl.redo()}>Redo</Button></Tooltip>
      <Tooltip label="Copy (Ctrl+C)"><Button size="xs" variant="default" data-testid="btn-copy" disabled={!sel} onClick={() => ctl.copy()}>Copy</Button></Tooltip>
      <Tooltip label="Paste (Ctrl+V)"><Button size="xs" variant="default" data-testid="btn-paste" disabled={!open || !ctl.clip} onClick={() => ctl.paste()}>Paste</Button></Tooltip>
      <Tooltip label="Duplicate (Ctrl+D)"><Button size="xs" variant="default" data-testid="btn-duplicate" disabled={!sel} onClick={() => ctl.duplicate()}>Duplicate</Button></Tooltip>
      <Button size="xs" variant="default" data-testid="btn-adopt" disabled={busy} onClick={() => ctl.openAdopt()}>Adopt…</Button>
      <Button
        size="xs"
        variant={ctl.logic.open ? 'filled' : 'default'}
        data-testid="btn-logic"
        data-open={String(ctl.logic.open)}
        disabled={!open}
        onClick={() => (ctl.logic.open ? ctl.closeLogic() : ctl.openLogic())}
      >
        Logic
      </Button>
      <Button size="xs" variant="default" data-testid="btn-quickgui" disabled={busy || !open} onClick={() => ctl.openQuick()}>Quick GUI…</Button>
      <Button size="xs" variant="default" data-testid="btn-distribute" disabled={busy || !open} onClick={() => ctl.tools.openDistribute(true)}>Build…</Button>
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
function PaletteItem({ type, ctl, fav }: { type: string; ctl: Controller; fav?: boolean }) {
  // a favourite also appears in its family: only one copy is draggable
  const { attributes, listeners, setNodeRef, isDragging } = useDraggable({ id: fav ? `f:${type}` : `p:${type}` });
  const starred = ctl.tools.favourites.includes(type);
  return (
    <div className="dz-palette-row">
      <button
        ref={setNodeRef}
        type="button"
        className="dz-palette-item"
        data-testid={fav ? `palette-fav-${type}` : `palette-item-${type}`}
        style={{ opacity: isDragging ? 0.5 : 1 }}
        {...attributes}
        {...listeners}
        onClick={() => ctl.insert(type)}
      >
        {type}
      </button>
      {!fav && (
        <button
          type="button"
          className={`dz-star${starred ? ' is-on' : ''}`}
          data-testid={`fav-${type}`}
          aria-pressed={starred}
          aria-label={starred ? `Remove ${type} from favourites` : `Add ${type} to favourites`}
          title={starred ? 'Remove from favourites' : 'Add to favourites'}
          onClick={() => ctl.tools.toggleFavourite(type)}
        >
          {starred ? '★' : '☆'}
        </button>
      )}
    </div>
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
      const fam = e.category || e.family || 'other';
      if (!out.has(fam)) out.set(fam, []);
      out.get(fam)!.push(e.name);
    }
    return [...out.entries()].sort(([a], [b]) => a.localeCompare(b));
  }, [ctl.catalogue, q]);
  const shown = new Set(groups.flatMap(([, names]) => names));
  const favs = ctl.tools.favourites.filter((n) => shown.has(n));
  return (
    <div className="dz-pane dz-palette-list">
      <TextInput size="xs" placeholder="Search components" value={q} onChange={(e) => setQ(e.currentTarget.value)} data-testid="palette-search" />
      <ScrollArea className="dz-scroll">
        {favs.length > 0 && (
          <div data-testid="palette-favourites">
            <div className="dz-family">Favourites</div>
            {favs.map((n) => <PaletteItem key={n} type={n} ctl={ctl} fav />)}
          </div>
        )}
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
function OutlineItem({ row, selected, primary, rejected, ctl }: { row: Row; selected: boolean; primary: boolean; rejected: string | null; ctl: Controller }) {
  const key = row.kind === 'slot' ? row.key : `o:${row.id}`;
  const root = row.kind === 'node' && row.parent === null;
  const { attributes, listeners, setNodeRef, transform, transition, isDragging, isOver } = useSortable({
    id: key,
    disabled: root ? true : row.kind === 'slot' ? { draggable: true, droppable: false } : false,
  });
  const style = { paddingLeft: 6 + row.depth * 14, transform: DndCSS.Transform.toString(transform), transition, opacity: isDragging ? 0.5 : 1 };
  const cls = `dz-outline-item${selected ? ' is-selected' : ''}${primary ? ' is-primary' : ''}${isOver ? ' is-over' : ''}${rejected !== null ? ' is-rejected' : ''}`;
  if (row.kind === 'slot')
    return (
      <li
        ref={setNodeRef}
        data-testid={`slot-row-${row.parent}-${row.slot}`}
        data-slot={row.slot}
        data-rejected={rejected ?? undefined}
        className={`${cls} dz-slot-row`}
        style={style}
        title={rejected ?? `${row.slot} slot of ${row.parent}: drop here`}
        onClick={() => ctl.select(row.parent)}
      >
        {row.slot} ({row.count})
      </li>
    );
  return (
    <li
      ref={setNodeRef}
      data-testid={`outline-item-${row.id}`}
      data-outline={row.id}
      data-selected={selected ? '' : undefined}
      data-rejected={rejected ?? undefined}
      className={cls}
      style={style}
      title={rejected ?? undefined}
      {...attributes}
      {...listeners}
      tabIndex={0}
      onClick={(e) => ctl.select(row.id, true, e.ctrlKey || e.metaKey ? 'toggle' : e.shiftKey ? 'range' : 'replace')}
    >
      {row.type} {row.id}
    </li>
  );
}

function Outline({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  const page = ctl.page;
  const rows = page ? outline(page.root, ctl.catalogue) : [];
  const rej = ctl.rejected;
  return (
    <div className="dz-pane dz-outline">
      <div className="dz-title">Outline</div>
      {rej && <Text size="xs" c="red" data-testid="outline-rejected">{rej.reason}</Text>}
      <ScrollArea className="dz-scroll">
        <SortableContext items={rows.map((r) => (r.kind === 'slot' ? r.key : `o:${r.id}`))} strategy={verticalListSortingStrategy}>
          <ol className="dz-outline-list">
            {rows.map((r) => {
              const key = r.kind === 'slot' ? r.key : r.id;
              return (
                <OutlineItem
                  key={key}
                  row={r}
                  selected={r.kind === 'node' && ctl.selection.includes(r.id)}
                  primary={r.kind === 'node' && ctl.selected === r.id}
                  rejected={rej && rej.row === key ? rej.reason : null}
                  ctl={ctl}
                />
              );
            })}
          </ol>
        </SortableContext>
      </ScrollArea>
    </div>
  );
}

// ------------------------------------------------------------------ side tabs
function LeftPane({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  return (
    <Tabs defaultValue="palette" className="dz-tabs dz-palette" keepMounted={false}>
      <Tabs.List grow>
        <Tabs.Tab value="palette" data-testid="tab-palette">Components</Tabs.Tab>
        <Tabs.Tab value="fragments" data-testid="tab-fragments" onClick={() => void ctl.refreshFragments()}>Fragments</Tabs.Tab>
        <Tabs.Tab value="library" data-testid="tab-library" onClick={() => void ctl.tools.loadLibrary()}>Library</Tabs.Tab>
      </Tabs.List>
      <Tabs.Panel value="palette"><Palette ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="fragments"><FragmentsPanel ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="library"><LibraryPanel ctl={ctl} /></Tabs.Panel>
    </Tabs>
  );
}

function RightPane({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  return (
    <Tabs defaultValue="inspector" className="dz-tabs" keepMounted={false}>
      <Tabs.List grow>
        <Tabs.Tab value="inspector" data-testid="tab-inspector">Props</Tabs.Tab>
        <Tabs.Tab value="docs" data-testid="tab-docs">Docs</Tabs.Tab>
        <Tabs.Tab value="pages" data-testid="tab-pages">Pages</Tabs.Tab>
        <Tabs.Tab value="assets" data-testid="tab-assets">Assets</Tabs.Tab>
        <Tabs.Tab value="project" data-testid="tab-project">Project</Tabs.Tab>
        <Tabs.Tab value="data" data-testid="tab-data">Data</Tabs.Tab>
      </Tabs.List>
      <Tabs.Panel value="inspector"><Inspector ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="docs"><Docs ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="pages"><PagesPanel ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="assets"><AssetsPanel ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="project"><ProjectPanel ctl={ctl} /></Tabs.Panel>
      <Tabs.Panel value="data"><DataInspector ctl={ctl} /></Tabs.Panel>
    </Tabs>
  );
}

const COLORS = ['blue', 'cyan', 'grape', 'green', 'indigo', 'lime', 'orange', 'pink', 'red', 'teal', 'violet', 'yellow', 'dark', 'gray'];

function CanvasBar({ ctl }: { ctl: Controller }) {
  const pages = ctl.sync.view?.pages ?? [];
  return (
    <Group gap="xs" wrap="wrap" className="dz-canvas-bar" title="Canvas preview only: not saved into the design">
      {pages.length > 1 && (
        <Select size="xs" w={160} data-testid="page-select" data={pages.map((p) => ({ value: p.id, label: p.title || p.id }))} value={ctl.pageId} onChange={(v) => v && ctl.setPage(v)} />
      )}
      <SegmentedControl
        size="xs"
        data-testid="theme-scheme"
        data-value={ctl.scheme}
        value={ctl.scheme}
        onChange={(v) => ctl.setScheme(v as 'design' | 'light' | 'dark')}
        data={[
          { value: 'design', label: 'Design theme' },
          { value: 'light', label: 'Light' },
          { value: 'dark', label: 'Dark' },
        ]}
      />
      <Select
        size="xs"
        w={120}
        data-testid="theme-primary"
        placeholder="primary color"
        clearable
        data={COLORS}
        value={ctl.primary}
        onChange={(v) => ctl.setPrimary(v)}
        comboboxProps={{ withinPortal: true }}
      />
      <Select
        size="xs"
        w={190}
        data-testid="viewport-preset"
        data={Object.entries(VIEWPORTS).map(([k, v]) => ({ value: k, label: v ? v.label : 'Fit the pane' }))}
        value={ctl.viewport}
        onChange={(v) => v && ctl.setViewport(v)}
        allowDeselect={false}
        comboboxProps={{ withinPortal: true }}
      />
    </Group>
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
  const vp = VIEWPORTS[ctl.viewport];
  return (
    <div className="dz-center">
      <CanvasBar ctl={ctl} />
      <div ref={setNodeRef} className={`dz-canvas-wrap${isOver ? ' is-over' : ''}`} data-mode={ctl.mode} data-viewport={ctl.viewport}>
        <div
          ref={host}
          className="dz-canvas-host"
          data-testid="canvas-host"
          style={vp ? { right: 'auto', bottom: 'auto', width: vp.w, height: vp.h } : undefined}
        />
        {ctl.wireError !== null && (
          <pre className="dz-wire-error" data-testid="wire-error">{JSON.stringify(ctl.wireError, null, 1)}</pre>
        )}
        {!ctl.sync.confirmed?.project && <Launcher ctl={ctl} />}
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

const editable = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  return !!el && (el.isContentEditable || ['INPUT', 'TEXTAREA', 'SELECT'].includes(el.tagName));
};

/** Workbench shortcuts: Ctrl+C/V/D/Z/Y (and Ctrl+Shift+Z), Delete. Not while
 * typing in a field, not in a dialog, not inside the canvas in simulate mode. */
function useShortcuts(ctl: Controller) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (editable(e.target) || (e.target as Element | null)?.closest?.('[role="dialog"]')) return;
      if (ctl.mode === 'simulate' && (e.target as Element | null)?.closest?.('[data-testid="canvas"]')) return;
      if (ctl.draft) return;
      const mod = e.ctrlKey || e.metaKey;
      const k = e.key.toLowerCase();
      if (!mod && (e.key === 'Delete' || e.key === 'Backspace')) {
        if (!ctl.selection.length) return;
        e.preventDefault();
        return ctl.deleteSelected();
      }
      if (!mod || e.altKey) return;
      if (k === 'c') {
        const text = ctl.copy();
        if (text) void navigator.clipboard?.writeText?.(text)?.catch(() => undefined);
      } else if (k === 'v') {
        if (!ctl.clip) return; // the paste event brings the system clipboard
        ctl.paste();
      } else if (k === 'd') ctl.duplicate();
      else if (k === 'z' && !e.shiftKey) ctl.undo();
      else if (k === 'y' || (k === 'z' && e.shiftKey)) ctl.redo();
      else return;
      e.preventDefault();
    };
    const onPaste = (e: ClipboardEvent) => {
      if (editable(e.target)) return;
      const text = e.clipboardData?.getData('text/plain');
      if (!text?.includes('neutralino-designer/nodes')) return;
      e.preventDefault();
      ctl.paste(text);
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('paste', onPaste);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('paste', onPaste);
    };
  }, [ctl]);
}

function Dialogs({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  return (
    <>
      <DraftDialog ctl={ctl} />
      <ExternalDialog ctl={ctl} />
      <AdoptWizard ctl={ctl} />
      <InspectDialog ctl={ctl} />
      <QuickGuiWizard ctl={ctl} />
      <NewWizard ctl={ctl} />
      <JobConfirm ctl={ctl} />
      <DistributeWizard ctl={ctl} />
    </>
  );
}

function Jobs({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  return <JobsPane ctl={ctl} />;
}

/** The logic view over the canvas and the bottom panes (they stay mounted). */
function Logic({ ctl }: { ctl: Controller }) {
  useCtl(ctl);
  return <LogicView ctl={ctl} />;
}

function Workbench({ ctl }: { ctl: Controller }): ReactNode {
  const [confirm, setConfirm] = useState(false);
  useShortcuts(ctl);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 5 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );
  const onDragEnd = (e: DragEndEvent) => {
    const a = String(e.active.id);
    const o = e.over ? String(e.over.id) : null;
    if (!o) return;
    const row = o.startsWith('o:') ? o.slice(2) : o.startsWith('s:') ? o : null;
    if (a.startsWith('p:') || a.startsWith('f:')) ctl.dropNew(a.slice(2), row);
    else if (a.startsWith('o:') && row) ctl.move(a.slice(2), row);
  };
  return (
    <DndContext sensors={sensors} collisionDetection={collision} onDragEnd={onDragEnd}>
      <div className="dz-app">
        <Toolbar ctl={ctl} onRun={() => setConfirm(true)} />
        <div className="dz-main">
          <LeftPane ctl={ctl} />
          <div className="dz-middle">
            <CanvasPane ctl={ctl} />
            <div className="dz-bottom">
              <SimLogPane ctl={ctl} />
              <Jobs ctl={ctl} />
              <RunPane ctl={ctl} />
            </div>
            <Logic ctl={ctl} />
          </div>
          <div className="dz-right">
            <Outline ctl={ctl} />
            <RightPane ctl={ctl} />
          </div>
        </div>
      </div>
      <RunConfirm opened={confirm} onClose={() => setConfirm(false)} ctl={ctl} />
      <Dialogs ctl={ctl} />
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
